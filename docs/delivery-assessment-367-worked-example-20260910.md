# 交付评估 — #367 (dog walking) 工作示例 (2026-09-10)

> 目的: 把 docs/delivery-assessment-design-20260910.md 的定稿模型, 用 #367 的**实测数字**
> 跑成一份可直接落进 `vibe_sub_health` 扩展字段的样例 (承诺 vs 现实投影)。
> 数据来源: 评论通道根因修复 + 干净配置实测 (docs/comment-channel-rootcause-fix-20260910.md
> §8/§9) + 帖侧探针 (docs/v22-face-ceiling-probe-20260910.md) + 官方评分样本 40 条。
> 时点: 2026-09-10 ~18:00 (+08); #367 = pro 档测试订阅。

## 1. 承诺口径 (已核实源码)

| 字段 | 值 | 口径 |
|---|---|---|
| quota | 3,000 | 当月**已交付**条数配额 (delivered_scope=3000/mo) |
| line | 200/天 | 入池供给线 = 2 × (quota // 30) |
| 交付目标 | 100/天 | quota / 30 |
| delivered_month | 69 | 订阅级本月交付累计 (截至样本完成) |

## 2. 现实供给实测 (干净配置: 5 从业者 sub + 15 从业者侧评论词)

| 通道 | 候选/天 | 相关率 | 相关/天 | 依据 |
|---|---|---|---|---|
| 帖 | 23.1 | 27.8% | **6.4** | 18-sub 面 7d 实测 162 候选/45 相关 (探针) |
| 评论 | 150.3 | **35%** | **52.5** | 5-sub 干净波 1,052 候选/7d; 官方评分样本 14/40 |
| **合计** | **173.4** | 34% | **≈59** | — |

- 评论词贡献: `my clients` 691 · `meet and greet` 172 · `cancel on me` 46 · `book a walk` 43 ·
  `cancellation policy` 37 · `booking request` 31 · `charge extra` 19 · `raise my rates` 6 ·
  `cancellation fee` 4 · `payment reminder` 3 (第一版词集)。
- 相关信号样例 (真实交付内容): 「Booking software is a lifesaver… I use Scritches」(85) ·
  「每周用 Zelle 发付款请求, 现在即时到账」(90) · 「书面 intake/取消/门禁政策 + 一个日历 +
  固定服务窗口 + 行驶半径上限」(90) · 「按社区/星期分组老客户, 给每位 walker 划区」(90) ·
  「客户在 meet-and-greet 前 e-sign terms of service」(80)。

## 3. 月预期交付 (定稿模型)

```
月预期交付 = 存量清面 + 增量预期 × 本月剩余天数
 存量清面  = 现存可评存量 × 近期相关率
           = 1,012 (pool new, comment) × 35% ≈ 354
 增量预期  = 59/天
 本月剩余  = 20 天 (09-10 → 09-30, 自然月)
 ⇒ 月预期交付 ≈ 354 + 59 × 20 = 1,534
 承诺剩余  = quota − delivered_month = 3,000 − 69 = 2,931
 gap       = 1,534 − 2,931 = −1,397 (缺口)
 status    = shortfall
```

**达成率**: 59/天 ÷ 100/天 = **59%**; 月折算 ≈ 1,770 / 3,000。

## 4. 缺口归因 (gap_reason)

| 候选归因 | 判定 | 证据 |
|---|---|---|
| `supply_ceiling` (垂直供给顶) | ✅ **主因** | 面已穷尽: catalog 精确核对, 宠物服务**业务**社区只有 RoverPetSitting (66.9k) + petsitting (17.1k); WagWalker/Dogwalking/DogDayCare 为小型补充; 其余 (AskVet/vet/dogswithjobs/Petloss/BackpackingDogs) 均为兽医职业或养狗人侧 → 扩面无余量 |
| `word_face` (词面) | ⚠️ 次要, 有边界 | 帖侧 2 轮收敛; 评论侧已换 15 个运营短语 (第二轮优化实验中)。词面能抬量, 但抬不动"垂直总量" |
| `collecting` (采集) | ❌ 排除 | arctic limited=false; 双通道正常; comment_store 49,742 条、帖 2,969 条 |

**结论**: dog 属于"有专业从业者社区但规模小"的垂直。评论通道打开后, 诚实日线从帖侧
6.4/天 抬到 **≈59/天**(约 9×), 但仍达不到 pro 的 100/天 —— 缺口约 1.7×, 且**无法靠扩面补齐**
(无更多从业者社区), 只能靠词面微调与接受现实日线。

## 5. 建议的客户呈现 (vibe_sub_health 评估块, 字段见设计文档 §4)

```json
{
  "commitment": { "quota": 3000, "delivered_month": 69, "line_per_day": 200,
                  "deliver_target_per_day": 100 },
  "assessment": {
    "status": "shortfall",
    "basis": "baseline_probe",
    "backlog_stock": 1012,
    "backlog_pass_rate": 0.35,
    "backlog_sweep": 354,
    "increment_per_day": 59,
    "days_left_month": 20,
    "increment_projection": 1180,
    "projected_month": 1534,
    "commitment_remaining": 2931,
    "gap": -1397,
    "gap_reason": "supply_ceiling",
    "assessed_at": "2026-09-10 18:00:00"
  }
}
```

## 6. 口径与局限 (必须随数字呈现)

1. 评论侧 150/天 是 **7d 语料窗折算的稳态估计**; 需再观察 1-2 个自然日确认(每日新增语料)。
2. 相关率 35% 来自 **40 条官方评分样本** (4 批 × 10, 按领取顺序 = 扫描序, 非严格随机);
   随机 12 条抽样给出 25%(仅强相关)~50%(含中等) → 35% 落在区间内。
3. 帖侧 23/天 来自 18-sub 面实测; 现清单已 trim 到 5 sub, 帖侧候选会同步下降
   (帖侧权重小, 影响有限, 但需重测确认)。
4. 词面第二轮优化 (5 个新运营短语 + 水位重置) 正在跑, 结果会更新 `increment_per_day`。
5. 存量清面 354 只计了当前 pool 存量; 若客户连续评分, 存量会滚动补充(由增量覆盖)。
6. 观察期 compare 的 09-10 16:00-18:00 段有人工尖峰(评论通道开闸/清池), 解读需排除。

## 7. 对客户/业务的含义

- pro 档"日线 100 交付"对 dog 这类窄垂直**不可承诺**; 诚实日线 ≈ **59/天**(月 ≈ 1,770)。
- 两条出路: ① 按垂直热度分层承诺/定价 (窄垂直给低日线档);
  ② 客户若坚持高日线 → 需接受更宽的语义面 (相邻垂类/更泛的需求词), 代价是相关率下降。
- 热垂直 (SaaS/创始人) 不受此限: 12 sub 即可 >100/天量级 (密度相近, 总量差 ~40×)。
