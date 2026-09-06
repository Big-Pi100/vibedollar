# SQLite 遗留盘点（2026-09-06，只盘点不删改）

> 背景：db.py 已 PG-only（e2dfc48）。本盘点回答"还有谁在碰 sqlite / mcp_store.db / marketing.db"，区分**可归档遗留**与**仍在跑的业务路径（需裁定）**。

## ✅ 裁定①核实结论（2026-09-06 追加——非计费断裂）

- **internal_api 已是双后端**：`_connect()` 在 `VIBEDOLLAR_DB_MODE=postgres` 走 `db_conn()`；服务有 systemd drop-in `pg.conf` 注入 PG env → **生产 set_tier/add_credit 写 PG**（与 v3 同库）。服务器版与 repo 内容一致（早前 hash 差异为 CRLF 假象）。
- PG 侧 `api_keys / credit_logs / subscriptions` 三表齐，SQL 可直接跑。
- **端到端实证**：08-21 唯一一次 creem `checkout.completed`（welcome_credit，key `vibedollar_088f…`）→ internal `add_credit 200×2` → PG `credit_logs` 6 行落账。
- 08-21 后零 webhook / 零 internal 调用 → **无真实交易 = 尚无 v3 付费客户（非"付费静默失败"）**；08-12 曾有一次 pro 尝试（GET checkout 302，key `vibedollar_54162…` 不在 PG、无 completed 事件）。
- 原"断裂 P0"假说基于 P1（`5e5e642`）之前的纯 sqlite 代码——**不成立**，internal_api 无需改码。
- 遗留噪音：09-05 起每小时 `POST /creem/checkout` 422——**已确认 = VPS 巡检脚本**（malformed body 探测，非支付流量，无影响）。

---

## A. 支付/tier 路径（2026-09-06 裁定①核实后——状态更新，勿再判"sqlite 直连"）

| 位置 | 实际数据层（实证）| 说明 |
|---|---|---|
| `internal_api.py`（active :8771）| **PG**：`_connect()` 双后端 + drop-in pg.conf → `db_conn()`；写 PG `api_keys/credit_logs/subscriptions` | 08-21 add_credit 端到端成功实证；无需改码 |
| `creem_payment/subscriptions_store.py` | 仍 `sqlite3.connect` mcp_store.db（cancelled/past_due… 状态更新）| **遗留死写**：v3 不读 sqlite subscriptions 决策 tier（tier 只读 PG api_keys）→ 无功能影响；可停用/改走 PG 或归档（裁定 2）|
| `creem_payment/events_store.py` | creem_events.db（独立事件流水）| 保留 |
| `payment/db.py` / `scripts/reconcile_orders.py` | 境内微信支付 store（sqlite）| 境内网关是否仍部署需业务确认 |
| `scripts/reconcile_creem.py` | 对账（默认 sqlite mcp_store.db；PG 分支 L51）| 手工工具；按 env 走 |
| `scripts/outreach_mail.py` | 现走 PG | 无需处理 |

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

## 待你裁定（按序，2026-09-06 更新）

1. ✅ **裁定①（内部 tier 路径）已核实**：internal_api = PG（drop-in pg.conf + 双后端），08-21 端到端实证——**无断裂、无需 A2 改码**。
2. ✅ **sqlite 31 老用户**：用户确认**全为测试账号，不迁移**（项目已关闭，见 legacy-users-migration-project-20260906.md）。
3. ⏳ **creem subscriptions_store 迁 PG**（潜在 P0：取消/欠费后 PG 订阅行 status 不更新 → tier 不降级）——用户已裁定"排"，dry-run 预检清单见 `creem-subscriptions-store-pg-plan-20260906.md`，待审后执行。
4. ✅ **B 组归档已执行**（`8a91bc6`）：6 个一次性 sqlite 脚本 git mv → `docs/archive/sqlite-legacy-20260906/`；qa_* 与 test_compat_bridge 留档待裁。
5. ✅ **C 组清理已执行**（`8a91bc6`）：18 个 vibedollar_v2 模块死 `DB_PATH` 常量清零（py_compile 全过、零残留）+ deploy service 模板 `VIBEDOLLAR_DB` 行移除（mcp 保留 V3_SWITCH）；服务器已同步 + 重启 + MCP 冒烟通过。
6. ✅ **服务器 mcp_store.db 冻结**（2026-09-06）：tar 备份 `backup/sqlite-freeze-20260906/mcp_store.db-20260906.tgz`（141MB）→ 改名 `data/mcp_store.db.frozen-20260906`（纯测试/老 sqlite 数据；creem 下次事件/重启会自建空文件——无害，与 #3 一并治理）。

（本盘点未删改任何文件；仅追加核实结论与状态更新。）
