# post_store / comment_store 数据健康治理 (2026-09-13)

> owner 定调：**"我们所有服务根基是 post_store 和 comment_store 的数据健康，务必确保这一点"**。
> 本文 = 体检数字 + 三项加固 + 运行期取证 + 残留清单。例行体检脚本：
> `_tools/store_health.py`（只读，每条查询自带 statement_timeout，可反复跑）。

## 1. 体检结论（2026-09-13 11:36，`store_health.py --quick`）

### 1.1 表 / 索引

| 表 | 总量 | 活元组 | 死元组 | 索引 | last_vacuum | **last_analyze** |
|---|---|---|---|---|---|---|
| post_store | **2,885 MB** | 2,200,062 | 0 | pkey 61 MB / idx_post_sub_utc 102 MB / idx_post_tsv_gin 405 MB | 09-13 06:40 | **`-`（从未）** |
| comment_store | 89 MB | 50,016 | 1,214 | pkey 2,568 kB / idx_comment_post_id 472 kB / idx_comment_tsv_gin 14 MB | 09-10 18:08 | `-` |
| comment_fetch_log | 272 kB | 2,364 | 0 | — | — | — |

全部索引 `indisvalid=t / indisready=t` ✓；`tsv` 生成列无 NULL ✓。
`seq_scan=1,617,702` / `idx_scan=3,761,233`（post_store）— 存在大量全表扫
（cleanup 的窗口函数 + `LOWER(sub)=?` 计数无函数索引，见 §5）。

### 1.2 数据质量

| 项 | 结果 | 判定 |
|---|---|---|
| created_utc 区间 | 06-13 21:25 → 09-13 11:28，零值 0，未来值 0 | ✓ |
| post_id 形态 | 非 reddit id **0**，超长 **0** | ✓ |
| 空 sub / 空 url / 空 title | 0 / 0 / 0 | ✓ |
| 空 body | 652,803（29.6%） | ✓ 链接帖无正文，符合 Reddit 形态 |
| sub 拼写含大写 | **1,165,710 行（53%）**，21,537 个不同 sub | ⚠ 见 §3 |
| comment_store 空 body/sub/post | 0 / 0 / 0 | ✓ |
| comment 命中水位 matched_at 非空 | 3,338（6.7%） | ⚠ 匹配腿活跃度低 |
| **评论挂靠的帖已不在 post_store** | **3,357 / 50,016（6.7%）** | ⚠ 两库保留窗不一致（见 §5） |
| comment 最后抓取 | **09-10 18:24**（近 3 天仅 575 条，近 7 天 42,221 条） | ⚠ 语料停增（见 §5） |
| comment_fetch_log 最后抓取 | 09-09 17:11 | ⚠ 帖评论富集腿早已停 |
| sub_reserve 分层 | deep 60 / high 50 / low 121 | ✓ 覆盖 231 sub |
| post_store 属 deep 的帖 | 140,381 | ✓ |
| delivered_log 保留豁免行 | 868 | ✓ |

## 2. 加固①：清理改「物化 + 分批提交」（原 4.5h 单事务）

**原实现**：`cleanup_expired` / `cleanup_comments` 各两条 `DELETE`，单事务删完
再 commit。当日一条 DELETE 跑了 **4.5 小时**，全程持 `RowExclusiveLock`；进程被
杀则**整批回滚**（4.5h 白跑）。

**关键澄清（体检 + EXPLAIN 修正了当初的判断）**：删除**行数其实很小** ——
`Sep 12 06:42 [v3-scheduler] daily: 清理 post_store=9533`。耗掉 4.5 小时的
**不是删除量，而是执行计划灾难**：

```sql
-- 原写法（禁止再出现）
AND post_id NOT IN (SELECT post_id FROM (
      SELECT post_id, row_number() OVER (PARTITION BY sub ORDER BY created_utc DESC) rn
      FROM post_store WHERE ...) t WHERE t.rn <= 3000)
```

线上 `EXPLAIN`（2026-09-13 12:11）：

```
基线 (NOT IN) : Index Scan on post_store  (cost=274535.39..129538196771.53)
                Filter: (... AND (NOT (SubPlan 3)))
                SubPlan 3 -> Materialize  ← 110 万行结果集被**逐外层行重扫**
新写法 (NOT EXISTS): Hash Anti Join  (cost=455622.04..715813.14)
```

→ PG **不能**把带 `WindowAgg` 的 `NOT IN` 子查询 hash 化，退化成
`Materialize` + 每外层行重扫 110 万行 = O(220 万 × 110 万) 比较，
代价 **1,295 亿**；改写为 `NOT EXISTS`（反连接）后走 **Hash Anti Join**，
代价 **71.6 万 —— 便宜约 18 万倍**。这既是当日 4.5 小时 DELETE 的真因，
也是新分批版物化 12 分钟不结束的真因（同一个子查询）。

**实测对照（2026-09-13 12:19，只读计数，同一 SQL 语义）**：

| 形态 | 待删行数 | 耗时 |
|---|---|---|
| 新 `NOT EXISTS`（非 deep 分支） | **8,612** | **9.02 s** |
| 新 `NOT EXISTS`（deep 分支） | 0 | 0.115 s |
| 旧 `NOT IN`（非 deep 分支） | — | **>10 分钟未完成**（timeout 杀掉） |

→ 待删集合只有 **8,612 行**（旧版 4.5 小时 = 9k 行删除量 + 1,295 亿代价的子计划），
新形态 **9 秒**完成物化，之后 1 批（≤2 万）即可删完。

**产线端到端实测（12:23，用新代码手动补做当日被中断的例行清理）**：

```
[post_store] cleanup 待删集物化: 8625 行 / 14.9s
cleanup_expired  -> 删除 8625 行 / 19.5s      ← 旧形态同操作: 4.5 小时
cleanup_comments -> 删除 0 行 / 0.3s
post_store live=2218460 dead=9556  last_analyze=12:23   ← 补上了 §1.1 的 '-'
lock_waiters=0   tsv_null=0   comment_matched=3338
```

**advisory 互斥在产线生效的实证**：新 v3-backend 12:14:03 的 daily 打出
`[post_store] cleanup_expired: 已有清理在进行 — 本次跳过` —— 当时那个旧形态
孤儿会话仍持锁，互斥正确挡住了并发清理。

**新实现**（`vibedollar_v2/pipeline/post_store.py`）：

```
① 物化（只读）: INSERT INTO _expired_ids (post_id)
                 SELECT p.post_id FROM post_store p
                 WHERE p.created_utc < ? AND <deep|非deep 谓词>
                   AND NOT EXISTS (窗口子查询 t WHERE t.post_id = p.post_id AND t.rn <= 3000)
                   AND NOT EXISTS (delivered_log d WHERE d.post_id = p.post_id)
   → 对 post_store 只取 ACCESS SHARE（不挡读、不挡写）；NOT EXISTS 让 PG 走 Hash Anti Join
② 分批删除:     WITH d AS (DELETE FROM post_store WHERE post_id IN
                   (SELECT post_id FROM _expired_ids LIMIT 20000) RETURNING post_id)
                 DELETE FROM _expired_ids WHERE post_id IN (SELECT post_id FROM d)
   → 每批 ≤2 万行、**独立短事务**；批间可自由 DDL/写入；中断只丢最后一批
③ 收尾: DROP 队列表 + ANALYZE post_store（补规划器统计）
```

常量：`CLEANUP_BATCH=20000` / `CLEANUP_MAX_BATCHES=300` / `CLEANUP_BUDGET_S=1200`
（时间预算到即停，剩余留到下轮）。

**运行期取证**（12:03，物化进行中）：

```
pg_locks:  3599607 | post_store | AccessShareLock | granted=t     ← 只有读锁
lock_waiters=0        long_txn(>60s)=1（就是这条只读物化，不持表写锁）
post_store 行数在物化期间持续增长（写入不受影响）
```

## 3. 加固②：tier 判断与保底窗口改 `LOWER(sub)`（防大小写静默误删）

源数据 sub 大小写混杂（`DogAdvice` / `AI_Agents` / `AskMarketing` …），而
**匹配侧本来就全是 `LOWER(p.sub) IN (清单)`**（`fts_match` / `fts_match_comments`
/ `product_match` / `product_sub_list` 去重）。只有 cleanup 是精确大小写比较：

- `sub IN (SELECT sub FROM sub_reserve WHERE tier='deep')` → **拼写不同的 deep sub
  会被当浅层按 7 天删**（静默数据损失）；
- `PARTITION BY sub` → 每 sub 保底 3000 被拆成多份。

现统一 `LOWER(sub)` + `PARTITION BY LOWER(sub)`。

**实测（重要）**：`deep 清单 60 个，精确命中 post_store 的只有 45 个，
`LOWER` 命中 60 个` → **15 个 deep sub 存在大小写拼写差异**；但
`>7 天 且 LOWER(sub) 属 deep 而精确拼写不在 deep 清单` 的行数 = **0**，
`split_subs = 0`（同一 sub 的拼写是自洽的，没有一 sub 多拼写）。
→ 结论：**结构缺陷真实存在，但今天还没有造成实际误删**（已修，属预防性）。
另：`comment_store` 同项 `cmt_split_subs = 0`。

## 4. 加固③：互斥 + 统计

- `pg_try_advisory_lock`（key `post` / `cmnt`）— 防两个进程/服务同时清理同一批行；
  `finally` 里 `pg_advisory_unlock_all()`（连接进池必须显式释放），拿不到锁则
  跳过并打日志。
- 清理后 `ANALYZE`（post_store / comment_store）— 直接补上 §1.1 的
  `last_analyze='-'` 缺口。

白盒测试：`_tools/test_cleanup_batching.py`（150 万行 → 75 实批 + 1 终止空批、
每批 commit、零大单条 DELETE、LOWER 归一、豁免子句、预算到即停、unlock 必执行）
+ `_tools/test_post_store_ddl_guard.py`（DDL 守卫）全绿。

## 5. 残留 / 待议（按优先级）

| # | 事项 | 说明 / 建议 |
|---|---|---|
| 1 | ~~comment_store 语料停增~~ | **已做（见 §7）**：`sub_pull.refresh_stale_comments()` = sub 锚点刷新，已上线。根因是 `enqueue_bulk_pull` 对**已在池**的 sub 直接跳过 |
| 2 | ~~物化仍慢（12 分钟）~~ | **已修**：`NOT IN` → `NOT EXISTS` 反连接（代价 1295 亿 → 71.6 万，见 §2）。残余成本仅剩窗口排序本身（同 sub 110 万行） |
| 3 | 评论 → 帖孤儿 3,357 行 | 两库保留窗不一致（帖 7 天/90 天 vs 评论 90 天）。评论匹配用 sub 锚点不受影响，但"评论看上下文"会取不到原帖 |
| 4 | `LOWER(sub)=?` 无函数索引 | `sub_pull.py:202/205` 的 `COUNT(*) ... WHERE LOWER(sub)=?` 是全表扫（seq_scan 160 万+ 的来源之一）。建议加 `post_store(LOWER(sub), created_utc)` / `comment_store(LOWER(sub))` 函数索引（需 `CREATE INDEX CONCURRENTLY`，安静窗口做） |
| 5 | 两表 autovacuum | comment_store 死元组 1,214（09-10 起未 vacuum）；大删后建议人工 `VACUUM (ANALYZE)` 一次 |
| 6 | 时间预算语义 | 现 `CLEANUP_BUDGET_S` 从物化起算；物化已快，改为**从 drain 起算**更严谨（可选） |
| 7 | 清理量口径 | 每日实际删除量很小（09-12 为 9,533 行）→ 若希望真正收缩 2.9 GB 表，需重新审视"每 sub 保底 3000"容量口径（当前 21,537 sub × ≤3000 保护了绝大多数老帖）。**✅ 2026-09-16 已处理**：口径改为**上限语义**，且**上限 = 该 sub 的取货帽**（**帖与评论共用同一套**按订户分档 300/1500/800；deep 30000，见 `core/02` §5 与 unified §0.2 方案 A；逆测 `tests/test_retention_ceiling.py` 33/33）→ 实测首轮一次性删 **2,144,478 行**（`post_store` 6,488,492 → 4,344,014，−34%） |
| 8 | `work_mem=4MB` / `shared_buffers=128MB` | 线上 PG 参数偏小（2.9 GB 表、排序易落盘：库累计 `temp_bytes=5.2 GB / temp_files=1060`）。可评估调大 work_mem |
| 9 | `mcp_server._init_db` 同类无条件 DDL | 只在进程启动时咬（`uq_delivered_log` / `uq_lead_pool_sub_urlhash` / `kw_change_log` 索引），同法加存在性检查 |

## 6. 部署与进程状态（2026-09-13 12:0x）

| 项 | 值 |
|---|---|
| 线上 post_store.py | `9e2def94e9c58cb28556c54f46ad7709`（分批 + NOT EXISTS 版） |
| 备份链 | `…pre_notexists_20260913_121205`（=`87a8c01f…` 分批版）/ `…pre_batchcleanup_20260913_115653`（=`73ab31c7…` DDL 守卫版） |
| v3-backend / mcp-server | 11:28:47 重启（DDL 守卫版）→ 11:56:53（分批版）→ 12:12:05（NOT EXISTS 版） |
| internal_api / ops-server / vibedollar-creem | 12:00 前后重启 → 不再有持旧代码的长命进程 |
| 旧 `backfill_sub_catalog`（跑了 5h20m，一直被锁堵） | 已 kill；supervisor 已起新进程（新代码，不再发 DDL） |
| 单条大 DELETE / 旧形态孤儿物化 | 均已 `pg_terminate_backend` 终止（客户端已死 → 跑完也无法提交） |

## 7. ① sub 锚点评论刷新（评论语料保活，已上线）

**背景**：`enqueue_bulk_pull` 对**已在池**的 sub 直接跳过（`reason=in_pool`）→ 只有新加
sub 才有新评论；线上 `comment_store` 最后写入停在 **2026-09-10 18:24**，207 个锚点里
**152 个陈旧 >3 天 / 50 个从未有评论** → 评论线索枯竭。

**owner 定调（2026-09-13）**：「评论与帖子无需考察对应，对我们来说都是独立线索」
「评论搜索也应该和帖子一样，用 sub 做锚点」→ 新增 `sub_pull.refresh_stale_comments()`：

- **锚点** = `product_sub_list`(active 订阅) ∪ `sub_monitor`(active 池内)，归一化去重
  = **207 个**；
- **陈旧判定** = 该 sub 在 `comment_store` 的最新 `fetched_at` < now-3d（从未拉过 = 最陈旧）；
- **优先级** = 从未拉过 → 最久未拉；
- **每轮上限** `REFRESH_COMMENTS_MAX_SUBS=60` → 207 锚点约 **3.4 天轮一遍**；
- **拉取** = `fetch_subreddit_comments_roll(sub, days=7, cap=3000)`
  → `post_store.upsert_comments`（按 comment_id 幂等）；
- **守卫** = 撞 429（`provider._RATE_LIMITED` 变化）立即收尾整轮 / `source_circuit` open
  直接停 / 单 sub 异常隔离不影响其余；
- **入口** = 调度器 `run_daily` 的 `-3.4c` 步骤（每日一轮）+ CLI
  `python -m vibedollar_v2.pipeline.sub_pull --refresh-comments
  [--max-subs N] [--stale-days N] [--days N] [--sub NAME] [--dry-run]`。

**验证（2026-09-13 12:36，线上）**：

```
dry-run  : anchors=207 stale=202 picked=60 skipped_fresh=5
真跑 3 个 : refreshed=[agency, appideas, army]  n_comments=3495  errs=0
comment_store: 50016 → 53511 行
最后写入   : 2026-09-10 18:24 → 2026-09-13 12:36
```
（日志里的 `ArcticShift HTTP 422 (瞬时)` 是 provider 自身重试告警，最终 `errs=[]` 全成功。）

白盒测试 `_tools/test_comment_refresh.py`：陈旧判定 / 优先级 / 每轮上限 / 429 中断 /
熔断 / 异常隔离 / dry-run / 入库载荷 / 锚点 SQL 形状 — 全绿。

**新评论如何变成线索**：`comment_store` 的匹配水位是 `matched_at=''`，
30min 管线轮（`run_product_pipeline`）自然接管新行 → 无需在刷新里显式触发匹配。

*（另：部署后另起一轮 `--max-subs 60` 后台补跑，把停更 3 天的语料一次性追回。）*

## 8. 并发/接续关系审计（owner 2026-09-13 追问："post 拉取和 comment 拉取是接续还是并行？确保没有冲突，别按下葫芦起了瓢"）

### 8.1 拉取腿全景（谁在调 Arctic）

| 腿 | 执行体 | 内容 | 并行关系 |
|---|---|---|---|
| **v3 tick** | v3-backend **单线程主循环** | post 拉取（池内到期 sub）→ **接续**：评论锚点刷新（每 20 轮 1 个陈旧 sub） | 同线程串行，无并行 |
| v3 bulk-pull worker | v3-backend **独立 daemon 线程** | `sub_pull_request` 队列：**同一请求内 posts → comments 接续** | 与主循环并行（既有设计） |
| **relay C2** | 独立进程（`_pool_phase_supervisor.sh`） | `scripts.backfill_sub_catalog`：sub 元数据 + 体量回填（每 sub ≤100 帖，`--min-interval 2.5`，≈900–1,400 请求/小时） | 与上面全部并行（既有设计） |
| relay P1 / P2 | 独立进程 | `scripts.shallow_pool_sweep`：**同一 sub 内 `for kind in (posts, comments)` 严格接续**，每 kind 有 `min_interval` 节流；阶段间由看守逐段等待 | 同上 |
| CLI `--refresh-comments` | 独立进程（一次性） | 评论锚点大批补跑 | 同上 |

**结论：帖子与评论的拉取在每一条腿内部都是「接续」的**（relay 是 sub 内 posts→comments 串行；
v3 tick 是 post 拉取 → 评论刷新串行）。跨腿之间是并行（多进程/多线程），这是既有设计。

### 8.2 冲突判定

- **数据层：无冲突** —— `upsert_posts` / `upsert_comments` 按主键幂等
  （`INSERT OR IGNORE` → `ON CONFLICT DO NOTHING`）+ 短事务；评论刷新只写
  `comment_store`，完全不碰 `post_store`。
- **锁层：无冲突** —— 两边都是行级/短事务；`cleanup_expired` 的 advisory lock 与它们无关。
- **API 层：共用 Arctic 配额，无跨进程互斥**（`_RATE_LIMITED` 是**进程内**全局变量）。
  并发时可能互相挤到 429；各方都有自己的退避：v3 tick 指数退避 + 整轮让路，
  relay 退出码 3 → 冷却 20 分钟。影响是"变慢"，不是"出错"。

### 8.3 已修掉的唯一真冲突（本次引入 → 本次修掉）

上一版把 `refresh_stale_comments()` 放在 **daily** 步骤里跑 60 个 sub（30–60 分钟）。
而 `scheduler_loop` 是**单线程 while 循环**（pull 60s / pipeline 30min / reserve 8h /
daily 24h 全部内联）→ 那 30–60 分钟里 **post 拉取与 30min 管线一起停摆** = 按下葫芦起了瓢。

**修法**：评论刷新移入 `tick_once` 末尾（`_comment_step`），与 post 拉取**同线程接续**，
每 `REFRESH_COMMENTS_EVERY_TICKS=20` 轮刷 `REFRESH_COMMENTS_PER_STEP=1` 个陈旧 sub
（≈72/天 → 207 锚点约 2.9 天轮一遍，单次 10–30s）；tick 内 429 退避会早返回 →
评论步自动让路；刷新异常吞成 `err` 不影响 post 拉取。daily 的 `-3.4c` 改为**体检打点
（dry_run，只查不拉）**。

### 8.4 线上验证（2026-09-13 13:17–13:21）

```
run_log event=comment_refresh : depression(+2470) stale=139 errs=0   ← tick 内接续步首次触发
run_log event=pull            : 13:18:23 pulled=25 / 13:19:41 pulled=21 / 13:20:52 pulled=12
pull 打点间隔                  : 61 67 86 63 65 61 … 121(含评论步那一轮) …
```
→ 评论步只让**那一轮** tick 长了 ~30–40 秒，前后 post 拉取节奏不变（~61–86s）✓

**语料恢复**：`comment_store` 50,016 → **112,758 行**（+62,742），锚点"陈旧 >3 天"
202 → **139**；CLI 补跑一轮 60 sub 新增 **59,247** 条（0 错误 / 0 限流）。

### 8.5 待议（可选加固）

若想把"共用配额"也变成硬保证，可加**跨进程 API 令牌桶**（DB 行或 advisory lock 控制
全局请求速率）。当前靠各自退避已足够（实测 0 限流中断）。**owner 2026-09-13 决定：不加。**

## 9. 第二批排查（2026-09-13 下午，owner："排查"）

### 9.1 `LOWER(sub)` 函数索引 —— 已建（实测快 ~40×）

**证据**：`sub_pull.account_daily_ingest` 的真实形态
`SELECT COUNT(*) FROM post_store WHERE LOWER(sub)=? AND fetched_at LIKE ?`
→ `Parallel Seq Scan`，**919 ms**，`Rows Removed by Filter: 778,173`×3，
读 210,847 buffers（≈1.6 GB）。一个账号 N 个 sub 就是 N 秒（且它在每次
`enqueue_bulk_pull` 都会被调用）。

**处置**（`CREATE INDEX CONCURRENTLY` — 不阻塞读写）：

```sql
CREATE INDEX CONCURRENTLY idx_post_sub_lower    ON post_store    (lower(sub), fetched_at);  -- 25 MB
CREATE INDEX CONCURRENTLY idx_comment_sub_lower ON comment_store (lower(sub), fetched_at);  -- 976 kB
```

| 同一查询 | 建索引前 | 建索引后 |
|---|---|---|
| `LOWER(sub)='saas' AND fetched_at LIKE '2026-09-13%'` | Parallel Seq Scan **669–919 ms** | Bitmap Index Scan **18.2 ms** |

两条索引 `indisvalid=true / indisready=true` ✓（无 INVALID 残留）。

### 9.2 `work_mem` —— **查证后不改**（无收益 + 内存本就紧）

同一清理物化 SQL：默认 `work_mem=4MB` → **9.18 s**；`SET work_mem='64MB'` → **9.69 s**。
→ **瓶颈不是排序落盘**，调大无收益；且机器 7.6 GB 内存当时仅剩 415 MB free
（40 连接 × 64 MB 反有 OOM 风险）。机器另有 2 vCPU / load 1.8–3.1（CPU 已饱和）。
**结论：不改。**（清理的真瓶颈已由 §2 的 `NOT IN`→`NOT EXISTS` 解决：12 min → 9–15 s。）

### 9.3 v2 遗留采集死循环 —— 已停（**释放 3 GB 内存**）

**发现**：业务机上积压 **20 个** `pipeline/daily_collect.py`（最久 19 天），
`vps_collect.sh`（cron 06:00）**无任何单例保护** → 每天起一个新实例。
它们其实**卡在死循环里持续干活**：

```
日志 /var/log/vibedollar_collect.log（11.7 MB，仍在增长）
  补评论批次: +0 (剩余 100 帖)      ← 反复打同一行
源码 while True: 取 comments<3 的 100 帖 → fetch_post_comments → +0 入库
      → 条件仍成立 → 永不 break
/proc/<pid>/io: rchar = 32 TB (19 天)  ← 单进程
```

- 这些是 **v2 遗留**：写 SQLite `data/posts.db`（v3 grep 确认**完全不消费**），
  却持续调用 ArcticShift `fetch_post_comments`（隐藏的 API 消费者）。
- 合计 **RSS 3,072 MB**（20 × 151 MB）。

**处置**：`pkill -f pipeline/daily_collect.py` + 注释 crontab 中的 `vps_collect.sh`
（备份 `backup/crontab.ubuntu.20260913_134052.bak`，22 行）。

| 指标 | 处置前 | 处置后 |
|---|---|---|
| 进程数 / RSS | 20 / **3,072 MB** | 0 / 0 |
| 内存 free / available | 407 MB / 3,848 MB | **3,170 MB / 6,660 MB** |
| 采集日志 | 11.7 MB 且持续增长 | 停止增长 |

### 9.4 `mcp_server._init_db` 同类 DDL 守卫 —— 已修（2 处）

审计 45 处 DDL：`_migrate_add_column` / `scoring_feedback` / `lead_pool` 加列 /
`uq_delivered_log` / `uq_lead_pool_sub_urlhash` **都已有存在性检查**（PRAGMA 或
`pg_indexes`）。**漏网 2 处**（每次进程启动无条件执行）：

1. `kw_change_log` 的 4 个 `CREATE INDEX IF NOT EXISTS` → 改为先查 `pg_indexes`
   再建（PG 的 `IF NOT EXISTS` 会先拿表锁再判存在）；
2. `ALTER TABLE lead_pool ALTER COLUMN comment_id SET DEFAULT ''` → 该 ALTER 拿
   **ACCESS EXCLUSIVE** 锁，原实现每次启动执行；改为**只在检测到引号污染
   （`''''`）时**才修（线上现值已是 `''::text` → 恒跳过）。

**验证**：全新进程 `_init_db` **0.27 s**（含解释器启动 1.79 s）；重启后
`lock_waiters=0`、8769 在听、`pg_conns=10`。

### 9.5 `comment_store` VACUUM —— 已做

`VACUUM (ANALYZE) comment_store` → 死元组 **1,214 → 1**（表另获统计）。
`post_store` 死元组 9,556（占 0.4%，autovacuum 阈值 20% 会自行处理），不手工 VACUUM。

### 9.6 本批结论

| # | 项 | 结论 |
|---|---|---|
| 1 | `LOWER(sub)` 函数索引 | ✅ 已建（919 ms → 18 ms） |
| 2 | `work_mem` | ✅ 查证**不改**（无收益 + 内存紧） |
| 3 | v2 僵尸采集 | ✅ 已停（+3 GB 内存，去掉隐藏 API 消费者） |
| 4 | `mcp_server` DDL 守卫 | ✅ 已修 2 处（init 0.27 s） |
| 5 | `comment_store` VACUUM | ✅ 已做（死元组 1,214 → 1） |

## 10. C2/P1/P2 接力衔接与"评论深度 vs 新鲜度"分工（2026-09-13 owner："看看"→"A"）

### 10.1 C2 进度（14:07）

| 项 | 值 |
|---|---|
| `sub_catalog` 总 / 未回填 | 27,637 / **2,797** |
| 速率 | ~**900 请求/小时**（日志自报 902/h；每批 1,000 请求 ≈ 67 分钟） |
| ETA | **~3.1 小时**（≈17:10） |

### 10.2 衔接是「接续」，且 relay **自带互斥**

`scripts/shallow_pool_sweep.py` 把 `c2_running` 写进 plan，并带 `--allow-concurrent`
（帮助文本："C2 回填在跑时也强跑（抢限流预算，**不建议**）"）→

- **C2 ↔ P1/P2**：C2 在跑时 P1/P2 不并发抢配额（默认拒绝）✓
- **C2 → P1 → P2**：看守逐阶段等（`wait_c2` → `run_until_done P1` → `P2 --both`）✓
- 我的锚点刷新仅占 ~**8 请求/小时**（P2 1,400/h、C2 900/h）→ 配额上可忽略

**P2 待办（脚本 `--json` dry-run 权威数）**：137 个 hot sub、**6,145 请求**
（帖 2,788 + **评 3,357**）→ ETA **4.4 小时**（按 1,400 请求/小时）。

### 10.3 目标集重叠：81.6%，但缺口按**计数**算 → 稳态不重复

| 集合 | 数量 |
|---|---|
| A = 我的锚点（订阅清单 active ∪ 池内 active） | 207 |
| H = P2 hot（**全部** `product_sub_list` ∪ 近 7 天交付） | 174 |
| **A ∩ H** | **169（81.6%）** |
| A−H / H−A | 38 / 5 |

P2 的评论缺口 = `3000 − count(comment_store where lower(sub)=key)` → 谁后算谁跳过；
只有"同一 sub 同时被两边拉"的竞态窗口才重复（很小）。

### 10.4 发现的真问题：**深度遮蔽**（P2 90 天 vs 本腿 7 天）

P2 用 **`--days 90`** 深挖 hot sub（cap 3000），本腿原用 **`days=7` / cap=3000** →
**本腿先用 7 天数据把计数顶到 3000，P2 就判定"无评论缺口"而跳过深挖**。
实测（14:07）：锚点里近 7 天评论量 ≥2500 的已有 **20 个**（今天 `--max-subs 60
--cap 3000` 那次补跑直接顶满），且 `总 == 7d`（历史深度 = 0）：

```
wicked_edge 7d=3054 总=3054   bjj 2953   handyman 2952   pcmasterrace 2950
unity3d 2936   dogadvice 2931   skincareaddiction 2916   artificialinteligence 2889
```

### 10.5 定调（owner 选 **A**）：本腿只管**新鲜度**，深度归 P2

- `REFRESH_COMMENTS_CAP` **3000 → 300**（7 天窗内最新 300 条）；常量注释写明
  **勿调回 3000**（防回归）；测试 `[K]` 断言 cap ≤500 / 窗口 ≤7 天 / 注释与 CLI 都在。
- CLI 新增 `--cap N`：需要一次性深挖时显式 `--refresh-comments --sub X --days 90 --cap 3000`
  （注意会重新遮蔽 P2 缺口，仅在 P2 无计划时用）。
- 实证（14:14）：`antiwork` 8 → **+299**（总 307）、`vent` 7 → **+277**（总 284）
  —— 都是 9 天未刷的陈旧大 sub，旧 cap 本会拉 ~3000 ✓

### 10.6 P2② 已改「深度口径」（owner 2026-09-13："改成深度口径"）

**原缺陷**：P2 评论缺口是**条数**口径（`3000 − have`），但取货是从最新往回翻的
**原始行** `cap = 缺口` → 对"最新 N 条已在库"的 sub 全落在已存前缀内 → upsert 新增 0
→ **每轮重复、永不推进**（实测 `bjj` have=2953/缺口 47 → 只拉 47 行全是 dupes）。

**改动**（两处，均已上线）：

1. **`comment_store.created_utc`**（`post_store.py`）：provider 一直返回评论的
   `created_utc`/`score`，但 `upsert_comments` 从未落库（score 还硬编码 0）→ 无法判断
   "某 sub 的评论覆盖到多久以前"。现：建表 + `_pg_ensure_schema` 守卫补列（存量行=0
   视为"未覆盖"→ 重拉一次建立深度）+ `upsert_comments` 写入 `score`/`created_utc`。
   实证：刷新 `pchelp` → `created_utc>0` 行 0 → **297**。
2. **`shallow_pool_sweep.plan()` 按 tier 分口径**（与保留规则一致）：
   - **`deep` tier → 深度口径**：保留规则本就是 90 天（无条数帽）→ 目标 = 覆盖到
     `now − days`（用 `min(created_utc)` 判断）；未覆盖则按 **原始行** 取货
     （`DEEP_COMMENT_PAGES=40` 页 ≈ 4000 行，**足以翻过已存前缀**）。
   - **非 deep（low/high）→ 条数口径**：保留规则是"最新 3000 条"→ 目标仍是 3000，
     但取货量改为 **`已存前缀 + 缺口`**（必须翻过前缀才拿得到更老的行）；
   - **每 sub 请求上限**：depth 用 `DEEP_COMMENT_PAGES`，count 用 `SUB_REQ_CAP(120)`。

**P2 新旧对比（`tier=hot` dry-run 实测）**：

| | 改前 | 改后 |
|---|---|---|
| plan 条数 | 137 | 137 |
| 请求合计（帖/评） | 6,145（2,788 / 3,357） | **7,266（2,786 / 4,480）** |
| ETA @1400rph | 4.4 h | 5.19 h |
| 评论口径分布 | 全部 count | **count 96 / depth 40** |

（请求数上升是**真实**的：旧估算偏低，因为那些请求只会拉到 dupes、零进展。）

那 15 个"被顶满"的 hot sub 现在的口径：14 个 → `count raw=3000 req=30`（真能翻过前缀、
拿到缺的那些更老行），`roverpetsitting`(deep) → `depth raw=4000 req=40`；
`wicked_edge`（have 3054 ≥ 3000）→ 评论通道关闭（容量已满，符合保留规则）。
白盒测试 `_tools/test_p2_depth_plan.py`（A–G 七项：depth/count/已覆盖/已满/存量 0 等）全绿。

### 10.7 那 20 个 hot sub 的结论（owner 问："是什么？不在队列中吗？要单独拉取？"）

**名单与分层**（锚点内近 7 天评论 ≥2500，`总 == 7d` = 历史深度 0）：
`wicked_edge 3054 / bjj 2953 / handyman 2952 / pcmasterrace 2950 / unity3d 2936 /
dogadvice 2931 / skincareaddiction 2916 / artificialinteligence 2889 /
selfimprovement 2881 / malegrooming 2871 / roverpetsitting 2869 / askgaybros 2867 /
puppy101 2825 / lgbt 2817 / fashionreps 2804 / newtubers 2790 / army 2772 /
techsupport 2729 / dogs 2689 / vancouver 2682`
→ **15 个 `low` + 4 个 `high` + 1 个 `deep`(`roverpetsitting`)**。

**在不在 P2 队列**：15/20 在 plan 内（主要为**帖子**补量）；评论通道原来只有
44–318 条缺口 → 只拉 1 页 dupes、零进展。另 **5 个根本不在 plan 内**
（`dogadvice / malegrooming / puppy101 / newtubers / dogs`）—— 它们**不在 `sub_catalog`**，
而 P2 `plan()` 只遍历 `sub_catalog` → P2 永远看不见它们。

**要不要单独拉**：
- 那 14 个非 deep 的（low/high）：**不需要**额外动作 —— 已由 §10.6 的 count 口径修复覆盖；
  而且**深挖对它们本就无意义**（保留规则只留最新 3000 条，更老的行会被 `cleanup_comments` 删）。
- `roverpetsitting`(deep)：**已由 depth 口径自动纳入**（无需单独拉）。
- **那 5 个不在 `sub_catalog` 的**：P2 看不见 → 要么把它们补进 `sub_catalog`，
  要么用 CLI 定向拉（`--refresh-comments --sub X --days 90 --cap 3000`）。**待办**。

## 11. sub_catalog 缺口治理（2026-09-13 owner："真正要查的是 sub_catalog 为什么有缺口"→"1+2，3 下调门槛到 50"）

### 11.1 根因（代码级确认）

- `sub_catalog` 的**唯一写入方 = 枚举扫描** `scripts/sub_catalog.py --scan`
  （服务端过滤 `…/subreddits/search?min_subscribers={min}`，见该文件 L242），
  默认门槛 **5000 订阅**（实测：`subscribers<5000` 行数 = 0、`subs=0` 行数 = 0）。
- **没有任何"写穿"路径**：`product_sub_list`（agent 加搜索面）与 `sub_monitor`
  （入池）的写入路径**从不登记目录**。
- C2（`backfill_sub_catalog`）**只回填已有行的体量**（`fetched`/`posts_90d`），不新增行。

**后果闭环**：P2（`shallow_pool_sweep.plan()` 只遍历 `sub_catalog`）与 B3
（`sub_discovery` 只在目录内词法匹配）都看不见这些 sub → 用户/agent 自己要的
niche sub 永远补不上货、也永远不会被推荐。

### 11.2 缺口量化（治理前）

| 集合 | 总数 | 不在 `sub_catalog` |
|---|---|---|
| 锚点（订阅 active ∪ 池内 active） | 207 | **45（21.7%）** |
| 有评论的 sub | 445 | 64 |
| 出过线索的 sub | 1,156 | **145（12.5%）** |

缺失名单正是客户要的 niche 面：`buildinpublic / n8n / postgres / seogrowth /
saassales / scaleinpublic / befreelance / dogwalking / sweatystartup / buhaydigital …`

### 11.3 ①②③ 已实施与验证

| # | 动作 | 结果 |
|---|---|---|
| **①** | **写穿登记** `post_store.catalog_ensure(sub, conn=None)`：在 `sub_pull.ensure_sub`（入池）与 `mcp_server.vibe_sub_list_update`（agent 加清单）时缺行即插（`fetched=0 / num_posts=-1 / subscribers=0`）；并行把 C2 的 `USABLE` 放宽为 `over18=0 AND (num_posts>=50 OR num_posts<0)`（否则登记行永远补不上体量） | 线上探针 `__writethrough_probe__`：首次 True / 再次 False（幂等），行形态 `(0,-1,0)` ✓（探针已清理） |
| **②** | **存量补登记** `scripts/sub_catalog.py --register-used`（四路并集：订阅清单 ∪ 池 ∪ 评论语料 ∪ 出过线索，`NOT EXISTS + ON CONFLICT` 幂等） | 在用并集 **1,401** 个 → **新登记 210 行**；`catalog_total` 27,637 → **27,847**；**锚点缺口 45 → 0** ✓；C2 待补自动 7 → **210**（下轮补体量）；P2 立即可见（`n8n 帖缺 2829 / postgres 2986 / seogrowth 2882 / saassales 2185`） |
| **③** | **枚举门槛 5000 → 50**：`sub_catalog.py --min` 默认值 + crontab 月度枚举（备份 `crontab.ubuntu.20260913_175948.bak`） | 已改 ✓（下次枚举 2026-10-01 04:10） |

白盒测试 `_tools/test_catalog_ensure.py`（A–F：缺行插入/幂等/归一/四路来源/ON CONFLICT/
USABLE 放行 num_posts<0/门槛 50）全绿。

### 11.4 修正一个我此前的误读（重要）

`dogadvice / malegrooming / puppy101 / newtubers / dogs` **本来就在目录里** ——
它们"不在 P2 plan"的原因是**不是 hot**（只在池内，既不在 `product_sub_list`、
近 7 天也没有交付）→ 被 P2 的 `--tier hot` 过滤掉。这是**另一个口径问题**
（P2 只管 hot/deep 储备；池内非 hot sub 目前只由 60s tick 做浅拉），与目录缺口无关。

### 11.5 ③ 引出的两个必须跟进项（时间压力：下一次枚举 2026-10-01）

1. **C2 待补量会暴涨**（门槛 50 → 新枚举进来的行全是 `fetched=0`，每行≈1 请求），
   而接力看守的**阶段1门控** `wait_c2()` 是"轮询到 `sub_catalog.fetched=0` 计数为 0 才进 P1"
   → 10-01 之后 P1/P2 会被**长期饿死**（按下葫芦起了瓢）。
   **建议**：把门控从"全表 fetched=0 = 0"改为**只计在用 sub**
   （`sub_monitor ∪ product_sub_list ∪ comment_store ∪ lead_pool` 引用面），或加时间上限。
2. **枚举本身会变成长爬**（服务端 `min_subscribers=50` 返回量级百倍；当前 cron
   `timeout 5400` + `--pages 2000` + 4s 间隔 → 单次跑不完）。脚本支持
   `--after-latest` / `--cursor-file` 断点续跑 ✓，但需要确认它能被反复触发（月度只跑一次不够）。

### 11.6 门控修复（owner："修"）—— 并修掉一个**运维脚本漂移**事故

**事故（我造成，已回滚）**：我用仓库里的 `_tools/pool_phase_supervisor.sh`
（**旧的 3 阶段版 C2→P1→P2**）覆盖了线上真身 —— 线上其实是**5 阶段版**
（**C2 → C6 → C2' → P1 → P2**，多了 500–5,000 订阅区间枚举 C6 + 新行体检 C2'）。
`diff` 显示 219 行差异。备份在 `/opt/vibedollar/backup/pool_phase_supervisor.sh.pre_gatefix_*`，
**已立即回滚**（线上 md5 恢复 `9106edeb…`），随后把线上真身下载、在真身上打补丁，
并**把它提交进仓库**（此前该脚本从未入库 → 才导致我拿旧版覆盖）。

**门控修复（打在真身上，3 处）**：

1. **门控只计"在用 sub"**：`plan_left()` = `fetched=0` **∩ C2 可处理**
   （`over18=0 AND (num_posts>=50 OR num_posts<0)`）**∩ 在用集合**
   （`sub_monitor ∪ product_sub_list ∪ comment_store ∪ lead_pool`）。
   全表待补仍照旧打印（`plan_left_all`）供观测。
   *（只加"在用"还不够：实测有 3 行在用但 C2 不可处理 → 会让阶段1 永远等不到 0，白耗 8h 预算。）*
2. **阶段1 硬预算**：`WAIT_C2_MAX_ROUNDS`（默认 48 轮 × 600s = **8 小时**）到点即继续
   —— 原 `seq 1 2880` × 600s = **20 天**（注释还写"8 小时窗口"，一并修正）。
3. **C2 在跑时 P1/P2 带 `--allow-concurrent`**（否则 `shallow_pool_sweep` **REFUSE 退出码 3**，
   原看守把 3 一律当 429 冷却 20 分钟 → 接力空转）；并把 rc=3 的两种含义分开记日志。
   `c2_rerun()`（阶段3 C2'）同样改用"在用"完成判据 —— 否则它也会追着几万枚举行长跑。

**验证（18:26:50 重启后）**：

```
阶段1: C2 (P0 体量回填) — 门控=在用 sub (全表待补 61 不挡接力)
阶段1 完成: 在用 sub 体量全覆盖 (目录 27847 行; 全表待补 61)     ← 1 秒完成 (原来空等)
阶段2: C6 小 sub 区间补全 (500–5,000 订阅) —— 目录当前 27847 行
  页 25: 本页 100 入库 — 累计 2483 (游标 …)                      ← 立即推进 ✓
```

**教训归档**：`ops_check.py` §12「运维脚本归属卫生」只覆盖 `/opt/vibedollar/ops` 与
`scripts/ops`，**根目录的 `_pool_phase_supervisor.sh` 不在其内** → 漂移无人发现。
**已补（owner："补"）**：新增清单 + 检查器 + 巡检段
（`scripts/check_systemd_scripts.py --update/--check/--list` + `scripts/systemd-scripts.json`
+ `ops_check.py` §13 `script_drift` + `inspect.py` 渲染 `[漂移]` 告警）——
见 §12。
