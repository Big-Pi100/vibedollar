# #138 system_score=heat_score 调查报告（终版，含行业词停用/清理决策）

> 报告日期：2026-08-28（二轮修订，含用户"停用+清理"拍板）
> 调查范围：#138 订阅打分链路 + 行业词机制定位 + 停用清理方案
> 数据来源：公网 MCP 实证（5 交还订阅候选）+ VPS 全系统实证（verdict 文档）+ 代码审计（E:\vibedollar）+ 历史决策追溯（compacted summary + docs）

---

## 一、问题陈述

1. **打分异常**：#138 订阅 555 条候选 `system_score=heat_score`（310/555 重合，含 803/1019 极值），质疑三类可能：保存错误 / LLM 打分全链路丢失 / 优化路径断裂
2. **机制定位**：用户指出"行业词入池不是应该停用吗？"——质疑帖驱动（行业词）backfill 仍在运行违背 V2 复兴定调

---

## 二、用户决策记录（追溯定稿）

### V2 复兴定调（compacted summary 记载，用户拍板）
> 产品-帖匹配**切回 V2 词驱动机制**（专属词 + 系统 LLM 打分 Plan C）作为**生产主路径**；
> **V3 行业词机制方向正确但需要数据基础（用户规模+数据），不是测试阶段的工作**；
> 只有当行业词质量追上 V2 时才切回（用用户评分/交付数据衡量，**≥10 万条匹配触发行业词重建**）。

### 文档佐证
- `v2-revival-phase2-plan.md` L5: "阶段 3 = 10 万条评分-交付匹配触发行业词重建（不在本文范围）"
- L150: "阶段 3（评分-交付匹配 → 行业词重建）单独立项"

### 本次用户拍板（2026-08-28）
**行业词入池：停用 + 清理**

---

## 三、根因定性（证据链）

### 3.1 `system_score=heat_score` 根因：交还模式关闭 LLM 打分

555 条候选分三组（公网 MCP 实况）：

| 组 | 数量 | score 语义 | score==heat | 来源 |
|---|---|---|---|---|
| raw（交还模式）| 153 | Reddit 赞数（0-1019）| **153/153 (100%)** | `_pool_raw`（product_match.py L324）|
| industry（帖驱动）| 397 | 行业词命中数（1-71）| 157/397 | post_driven_match.py L95 |
| LLM 打分 | **5** | 相关度 65-90 | 0/5 | batch_score（仅 08-22 首批）|

**时间线**：08-22 16:13 打 5 条 → 交还触发（`_has_user_scoring≥3`，drain 脚本批量评分填满）→ 08-22 21:22 起全部 raw → 08-25~26 帖驱动 397 条。

### 3.2 交还模式仍在生效（公网实测，推翻 verdict 更新版"已恢复"）

5 个交还订阅（138/178/180/182/183）当前候选实证：

| 订阅 | 实测 | reason 模式 | 判定 |
|---|---|---|---|
| sub178 | posts=10 | **全部"候选（未预评分）"** | 100% 交还 |
| sub180 | posts=20 | industry:4/29 + 未预评分 | 交还 + 帖驱动，零 LLM |
| sub182 | posts=20 | industry:2/35 + 未预评分 | 交还 + 帖驱动，零 LLM |
| sub183 | pending 5 | — | 交还（score=1/8）|
| sub138 | pending 5 | — | **交还（score=2169/458/165/108/65 赞数级）** |

- 5 订阅候选**零 LLM 打分**（无中文 reason、无 strong/medium/weak intent）
- score 全赞数级（2169 超出 LLM 0-100 上限）→ 交还模式**仍在运行**
- verdict 更新版"raw 0 / llm 92"、"交还未关打分"**与实证相反**——133 条 verdict 疑为 audit_sample 抽检回填的 sys_verdict，被误当词驱动实时打分

### 3.3 行业词入池违背 V2 复兴定调（本次核心发现）

| 项 | 定调要求 | 代码现状 | 违背 |
|---|---|---|---|
| 主路径 | V2 词驱动（专属词+LLM 打分）| 词驱动循环（Plan C）| ✅ 符合 |
| 行业词入池 | **停用**（等 10 万条数据重建）| **POST_DRIVEN_INTERVAL=3600 每小时 backfill 仍在跑**（v3_scheduler.py L112-117）| ❌ 违背 |
| 行业词候选 | 不应存在 | **13,972 条**（今日 +4,492）intent 全空 | ❌ 污染 |

**verdict 更新版 L95 判断错误**："行业词机制确认未废弃（POST_DRIVEN_INTERVAL=3600 每小时 backfill——用户'废弃'记忆不成立）"——以"代码还在跑"反证"未废弃"，但代码正是 agent 保留的，与用户定调矛盾。

---

## 四、影响评估

1. **质量**：13,972 条行业词候选零相关度分 → lead_pool 约 20%（13,972/70,794）被零分垃圾占据，用户领取时按赞数排序（与相关性无关）
2. **成本**：交还模式省了 LLM 打分，但帖驱动每小时 backfill 持续制造垃圾候选（全库 tsv @@ 扫描）
3. **数据污染**：行业词候选 kw 关联行业词，用户评分后可能触发行业词降权（word_optimizer L332-355）——在停用机制上继续积累"质量信号"无意义
4. **误导决策**：verdict 更新版基于错误数据将 P0-1 降级、P0-3 定义为"补打分"——方向错误

---

## 五、行动方案（用户拍板：停用 + 清理）

### 5.1 停用帖驱动行业词入池

**代码改动（v3_scheduler.py）**：
```python
# 停用 (2026-08-28 用户拍板): 行业词入池违背 V2 复兴定调 —
# 行业词机制需数据基础 (≥10万条评分-交付) 阶段 3 重建
# 原: POST_DRIVEN_INTERVAL = 3600 + run_pipelines 帖驱动分支
# 改为: 分支跳过 (保留 is_pg() 判断结构, 避免破坏词驱动主路径)
if False and is_pg():   # 停用开关 (或直接删除分支)
    ...
```
**要点**：
- 只停帖驱动 backfill 入池；**词驱动主路径、词搜库内化、sub_pull、commitment_guard 均不受影响**
- 帖驱动 by_sub 回馈 sub_feedback（正反馈闭环）一并停用（依赖 backfill 返回值）
- `post_driven_match.py` 保留（脚本可手动调用回退），仅调度停用

### 5.2 清理现有行业词候选

**清理范围（VPS 执行）**：
```sql
-- 1. 确认范围 (预检)
SELECT COUNT(*) FROM lead_pool WHERE kw_type='industry';          -- 13,972
SELECT COUNT(*) FROM lead_pool WHERE kw_type='industry' AND status='new';
SELECT COUNT(*) FROM lead_pool WHERE kw_type='industry' AND status IN ('sent','delivered','rejected');

-- 2. 清理 (只清未交付/未评分候选 — 已交付不追溯)
DELETE FROM lead_pool WHERE kw_type='industry' AND status='new';
-- sent 未评分的: 回退或删除? (建议删除 — 零分无价值)
DELETE FROM lead_pool WHERE kw_type='industry' AND status='sent';
-- delivered/rejected: 保留 (已评分/已交付, 不追溯 — 对齐 v3.1 存量语义)
```

**清理决策点**：
| 状态 | 建议 | 理由 |
|---|---|---|
| new | **删除** | 零分垃圾，用户未见过 |
| sent | **删除** | 已领取未评分，零分无价值 |
| delivered/rejected | **保留** | 已交付/已评分，不追溯（对齐 v3.1）|

**关联清理**：
- `scored_posts`：行业词候选的 scored_posts 记录保留（防重入池防护，停用后无新写入）
- `industry_keywords` / `product_industries`：**保留数据不动**（阶段 3 重建要用；停用不等于删除机制）

### 5.3 联动检查
- `word_optimizer.consume_feedback` 行业词降权分支（L332-355）：停用后无新行业词候选 → 该分支自然空转，保留无害
- `scripts/industry/map_products.py`（每日行业映射兜底）：只写 product_industries 映射，不写 lead_pool——**可保留**（映射数据阶段 3 有用）
- `optimize_industry_words.py --retire`（每日）：只衰减 industry_keywords 元数据，**可保留**（不产生候选）

---

## 六、修正后的结论

| 项 | 原 verdict 更新版 | **终版结论** |
|---|---|---|
| 交还订阅数量 | 138/178/180/182/183 | ✅ 确认 |
| 交还是否关闭打分 | "未关（llm=100%）" | ❌ **仍关闭**（5 订阅候选全 raw/industry，零 LLM 分）|
| 138 LLM 打分 | "已恢复（strong 116）" | ❌ **未恢复**（pending 赞数分 2169 实证）|
| 行业词机制 | "确认未废弃" | ❌ **应停用**（用户定调：数据基础未到，阶段 3 重建）|
| 行业词 13,972 条 | P0-3 补打分 | ❌ **停用+清理**（不是补打分，是机制定位错误）|
| P0-1 交还触发校验 | 降级观察 | ⚠️ **保持 P0**（交还仍在实际运行）|
| P0-3 行业词处理 | 补 LLM 打分 | ✅ **改为停用+清理**（本次拍板）|

**核心判断**：#138 事件的三层问题——① 交还机制关闭 LLM 打分（系统性，5 订阅受影响）；② 行业词入池违背 V2 复兴定调（机制定位错误，13,972 条零分垃圾）；③ verdict 文档两轮误判（基于错误数据推导）。修复方向 = 停用行业词入池 + 清理存量 + 交还触发加校验（P0-1 保持）。

---

## 七、行动清单

| # | 动作 | 类型 | 责任人 |
|---|---|---|---|
| 1 | v3_scheduler 停用帖驱动 backfill 分支 | 代码 | agent |
| 2 | VPS 清理 lead_pool kw_type='industry' new+sent | SQL | agent |
| 3 | 确认清理后 lead_pool 量级（预期 -13,972）| 验证 | agent |
| 4 | 交还触发校验（间隔/一致率/阈值）| 代码（P0-1）| agent |
| 5 | verdict 文档第三轮修正（行业词停用+清理）| 文档 | agent |

## 附录：关键代码位置

| 文件 | 行 | 逻辑 |
|---|---|---|
| vibedollar_v2/v3_scheduler.py | L59, L110-132 | POST_DRIVEN_INTERVAL + 帖驱动分支（停用点）|
| vibedollar_v2/pipeline/post_driven_match.py | L95-100 | 行业词入池（score=命中数，零 LLM）|
| vibedollar_v2/pipeline/product_match.py | L218-219, L312-321, L324-365 | 交还判定 + _pool_raw（score=赞数）|
| vibedollar_v2/pipeline/word_optimizer.py | L332-355 | 行业词降权（停用后自然空转）|
| vibedollar_v2/pipeline/word_optimizer.py | L380-449 | audit_sample 抽检（133 verdict 误判来源）|
