# creem subscriptions_store 迁 PG（#3，✅ 已执行 2026-09-06）

## ✅ 执行记录
- `subscriptions_store.py` 双后端 `_connect()`（MODE=postgres → db_conn PG；否则 sqlite 测试回退）——commit `6353917`；服务器同步（hash 一致）
- vibedollar-creem 加 drop-in `pg.conf`（DB_MODE=postgres + DSN）+ 重启；进程 env 实证 PG；服务 active
- 集成验证：临时 PG 行 insert → `mark_status('cancelled')` → **rows_updated=1 / status=cancelled** → 清理（PG 往返 OK）
- 单测：146 passed；2 个 welcome_credit checkout 失败为**既有**（topup 取代 welcome_credit 后测试未同步，与本次改动无关）
- 空 mcp_store.db（0 字节，重启瞬时旧路径触碰）已删除——仅保留 `.frozen-20260906`
- reconcile_creem 执行时须 PG env（文档注明，未改脚本）

## 预检结果（2026-09-06，只读）

**① PG subscriptions 表结构对比（通过）**：PG `information_schema` 实测 10 列与 internal_api INSERT 列集及 SubscriptionsStore DDL **完全一致**——`mark_status`/`get_by_provider_sub_id` 列全在，无崩点。

**② 测试策略（定案）**：双后端同 internal_api——PG 模式 db_conn；否则 sqlite（本地/测试回退，creem conftest tmp 夹具可用）。生产 drop-in pg.conf。

## 问题（实证）
- 升档链（internal_api）在 PG；取消/欠费链原写 sqlite mcp_store.db → PG 订阅行 status 永不更新 → reconcile 不降级（潜在 P0，已修复）。
