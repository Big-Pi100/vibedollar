# 销售障碍客服知识库（objection_kb）设计 — 内部话术库（2026-08-31）

> **归属**：营销自动化内部资产（docs/marketing/）。
> **系统边界**（2026-08-31 整体审视定调）：本设计只覆盖**内部消费层 1+2**（B3 回复 + 我们自己的产品改进看板）。**消费层 3（客户拿"谁抱怨+谁解决"优化产品）与双维打分 = 主程序产品能力（v2.3）**——已移入 `docs/improvement-signals-v2.3-design-20260831.md`（主程序侧——产品机制由主程序主导，营销自动化 = 第一个消费者 + 试点 dogfooding）。

## 背景（用户定调）

Andrei 案例暴露 B3 跟进缺陷：泛泛"价值递送"解决不了真实销售障碍（banned 封名 → 无法联系线索用户 → 拒绝成交）。用户要求：

> 从 vibedollar 自订阅（sub278）和竞品贴（comp_01）中找到真实抱怨 → 整合抱怨下的回复（社区解决方案）→ 找到更多解决方案 → 建立完整的"客服知识库" → 解决用户疑问和销售阻碍，而不是泛泛回复。持续优化（数据 → 新条目）。

## 内部定位（消费层 1+2——营销自动化范畴）

| 消费层 | 用途 | 消费者 |
|---|---|---|
| **1** | **B3 客服回复**（知识库驱动的针对性答复——非泛泛价值递送）| 我们（跟进） |
| **2** | **vibedollar 自身产品改进信号**（真实抱怨 → 能否解决 → 内部看板）| 我们（产品） |

> **客服 agent 定位**：B3 增强（followup_sender 起草匹配知识库）= 客服 agent 的第一实现——知识库驱动的针对性回复。后续对话链（多轮）同属 B3 范畴。**消费层 3 与双维打分不在本文档**（主程序 v2.3——见系统边界）。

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
  ② 评论采集: Arctic Shift comments/tree → 帖内回复
  ③ 提取: LLM 判障碍 + 分类 (封号/联系障碍/定价/功能/信任/迁移/数据)
  ④ 整合: LLM 提炼 → {障碍, 社区共识方案, 证据 URL, 来源 sub}
  ⑤ 落表: objection_kb (去重——UNIQUE(objection_hash))

B3 客服 agent（followup_sender 起草时）
  ⑥ 匹配: 回复障碍 → objection_kb 同/近义条目 → 针对性起草
     (障碍关键词初筛 + LLM 近义判定——引用社区真实方案)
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

## 应用（B3 客服 agent 闭环）

- followup_sender 分类 objection 后 → 查 objection_kb（同/近义障碍）→ 起草时带社区真实方案上下文 → **针对性回复**
- 新回复障碍不在库 → 起草后自动入库（待人工 verified）
- usage_count 追踪——被引用越多价值越高（排序展示）

## 首期种子（手工+自动混合）

- 手工：Andrei 案例（banned → 联系障碍 → 私信方案）→ 首条已验证条目
- 自动：builder 首跑（comp_01 + post_store 障碍词检索 → 评论 → 条目候选 → 人工 verified）

## 系统边界（2026-08-31 整体审视定调——重要）

**知识库内部资产 vs 产品交付数据——数据流向明确**：

```
内部消费（本文档）: objection_kb 表（marketing.db）← builder 采集提炼
                    → B3 回复 + 内部改进看板 —— 全程营销自动化内部

产品交付（主程序 v2.3 — 见 improvement-signals-v2.3-design）:
  客户拿"优化线索"→ 经产品 API 导出（vibe_leads 分型——verdict 含
  improvement）—— 不直连营销 DB —— 主程序主导数据流
```

- **营销自动化 = 主程序的客户**（公网 MCP 操作——与普通客户同一 API——Bc 红线不变）
- 营销角色 = **产品能力试点（dogfooding）**：先用内部话术库跑出方案词/分类质量，验证后产品化（由主程序主导）
- **产品机制改动（双维打分/signal_lexicon 扩展）由主程序主导**——营销侧只消费结果，不直连主程序内部

## 保密红线

- **本设计文档在仓库 OK**（docs/marketing/）
- **知识库数据（db 条目/证据帖）不入公开仓库**——内部资产
- 公开文案禁含方法论（vibedollar 侧话术用 public Reddit threads 口径——与 A2/B2 一致）
- 知识库的**方案词/双维打分机制**属主程序内部（v2.3 保密）——客户可见的只是结果（优化线索帖），不见机制

## 实施清单（内部话术库——消费层 1+2）

| # | 项 | 阶段 | 依赖 | 说明 |
|---|---|---|---|---|
| 1 | objection_kb 表（含 objection_hash 去重列）| **P4 跟进链** | 本地 | marketing_db 迁移 |
| 2 | objection_kb_builder.py | P4 跟进链 | 本地 + Arctic Shift comments/tree | 采集→评论→提炼→落表——cron 周跑（P4 挂载）|
| 3 | B3 客服 agent 增强（起草匹配知识库）| P4 跟进链 | 本地 | 障碍关键词初筛 + LLM 近义判定 |
| 4 | 首期种子（Andrei 手工 + builder 首跑）| P4 跟进链 | 本地 | 冷启动 |
| 5 | 内部改进看板（消费层 2——抱怨分类聚合展示）| P4 跟进链 | 本地 | 产品团队消费 |
| 6 | 同步主文档（A0 表清单 9→10 张 + B3 客服 agent 增强 + P4 阶段 objection_kb）| P4 跟进链 | 本地 | 防主文档过期（review 第三轮——拆分时丢失项补回）|

> **消费层 3 + 双维打分 = 主程序 v2.3**（不在本文档——见 `docs/improvement-signals-v2.3-design-20260831.md`——产品机制由主程序主导，营销 = 试点验证）

## 附录：Arctic Shift 评论接口验证证据（review 固化）

```
GET https://arctic-shift.photon-reddit.com/api/comments/tree
    ?link_id=t3_1rpsdp5&limit=50
HTTP 200 → {"data": [{"kind": "t1", "data": {id, body, author, score, ...}}, ...]}
实测: t3_1rpsdp5 (Cold outreach: Worth it or not?) → 27 条评论 ✓
变体: /api/comments/search?link_id={id无t3前缀}&limit=100 (ID 查找)
注意: 接口漂移会断链 — builder 采集失败时明确报错 (不降级)
```
