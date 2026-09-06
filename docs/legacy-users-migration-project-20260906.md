# 项目：SQLite 31 老用户承接迁移（2026-09-06 立项 → ✅ 已关闭）

> **关闭结论（2026-09-06）**：用户确认 sqlite `api_keys` 31 行**全部为测试账号，不承接、不迁移**。项目关闭，无执行动作。

## （保留的原始立项背景，仅存档）

> 背景：裁定①核实确认 v1/v2 老体系（sqlite mcp_store.db）在 08-24 冻结；`api_keys` 31 行（真实付费 8：hex key pro/starter）与 PG 0 重叠——老用户 key 在 v3（PG）无法使用。立项承接：**把这些付费老用户迁入 PG，使其 key/额度/tier 在现行体系继续有效**。
> —— 用户裁定：均为测试账号，无需承接。原 Q1-Q4 全部作废。

## 1. 目标

- 老付费用户（8 个非 free）与其余老账号（23）按其真实状态进入 PG `api_keys`，key/email/tier/credit_usd 保留
- 迁移后老 key 可在 v3 产品直接鉴权（`vibe_balance`/领取等）——不强制重新注册
- 幂等、可回滚（先备份 sqlite → 迁移脚本 dry-run → 双写校验）

## 2. 待业务确认（决定字段映射与承接口径）

| 问题 | 选项 | 影响 |
|---|---|---|
| Q1 老 key 是否应继续可用 | 迁移即激活 vs 仅存档不激活 | 激活=老用户无感续用；存档=防旧 key 安全面（v1 无 key 轮换）|
| Q2 email 去重冲突 | PG 已有同 email（如已注册新 key）→ 跳过并报告 vs 合并（旧 key 覆盖/绑定）| 决定脚本冲突策略 |
| Q3 credit_usd/usage 口径 | 只迁 api_keys 主行 vs 连带 credit_logs/usage 历史 | 余额需要主行 credit_usd；账单历史可只留对账 |
| Q4 老 8 付费用户当前状态 | 是否还在活跃订阅（sqlite subscriptions 查）| 决定 tier 落 PG 值（pro/starter）是否要续期 |

## 3. 技术方案（草案，待 Q1-Q4 定后细化）

1. **备份**：服务器 `cp data/mcp_store.db backup/legacy-migration-<ts>/`（317MB）+ 记录 sqlite schema 快照
2. **预检脚本**（dry-run）：读 sqlite `api_keys`（31）→ 对比 PG 同 email/同 key → 输出 {可迁, email冲突, key已存在} 三清单；打印 sqlite `subscriptions` 里 8 付费用户 active 状态
3. **迁移脚本**（幂等）：INSERT INTO PG api_keys ... ON CONFLICT(email) 处理（按 Q2）; 保留 account_kind='customer'（若 email 与内部/营销冲突则拒绝）
4. **验证**：迁移后 key 调 `vibe_balance`（PG 读）档位/余额正确；原 sqlite 冻结只读不再写
5. **回滚**：脚本按清单记录插入 id，异常可 DELETE 该批（先备份双保险）

## 4. 执行序

- 待 Q1-Q4 → P1 预检 dry-run（只读，出清单）→ 用户审 → P2 迁移 + 验证 + 提交
- 关联：`docs/sqlite-legacy-inventory-20260906.md` B 组归档可在迁移后并行

## 5. 安全边界

- 迁移不触碰 marketing.db；不触碰 PG internal/营销 key
- sqlite 老库迁移后保留冻结备份，不删除（防老脚本/对账依赖）
