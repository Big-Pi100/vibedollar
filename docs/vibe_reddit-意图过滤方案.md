# vibe_reddit 意图过滤方案（v1.1 设计稿）

> 目的：解决 9.6 节剩余问题——"主题相邻但意图过滤弱"（dog grooming 只命中 business、
> self hosted note taking 主题偏离、email marketing 只命中 marketing）。
> 核心：**从"按主题匹配"升级为"按需求意图匹配"**——找到"正在等你的客户"，而不是"提到这个主题的人"。

---

## 0. 已确认决策（2026-08-15 用户拍板）

| 决策 | 内容 | 理由 |
|------|------|------|
| **帖子/评论完全独立** | 帖子 intent_score 与评论 relevance **互不影响**：弱帖不降评论分，强评论不抬弱帖分 | 评论 relevance = "这个人像不像买家"（内容信号，不该被帖子好坏抹掉）；弱帖里恰好有强买家，独立反而准 |
| **关键词打分（零 LLM）** | 复用 `signal_lexicon.py` 的 `match_signals()` 对帖子 title+body 打分 | 已有资产直接复用；<5ms 性能；零成本；与评论级机制同构；方法论保密（LLM 只保留在关键词扩展 M3 一处） |
| **排序独立展示** | 帖子按帖子分排，评论按评论分展示，各层独立 | 用户看帖子时知道"帖子本身需求强度"，点开看评论知道"评论作者像不像买家"——两层信息不混淆 |

**局限（接受）**：无信号的隐性需求（"我刚买了 X"）会漏网——规则在召回高确定性信号，宁缺毋滥。

---

## 1. 现状盘点（已有资产，不重复造轮子）

| 资产 | 位置 | 状态 |
|------|------|------|
| **信号词库**（6 类）| `pipeline/signal_lexicon.py` | ✅ 已存在，评论级在用 |
| 评论级相关性评估 | `_evaluate_comment_relevance()` | ✅ 已存在（score/tags/reason）|
| 需求论证报告聚合 | `_build_demand_report()` | ✅ 已存在（signal_stats/intent_breakdown）|
| 查库匹配 | `search_posts_by_keywords()` | ✅ 已收严（词边界+标题优先）|

**缺口**：信号检测只作用于**评论**，**帖子本身没有意图评估**——返回"提到 business 的帖子"，不区分"抱怨业务难做的老板"（潜在客户）vs"分享创业经验的顾问"（非客户）。

---

## 2. 核心设计：帖子级意图评分（intent_score）

复用 `match_signals()` 对**帖子 title + body** 打分，输出每个帖子的需求意图强度：

```
intent_score = 信号命中数加权 + 主题匹配度加权
```

### 2.1 信号维度（复用 signal_lexicon）
- 帖子 title/body 跑 `match_signals()` → 命中 pain_point / solution_request / alternatives 等类别
- **命中类别权重**（商业强度）：
  - `solution_request`（"looking for a tool that..."）→ **+40**（最直接买家信号）
  - `pain_point`（"so frustrated with..."）→ **+30**（痛点持有者）
  - `alternatives`（"switching from notion"）→ **+25**（竞品迁移者）
  - `advice_request` / `optimization` → **+15**（弱需求）
  - `money`（"would pay for"）→ **+20**（付费意愿）

### 2.2 主题匹配度（解决"business 淹没 dog grooming"）
- **db_kw 加权**：product 拆词中**具体长词权重大**、泛词权重小
  - `grooming`（8字符，具体）权重 3
  - `business`（8字符，泛）权重 1（停用词边界，但保留低权重）
- **命中位置**：title 命中 +2，body 词边界命中 +1

### 2.3 意图分合成
```
intent_score = sum(信号类别权重) + 主题匹配度
分级:
  intent_score >= 40  → intent = "strong"   (需求明确: 抱怨+求方案)
  intent_score >= 20  → intent = "medium"   (主题相关+部分信号)
  intent_score <  20  → intent = "weak"     (主题相关但无需求信号)
```

---

## 3. 应用位置（改哪里）

### 3.1 查库层（`search_posts_by_keywords`）
- **不改 SQL**（保持性能），在 Python 层对返回帖子算 intent_score
- **排序**：`ORDER BY intent_score DESC, title命中 DESC, score DESC`
- **过滤**：`intent=weak` 的帖子**降权到末尾**（不删，保证有结果）

### 3.2 响应层（`vibe_reddit` 输出）
每个帖子加字段：
```json
{"title": "...", "intent": {"level": "strong", "score": 55, "tags": ["pain_point"], "reason": "提到「so frustrated with」（痛点）"}}
```
- 客户端可看到"这条线索的需求强度"——**用户拿去发触达前知道值不值**

### 3.3 报告层（`_build_demand_report`）
- **signal_stats 不变**（只看评论信号，帖子 intent 不掺入——完全独立）
- **verdict 可加帖子维度**：`n_post_intent`（intent=strong 的帖子数）作为独立信号参考，但**不改变评论统计口径**
- 全 weak 时 verdict=weak + 提示"换更具体的词"（诊断建议③）

---

## 4. 落地步骤

| 步骤 | 内容 | 工作量 |
|------|------|--------|
| 1 | 写 `_score_post_intent(title, body, db_kw)`（复用 match_signals + 加权）| 小 |
| 2 | `search_posts_by_keywords` 返回带 intent 的帖子（Python 层打分）| 小 |
| 3 | `vibe_reddit` 输出帖子带 `intent` 字段 + 排序用 intent | 小 |
| 4 | `_build_demand_report` verdict 用帖子意图 | 中 |
| 5 | 测试：dog grooming / self hosted note taking / email marketing 三场景回归 | 中 |
| 6 | 部署 + 复测 | 小 |

---

## 5. 预期效果（对 9.6 节三个问题）

| 查询 | 现在 | 加了意图过滤后 |
|------|------|--------------|
| dog grooming business | r/startups "Serial Founder"（泛 business）| **"looking for grooming software" 类帖排前**（solution_request 加权），纯 business 讨论沉底 |
| self hosted note taking | r/MaleSurvivingSpace 主题偏离 | **"recommend a notes app" / "self-hosted alternative" 类帖排前** |
| email marketing tool | 全是 marketing 职业帖 | **"what tool do you use for email" / "mailchimp too expensive" 类帖排前** |

---

## 6. 风险与取舍

| 风险 | 应对 |
|------|------|
| 误伤：好帖被降权（无信号词的隐性需求）| intent=weak 不删除，只沉底；无结果时仍返回（保底）|
| 词库覆盖不足（新表达方式）| signal_lexicon 已维护；意图过滤复用，后续扩词只加词表 |
| 性能：Python 层打分增加耗时 | 只对查库返回的 ≤10 帖打分，<5ms 可忽略 |

---

## 7. 与"静态 sub 表覆盖不到"的关系（用户提出的点）

**意图过滤 ≠ 解决覆盖**，两者互补：
- **覆盖问题**（库里没 r/dogs 数据）→ 需要**动态 sub 发现**（后续单独方案：用 ArcticShift subreddit 搜索端点/用户画像自动发现相关 sub，替代静态表）
- **意图问题**（有数据但匹配泛）→ 本方案解决

**建议顺序**：先做意图过滤（快、立竿见影）→ 再做动态 sub 发现（结构改造）。
