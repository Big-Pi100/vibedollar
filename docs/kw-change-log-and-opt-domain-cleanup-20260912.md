# 词级变更日志 kw_change_log + 优化域死表清理 — 2026-09-12

> 触发：owner 两问 —— ① `kw_feedback` 与 `kw_backup` 功能是否重叠？② 现在 agent 和 app
> 的词优化日志有没有记录、能不能找回？如果没有，应该有这个记录。
> 结论：① 字段重叠、职责不重叠，但两表均已停写且"回滚依据"理由消失 → 清理；
> ② **日志是"自愿调用"而非结构必然** —— 三条写词路径里两条完全没接 → 建 `kw_change_log`。
> 决策（owner 2026-09-12）：**新表按词一行**；**两张表并进清理一起清（先 pg_dump 再删）**。

---

## §0 审计结论 ①：`kw_feedback` vs `kw_backup`

### 0.1 列结构（生产实测）

| | 列 | 主键 | 语义 |
|---|---|---|---|
| `kw_feedback` | kw, angle, query_count, hit_count, avg_score, last_observed, status, n_candidates, n_pooled（9 列） | **kw** | 活词**当前累计表现**，随每次查询**原地累加**（一词一行） |
| `kw_backup` | id, kw, avg_score, n_candidates, n_pooled, hit_rate, replaced_by, product, replaced_at, status（10 列） | **id** | 词被换/被停那一刻的**冻结快照** + 决策状态 + 替换目标（一词多行、追加不改） |

- 重叠字段：`kw / avg_score / n_candidates / n_pooled` —— 约占两表列数 60%。
- 交集实测：`kw_backup` 含 4,900 个不同词，其中 **2,687 个（55%）在 `kw_feedback` 中也有**。
- **关系是"派生"不是"双写"**：退役/替换时从 `kw_feedback` 拷一份进 `kw_backup`
  （`optimizer.py` 旧 `replace_low_value` 路径）。故**不算功能重叠**：一个是滚动计数器，
  一个是带状态机（pending/kept/rolled_back/archived）的事件留档。

### 0.2 但两表实际价值均已归零

| 表 | 行数 | 最后写入 | 现状 |
|---|---|---|---|
| `kw_feedback` | 6,711 | **2026-08-29 02:06:06** | A'' 方案（2026-08-29）把表现列并入 `product_keywords` 后停写 |
| `kw_backup` | 6,851<br>rolled_back 2,979 / pending **1,916** / archived 1,282 / kept 674 | **2026-09-08 10:07:54** | `rollback_pending` 停用后停写 |

**关键**：`kw_backup` 的唯一用途是**回滚依据**，而回滚调度已停（2026-09-09
`docs/backend-role-boundary-audit-fix-20260909.md` A1a + 裁决⑥）→ 表内 **1,916 行
`pending` 永远不会被处理**。"留档供回滚"这个保留理由**已经不存在**。

---

## §1 审计结论 ②：词优化日志的实际缺口

### 1.1 落点存在，但依赖调用方自觉

落点 = `optimize_events`（工具 `vibe_opt_log`，`mcp_server.py:2825`）。**问题**：写词表的三个
工具 `vibe_keyword_add` / `vibe_keyword_add_batch` / `vibe_keyword_remove` **内部一行日志都不写**
（只改 `product_keywords` 的 `status/source/kw_type/created_at/removed_at`）。

| 路径 | 代码位置 | 是否留痕 |
|---|---|---|
| agent（MCP 客户端） | 需**主动**调 `vibe_opt_log` | ⚠️ 忘调即无 |
| **app（用户手动加/停词）** | `site/js/app.js:1328` `vibe_keyword_remove`、`:1350` `vibe_keyword_add` | ❌ **完全无**（UI 调完即结束，不补 `vibe_opt_log`） |
| **营销舰队补词** | cron `20 6 * * *` `scripts/sub_operator.py:148` → `mkt_keyword_seed.seed_keywords` → `vibe_keyword_add_batch(source=auto)` | ❌ **完全无** |

补充：app 端**即使有日志也看不到历史** —— `site/js/app.js:1481` 只渲染
`vibe_sub_health` 返回的 `last_opt`（"上次优化 +N −M"）一行，无优化历史列表。

### 1.2 对账实测（覆盖率 43%，09-10 之后断流）

```
近14天  词表新增 5,101 (created_at)   vs  日志 Σn_new_kw    2,206   → 覆盖 43%
近14天  词表停用 3,003 (removed_at)   vs  日志 Σn_replaced  3,434
09-10起 词表新增   175                vs  日志事件 1 条 (n_new_kw=8, n_replaced=3)
09-10起 词表停用     9
```

`optimize_events` **最后一条 = 2026-09-10 00:18:14**（"perf round2: removed 3 zero-hit
words"，n_new=8 / n_replaced=3）。

09-10 之后那 175 个新词的归属实测：

| 来源 | 词数 | 特征 | 日志 |
|---|---|---|---|
| 营销订阅 `vibedollar_mkt_01…08` | **108**（9 订阅 × 12 词） | 全部落在 06:17–06:22 秒级批量 | ❌ 无 |
| **owner 本人账号** `vibedollar_198db5…`（sub 367 42 词 / sub 371 24 词）、`vibedollar_cfbd87…`（sub 375 1 词，另一 customer 账号） | 67 | relay agent 轮次所为 | ⚠️ 仅 8 词有 |

### 1.3 "能不能找回" —— 分三层

| 层 | 可否 | 依据 / 限制 |
|---|---|---|
| **状态层** | ✅ 能 | `product_keywords` 有 `source` / `created_at` / `removed_at` → 可还原"哪天加了什么词、auto 还是 manual" |
| **动作层** | ❌ 不能 | `product_keywords` **12 列无任何 actor 列**（已核）；`optimize_events` 是"按次"不是"按词"，且没调就没有 → **谁做的、为什么、属于哪一批**全丢 |
| **历史层** | ⚠️ 部分抹掉 | 复活逻辑 `created_at=COALESCE(NULLIF(created_at,''), now)` 保留旧值且清空 `removed_at` → 一个词"停用→复活"的中间史不可见 |
| 兜底 | 近似 | 每日 03:00 `ops/pg_backup.sh` 全库 dump 可逐日 diff 重建变更流水 —— 成本高、不可查询，**不是日志** |

**唯一正面样本**：规则化退役段（2026-08-29~09-08）审计完整 —— `optimize_events` 带 800 字
`reason`、11–12 个账号、`auto_retire` 1,291 条。证明机制本身好用，坏在**挂在调用方自觉上**。

---

## §2 `kw_change_log` 设计（owner 定：按词一行）

### 2.1 DDL

```sql
CREATE TABLE IF NOT EXISTS kw_change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,                    -- 'YYYY-MM-DD HH:MM:SS'
    kw TEXT NOT NULL,           -- 已 lower/strip（与 product_keywords 同规范）
    action TEXT,                -- add | revive | update | remove
    via TEXT DEFAULT '',        -- vibe_keyword_add | vibe_keyword_add_batch | vibe_keyword_remove
    source TEXT DEFAULT '',     -- manual | auto
    kw_type TEXT DEFAULT '',    -- entity/tail/competitor/comment
    api_key TEXT DEFAULT '',    -- **actor**（账号）
    sub_id INTEGER DEFAULT 0,
    product_id INTEGER DEFAULT 0,
    batch_id TEXT DEFAULT '',   -- 同一次调用共享（批内可归组）
    prev_status TEXT DEFAULT '',-- 变更前状态（'' = 新词）
    note TEXT DEFAULT ''        -- 可选理由（调用方传入）
);
CREATE INDEX IF NOT EXISTS idx_kwcl_kw    ON kw_change_log(kw);
CREATE INDEX IF NOT EXISTS idx_kwcl_ts    ON kw_change_log(ts);
CREATE INDEX IF NOT EXISTS idx_kwcl_sub   ON kw_change_log(sub_id, ts);
CREATE INDEX IF NOT EXISTS idx_kwcl_batch ON kw_change_log(batch_id);
```

### 2.2 写入点（**结构必然**，不依赖调用方）

| 工具 | action | 说明 |
|---|---|---|
| `vibe_keyword_add` | `add` / `revive` / `update` | 无同词行 → `add`；曾有且 `status='removed'` → `revive`；已 active但改 source/kw_type → `update` |
| `vibe_keyword_add_batch` | 同上（逐词） | 一次调用共享一个 `batch_id` |
| `vibe_keyword_remove` | `remove` | 记 `prev_status`；`force=True` 写入 `note` |

**只记真实变更**：非法词（空/超长）、批内重复、已是 `removed` 的重复请求 → 不记
（日志语义 = "实际发生了什么"）。

### 2.3 新增可选入参（补"为什么"）

- `vibe_keyword_remove(..., note: str = "")`
- `vibe_keyword_add_batch(..., note: str = "")`

可选参数 → 向后兼容，不影响既有 agent/app 调用。

### 2.4 与 `optimize_events` 的分工（不合并）

| | 粒度 | 内容 |
|---|---|---|
| `kw_change_log` | **按词** | 事实流水：谁、何时、对哪个词、做了什么、哪一批 |
| `optimize_events` | **按次** | 决策事件：outcome/reason（800 字）/n_new_kw/n_replaced；`vibe_sub_health.last_opt` 读它 |

两者**保持分离**：粒度不同，强行合并会让"按次决策"与"按词变更"互相污染。

---

## §3 清理清单（4 表）

| 表 | 行数 | 最后写 | **每日复活点（关键）** | 复活调用链 |
|---|---|---|---|---|
| `kw_feedback` | 6,711 | 2026-08-29 02:06 | `feedback._conn() → _migrate` | `product_match._pool_raw → record_kw`（现役管线） |
| `kw_backup` | 6,851 | 2026-09-08 10:07 | `word_optimizer._ensure_opt_tables` | **`consume_feedback`（现役，v3_scheduler 每日）** |
| `optimize_log` | 1,483 | 2026-09-05 12:13 | 同上 + `optimizer._conn()` | 同上 + `check_all_users_commitment`（现役） |
| `eval_pool` | 3,839 | 2026-08-19 16:42 | `monitoring._conn() → _migrate` | `update_circuit`（熔断器，现役） |

> 上一轮清理（76→45→41）没做这一步，所以只 DROP 会被**每天建回来** —— 本轮
> 先删代码里的 CREATE，再 DROP 表。

### 3.1 执行顺序（不可颠倒）

1. 改代码，去掉 4 个 CREATE（§4）
2. 部署 + 重启 + **观察一个调度周期确认无复活**
3. `pg_dump` 4 表 → 双端 md5 校验
4. 逐表 `DROP TABLE`（**不用 CASCADE**）
5. 复核表数 41 → **37**，+`kw_change_log` = **38**

---

## §4 代码改动清单

| 文件 | 改动 |
|---|---|
| `vibedollar_v2/mcp_server.py` | `_init_db` 增 `kw_change_log` + 4 索引 + `optimize_events`（现役写入方自持表）；新增 `_log_kw_change()`；三个词表工具内部自动落日志；`vibe_keyword_remove` / `vibe_keyword_add_batch` 增可选 `note` |
| `vibedollar_v2/pipeline/feedback.py` | `_migrate` 去 `kw_feedback` CREATE；`record_kw` 的 `product_id<=0` 旧路径改 no-op（**已核两个调用方恒传 >0**：`product_match.py:426/474`，`pid` 在 `:255` 已排除 None/0）；`summary` 去掉 `kw_feedback` 兜底；模块 docstring 更新 |
| `vibedollar_v2/pipeline/word_optimizer.py` | `_ensure_opt_tables` 去 `kw_backup` + `optimize_log` CREATE（留 `optimize_events` + `feedback_trust`）；docstring 更新 |
| `vibedollar_v2/pipeline/optimizer.py` | `_conn()` 去 `optimize_log` CREATE |
| `vibedollar_v2/pipeline/monitoring.py` | `_migrate` 去 `eval_pool` CREATE（留 `source_health` / `source_circuit`）；docstring 更新 |
| `vibedollar_v2/pipeline/commitment_guard.py` | 删 `_today_opt_count`（**零调用 + 读已删表**） |
| `publish/vibedollar-skill/SKILL.md` / `SKILL.zh-CN.md` | 工具表补 `kw_change_log` 落点与 `note` 入参说明 |
| `docs/mcp-service-guide.md` | 同上 |

---

## §5 验证方案

| # | 验证 | 判据 |
|---|---|---|
| V1 | app 路径 | `vibe_keyword_add` 后 `kw_change_log` 有 `action=add`/`via=vibe_keyword_add`/`api_key` 行 |
| V2 | 批路径 | `vibe_keyword_add_batch` 12 词 → 12 行**同一 `batch_id`** |
| V3 | 停用路径 | `vibe_keyword_remove(force=True)` → `action=remove` + `prev_status='active'` |
| V4 | agent 路径 | `vibe_opt_log` 仍有 `optimize_events` 行（未回归） |
| V5 | 复活/update 语义 | 同词二次 add → `revive`；改 source → `update` |
| V6 | **无复活** | 部署后跑满 `consume_feedback` + 一轮 `product_match` + `update_circuit`，4 表仍不存在 |
| V7 | 清理完整性 | 表数 38；4 表在 `pg_dump` 中可完整恢复（行数对账） |
| V8 | 编译/语法 | 全部改动文件 `py_compile` 通过 |

---

## §6 残留与风险

1. **09-10 之前的历史无法补齐**：175 词的 actor 只能靠 api_key 归属反推（营销舰队 / 客户账号），
   真实用户若在 09-10 之前手动改过词，**不可追溯**。仅能靠每日 dump diff 近似重建。
2. **app 端仍看不到历史**：本轮只保证"记得下来"；把 `kw_change_log` 渲染成 app 的
   优化历史列表是**独立的前端事项**，未含在本轮。
3. **`feedback_trust`（2 行，2026-08-26）** 仍被现役 `consume_feedback` LEFT JOIN → 保留。
4. `optimize_events` 的 CREATE 同时留在 `word_optimizer._ensure_opt_tables` 与
   `mcp_server._init_db`（幂等双保险），不再依赖死函数的调用时机。
5. **`kw_change_log` 的读取方**：2026-09-12 当晚已补上 —— 新工具
   `vibe_kw_history(subscription_id, limit)`（read 桶/免费）把 `kw_change_log`（按词）
   与 `optimize_events`（按次）合并成时间线，供 **app 词表 tab「优化历史」/ skill agent /
   营销自建 agent 共用**；营销端补种也已开始写 `optimize_events`（见
   `docs/marketing-client-alignment-and-kw-history-20260912.md`）。

---

## §7 执行结果（2026-09-12 23:0x，全部完成）

| 项 | 结果 |
|---|---|
| 代码部署 | 8 个文件 scp + 备份到 `/opt/vibedollar/backup/pre-kwlog-20260912_230731/`；**双端 md5 一致** + `py_compile` 通过；`mcp-server` / `v3-backend` 重启后 active |
| 表结构 | **42 → 38**；4 张死表不存在、`kw_change_log` 已建（13 列 + 4 索引） |
| dump | `backup/legacy_tables_20260912_230903.sql`（9.55 MB，md5 `9b512b429e0a51d2a5e2d8454c1bbf92`）；逐表 COPY 行数 6711 / 6851 / 1483 / 3839 **与库内一致** |
| V1 app 单条 | ✅ `action=add` `via=vibe_keyword_add` + actor/sub_id/product_id + note |
| V2 批 | ✅ 12 词一调 → 同一 `batch_id`（2 add + 1 update），批内重复**不记** |
| V3 停用 | ✅ `action=remove` `prev_status=active` `note=[force] …` |
| V5 复活/接管 | ✅ `revive`(prev=removed) 与 `update`(source auto→manual) 正确区分 |
| V4 回归 | ✅ `vibe_opt_log` 仍写 `optimize_events`（新行 23:08:42） |
| V6 不复活 | ✅ 逐个触发 4 个现役入口（`optimizer._conn` / `feedback._migrate` / `monitoring._migrate` / `word_optimizer._ensure_opt_tables`）+ 真实 `run_product_pipeline(367)` 一轮 → **4 表均未复活**，表数稳定 38 |
| V7 链路 | ✅ `product_keywords.last_observed` → 23:09:28（`record_kw` 的 A'' 路径未被清理打断）；`sub_feedback` 1430 行正常 |
| V8 文档 | ✅ `pg-schema-producers-consumers-20260912.md`：§0.3 / §1 图与表清单 / §3.2+§3.5+§3.7 / §4.9 / §7 附录（38 表）全部更新；`doc_coverage_check.py` → **表数 38、文档缺失 0** |

### 7.1 顺带修复的真缺陷（非本轮引入）

巡检**真跑的那份** `/opt/vibedollar/ops/ops_check.py` 是 **2026-09-12 12:39 的旧版** ——
上一轮的行业清理只部署到 `/opt/vibedollar/scripts/ops/`，而 `inspect.py`（运维机 cron 每小时）
执行的是 `ssh … python3 /opt/vibedollar/ops/ops_check.py`。后果实测：

```
修复前  quality = {"err": "relation \"industry_keywords\" does not exist", "status": "⚠️"}
修复后  quality = {"kw_rate": 99.9, "status": "✅"}
```

同一次修复把 `opt` 段（`today` / `detail` / `starv` 的 `last_opt`）的数据源从死表
`optimize_log` 改为现役 `optimize_events`。**教训：部署必须核对"谁真正被执行"的路径**，
而不是只校验文件到齐。

### 7.2 有意留下的（下轮再议）

- **`opt.starv` 仍列 14 个订阅**（多为 `vibedollar_mkt_*` 营销订阅）：语义 = "近 1h 无新增候选
  且今日无优化动作"。营销舰队本就该被这条推着动，故**未擅自排除**；若判定为噪音，
  可按 `commitment_guard` 的做法排除 `vibedollar_mkt_` / `vibedollar_comp_`。
- **app 优化历史列表**（见 §6.2）。
- **`kw_change_log` 无读取方**（见 §6.5）。
