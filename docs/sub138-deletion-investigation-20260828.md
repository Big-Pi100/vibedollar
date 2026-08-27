# #138 订阅消失根因调查报告（2026-08-28 04:14 核实确认）

> 来源: 用户公网 MCP 实证 + VPS 数据核实（本报告）
> 结论: **138 被 R19（08-26）去重清理误删——"保留旧 cancelled 行、删除新 active 行"的去重缺陷（与 api_keys 误删事故同源，第二次表现）**

## 一、核实证据（VPS 实测）

### 1. 138 孤儿数据实锤（曾存在且活跃使用中）
```
lead_pool sub_id=138:     683 条候选
scoring_feedback sub_id=138: 90 条评分反馈
```
**683 候选 = 该订阅在正常积累候选——被删前是活跃订阅**（不是废弃行）。

### 2. 该账号订阅现状（944cfb...）
| id | product | status | 创建 |
|---|---|---|---|
| 4 | meal prep app | cancelled | 08-17 13:05 |
| **5** | **reddit lead generation tool...** | **cancelled（旧行被保留）** | 08-17 13:31 |
| 8 | ai coding assistant | active | 08-17 23:34 |
| 137 | email marketing | cancelled | 08-18 |
| 146 | reddit mentions monitor | active | 08-20 |
| 147 | freelance invoicing | active | 08-20 |
| ~~138~~ | ~~reddit lead gen（同 5 产品）~~ | **被删（原 active）** | 08-18~20 |

→ **与推断完全一致：id 5（cancelled）保留，id 138（active + 683 候选）被删**

### 3. 全库重复残留：无（UNIQUE 约束已生效）✅

## 二、根因定性

```
08-17  用户订阅 reddit lead gen（id 5）→ 取消（cancelled）
08-18~20 再次订阅同类 → vibe_subscribe 重复检查只查 active
        （id 5 cancelled 查不到）→ 允许创建 → id 138（active）
08-26  R19 清重复: GROUP BY min(id) → 保留 id 5（cancelled 旧行）
        → 删除 id 138（active 新行）→ 活跃订阅 + 683 候选丢失
```

**缺陷**：R19 去重策略"保留 min(id)（旧行）"未考虑 status——**应保留 active、删除 cancelled**（或保留最近创建的）。与同提交 api_keys 误删事故（GROUP BY 误删 NULL 组）同源。

## 三、善后建议（待用户确认）

### 1. 恢复 138（推荐——active 订阅 + 683 候选）
```sql
-- 前提: id 5 与 138 同 (api_key, product) — UNIQUE 约束会冲突
-- 步骤: 删 cancelled 旧行 id 5 → 恢复 138
DELETE FROM product_subs WHERE id=5;   -- cancelled 旧行（无候选价值）
-- 138 若已物理删除需重建（product/词表/候选关联恢复 — 复杂）
-- 或仅恢复引用关系（若 138 行仍在但 status 改过）
```
**需用户确认**：138 当时的 status（用户在用？）+ 恢复方式（重建订阅 vs 还原孤儿候选到新订阅）。

### 2. 修复 R19 去重逻辑（代码——防第三次）
```
去重策略: GROUP BY api_key, product 时保留 active/最近创建
         （当前按 min(id) 保留旧 cancelled 行 → 缺陷）
```

### 3. 补充检查
```
vibe_subscribe 重复检查只查 active → cancelled 行导致重复创建风险
→ 建议: 重复检查含 cancelled（或 cancelled 行做软删除标记）
```

## 四、待确认
1. **恢复 138？**（你确认 138 原 status——若 active 且在用 → 建议恢复）
2. **修 R19 去重逻辑**（保留 active 删除 cancelled）？
3. **vibe_subscribe 重复检查**含 cancelled？
