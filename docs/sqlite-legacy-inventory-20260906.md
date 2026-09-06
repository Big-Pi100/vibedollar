# SQLite 遗留盘点（2026-09-06，只盘点不删改）

> 背景：db.py 已 PG-only（e2dfc48）。本盘点回答"还有谁在碰 sqlite / mcp_store.db / marketing.db"，区分**可归档遗留**与**仍在跑的业务路径（需裁定）**。结论先行：**"生产纯 PG" 只对 vibedollar v3 数据层成立**；支付/内部 tier 路径（internal_api / creem_payment）代码仍是 sqlite 直连，服务器上 mcp_store.db（317MB）9-05 仍有写入——**这一块是否仍为 sqlite 事实源，需单独裁定**，未核实前不能宣称全栈无 sqlite。

---

## A. 仍在跑的业务路径——sqlite 直连（⚠️ 需裁定，勿归档）

| 位置 | 用途 | 证据 | 现状/风险 |
|---|---|---|---|
| `internal_api.py`（服务 active :8771）| set_tier 写 subscriptions（sqlite `sqlite3.connect(DB_PATH)` L177/199）| 服务由 drop-in pg.conf 注入 PG 环境——但代码**不读 db_conn**，直连 sqlite 文件 | 若仍被支付回调调用：写 sqlite 的 api_keys/subscriptions 与 PG 里 v3 读的 api_keys 是否同一事实源？**两套 api_keys 表象**——需核实 internal_api 服务器版是否与 repo 漂移（srv hash d1ccf85… 待与 repo 比对）|
| `creem_payment/subscriptions_store.py` | Creem webhook 状态类更新（cancelled/past_due/unpaid/expired）→ mcp_store.db | 服务 vibedollar-creem active；`sqlite3.connect` L36/44 | creem_events.db mtime 08-21（久未写）——近期少触发；订阅状态事实源归属待核实 |
| `creem_payment/events_store.py` | creem webhook 事件流水 → 自身 creem_events.db | sqlite | 事件流水库（独立，可保留）|
| `payment/db.py` / `scripts/reconcile_orders.py` | 境内微信支付 store（sqlite `payment/…`）| sqlite | 境内网关是否还部署/运行？若停用→归档候选 |
| `scripts/reconcile_creem.py` | 对账（默认 sqlite mcp_store.db；有 PG 模式分支 L51）| R25 双后端 | 手工运维工具；触发时按 env 走哪边需确认 |
| `scripts/outreach_mail.py` | 发件落库（已改 db_conn 双后端，注释 L159 历史 sqlite）| 现走 PG | 无需处理 |

## B. 明确遗留/一次性——归档候选（安全，建议移 docs/archive/sqlite-legacy-20260906/）

| 文件 | 用途 | 备注 |
|---|---|---|
| `scripts/cleanup_test_accounts.py` | 清测试账号（直连 mcp_store.db）| 一次性 |
| `scripts/fix_usage_log_dupes.py` | 修 sqlite usage_log 重复 | 一次性（PG 账单已建 usage_log）|
| `scripts/pg_sync_posts.py` | sqlite→PG 帖子同步 | 一次性迁移 |
| `vibedollar_v2/pipeline/migrate_sqlite_to_pg.py` | 全库迁移脚本 | 已完成使命 |
| `scripts/expand_sub_pool_v4.py` | sqlite 词池扩展（v4 旧）| 旧链 |
| `scripts/e2e_creem_smoke.py` / `qa_*.py|sh|json` / `_tools/p3work/pipeline_*.py` | 一次性 e2e/QA | 历史脚本 |
| `scripts/tests/test_compat_bridge.py` | 双后端兼容测试 | db.py 已单 PG → 测试过时（改/删，勿擅自删——按仓库惯例留档待裁）|
| 大量 `docs/*.md` 里 mcp_store.db/sqlite 历史叙述 | 文档 | 历史记录保留，不删 |

## C. 死代码/常量残留（可顺手清，低风险）

- v3 模块里 `DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", …mcp_store.db))` 常量（word_pool/word_optimizer/product_match/post_store/sub_*/metrics/feedback/distill/monitoring/commitment_guard/run_log…）——模块已走 db_conn，**这些常量多数已无引用**（或仅注释提及），清理前逐个 grep 确认
- `deploy/*.service` 里 `Environment=VIBEDOLLAR_DB=…mcp_store.db`（db.py 已不读）→ 可移除（无行为影响）
- 服务器 `data/mcp_store.db`（317MB，9-05 仍写入？）→ **先备份/冻结**，再定迁移或停写

## D. 独立保留（不是"遗留"）

- `marketing.db`（marketing_db.py 独立 SQLite 运营库）+ 依赖它的 scripts/ops_server/ops_check/mkt_check/crawl_daily/casebase_launcher——**活跃，保留**
- `creem_payment/creem_events.db`（事件流水，独立）——保留
- tests/ 里大量临时 mcp_store.db 夹具——测试用，保留

---

## 待你裁定（按序）

1. **A 组支付/tier 路径**：internal_api / creem subscriptions_store 是否仍应写 sqlite mcp_store.db？
   - 选项 A1：确认停用/不再被调用 → 归 B 归档，mcp_store.db 冻结备份
   - 选项 A2：仍在用 → 需排"tier/订阅状态迁 PG"（internal_api 改 db_conn PG + creem store 改 PG/经 mcp 工具），完成才可真·全 PG
2. **B 组归档**：确认清单后执行 `git mv` 到 docs/archive/（沿用此前归档惯例，先备份）
3. **C 组清理**：死 DB_PATH 常量 + service 文件 VIBEDOLLAR_DB 行——是否本次顺手清
4. 服务器 mcp_store.db 317MB：备份后冻结/移除策略

（本盘点未删改任何文件。）
