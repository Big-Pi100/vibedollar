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

## 数据源（盘点实证——3+1 入料端）

| 端 | 源 | 数据 | 用途 |
|---|---|---|---|
| **1** | **comp_01 竞品订阅** | 用户对 F5Bot/Syften 等工具的讨论 | **真实抱怨金矿**（现有工具缺陷/被封/定价——vibedollar 潜在客户） |
| **2** | **sub278 自订阅** | 需求讨论 + vibedollar 品牌提及（lead_pool 200 rejected 含讨论） | 需求信号 + 品牌障碍 |
| **3** | **post_store**（58,273 帖） | 90 天仓库（title/body/url）+ Arctic Shift comments/tree | 障碍关键词检索 + 社区解决方案 |
| **4** | **inbound 回复筛选**（缺口 A——2026-08-31 审视补）| fetch_inbound 捕获的用户回复（已发邮件的回信）| **最真实的客户障碍**（我们的销售对话 vs 社区抱怨）——`source=inbound` 高置信 |

> **第 4 端（inbound 筛选）**：每封回复（无论是否 B3 触发）→ LLM 判"是否含障碍/疑虑/拒绝理由"→ 入库（verified=0，source=inbound）——真实客户说给我们听的，优先级高于社区抱怨（可信度标记）。与 D2（回复率聚合——"哪个产品回复多"）**同源不同用**：同一 inbound 流的两个视角，不冲突。

## 架构

```
入料（3+1 端）: comp_01 抱怨 + sub278 需求 + post_store 障碍词+评论
  + inbound 回复筛选（缺口A——source=inbound 高置信——LLM 判障碍入库）
       ↓
objection_kb_builder.py（每日增量——稳定前每日——稳定后降周跑——2026-09-01 用户指正: 稳定前不设周节奏）
  ① 采集: 3 端社区源 + 障碍关键词命中 (banned/deleted/price/expensive/
     refund/limit/cannot/blocked/no api/steep/overpriced...)
  ② 评论采集: Arctic Shift comments/tree → 帖内回复
  ③ 提取: LLM 判障碍 + 分类 (封号/联系障碍/定价/功能/信任/迁移/数据)
  ④ 整合: LLM 提炼 → {障碍, 社区共识方案, 证据 URL, 来源 sub}
  ⑤ 落表: objection_kb (去重——UNIQUE(objection_hash) + source 标记)
  ⑥ inbound 筛选: fetch_inbound 回复 → LLM 判障碍 → 入库 (source=inbound)

B3 客服 agent（followup_sender 起草时）
  ⑦ 匹配: 回复障碍 → objection_kb 同/近义条目 → 针对性起草
     (障碍关键词初筛 + LLM 近义判定——引用社区真实方案)
  ⑧ 闭环: 新回复障碍 → 自动入库 (增量优化——用户: 不断优化)

自身优化循环（缺口 C——采纳率驱动）
  使用（B3 用条目 X）→ 客户后续回应/接受/成交 vs 无回应/再拒
  → 采纳率 = 有效使用/总使用（≥5 次才评——对齐 D5 样本门槛）
  → 高采纳 → 加权优先匹配 + verified 自动升级
  → 低采纳/零使用 N 周 → 降权/待人工复核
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
    source TEXT DEFAULT 'community', -- 来源端: community (1-3 端) / inbound (缺口A——真实客户回复——高置信)
    usage_count INTEGER DEFAULT 0,   -- 被 B3 引用总次数
    effective_count INTEGER DEFAULT 0, -- 有效使用次数 (客户后续回应/接受/成交) — 采纳率 = effective/usage (缺口C)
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

## 元认知层（能力边界——2026-08-31 用户定调：不能胡编乱造）

**B3 起草前必须回答：这个问题我能解决吗？**——无匹配/无方案时 LLM 会编（幻觉）——Andrei 案例第一版草稿即乱答的教训延伸。

```
① 知识库匹配 (关键词初筛 + LLM 近义):
   - 命中 + solution 非空 → 知识库方案起草 (走②置信分级)
   - 命中 + solution 空 → 不引用 (无方案不编 — 走③)
   - 未命中 → 走③
② 置信分级 (方案可用性):
   verified=1 (人工确认)         → 直接可用 (最高)
   source=inbound (真实客户回复) → 高置信可用
   community (社区提炼未人工核)  → 可用 — 起草注明社区来源 (不冒充官方)
   solution 空                    → 不可用 (红线: 不编造方案)
③ 不能解决 (无匹配/无方案/低置信) → 三条兜底:
   a. 诚实回应: "I don't have a solid answer for that one yet — let
      me check with the team and get back to you." (承认不知道 —
      承诺跟进 — 比编造好 — 尊重真实用户)
   b. 升级人工: emails status=needs_human (人工回复队列 — 控制台/CLI
      待办) — 首次回复人工确认边界之上再兜一层
   c. 知识库补料: 该障碍记入 objection_kb (solution 空 — verified=0) —
      builder 持续找方案 — 找不到保持"未解决"状态 (不标记完成)
④ 红线: 任何情况不得编造解决方案 — 无方案宁诚实 (LLM 幻觉防护 —
   起草 prompt 硬约束 + 落库前检查 solution 来源)
```

> **元认知落点**：followup_sender 起草流程改为——分类 → 匹配 → **置信判定** →（可用）知识库方案起草 /（不可用）诚实兜底 + needs_human + 补料。与首次回复人工确认边界叠加：即使知识库可用，首封回复仍人工审后发。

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

## 内容供给出口（消费 4——2026-08-31 审视缺口 B 补）

objection = 内容金矿——知识库在内容优化循环中扮演**素材供给源**（同 post_store 角色）——不是 D3/D5 的替代：

| 内容模块 | 知识库供给 | 关系定义 |
|---|---|---|
| **B5 官网优化** | FAQ/llms.txt 直接取知识库（真实障碍 + 社区方案 = 现成 FAQ 对）| **最高杠杆** |
| **A3 选题** | 高频障碍 → 需求文选题素材（"用户卡在 X" = 文章主题）| D3 决定"写什么话题"（表现驱动）——知识库提供"话题里有什么真痛点"（内容驱动） |
| **A4 竞品情报** | 竞品抱怨条目 = 竞品弱点清单（对比页"为什么选我们"段落）| 供给素材 |
| **A2 邮件模板** | 障碍语言 → v4.4 模板的价值句/相关性句措辞（D5 参数之一）| D5 决定"怎么写"（参数驱动）——知识库提供"该写什么语言"（障碍措辞） |
| **B2 案例/洞察** | 高频障碍+方案 → 洞察文素材 | 供给素材 |

> **关系**：知识库 = **D3/D5 的输入素材层**——不重叠：D3 表现驱动选题、D5 参数驱动写法、知识库内容驱动供给。

## 自身优化循环（缺口 C——2026-08-31 审视补）

usage_count（引用次数）≠ 有效性——补采纳率闭环（对齐 D5 样本门槛模式）：

```
使用（B3 回复用条目 X）→ 效果反馈（客户后续回应/接受/成交 vs 无回应/再拒）
  → 采纳率 = effective_count / usage_count（≥5 次使用才评——防噪声）
  → 采纳率高 → 加权优先匹配 + verified 自动升级
  → 采纳率低 / 零使用 N 周 → 降权 / 标记待人工复核
```

- 五层保障对齐 D5：**样本门槛**（≥5 次才评有效性）/ **指标驱动**（采纳率 = 真实回复结果，非 LLM 判"好不好"）/ **人工 verified 保留**（高置信条目）
- 这是**内容质量循环**（条目有效性）——与 D5 创作参数循环（怎么写）层级不同，不重叠
- **试点价值**：营销侧采纳率数据可作为 v2.3 improvement 分型的质量验证源（见 v2.3 文档）

## 保密红线

- **本设计文档在仓库 OK**（docs/marketing/）
- **知识库数据（db 条目/证据帖）不入公开仓库**——内部资产
- 公开文案禁含方法论（vibedollar 侧话术用 public Reddit threads 口径——与 A2/B2 一致）
- 知识库的**方案词/双维打分机制**属主程序内部（v2.3 保密）——客户可见的只是结果（优化线索帖），不见机制

## 实施清单（内部话术库——消费层 1+2）

| # | 项 | 阶段 | 依赖 | 说明 |
|---|---|---|---|---|
| 1 | objection_kb 表（含 objection_hash 去重列）| **P4 跟进链** | 本地 | marketing_db 迁移 |
| 2 | objection_kb_builder.py | P4 跟进链 | 本地 + Arctic Shift comments/tree | 采集→评论→提炼→落表——cron 每日（稳定前——稳定后降周跑——2026-09-01）|
| 3 | B3 客服 agent 增强（起草匹配知识库）| P4 跟进链 | 本地 | 障碍关键词初筛 + LLM 近义判定 |
| 4 | 首期种子（Andrei 手工 + builder 首跑）| P4 跟进链 | 本地 | 冷启动 |
| 5 | 内部改进看板（消费层 2——抱怨分类聚合展示）| P4 跟进链 | 本地 | 产品团队消费 |
| 6 | inbound 回复筛选入料（缺口 A——source=inbound 高置信）| P4 跟进链 | 本地 | fetch_inbound 回复 → LLM 判障碍 → 入库（与 B3 同期）|
| 7 | 内容供给出口（消费 4——B5 FAQ / A3 选题 / A4 竞品弱点 / A2 措辞）| P4 跟进链 | 本地 | 各模块消费端接入（随各模块排期）|
| 8 | 自身优化循环（缺口 C——采纳率 effective/usage——≥5 样本门槛 + 加权/淘汰）| P4 跟进链 | 本地 | 对齐 D5 五层保障 |
| 9 | 同步主文档（A0 表清单 + B3 客服 agent + P4 阶段 + D 部分知识库供给关系）| P4 跟进链 | 本地 | 防主文档过期（review 第三轮——拆分时丢失项补回）|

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
