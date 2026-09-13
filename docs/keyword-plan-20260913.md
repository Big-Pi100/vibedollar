# 关键词规划 (2026-09-13, owner 定调)

> owner：「demand discovery / buyer signals，这些项目本身的营销也不是非常成功，
> 我们要有个专门的关键词规划文档；营销系统中有**从自订阅中提取关键词**的机制，
> 你综合一下。同时营销体系中也有**竞品分析**，把这两个（新竞品）加入。
> Reddit Growth MCP 我更感兴趣 —— 它讲发帖；我们现在有线索但**缺乏触达**，
> 而 Reddit 对发帖管理很严、很容易被封。」

本文 = 三层关键词来源的**综合口径 + 落地清单 + 度量**。
配套改动：`data/competitor-tools.json` 新增 `watchlist`（发帖侧竞品，不进公开对比页）。

## 0. 定位（先定锚，再谈词）

| 我们做 | 我们**不**做（至少要讲清） |
|---|---|
| **demand discovery / buyer signals** —— 从 Reddit 语料里发现**正在表达需求的人**，给线索 + 判定理由 | 不是"发帖涨粉工具"（那是 `reddit-growth-mcp` 的认知位） |
| 持续订阅式线索流（词表→匹配→线索池→交付→评分回灌） | 不是泛社媒监听（Brand24/Syften 的位） |
| **有证据的交付**（正文快照 + 判定理由 + 可复核） | 不是"给一堆通知"（F5Bot 的位） |

一句话对外：**"Describe your product once, get a continuous stream of Reddit leads with intent scores and the reason each one matters."**（已是我们对比页的文案 ✓）
**新增一句区分语**（针对发帖工具）：**"Know who is already asking — before you ever post."**

## 1. 三层关键词来源（综合）

### L1 定位词（我们主动定义 → 用于**我们自己的获客面**）

| 语言 | 品类词（认知） | 意图词（高转化） | 差异化词（防御） |
|---|---|---|---|
| EN | demand discovery, customer discovery, buyer signals, buyer intent signals, social listening for founders | find customers on Reddit, Reddit lead generation, Reddit leads, Reddit buyer intent, leads with intent scores, continuous lead stream | not just alerts, why this lead matters, evidence-backed leads, no more notification noise |
| ZH | 需求发现、买家信号、线索发现、客户挖掘 | Reddit 获客、Reddit 线索、意向评分、持续线索流 | 不止是提醒、线索为什么重要、有证据的交付、不再被通知淹没 |

**用途**：官网首屏/标题、`pricing.html`、`mcp.vibedollar.net` 的 server/tool 描述、MCP 注册表（CodeGuilds / glama，待做）、目录/Product Hunt（待做）、App 商店式简介。
**纪律**：不写"涨粉/发帖"承诺（我们不代发）；不写无法核实的量级（owner 规则：不实文案一票否决）。

### L2 需求语言词（**既有机制：从自订阅中提取** → 用于**产品内容/SEO 选题**）

链路（代码即事实）：

```
casebase_launcher / sub_operator 建「自订阅」= vibedollar_mkt_01..10 (10 个营销订阅)
        │
        ├─ mkt_keyword_seed.seed_keywords()   LLM 初词写入 product_keywords (source=auto)
        └─ mkt_keyword_seed --sweep (cron 08:30, 阈值 ≥5 词)  每日保活/回填
                        │
      product_match 全语料匹配 (post_store 264 万 / comment_store 12 万)
                        │
        pipeline_leads (lead_judge_sync 每日领取 + 服务端判真)
                        │  高分帖 score≥90 + kw(词表词=需求语言) + evidence
                        ▼
        content_planner (A3 选题器)  → LLM 标题(六-f 需求文风格) → articles(draft)
                        │
        B2 生成正文 → 审批闸 → 发布 site/blog/
                        │
        blog_perf (nginx bot 抓取/24h) → 滚动更新优先级 (表现好先刷)
```

**为什么它比 L1 更值钱**：`kw` 来自**真实需求帖的匹配**，是客户的**原生语言**（不是我们猜的品类词）；A3 又用 `score≥90` 的证据门槛（`--min-evidence`）过滤，天然高相关。
**用途**：文章选题/标题/正文关键词、站点内链锚文本、FAQ/objection 词（`objection_kb_builder`）。
**现状参数**：`mkt_keyword_seed --sweep` 阈值 5 词；`content_planner --min-evidence 20`（营销巡检 cron 传 5）。

### L3 竞品/市场词（**既有机制：竞品分析** → 用于**差异化话术**）

```
competitor_discovery.py  (Reddit 提及 → 新竞品候选, 输出 data/competitor-discovery-{date}.json)
        │
        ▼
data/competitor-tools.json          ← competitor_pricing_check.py (周跑, 官网定价核对, 只读不改)
        │                                → marketing/competitor-pricing-weekly.md
        ├─ gen_competitor_page.py  → 公开对比页 site/blog/reddit-customer-discovery-tools/
        └─ watchlist (本次新增)     → 相邻/新兴（发帖侧）竞品, **不进公开页**
```

**本次新增 `watchlist`（3 条）**：

| 名称 | 是什么 | 定价 | 关系 |
|---|---|---|---|
| `reddit-growth-mcp` (latent-9) | MIT 开源 MCP + CLI：按增长/删帖风险排名 sub、读社区"爆款配方"、**草稿评分**；纯档案、无需 API key | 免费 | **同源不同命**（同用 Arctic Shift）：它做**发帖**，我们做**线索** |
| `gtm-coding-agent` (shawnla90) | GTM 编码 agent 脚手架，含 "**Clearbox Reddit buyer-signal engine — find buyers without getting banned**" | 免费（OSS） | ⚠️ **与我们的"买家信号"定位直接撞车**，优先跟踪 |
| `RedditGrow MCP` (VePrompts 收录) | Reddit 增长类 MCP 列表项 | 未核实 | 待核实（**宁缺勿猜**：定价/能力未证实前只登记） |

## 2. 综合规则（三层怎么合，不打架）

| 层 | 语言来源 | 用在哪 | 优先级 |
|---|---|---|---|
| L2 需求语言词 | 自订阅线索的真实 `kw` | 文章/选题/FAQ/内链（**产品内容面**） | **1（最高）** |
| L1 定位词 | 我们定义 | 官网/定价页/MCP 描述/注册表（**获客面**） | 2 |
| L3 竞品词 | 竞品分析与 watchlist | 对比话术/防御（**不主动投竞品品牌词**） | 3 |

**冲突处理**：同一关键词若既出现在 L2 又出现在竞品页锚文本 → **优先 L2 的语境**（那是需求语言，不是竞品术语）；竞品品牌词只用于"对比/替代"页，用于拦截意图明确者，**不用于首页定位**。

## 3. 落地清单（可执行 + 节奏）

| # | 动作 | 承载 | 节奏 | 现状 |
|---|---|---|---|---|
| 1 | L1 词落官网首屏/标题/描述 | `site/index.html`、`pricing.html`、MCP server 描述 | 一次 + 季度复核 | 部分已有（"customers, not notifications"） |
| 2 | **登记 MCP 注册表**（CodeGuilds / glama）+ quickstart + demo | 新资产 | 一次 | **待做**（对标 reddit-growth-mcp 的分发） |
| 3 | L2 保活：`mkt_keyword_seed --sweep` | cron 08:30 | 每日 | 已跑 |
| 4 | L2 选题：`content_planner --min-evidence` | cron 09:30 | 每日 | 已跑 |
| 5 | L3 竞品候选发现 | `competitor_discovery.py` | 月 | 已跑（`0 9 * * 1`? 见 crontab） |
| 6 | L3 定价核对 | `competitor_pricing_check.py` | 周 | 已跑 |
| 7 | **watchlist 复核**（3 条） | 本文 §1 L3 + `competitor-tools.json` | 月 | 新增 |
| 8 | 度量闭环 | 见 §4 | 周 | **待做** |

## 4. 度量（怎么知道词选对了）

| 层 | 指标 | 现有数据源 |
|---|---|---|
| L1 | 官网/定价页曝光→注册转化；MCP 工具调用量 | `mcp_usage`、站点统计 |
| L2 | A3 文章被 bot 抓取数（24h/篇）；文章→注册 | `blog_perf`（nginx access.log）、`articles` |
| L3 | 对比页访问；替代类查询占比 | nginx 日志 |

**一次话**：L2 的 `blog_perf` 与 L1 的 MCP 调用量已存在 → 只需每周把这两个数与「当周新词」对一遍，就能判断加词有效与否。

## 5. 触达缺口：Reddit Growth MCP 的启示（owner 感兴趣的方向）

**事实（该工具）**：它**不代发帖**（不需要账号/API key，只做档案分析）+ 输出"去哪发/发什么/会不会被删"+ 草稿 0–100 分；方法论里最值钱的是 **删帖率与安全标签**（safe/moderate/strict）、**AutoMod 过滤 ≠ 被删**（标"不确定"）、**分数 settled ≈36h**（排除最近 2 天）、**中位数排名 + 最小样本门槛 + 置信度标注**、**反点击诱饵**。

**我们的缺口**：线索有了（`delivered` 带 url + body），但**客户要自己去回帖** → 缺"**触达**"这一半；而 Reddit 对发帖/自我推广管得严（karma/账号年龄/AutoMod/sub 规则）→ 一封就等于白干。

**我的建议（低风险优先，不代发）**：

| 档 | 能力 | 风险 | 我们已有的数据 |
|---|---|---|---|
| **A（推荐先做）** | 每条线索附"**可回复性**"：该 sub 的删帖率/安全标签、是否需要 flair、Automod karma/年龄门槛（有凭据时精确，无凭据标不确定）+ **回复草稿**（先帮到人，不推销）+ 反点击诱饵自检 | 低（只给建议） | `post_store`/`comment_store` 语料可算删帖率；flair/时间窗可从档案推 |
| B（半自动） | 草稿交给**客户自己的账号**手动发（我们只准备内容） | 低 | 同上 |
| C（不推荐） | 我们代发/批量私信 | **高**（ToS + 封号 + 声誉） | — |

**结论**：把"发帖能力"做成**触达助手（建议+草稿+风险提示）**，而不是自动发帖机；这样既补上"缺乏触达"，又不碰封禁红线。**方法论直接借它那 6 条**（它们和 owner 的"宁缺勿猜"一致）。

## 6. 待议

1. A 案（触达助手）是否立项？先做哪个 sub 集合（我们的 207 锚点）？
2. MCP 注册表登记（CodeGuilds/glama）由谁做、用哪段文案（L1 已备）？
3. `gtm-coding-agent`（Clearbox 买家信号引擎）是否需要单独深挖 —— 它比 `reddit-growth-mcp` 更贴近我们的定位。
