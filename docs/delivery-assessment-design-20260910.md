# 交付评估 (Delivery Assessment) — 设计记录 (2026-09-10)

> 触发: owner 2026-09-10 定方向 — 性能测试证明全链路分钟级 (非速度问题);
> 若某订阅的真实供给投影**无法完成订阅承诺**, 不应空挂承诺线, 而应向客户给出
> **交付评估: 存量清面 + 增加预期 = 月预期交付**, 让客户心中有数。
> 关联: docs/v22-sub-face-strategy-20260910.md (垂直供给 vs 承诺线一页分析);
> 承诺线语义 (2026-09-08 定稿: 只做累计核算, 非每日门槛, docs/llm-frontend-refactor-design §3.3);
> reserve tiers (deep/high/low by delivered); 面上限探针 (运行中, 供"增加预期"参数)。

## 1. 模型

```
月预期交付 = 存量清面 + 增量预期 × 月剩余天数
约束: 月配额剩余 / 评分活动容量 (领取+评分是客户侧活动, 后端只保证供给)
```

- **存量清面**: 现存候选存量 (lead_pool 中 new/sent 未评部分) 的交付潜力
  = 存量 × 近期通过率 (delivered/submitted, 按订阅近 30 天评分史)。
- **增量预期**: 搜索面 (sub 清单) 日均新增相关供给 × 月剩余天数。
  参数来源: 面上限探针 per-sub 日均 relevant (probe_supply) + 观察期
  compare/ops_check 数据; 清单/词表变化后滚动更新。
- **承诺可达时**: 照常运行 (承诺线 = 系统拉数据能力口径)。
- **承诺不可达时** (判据见 §3 Q3): 向客户呈现交付评估 — 不撤承诺,
  透明给出 现实投影 + 缺口归因 (采集供给不足 / 垂直热度低 / 词面瓶颈),
  支撑客户决策: 请求扩面 / 换垂直 / 接受现实预期。

## 2. 数据源 (全部只读/已有, 零新增采集)
| 组件 | 来源 | 现状 |
|---|---|---|
| 存量 | lead_pool new/sent 计数 | 已有表 |
| 通过率 | 评分史 delivered/submitted | 已有 |
| 增量预期 | 探针 per-sub 日均 + 观察期数据 | 探针运行中 |
| 配额 | 月度 quota / 已用 (vibe_balance/usage) | 已有 |
| 面/词表状态 | 订阅清单 + 关键词 | 已有 |

## 3. 定稿决策 (owner 2026-09-10 拍板)
- Q1 展示面: **扩展 vibe_sub_health** 返回字段 (不新增独立工具; 仍只读/零 LLM)。
- Q2 展示时机: **始终并存** — sub_health 同时返回 承诺口径 与 现实投影 (评估),
  达标时两者自动一致; 缺口时客户直接看到差距与归因。
- Q3 判据: **收敛后判定 + 滚动复核** — 词表收敛 (relevant ≥30% 或连续 2 轮无提升)
  且面上限基线 (探针) 就绪后, 计算供给投影; < 月承诺 → status=shortfall (建评估
  基线); 之后清单/词表变更或观察期增量数据显著变化时滚动重算, 恢复可达则回
  committed_ok。
- Q4 时间口径: **自然月** — 月预期交付 = 存量清面 + 日均增量 × 本月剩余天数;
  与月度配额重置一致。

## 4. 字段规格 (vibe_sub_health 扩展, 实现前仍需核实的具体口径见注)
承诺块 (已有语义沿用) + 评估块 (新增):

| 字段 | 含义 | 来源 |
|---|---|---|
| assessment.status | committed_ok / shortfall (可达/缺口) | 判定流程 §3-Q3 |
| assessment.basis | baseline_probe / rolling | 判据来源 |
| assessment.backlog_stock | 现存可评存量计数 (lead_pool new+sent) | lead_pool |
| assessment.backlog_pass_rate | 近期通过率 delivered/submitted (近 30d) | 评分史 |
| assessment.backlog_sweep | 存量清面 = stock × pass_rate (受剩余配额/评分容量约束) | 计算 |
| assessment.increment_per_day | 日均新增相关供给 | 探针 per-sub 日均 → 观察期滑动更新 |
| assessment.days_left_month | 本月剩余天数 (自然月) | 日历 |
| assessment.increment_projection | 增量预期 = increment_per_day × days_left | 计算 |
| assessment.projected_month | 月预期交付 = backlog_sweep + increment_projection | 计算 |
| assessment.commitment_remaining | 月承诺剩余 (quota 换算 − 本月已交付累计) | quota/usage |
| assessment.gap | projected_month − commitment_remaining; 缺口为负 | 计算 |
| assessment.gap_reason | supply_ceiling / vertical_heat / word_face / collecting | 判定归因 |
| assessment.assessed_at | 评估时间戳 | 计算 |

注 (口径已核实 2026-09-10, 源码 mcp_server.py):
- quota = **当月"已交付"条数配额** (TIER_LIMITS[tier]["delivered_scope"]: starter 800/mo,
  pro 3000/mo) — 不是评分提交数, 也不是领取数。
- delivered_month = **订阅级**本月交付累计 (L2120); quota_used = **账号级**当月累计交付
  (跨订阅, vibe_balance L663/L1284)。
- line = 2 × (quota // 30) = pro 200/天 (入池余量线, L2062); gap = pooled_today < line
  or stock < 20 (L2095, stock 低阈值 20)。
- 因此: 月承诺 = quota (3000) = 交付上限/目标; commitment_remaining =
  quota − delivered_month; 评估投影与它比较 (line 是入池供给线, 不进交付评估)。
- 通过率窗口 (30d vs 自基线) 实现时定 (default 30d)。

## 5. 依赖与下一步
- 面上限探针 (后台运行中) → 增量预期参数 (垂直日均相关供给) → #367 工作示例。
- 探针报告归档后: ① 参数化 increment_per_day ② 出 #367 工作示例 (承诺 vs 评估
  双口径) ③ owner 绿灯 → 进实现设计 (vibe_sub_health 扩展 + 判定/复核落点)。
- 公开定价/承诺文案改动暂缓 (owner: 先交付评估, 不动公开口径)。
