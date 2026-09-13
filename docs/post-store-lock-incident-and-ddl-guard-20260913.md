# post_store 锁队列停产事故 + DDL-on-init 修复 (2026-09-13)

## 0. 一句话

`post_store.init_tables` 里两条**无条件 `CREATE INDEX IF NOT EXISTS`** 在**每次
`_conn()`（每请求）**都执行；PG 的 `CREATE INDEX IF NOT EXISTS` / `ALTER ... IF NOT
EXISTS` **先拿表锁再判断对象是否存在**（对象已存在也照样排队等锁）。当日 06:43 一条
`cleanup_expired` 的大 DELETE 持有 `RowExclusiveLock` 4.5 小时，于是：

- 每次连接的 `CREATE INDEX idx_post_sub_utc` → 等 `ShareLock`（4h35m）；
- 每个新进程的 `ALTER TABLE post_store ADD COLUMN IF NOT EXISTS pid` → 等
  `AccessExclusiveLock`（0h21m–0h51m）；
- **PG 锁队列**：排在未授予的 `AccessExclusiveLock` 之后的**任何** `AccessShareLock`
  （即普通 `SELECT`）都被堵住 → **post_store 全表访问（含读）不可用**，客户侧
  `vibe_leads` 类请求挂死 28 分钟，`ops_check` 挂死 23 分钟。

## 1. 时间线（业务机 43.160.214.151，均为北京时间）

| 时刻 | 事件 |
|---|---|
| 06:00 | cron `vps_collect.sh`；`scripts/backfill_sub_catalog`（pool-phase 子进程）起 |
| 06:36:40 | `backfill_sub_catalog` 起（pid 3517663） |
| 06:39/06:43 | 旧 v3-backend 的 `run_daily` → `post_store.cleanup_expired()` 发出大 DELETE（backend 3518361） |
| 06:43:56 | `backfill_sub_catalog` 的 `_conn()` → `CREATE INDEX idx_post_sub_utc` 开始等锁（3517664） |
| 10:36 | **我**部署 comment_store 去掉 kw 死的改动 → 重启 mcp-server / v3-backend → 旧 v3-backend 被杀 → **那条 DELETE 变成孤儿**（客户端消失，见 §3），4 个新进程的 `ALTER ... pid` 开始排队 |
| 11:18 | 探针发现：锁等待链 9 个 backend，`SELECT count(*) FROM post_store` 报 `canceling statement due to lock timeout` |
| 11:28 | owner 批准 → 终止 5 个孤儿 backend（DELETE + 2 死客户端 ALTER + 2 死探针读）→ 队列立即清空，读恢复 |
| 11:28:47 | 部署 `post_store.py` 修复 + 重启 mcp-server / v3-backend → 全新进程 init **0.08s** |

## 2. 根因（三层）

1. **热路径 DDL**：`post_store.py` 旧版第 85 行 `CREATE INDEX IF NOT EXISTS
   idx_post_sub_utc` 与第 139 行 `CREATE INDEX IF NOT EXISTS idx_comment_post_id`
   在 `_PG_SCHEMA_DONE` 守卫**之外**（守卫只包住 `pid`/`tsv`/GIN 三条）→ 每次
   `_conn()` 都发一次。R32（2026-08-26）只修了 `ALTER`，漏了这两条 `CREATE INDEX`。
2. **PG 语义**：`... IF NOT EXISTS` **不解锁先行**——先按对象类型取锁（`CREATE INDEX`
   → `ShareLock`，`ALTER TABLE` → `AccessExclusiveLock`），命中已存在才发 NOTICE 跳过。
3. **锁队列连带**：未授予的 `AccessExclusiveLock` 会挡住其后所有锁请求（PG 防饿死），
   于是"只是加个列"的排队把**正常读**也拖死 → 影响面从"新进程起不来"升级为"post_store
   全面不可用"。

## 3. 孤儿事务（重要教训）

10:36 重启 v3-backend 时，**旧进程正在跑那条 DELETE**。进程被 systemd 杀掉后：
- PG 的 backend 仍在执行该语句（不检查客户端存活），
- 但**再没有任何客户端会发 `COMMIT`** → 这条 DELETE **跑完也永远无法提交**，最终只会
  回滚；
- 期间它继续持有 `RowExclusiveLock`，把锁队列的堵塞维持下去。

判定手段（可复用）：`pg_stat_activity.client_port` → `ss -tnp` 看该端口是否有属主；
CLOSE-WAIT 且无属主 = 客户端已消失 = 孤儿。本次 5 个孤儿全部由此定位：
`[53836, 41110, 54678, 49768, 36712]`。

**结论：重启任何服务前，先确认它没有长事务在跑**
（`SELECT pid, now()-xact_start FROM pg_stat_activity WHERE xact_start IS NOT NULL`）。
本次 3h53m 的清理进度 + 4.5h 的 IO 全废。

## 4. 修复（已上线）

`vibedollar_v2/pipeline/post_store.py`：

- 新增 `_pg_column_exists` / `_pg_index_exists`（`information_schema.columns` /
  `pg_indexes` 纯 SELECT，**不拿表锁**）；
- 新增 `_pg_try_ddl`：DDL 前 `SET lock_timeout='3s'`，失败 `rollback` + 告警，**不抛**；
- 新增 `_pg_ensure_schema`：把 PG 侧 7 个对象（`post_store.pid/tsv`,
  `idx_post_tsv_gin`, `idx_post_sub_utc`, `comment_store.tsv`, `idx_comment_tsv_gin`,
  `idx_comment_post_id`）收敛到一处，**先查存在性，只在缺失时才发 DDL**；
- 两条 `CREATE INDEX` 从热路径移出（原 SQLite 分支保留在 `if not is_pg()` 内 —
  注：`db.is_pg()` 自 2026-09-06 起恒 `True`，该分支为死代码）；
- `_PG_SCHEMA_DONE = _pg_ensure_schema(c)`：任一 DDL 被跳过则下次 init 重试（自愈）。

白盒测试：`_tools/test_post_store_ddl_guard.py`（A 对象齐全=零 DDL；B 全缺=7 条限时
DDL；C 拿不到锁=吞异常+返回 False；D catalog 挂=仍自愈；E 源码静态审计）。

## 5. 验证（线上实证）

| 项 | 修复前 | 修复后 |
|---|---|---|
| 全新进程 `init_tables` | **挂 20–51 分钟**（等锁） | **0.08s / 0.05s** |
| `pg_stat_activity` 锁等待 | 9 个 backend | **0** |
| `SELECT count(*) FROM post_store` | `canceling statement due to lock timeout` | 2,204,399 行 ✓ |
| post_store 写入 | 全停 | 行数持续增长（2,202,356 → 2,204,399）✓ |
| 线上文件 md5 | `83a06a54e29282d78b6542191cfb889a` | `73ab31c7dc918cafa06cd6e1f4725652` |

备份：`/opt/vibedollar/backup/post_store.py.pre_lockfix_20260913_112847`（= 旧版 md5）。
服务：mcp-server / v3-backend 已重启为新代码（新 pid 3591689 / 3591692）。

## 6. 残留风险 / 待办

1. **`cleanup_expired` 仍是单条大 DELETE**（本次 4.5h）。修复后它不会再堵死读（没有
   人在它后面排 `AccessExclusiveLock` 了），但仍会长时间占 `RowExclusiveLock` →
   期间**任何 DDL 迁移**都做不了，且下次日跑（06:00 前后）会重演长事务。
   建议：改**分批 DELETE（LIMIT + 循环提交）**。
2. **老代码长命进程**（内存里仍是旧 `post_store`）：`ops_server`(Sep 6)、
   `internal_api`(Sep 11)、`vibedollar-creem`(Sep 11)、`backfill_sub_catalog`(06:36)。
   它们若在长事务期间 `_conn()` 仍会重演排队 → 建议择机重启。
3. **`mcp_server._init_db` 里同类的无条件 DDL**（`uq_delivered_log` /
   `uq_lead_pool_sub_urlhash` / `kw_change_log` 索引）：只在进程启动时咬，未修。
4. **`ALTER ROLE vibedollar SET lock_timeout='5s'`**：可作全局兜底（把"无限排队"变成
   "3–5s 后失败"），代价是合法慢锁也会失败 —— 待 owner 定。
5. **~20 个 `pipeline/daily_collect.py` 僵尸进程**（Aug 25 起每天 06:00 一个，至今
   不死，最久 19 天）：v2 遗留脚本，需单独排查（FD/连接/内存）。
6. 本次被终止的清理**未执行**（行数已因回滚复原）→ 下次日跑仍会删，建议先做 ①②。
