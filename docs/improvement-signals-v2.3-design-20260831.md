# vibedollar v2.3 能力升级：优化信号（improvement signals）设计 — 2026-08-31

> **归属**：主程序产品能力（vibedollar 本体——vibedollar_v2 + pipeline）。
> **来源**：2026-08-31 用户整体审视定调——objection_kb 扩展中**产品侧部分**（消费层 3 + 双维打分 + 方案词）从营销文档移入主程序，作为产品 v2.3 能力升级。
> **定位**：数据底座从"线索"升级到"**线索 + 优化信号**"——所有客户受益（不只营销）。

## 背景（用户定调）

> 真实抱怨应该通过关键词进入用户的候选池但解决方案的关键词并未进入候选池——用户可以拿到这些帖子优化自己的产品，同时打分逻辑也要从单纯的"是不是潜在客户"拓展到"是不是潜在客户，是否是对产品有价值的优化线索"。

Andrei 案例（banned 封名 → 无法联系线索用户 → 拒绝成交）证明：用户的痛点不止"找客户"——还有"**理解用户/优化产品/解决疑虑**"。vibedollar 的数据底座应同时服务两者。

## 产品价值主张（"What you can do with the data" 第四用途）

官网 `What you can do with the data` 现有三用途（Customer interviews / First 100 customers / SEO & GEO optimization）→ **第四用途 Product optimization**：

> *Product optimization: the complaints people have with tools like yours, plus the workarounds the community actually upvotes. Use them to fix what matters and answer customer objections with real, community-backed answers.*

（官网 `site/index.html` / `site/llms.txt` / `docs/mcp-service-guide.md` 三处为生产资产——**文案更新需单独授权**，随 v2.3 上线排期。）

## 机制设计

### ① 方案词扩展（signal_lexicon——主程序词表）

**现状缺口**：抱怨词（obstacle）通过关键词进候选池——但**解决方案词未进池**。

```
现在:  抱怨词 (banned/deleted/expensive/cannot/blocked) → 候选池 ✓
      解决方案词 (I fixed it by/what worked/solved it/switched to/
      better than/worked for me...) → 候选池 ✗ ← 缺口
优化:  词表加"方案词"维度 → 用户同时拿到:
      "谁在抱怨什么" + "谁用什么方案解决了" → 产品优化闭环
```

**方案词表**（signal_lexicon 扩展——pipeline/ 词表）：
- 解决类：fixed/solved/workaround/switched/替代/migrated/settled on...
- 对比类：better than/difference/recommend/choose between...
- 经验类：what worked/lesson learned/my setup...

### ② 打分双维化（评分核心扩展——vibe_submit_score / vibe_leads）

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

**评分命名区分**（防混淆——对齐主文档 D5 先例）：
| 名称 | 归属 | 含义 |
|---|---|---|
| 素材评分（relevance）| P1b mkt_scoring | 候选与订阅相关度 |
| 内容效果评分 | D5 反馈链 | 已发内容的表现 |
| **优化价值评分（score_improve）** | v2.3 本设计 | 抱怨/方案的改进信号强度 |

### ③ 产品 API 变更（服务端）

| 工具 | 变更 |
|---|---|
| `vibe_submit_score` | 收双维（verdict 支持 improvement/both——评分回传结构扩展） |
| `vibe_leads` | 返回含 verdict 分型（lead/improvement/both——客户可筛选"优化线索"） |
| 订阅看板/报告 | 可含 improvement 分型（客户消费层） |

**兼容**：verdict 新增值向后兼容（旧客户端默认 lead 语义不变）；新字段可选。

**verdict 词汇迁移映射**（review 第三轮——代码级正确性）：

| 现有（v2.x）| v2.3 新词汇 | 语义 |
|---|---|---|
| `relevant` | `lead`（或 `both`——同时有优化价值）| 潜在客户——现有消费路径不变 |
| `irrelevant` | `none` | 拒绝——现有路径不变 |
| （新）| `improvement` | 仅优化价值（非购买意图——方案帖/抱怨帖）|

- **迁移策略**：`vibe_submit_score` 旧值（relevant/irrelevant）**继续接受**（映射到 lead/none）——兼容期 ≥ 1 个发布周期；vibe_leads 返回含新分型（旧客户端忽略未知字段——向后兼容）
- **内部映射**：营销侧 mkt_scoring 提交结构在 v2.3 上线时同步迁移（原子变更内）

## 客户消费层（数据流向）

```
客户订阅产品 → 候选池（含 improvement 分型）
  → 客户经产品 API 拉取: 谁在抱怨 (lead/improvement) + 谁用什么方案解决了
  → 客户优化自己的产品 + 回答客户疑虑（用社区真实方案）
```

- **经产品 API 导出——不直连任何内部 DB**
- 知识库（营销内部 marketing.db）≠ 产品交付数据（经 API 导出的分型候选）——两条数据流，边界清晰

## 营销自动化的角色（试点 dogfooding）

**营销自动化 = 主程序的客户 + 产品能力第一个消费者/先行试点**——不是产品开发者：

1. 营销先用内部话术库（objection_kb——消费层 1+2）跑出**方案词/分类质量验证**
2. 验证有效后 → 产品化（v2.3 落地——由**主程序主导**）
3. 营销侧走公网 MCP（与普通客户同一 API——Bc 红线不变）——不直连主程序内部
4. **质量验证源**（2026-08-31 审视补）：营销侧 objection_kb 的**采纳率数据**（条目有效使用/总使用——自身优化循环）可作为 v2.3 improvement 分型的**质量验证源**（试点数据——社区方案 vs 真实采纳的对照）

## 原子变更（重要）

方案词入池会污染现有评分（方案帖误判 lead）——**方案词扩展 + 双维打分 + 服务端分型必须一起上线**（原子变更），不能单独上方案词。

## 实施清单（主程序 v2.3——由主程序主导）

| # | 项 | 依赖 | 说明 |
|---|---|---|---|
| 1 | signal_lexicon 方案词扩展 | 本地（主程序词表）| 解决/对比/经验三类——与 2/3 原子上线 |
| 2 | 打分双维化（score_lead + score_improve + verdict）| 服务端 | 评分核心改动——pipeline 评分器 + 提交结构 |
| 3 | 产品 API（vibe_submit_score 收双维 / vibe_leads 分型）| 服务端 | 客户消费层 |
| 4 | 客户交付（订阅看板/报告含 improvement）| 服务端 | "What you can do with the data" 第四用途落地 |
| 5 | 官网三处文案（index/llms/mcp-guide）| 需授权 | **随 1–3 原子变更上线后发布**（机制未上文案先上 = 过度承诺——review 第三轮）|

## 保密红线

- "方案词/双维打分" = **主程序内部机制**——客户可见的只是结果（优化线索帖 + verdict 分型标签），不见机制
- 公开文案（官网第四用途）只讲结果承诺——禁含方法论

## 关系（与营销内部话术库）

```
营销内部（docs/marketing/objection-kb-design）：消费层 1+2（B3 回复 + 内部改进看板）
主程序 v2.3（本文件）：消费层 3 + 双维打分 + 方案词（产品能力——所有客户）
营销 = 试点（先内部跑出质量 → 产品化由主程序主导）
```
