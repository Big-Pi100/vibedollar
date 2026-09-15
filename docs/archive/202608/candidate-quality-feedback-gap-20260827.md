# vibedollar 候选质量与反馈闭环缺口调查报告

> **状态**: 当前（审查报告——2026-08-27 存档——代码实证已核实）
> **触发**: PlayHub 候选错配（多人游戏产品收到获客/社媒帖）→ 质疑"评分机制失效"与"优化机制对象单一"
> **数据源**: 代码审查（生产 PG 主链路）+ 行业映射审计（industry-mapping-audit-20260827）

---

## 一、结论摘要

```
① 评分机制未"失效"——是 v3.1 定稿的设计降级（系统 LLM 评分 → 用户评分 + 抽检），
   且帖驱动路径（PG 生产主路径）从未接入系统 LLM 评分
② 但反馈闭环存在 4 个断点——评分数据流断裂导致优化机制"无数据可用"（空转）
③ 优化对象只有产品专属词表——行业词（2593 个）与 sub 两个 V3 新维度零反馈零优化
→ 候选质量 = 开环（静态 seed + 静态映射，无自愈闭环）——错配/劣质词无法自我纠正
```

---

## 二、评分机制现状（三条路径，代码实证）

| 路径 | 系统 LLM 评分 | 生产现状 |
|---|---|---|
| **词驱动**（product_match）| ✅ `batch_score`（product_match.py:219，score≥20 入池）| **PG 下空转**：`match_posts` 依赖 `post_store.fts_match`（B1 废弃，PG 返回空）→ 无帖可评 → 不产生候选 |
| **帖驱动**（post_driven_match，**PG 主路径**）| ❌ **从未评分** | 入池 `score=行业命中数 n_hit`、`reason="industry:{iid}"`、**不带 kw 列**——纯规则粗筛 |
| **v3.1 用户评分**（vibe_submit_score）| 用户自己的 LLM 评分 | 候选免费领 → 用户评分回传计费；系统仅 15% 抽检（audit_sample）|

**根因（设计决策，product_match.py:205-210 注释）**："评分历史 ≥ GRACE_SCORE_THRESHOLD → 交还用户 raw 入池，不调系统 LLM；冷启动 → 系统预打分；语义：用户评分定去留，系统只做抽检"——v3.1 用户定稿。

**关键副作用**：帖驱动候选的**唯一相关性防线 = 行业映射**——映射错配（PlayHub→社媒/hosting）即错配帖直达用户，无任何语义校验拦截。

---

## 三、反馈闭环 4 个断点（优化机制"无数据可用"实证）

```
断点 1 — kw_feedback 断流:
   record_kw 调用点 = sub_backend（V2 不跑）/ product_match（PG fts 空不执行）
   → 帖驱动路径无 record_kw → kw_feedback 冻结在 V2 时代
   → word_optimizer._weak_kws（取低效词）无数据可判 → 每日优化空转

断点 2 — 用户评分无法降权:
   帖驱动候选 kw='' → scoring_feedback.kw=''
   → consume_feedback 的 f.kw != '' 过滤 → 用户 irrelevant 反馈关联不到词

断点 3 — 行业词零反馈:
   industry_keywords 2593 词（seed_words 灌入后静态）
   grep 无任何 UPDATE/降权/淘汰 → LLM 种子质量即终态，无自愈

断点 4 — sub_feedback 断流:
   帖驱动路径无 record_sub → sub_feedback 冻结
   → optimize_sub_pool（sub 换血）无数据支撑
```

---

## 四、优化对象缺口

| 维度 | 现状 | 优化机制 |
|---|---|---|
| product_keywords（专属词表）| ✅ | 完整（optimize_daily / commitment_guard / rollback_pending / consume_feedback 降权）|
| **industry_keywords（行业词）**| ❌ | **零优化**——seed 即终态，无淘汰/扩充/降权 |
| **sub（sub_feedback/sub_pull_state）**| ❌ | 仅间隔自适应（D1）；sub_feedback 断流 → 换血空转 |
| **映射（product_industries）**| ❌ | R16 只处理 NULL（unmapped）；wrong-mapped 无检测（审计确认）|

---

## 五、影响评估

```
① 候选质量开环: 依赖"初始 seed 行业词 + 一次性映射"静态配置——错配/劣质词
   无法通过反馈自愈（PlayHub 1456 条污染候选即为实证）
② 优化机制名存实亡: 弱词判定/回滚/换血无数据 → 无法优化候选来源
③ 用户价值受损: 收到噪音（非客户信号）→ 流失/退款（候选质量 = 产品生命线）
④ 成本浪费: 全量候选入池（new=63757+）未经任何语义过滤，用户需自行筛选
```

---

## 六、修复建议（分层）

```
P0 — 恢复数据流（最小改动，让优化"有数据可用"）:
   ① post_driven_match 入池带 kw（命中行业词 + kw_type='industry'）
     → 用户评分反馈可关联到具体行业词（断点 2 解除）
   ② consume_feedback 支持行业词降权（断点 3 起步——行业词开始有"好坏"数据）
   ③ 帖驱动路径写 record_sub（断点 4 解除——sub 换血有数据）

P1 — 行业词优化机制（对齐 word_optimizer 模式，对象换 industry_keywords）:
   - 低效行业词淘汰（评分普遍 irrelevant → 标记/移除）
   - 行业缺口 LLM 生成新词（按行业表现数据驱动）
   - map_products/seed_words 两处清单同步扩充（游戏/娱乐/教育等非 SaaS 向）

P2 — 映射与质量自愈:
   - 相关性审计（候选帖 vs 产品低相关 → 映射重检——wrong-mapped 闭环）
   - verify_mapping 接调度（LLM 双检）
   - 候选质量巡检指标（每订阅候选相关性评分监控）
```

---

## 七、核实结论（2026-08-27 02:05 代码实证复核）

```
✅ 报告代码实证全部成立:
   评分三路径（词驱动 LLM 空转 / 帖驱动无评分 kw 列缺失 /
   v3.1 用户评分降级）——product_match.py:205-222 GRACE 注释 +
   batch_score 确认
   断点 1: record_kw 仅 product_match:283/370（词驱动——PG 空转）
   断点 2: consume_feedback WHERE f.kw != ''（word_optimizer:314）
   断点 3: industry_keywords 无任何写操作（grep 全库 0 命中）
   断点 4: 帖驱动无 record_sub
✅ 补充实证: 帖驱动 INSERT 无 kw/kw_type 列（post_driven_match:89）
   ——断点 2 的直接原因（候选 kw='' 无从关联）
✅ 行业 id 实证: 34=link-in-bio / 57=automation / 43=database-service
   （industries 表——审查意见中 34=hosting/57=stock-photo 不符）
```

*报告存档 2026-08-27 | 修复待审批*
