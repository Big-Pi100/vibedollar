# decide_kw 降权分误 retire bug 记录（2026-09-08）

> 发现来源：vibedollar-skill Agent decision loop 验收 round-2（订阅 345）。子 agent
> 报告"服务端在 avg=−3、removed_at 为空、无 optimize_events 记录下 retire 了 2 词"——
> 追查为真 bug（非文档缺口）：`decide_kw()` 用旧 hit-率阈值读降权分语义。

## Bug 机制

`vibedollar_v2/pipeline/feedback.py` `decide_kw()`（L190-238）：

- **2026-08-29 A'' (2be7a9f)** 把 `product_keywords.avg_score` 语义从"每次查询平均进池候选数
  (hit 率)"改为"**降权分**（低=差, 无降权=0 中性, 每条 irrelevant 由 consume_feedback 写 −3）"；
  docstring 已同步改写（L193："avg_score 语义 = 降权分 … 无降权=0（中性）"）。
- **但判定条件未随语义迁移**（L223）：`if avg <= RETIRE_SCORE and hc <= 1:` 仍用旧常量
  `RETIRE_SCORE = 1.0`（hit-率口径"平均每 query ≤1 候选 → 淘汰"）。
- 降权分语义下 avg=0（中性）与 avg=−3（有降权）都满足 `<= 1.0` → 任何 `hit_count<=1`
  的 active auto 词都被当"低产" retire。

## 实证

| 词 | avg_score | hit | 何时/被谁 retire |
|---|---|---|---|
| at home manicure (345) | −3.0（1 条 irrelevant 降权） | 1 | 2026-09-08 03:01:44, daily decide_kw（removed_at 空, 无 opt event）|
| diy gel nails (345) | −3.0 | 1 | 同上 |

- 这两词是 round-1 主动**保留观察**的词（各仅 1 拒, 未达 row-1 ≥2 阈值）——被误杀。
- 全库现仍处临界、会被下一轮 daily decide_kw 误 retire 的 active auto 词：**9 词 / 7 产品**
  （hootsuite vs later vs buffer / async video updates for devs / send messages to social
  networks api / postgres slow query optimization / build mvp without code / xano backend /
  best ats for staffing agencies / skiing stats tracker / slopes app review；其中
  build mvp without code / xano backend / best ats / skiing stats tracker 语义上是有
  真实需求的词, hit=1 说明匹配到过帖）。

## 语义冲突全景（同列三套状态机）

| 状态机 | avg_score 口径 | retire 条件 | 审计 |
|---|---|---|---|
| consume_feedback (F1.5/F2 系) | 降权分（写） | — | — |
| F2 word_optimizer.retire_sick_words | 降权分（读） | qc≥3 & avg≤−6 | kw_backup + optimize_events ✅ |
| F3 word_optimizer.retire_zero_hit | 不读 avg | qc≥1 & hit=0 & n_pooled=0 | kw_backup + optimize_events ✅ |
| **decide_kw (feedback.py)** | **旧 hit-率（读, 未迁移）** | qc≥3 & avg≤1.0 & hit≤1 | **无留档无事件** ❌ |

decide_kw 的 monitor 迁移（hc≥4 且 n_pooled>0 → monitor）目前无替代路径——修复时需保留。

## 修复选项（待裁决）

1. **改 decide_kw retire 条件对齐降权分**：`avg <= RETIRE_SCORE and hc <= 1` →
   `avg < 0 and hc <= 1`（只有"有实际降权"才淘汰）；monitor 分支不动。最小改动、保留
   monitor 迁移。副作用：与 F2 仍有重叠（avg≤−6 的 F2 先跑, −6<avg<0 的 decide_kw 退）——
   可接受或顺带调 F2 为唯一 deep 通道。
2. **decide_kw retire 分支退役**（交给 F2/F3），只保留 monitor 迁移 —— 干净但改动面大,
   且 F2 需补"浅降权词"覆盖（−6<avg<0 且 hit≤1）。
3. 只修 345 现状（把 2 词加回 active）+ 不改代码 —— 治标, 明天 9 词继续被杀。

推荐 **1**：语义迁移是 A'' 应做未做的收尾, 最小 diff 对齐口径, monitor 不破坏。
改动前备份 feedback.py；改后每日观察 decide 输出不再误杀。
