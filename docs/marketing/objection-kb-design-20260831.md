# 销售障碍客服知识库（objection_kb）设计 — 2026-08-31

## 背景（用户定调）

Andrei 案例暴露 B3 跟进缺陷：泛泛"价值递送"解决不了真实销售障碍（banned 封名 → 无法联系线索用户 → 拒绝成交）。用户要求：

> 从 vibedollar 自订阅（sub278）和竞品贴（comp_01）中找到真实抱怨 → 整合抱怨下的回复（社区解决方案）→ 找到更多解决方案 → 建立完整的"客服知识库" → 解决用户疑问和销售阻碍，而不是泛泛回复。持续优化（数据 → 新条目）。

## 数据源（盘点实证）

| 源 | 数据 | 用途 |
|---|---|---|
| **comp_01 竞品订阅** | 用户对 F5Bot/Syften 等工具的讨论 | **真实抱怨金矿**（现有工具缺陷/被封/定价——vibedollar 潜在客户） |
| **sub278 自订阅** | 需求讨论 + vibedollar 品牌提及（lead_pool 200 rejected 含讨论） | 需求信号 + 品牌障碍 |
| **post_store**（58,273 帖） | 90 天仓库（title/body/url） | 障碍关键词检索 |
| **Arctic Shift comments API** | 帖内评论（按 link_id 查——已验证接口存在） | **社区解决方案**（抱怨下的回复——用户说的"整合这些抱怨下的回复"） |

## 架构

```
objection_kb_builder.py（每周增量——cron 周一）
  ① 采集: comp_01 + sub278 候选 + post_store 障碍关键词命中
     (障碍词: banned/deleted/price/expensive/refund/limit/cannot/
      blocked/no api/steep/overpriced...)
  ② 评论采集: Arctic Shift comments/search?link_id → 帖内回复
  ③ 提取: LLM 判障碍 + 分类 (封号/联系障碍/定价/功能/信任/迁移/数据)
  ④ 整合: LLM 提炼 → {障碍, 社区共识方案, 证据 URL, 来源 sub}
  ⑤ 落表: objection_kb (去重——UNIQUE(objection_hash))
  
B3 增强（followup_sender 起草时）
  ⑥ 匹配: 回复障碍 → objection_kb 同分类条目 → 针对性起草
     (引用社区真实方案——不是泛泛价值递送)
  ⑦ 闭环: 新回复障碍 → 自动入库 (增量优化——用户: 不断优化)
```

## 表结构（marketing.db — objection_kb）

```sql
CREATE TABLE IF NOT EXISTS objection_kb (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,          -- 封号/联系障碍/定价/功能/信任/迁移/数据
    objection TEXT NOT NULL,         -- 障碍描述 (社区原话提炼)
    solution TEXT NOT NULL,          -- 社区共识解决方案
    evidence_urls TEXT DEFAULT '[]', -- JSON: 证据帖 URL
    source_sub TEXT DEFAULT '',      -- 来源 subreddit
    usage_count INTEGER DEFAULT 0,   -- 被 B3 引用次数 (价值证明)
    verified INTEGER DEFAULT 0,      -- 人工确认 (可信条目)
    created_at TEXT NOT NULL
);
```

## 应用（B3 跟进闭环）

- followup_sender 分类 objection 后 → 查 objection_kb（同/近义障碍）→ 起草时带社区真实方案上下文 → **针对性回复**
- 新回复障碍不在库 → 起草后自动入库（待人工 verified）
- usage_count 追踪——被引用越多价值越高（排序展示）

## 首期种子（手工+自动混合）

- 手工：Andrei 案例（banned → 联系障碍 → 私信方案）→ 首条已验证条目
- 自动：builder 首跑（comp_01 + post_store 障碍词检索 → 评论 → 条目候选 → 人工 verified）

## 三用引擎（2026-08-31 用户扩展——知识库价值边界）

"真实抱怨-解决方案"不止用于邮件答复——**三个消费层**：

| # | 用途 | 消费者 | 说明 |
|---|---|---|---|
| 1 | **邮件答复** | 我们（B3 跟进） | 针对性回复（原设计——匹配障碍 → 社区真实方案） |
| 2 | **vibedollar 自身优化** | 我们（产品） | 真实抱怨 → vibedollar 能否解决？→ 产品改进信号（内部看板） |
| 3 | **客户服务** | vibedollar 客户 | 客户拿到"优化线索"（谁的抱怨 + 谁解决了）→ 客户优化自己的产品 |

## 关键词逻辑优化（用户定调——机制核心）

**现状缺口**：真实抱怨（obstacle 词）通过关键词进候选池——但**解决方案的关键词并未进池**。

```
现在:  抱怨词 (banned/deleted/expensive/cannot/blocked) → 候选池 ✓
      解决方案词 (I fixed it by/what worked/solved it/switched to/
      better than/worked for me...) → 候选池 ✗ ← 缺口
优化:  词表加"方案词"维度 → 用户同时拿到:
      "谁在抱怨什么" + "谁用什么方案解决了" → 产品优化闭环
```

**方案词表**（signal_lexicon 扩展）：
- 解决类：fixed/solved/workaround/switched/替代/migrated/settled on...
- 对比类：better than/difference/recommend/choose between...
- 经验类：what worked/lesson learned/my setup...

## 打分逻辑双维化（用户定调——评分核心扩展）

```
现在:  score = 潜在客户度（购买意图——lead 一维）
拓展:  双维:
  score_lead       = 潜在客户度（现有逻辑——是否在找类似方案）
  score_improve    = 优化价值（新增——抱怨/方案的改进信号强度）
  verdict ∈ {lead, improvement, both, none}
      lead        → 敲门槛/跟进（现有）
      improvement → 优化线索（产品反馈——可展示给客户）
      both        → 双用途
      none        → rejected
```

影响面：
- signal_lexicon（词表加方案词）
- mkt_scoring/vibe_submit_score（评分回传双维）
- vibe_leads 返回（verdict 分型标记）
- 客户交付（订阅报告/看板可含 improvement 分型）

## 保密红线

知识库内容 = 社区公开讨论提炼——**公开文案禁含方法论**（vibedollar 侧话术用 public Reddit threads 口径）；知识库本身是内部资产（不入公开仓库文档）。"方案词/双维打分"属内部机制——**客户可见的只是结果**（优化线索帖），不见机制。

## 实施清单（更新）

1. objection_kb 表（marketing_db 迁移）
2. objection_kb_builder.py（采集→评论→提炼→落表——cron 周跑）
3. B3 增强（起草匹配知识库——针对性回复）
4. 首期种子（Andrei 条目手工 + builder 首跑）
5. **词表方案词扩展**（signal_lexicon——解决/对比/经验类）
6. **打分双维化**（score_improve + verdict 分型——评分核心改动）
7. **客户消费层**（vibe_leads 返回分型 + 订阅看板/报告含 improvement）
