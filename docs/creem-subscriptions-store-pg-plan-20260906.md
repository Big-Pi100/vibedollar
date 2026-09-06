# creem subscriptions_store 迁 PG（#3，预检/计划——待审后执行）

## ✅ 预检结果（2026-09-06，只读）

**① PG subscriptions 表结构对比（通过）**：PG `information_schema` 实测 10 列 = `id/api_key/tier/status/provider/provider_sub_id/current_period_start/current_period_end/plan_price_usd/created_at`，与 internal_api `INSERT` 列集及 SubscriptionsStore `CREATE TABLE IF NOT EXISTS` DDL **完全一致**（含 status 默认 'active' 语义、text 类型）——`mark_status`/`get_by_provider_sub_id` 的 UPDATE/SELECT 列全部存在，**无列不匹配崩点**。

**② 测试策略（定案）**：`SubscriptionsStore._connect()` 采用与 internal_api **相同的双后端模式**——`VIBEDOLLAR_DB_MODE=postgres` → `db_conn()`（PG）；否则 sqlite（**测试/本地回退**，creem conftest 现有 tmp sqlite 夹具继续可用、本地无 PG 也能跑单测）。生产给 vibedollar-creem 服务加 systemd drop-in `pg.conf`（同 internal_api/mcp 先例）→ 状态事件落 PG。reconcile_creem 读取侧执行时须 PG env（已有 PG 分支，默认仍 sqlite 需注意——纳入改动清单强制 PG 或文档注明）。

## 问题（实证）
- 升档链（internal_api）已在 PG（drop-in pg.conf）；`set_tier` 在 **PG `subscriptions`** 建/更新行。
- 取消/欠费链 `creem_payment/subscriptions_store.mark_status` 仍 `sqlite3.connect(mcp_store.db)` UPDATE → 新 v3 用户的订阅行在 PG，sqlite 侧 0 行 → **status 永不更新 → reconcile 不降级 tier**（取消后仍保档）。潜在 P0（目前无真实订阅者未暴露）。

## 目标
- 状态类事件（cancelled/past_due/unpaid/expired/paused）落到与 set_tier **同一 PG subscriptions 行** → reconcile_creem（PG 侧）能正确置 free。
- creem_events.db（事件流水）保持 sqlite（独立，不动）。

## 方案（草案）
1. `SubscriptionsStore._connect()` 双后端（同 internal_api）：PG 走 `db_conn()`；`_init_db` 幂等 IF NOT EXISTS（列与 PG 现存一致，已验证）。
2. vibedollar-creem 服务加 drop-in `pg.conf`（DB_MODE=postgres + DSN），重启。
3. `reconcile_creem.py`：执行时强制/文档注明 PG env（读取 PG subscriptions）。
4. 清理：sqlite mcp_store.db 路径依赖（文件已冻结 2026-09-06；creem 自建空文件无害）。

## 验证
- 单测（本地 sqlite 回退不破坏现有 conftest）：webhook 流 mark_status 覆盖 cancelled/past_due/unpaid/expired/paused/update
- 服务器集成（读 PG）：构造 cancelled 事件 → 确认 PG subscriptions.status 更新；reconcile 后 api_keys.tier 降级（dry-run 先行）
- 服务重启后 creem webhook 验签/事件正常

## 回滚
- subscriptions_store 改动可 git revert；PG 无破坏性变更（UPDATE 既有行 + IF NOT EXISTS）
- drop-in 移除即回 sqlite（测试路径）

## 关联
- 盘点文档 #3；与已关闭的老用户迁移无关（纯数据层收敛）
