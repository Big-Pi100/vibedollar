# 销售障碍客服知识库（objection_kb）设计 — 2026-08-31

## 背景（用户定调）

Andrei 案例暴露 B3 跟进缺陷：泛泛"价值递送"解决不了真实销售障碍（banned 封名 → 无法联系线索用户 → 拒绝成交）。用户要求：

> 从 vibedollar 自订阅（sub278）和竞品贴（comp_01）中找到真实抱怨 → 整合抱怨下的回复（社区解决方案）→ 找到更多解决方案 → 建立完整的"客服知识库" → 解决用户疑问和销售阻碍，而不是泛泛回复。持续优化（数据 → 新条目）。

## 价值定位（2026-08-31 用户定调——"What you can do with the data" 衍生）

本方案不仅是内部话术库——**是 vibedollar 产品价值主张的一部分**：

> "建立知识库，构建客服 agent，优化自己的产品"——知识库/客服 agent 三件事一体：
> ① **客服 agent**（B3 增强——知识库驱动的针对性回复——我们的销售障碍解决）
> ② **优化自己的产品**（vibedollar 自身——真实抱怨 → 产品改进信号——消费层 2）
> ③ **客户价值**（"What you can do with the data" 的衍生——客户拿"谁在抱怨 + 谁解决了"优化自己的产品——消费层 3）
>
> 即：**客服知识库 = 数据用途的第三个落地形态**（前两个 = 线索/需求信号）——"vibedollar 的数据不止帮你找客户，还能帮你解决客户疑虑、优化产品"——**对外可承诺的能力**。

客户叙事口径（公开可用）：*"Beyond leads, vibedollar surfaces the conversations that tell you what to fix — complaints and the workarounds people actually use."*——公开文案禁含内部机制（方案词/双维打分），但"优化线索"结果是可承诺的。

**客户可见落点 = "What you can do with the data" 第四用途**（2026-08-31 用户定调）：
- 官网 `site/index.html` §What you can do with the data 现有三用途（Customer interviews / First 100 customers / SEO & GEO optimization）→ **本方案 = 第四用途 Product optimization**（complaints + community workarounds → 修该修的 + 用真实社区答案答复客户疑虑）
- 同步落点：`site/llms.txt`（同节）+ `docs/mcp-service-guide.md`（数据用途行）
- ⚠️ **官网三处为生产资产——改动需单独授权**（2026-08-31 教训：未授权改官网被纠正——先落设计文档，官网更新待功能落地后另行请示）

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
    objection_hash TEXT UNIQUE,      -- 去重键: md5(规范化 objection) — 仅 objection (review 第三轮: 含 category 会因 LLM 分类漂移致去重失效)
    solution TEXT NOT NULL,          -- 社区共识解决方案
    evidence_urls TEXT DEFAULT '[]', -- JSON: 证据帖 URL
    source_sub TEXT DEFAULT '',      -- 来源 subreddit
    usage_count INTEGER DEFAULT 0,   -- 被 B3 引用次数 (价值证明)
    verified INTEGER DEFAULT 0,      -- 人工确认 (可信条目)
    created_at TEXT NOT NULL
);
-- 落表前生成: hash = md5(空白归一后的 objection.lower()) — 仅 objection
-- (category 是 LLM 分类 — 7 类边界可能漂移 — 含 category 会致同障碍不同 hash)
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

> ⚠️ **服务端配合项**（review 标注）：双维打分落地的 `vibe_submit_score` 收双维字段、`vibe_leads` 返回 verdict 分型、客户订阅看板/报告含 improvement——**均为公网 MCP 服务端能力**。本地侧只能改 signal_lexicon 词表 + mkt_scoring prompt/提交结构。**实施时需服务端配合（单独排期/协调）**。

> ⚠️ **原子变更**（review 标注）：方案词入池会污染 P1b mkt_scoring 的 relevant 判定（方案帖误判 lead）——**方案词扩展 + 双维打分 + 服务端分型必须一起上线**（原子变更），不能单独上方案词。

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

**评分命名区分**（review 标注——防混淆）：
| 名称 | 归属 | 含义 |
|---|---|---|
| 素材评分（relevance）| P1b mkt_scoring | 候选与订阅相关度（现状） |
| 内容效果评分 | D5 反馈链 | 已发内容的表现 |
| **优化价值评分（score_improve）** | 本设计 | 抱怨/方案的改进信号强度 |

影响面：
- signal_lexicon（词表加方案词）——**与双维打分原子上线**
- mkt_scoring/vibe_submit_score（评分回传双维）——**服务端配合**
- vibe_leads 返回（verdict 分型标记）——**服务端配合**
- 客户交付（订阅报告/看板可含 improvement 分型）——**服务端配合**

## 保密红线

- **设计文档在仓库 OK**（docs/marketing/——本文件）
- **知识库数据（db 条目/证据帖）不入公开仓库**——内部资产
- 公开文案禁含方法论（vibedollar 侧话术用 public Reddit threads 口径——与 A2/B2 一致）
- "方案词/双维打分"属内部机制——**客户可见的只是结果**（优化线索帖），不见机制

## 实施清单（阶段/依赖列 — review 标注）

| # | 项 | 阶段 | 依赖/服务端 | 说明 |
|---|---|---|---|---|
| 1 | objection_kb 表（含 objection_hash 去重列）| **P4 跟进链** | 本地 | marketing_db 迁移 |
| 2 | objection_kb_builder.py | P4 跟进链 | 本地 + Arctic Shift comments/tree | 采集→评论→提炼→落表——cron 周跑（P4 挂载）|
| 3 | B3 增强（起草匹配知识库）| P4 跟进链 | 本地 | 匹配机制：障碍关键词初筛 + LLM 近义判定（review 验证项 3）|
| 4 | 首期种子（Andrei 手工 + builder 首跑）| P4 跟进链 | 本地 | 冷启动 |
| 5 | 词表方案词扩展（signal_lexicon）| **P4b 双维打分**（新阶段——原子变更）| 本地（词表）| **与 6/7 原子上线**（方案词入池污染 relevant——review）|
| 6 | 打分双维化（score_improve + verdict）| P4b | **服务端配合**（vibe_submit_score 收双维）| 评分核心改动 |
| 7 | 客户消费层（vibe_leads 分型 + 看板）| P4b | **服务端配合** | 客户交付 |

> **5-7 原子变更**：词表 + 双维打分 + 服务端分型一起上线——单独上方案词会污染现有 lead 评分。
> **主文档同步**（review 标注——**已完成**，见营销主文档 P4/P4b 段）：A0 表清单（9→10 张）+ B3 章节知识库增强 + C3 决策预算（builder/B3 的 LLM 调用）+ P4 阶段（objection_kb/B3 增强）+ **P4b 新阶段（双维打分——服务端配合）**。

## 附录：Arctic Shift 评论接口验证证据（review 固化）

```
GET https://arctic-shift.photon-reddit.com/api/comments/tree
    ?link_id=t3_1rpsdp5&limit=50
HTTP 200 → {"data": [{"kind": "t1", "data": {id, body, author, score, ...}}, ...]}
实测: t3_1rpsdp5 (Cold outreach: Worth it or not?) → 27 条评论 ✓
变体: /api/comments/search?link_id={id无t3前缀}&limit=100 (ID 查找)
注意: 接口漂移会断链 — builder 采集失败时明确报错 (不降级)
```
