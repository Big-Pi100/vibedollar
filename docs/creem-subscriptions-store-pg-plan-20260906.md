# creem subscriptions_store 迁 PG（#3，预检/计划——待审后执行）

## 问题（实证）
- 升档链（internal_api）已在 PG（drop-in pg.conf）；`set_tier` 在 **PG `subscriptions`** 建/更新行。
- 取消/欠费链 `creem_payment/subscriptions_store.mark_status` 仍 `sqlite3.connect(mcp_store.db)` UPDATE → 新 v3 用户的订阅行在 PG，sqlite 侧 0 行 → **status 永不更新 → reconcile 不降级 tier**（取消后仍保档）。潜在 P0（目前无真实订阅者未暴露）。

## 目标
- 状态类事件（cancelled/past_due/unpaid/expired/paused）落到与 set_tier **同一 PG subscriptions 行** → reconcile_creem（PG 侧）能正确置 free。
- creem_events.db（事件流水）保持 sqlite（独立，不动）。

## 方案（草案）
1. `SubscriptionsStore` 改走 `db_conn()`（PG）：`_connect()` 双后端同 internal_api 模式；`mark_status/get_by_provider_sub_id` SQL 不变（? 占位由桥归一）。`_init_db` 确保 PG subscriptions 表存在（IF NOT EXISTS 幂等——与 internal_api 在 PG 建的同一张表）。
2. `reconcile_creem.py` 的订阅状态读取侧确认 PG（其已有 PG 分支 L51 env 判断；核对默认不再落 sqlite mcp_store.db）。
3. 删除/忽略 sqlite mcp_store.db 路径依赖（该文件已冻结 2026-09-06）。

## 预检（dry-run，先做给你审）
- 只读脚本输出：PG `subscriptions` 现有行（1）与状态；sqlite subscriptions 行数（历史测试）——确认无"PG 缺失但 sqlite 有"的在用订阅
- 列出 webhook_service 各状态事件映射 → mark_status 调用点（cancelled/past_due/unpaid/expired/paused/update），确认无遗漏
- 代码 diff 预览（subscriptions_store 改动 + reconcile 校验）

## 验证
- 单测：creem_payment/tests 现有 webhook 流（fake internal/subs store）适配 db_conn PG（测试库用临时 PG？——沿用 conftest 结构改 fake store）
- 实测（沙箱无真实订阅）：构造 cancelled 事件 → 确认 PG subscriptions.status 更新；reconcile 后 PG api_keys.tier 降级逻辑单测
- 服务重启后 creem_webhook 验签/事件正常

## 回滚
- subscriptions_store 改动可 git revert；PG 无破坏性变更（仅 UPDATE 既有行 + IF NOT EXISTS 建表）
- 冻结的 sqlite 文件保留备份可还原

## 关联
- 盘点文档 #3；与已关闭的老用户迁移无关（纯数据层收敛）
