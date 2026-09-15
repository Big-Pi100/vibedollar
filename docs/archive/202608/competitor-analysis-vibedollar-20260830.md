# vibedollar 深度竞品分析（2026-08-30——完成版）

> ⚠️ **2026-09-10 口径更新（本文主体为历史分析，勿按旧价/旧叙事对外）**
> 计费模型已改为**按账号合计的"首次领取候选条目"计费**（服务端可核验），
> 旧的"按相关线索付费 / pay-per-outcome"叙事**已废弃**——评分在用户自己的 LLM 上做，
> 服务端无法核验，因此不能作为计费口径。
> 新价：Free $0 1,000 条/月(+1,000/日) · **Starter $19/mo 含 5,000 条**，超出 **$5/千条** ·
> **Pro $79/mo 含 30,000 条**，超出 **$3.50/千条**；评分/重复查看/导出免费；
> 日上限超出顺延次日；公平使用入库上限 free 5k / starter 25k / pro 50k 条/日（不计费）。
> 权威口径见 `docs/billing-spec-20260910.md`；对外文案清单与进度见
> `docs/billing-public-copy-inventory-20260910.md`。
> 下文 §〇/§一 的"按相关线索付费=赛道唯一"与 $39/800/$0.05 等数字**均已失效**，
> 竞品价格与能力对比部分仍然有效。

> 目标: 9+ 竞品能力 vs vibedollar 深度对比（3 子代理研究 + 一手官网抓取 + 信号反推）
> 方法: 子代理① Reddit 监控类 / ② lead gen 类 / ③ AI 可见度类 + 直接抓取
> 状态: 完成——三路研究全部闭环

## 〇、结论速览（TL;DR）

```
✅ vibedollar 主战场（Reddit lead gen）无直接强敌:
   竞品要么是关键词提醒（F5Bot/Syften——被动监控"谁提你"）、
   要么已关停（GummySearch）、要么极小（Linkeddit $1K MRR 在售/
   Apify 2 用户）、要么供应商 AI 评分（RedLeads/reddapi）
✅ 差异化三件套赛道唯一（2026-09-10 修正）: 语义匹配 + 用户 LLM 自评（BYOK）+ MCP 交付,
   计费按**首次领取条目**（服务端可核验; 竞品多为订阅/用量/买断制）
⚠️ ~~"按相关线索付费"是核心对外叙事~~ **已废弃 2026-09-10**（GummySearch 之死 +
   LeadSleuth 弃 Reddit 的行业成本实证仍成立, 但不能再表述为"只为相关线索付费"）
✅ GEO 延伸机会: 不做"又一个 Peec"——主打"Reddit 真实问题 →
   官网内容策略 → AI 可见度"闭环（纯监测工具没有的词表来源）
✅ 黑名单纠正: RankedByAI/Scalestack/Zyncli/Nektr 均非 Reddit
   lead gen 竞品（产品确认失误——真正的同类是 GummySearch/Reddibee/
   replyagent/reddapi）
```

## 一、vibedollar 能力基线（对比基准）

```
定位: Reddit 需求发现/lead gen——"find customers on Reddit"
核心机制: 产品描述 → 语义匹配（免维护词表）→ 候选帖（帖主+原话）
         → 用户自己 LLM 评分（免费）→ 领取候选条目时计费
工具（15 个 MCP）: vibe_subscribe/leads/submit_score/delivered/
         mark_leads/list_subs/score_discuss/set_notify + 注册类
定价 (2026-09-10 现行): Free $0 1,000/月 | Starter $19/mo 含 5,000 条 | Pro $79/mo 含 30,000 条
         | 超出 $5 / $3.50 每千条（钱包）
交付: 远程 MCP（mcp.vibedollar.net——AI Agent 可调用）
差异化候选: ① 语义匹配非关键词 ② BYOK 自评（评分免费, 计费在领取）
           ③ MCP 交付（Agent 原生）④ 数据用法延伸（访谈/首100/SEO-GEO）
```

## 二、竞品初步对比（一手数据 + 子代理① Reddit 监控类——已确认）

| 竞品 | 核心定位 | 机制 | 定价 | 2026 现状 | 与 vibedollar 关系 |
|---|---|---|---|---|---|
| **F5Bot** | Reddit/HN/Lobsters 关键词提醒 | 自定关键词→邮件提醒 | 免费 | 活着（2017起, 430K 日提醒）| 纯监控非 lead gen——无语义匹配/无评分 |
| **Syften** | 18+ 平台关键词提醒 | 自定关键词→邮件/Slack/API | 数十~$100+/月 | 活着（2019起）| 关键词范式——无 BYOK/无按领取量计费 |
| **GummySearch** | Reddit 市场研究 | 关键词+社区分析 | $49-249/月（关停前）| **已关停 2025-11-30**（Reddit API 成本+订阅制不可持续）| 市场真空（KWatch/Needle 等瓜分）|
| **Brand24** | 通用品牌监听 | 多源监听 | $199-599/月 | 活着 | Reddit 仅一源——无语义匹配/自评 |
| **Mention** | 通用品牌监听 | 多源监听 | $49+/月 | 活着 | 同上 |
| **Awario** | 通用品牌监听 | 多源监听 | $39-99/月 | 活着 | 同上 |
| **LeadSleuth** | AI 线索侦探（带引用档案）| intent≥60 过滤 | Beta 免费（未来 $49/99/199）| 活着——**扫描源已不含 Reddit**（成本实证）| 直接竞争（主动 lead gen——但已弃 Reddit）|
| **RedLeads**（redleads.app）| 纯 Reddit 意图情报 | 供应商 AI 评分+草稿 | $29/39 月 + $199 买断 | 活着（330+ 用户）| 直接竞争——但供应商评分非 BYOK |
| **Voris AI**（纠正）| **AI 引用归因分析**（非 lead gen）| 追踪 AI 引用→收入 | Free/$29/$79 | 活着 | **不同赛道**（相邻趋势——AI 原生监控）|
| **Linkeddit** | 全栈 Reddit 营销平台 | 购买意图评分 + MCP | Pro $49/Compete $99 | **MRR 仅 $1,031 在售** | 直接竞争——但几乎无收入 |
| **reddapi.dev** | Reddit 语义向量 lead | 0-100 评分+5 类 lead | Free/$19.9/$49/$99 | 活着（有 MCP）| **概念上最接近 vibedollar** |
| **LeadsFromURL** | URL→lead 评分 | 1-10 分+原因+草稿 | $49.90/149/299 | 活着（690+ 用户）| 间接竞争 |
| **RankedByAI** | 免费 AI 可见度扫描（rankedbyai.io 已停放; rank.zalize.com 低活跃）| 一次性诊断 | 免费 | 刚发布近零流量 | GEO 延伸同品类——威胁极小 |
| **Scalestack** | **企业 GTM 数据编排层**（scalestack.ai——.io 不存在）| AI agent 富化/ICP/路由 | 企业 Demo | $1M+$3M 融资 AWS/IBM 渠道 | **非竞品**（数据管道）|
| **Zyncli** | **AI 文章插图生成器**（Skill 视觉系统）| 内容视觉化 | Free/$9.9/$19 | 正常运营 | **完全无关** |
| **Nektr** | **AI 小企业建站** | 建站/CMS | Free/$19 起 | 新晋 indie | **非竞品** |
| **Peec AI** | AI 搜索监测（来源归因强项）| prompt 监测 | ~€85-425/月 | €25M 融资 $10M ARR | **GEO 延伸直接竞品** |
| **Profound** | AEO/GEO 平台（9 引擎+agents）| prompt 监测+agent | $99-399/月 | $10亿估值独角兽 | **GEO 延伸直接竞品** |
| **Otterly.ai** | 自服务 AI 可见度+GEO audit | prompt 监测 | $29-489/月 | Gartner Cool Vendor 2025 | **GEO 延伸直接竞品（低价型）** |
| **reddapi.dev** | Reddit 语义向量 lead | 0-100 评分+5 类 lead | Free/$19.9/$49/$99 | 活着（有 MCP）| **概念上最接近 vibedollar** |

## 三、核心洞察（子代理①②确认）

> ⚠️ 本节 ① ② ④ ⑤ 的计费表述为 **2026-08-30 旧口径**，2026-09-10 已改（见顶部 banner）：
> 计费单位从"评分相关"改为"**首次领取的候选条目**"，"按相关线索付费=赛道唯一"不再成立。
> ③（BYOK 用户自评）与 ⑥（赛道玩家规模）结论仍有效。

```
① 组合空白确认（最重要的差异化结论）: 全部竞品无人同时具备
   vibedollar 三件套（2026-09-10 修正后）:
   语义匹配（按产品描述）+ 用户 LLM 自评（BYOK, 评分免费）+ 按领取条目计费
   + MCP 交付
② ~~"按相关线索付费"（$39/$79）——赛道内唯一~~ 【已废弃 2026-09-10】
   新口径: 竞品多按监控面/席位/条数固定订阅; vibedollar 按服务端可核验的
   **领取条目**计费（$19 含 5,000 条; 超出 $5/千条）, 评分与重复查看免费
③ "用户自评（BYOK 自带 LLM 评分）"——无竞品
   （所有竞品都是供应商 AI 出结论——RedLeads 98% Match/
     reddapi 语义向量/LeadsFromURL 评分——只有 vibedollar 让你
     自己的 LLM 判定"是否你客户"）
④ MCP 已成标配叙事（Linkeddit 主打 MCP/reddapi/Apify/LeadSleuth
   都有）——vibedollar 需把"MCP 原生 + 评分免费 + 按领取量计费"三者绑定
⑤ Reddit 数据源成本风险实证: LeadSleuth 已退出 Reddit 扫描源
   （当前 HN/Bluesky/GitHub/Dev.to——Reddit 成本不可持续）——
   旧"按线索付费转嫁成本"论证已随改版失效; 新模型按入库量兜底
   （条款级公平使用上限）
⑥ 赛道拥挤但玩家都很小（Linkeddit ~$1K MRR 在售/Apify actor 2 用户）
   ——进入窗口仍开放
```

## 三b、lead gen 类竞品详情（子代理②——含两个纠正）

```
⚠️ 纠正 1: RedLeads 实际域名 redleads.app（redleads.io 已死）;
   意图评分不是 Hot/Warm/Cold 而是 HIGH/MEDIUM MATCH + "98% Match"
   AI 评分; Starter $29/月, Growth $39/月, Lifetime $199 买断
⚠️ 纠正 2: voris.ai 不是 Reddit lead gen——是 AI 引用归因分析
   （追踪 ChatGPT/Perplexity/Gemini/Claude/Grok 引用→访问→收入;
   cookieless/德国托管; Free/$29/$79）——不同赛道但印证
   "AI 原生监控"是相邻趋势

LeadSleuth（leads.zalize.com——ZALIZE 旗下）:
  - AI 线索侦探——生成带引用档案（who/why now/how/what to say）
  - intent≥60 阈值过滤; Beta 全免费; 未来 $49/$99/$199
  - ⚠️ 发布页说扫 Reddit——但官网当前扫描源已不含 Reddit
    （HN/Bluesky/GitHub/Dev.to/Spiceworks）——Reddit 成本风险实证
  - 页脚有 MCP setup

RedLeads（redleads.app）:
  - 纯 Reddit 意图情报——"Find your first 100 users on Reddit"
  - 供应商 AI 评分+草稿; 订阅/买断制（非按领取量计费）; 无 MCP 宣传

Linkeddit:
  - 全栈 Reddit 营销平台; Pro $49/Compete $99; 内置购买意图评分
  - 主打 MCP for AI assistants（Claude 连接器教程）
  - 2026 现状: Stripe 验证 MRR 仅 $1,031/19 订阅; 创始人 Om Patel 在售公司

生态补充（子代理②）:
  - LeadsFromURL（URL→1-10 分+原因+草稿; $49.90/$149/$299; 690+ 用户）
  - reddapi.dev（语义向量 0-100 + 5 类 lead + 人物画像 + 预估 ARR;
    Free/$19.9/$49/$99; 有 Skills&MCP——概念上最接近 vibedollar）
  - Apify Reddit Lead Finders（$20/1,000 线索 + $60/1,000 搜索; 按用量;
    可作 MCP; 2 用户——很小）
  - RedReach/SignalPipe/LeadSniper/RedToLead 等长尾
```

## 三c、AI 可见度类竞品详情（子代理③——产品确认纠正）

```
⚠️ 重大纠正: RankedByAI/Scalestack/Zyncli/Nektr 都不是 Reddit lead gen——
   "竞品黑名单"把它们列进来是产品确认失误:
   - RankedByAI: 免费 AI 可见度扫描器（rankedbyai.io 已停放;
     rank.zalize.com 低活跃——2026/08 才发布, DR 7, 近乎零流量）
     → GEO 延伸同品类但威胁极小
   - Scalestack: 企业 GTM 数据编排层（scalestack.ai——.io 不存在;
     AWS/IBM 渠道; $1M+$3M 融资）→ 完全非竞品（数据管道 vs 洞察）
   - Zyncli: AI 文章插图生成器（Free/$9.9/$19）→ 完全无关
   - Nektr: AI 小企业建站（Free/$19 起）→ 非竞品
   真正的 Reddit lead gen 同类（子代理③确认）: GummySearch/Reddibee/
   replyagent/Linkeddit/reddapi
   真正的 GEO 延伸竞品: Peec AI（€85-425, $10M ARR）/ Profound
   （$99-399, $10亿估值独角兽）/ Otterly.ai（$29-489, Gartner 2025）
   + HubSpot AEO Grader（免费）/ Semrush AI Toolkit（$99）
```

## 三d、GEO 延伸差异化机会（子代理③——战略含义）

```
① Peec/Profound/Otterly 卖的都是"prompt 监测仪表盘"——词表来自
   用户手填; vibedollar 差异化: GEO 词表来自 Reddit 用户真实语言、
   与 lead gen 数据同源一体——纯监测工具没有这个闭环
   → 不要把 GEO 延伸做成"又一个 Peec"（拼监测深度拼不过）——
     强调 "Reddit 真实问题 → 官网内容策略 → AI 可见度" 闭环
② 定价参考: GEO 监测 $0（HubSpot Grader）到 $500+/月;
   vibedollar GEO 延伸可定位 $49-149/月 作为 Reddit 套餐 add-on
   ——价格带是空的（$29 Otterly Lite / $85+ Peec 起步）
③ Reddit lead gen 是独立品类——vibedollar 主战场无直接强敌
```

## 四、战略建议（综合三路研究）

```
① 主定位（对外叙事）: **2026-09-10 改版** —— "先把人找出来, 按领取量付费"
   - 旧叙事"按相关线索付费 / 唯一按效果付费"已废弃: 评分在用户 LLM 上做,
     服务端不可核验, 不能作为计费承诺 (见本文顶部 banner + billing-spec)
   - 新叙事主轴: 供给侧可核验的**搜索面 + 领取额度**（你监控多少 sub/词由你定,
     服务端不按监控面收费也不做用量诱导）; 计费单位 = 账号合计的首次领取候选条目
   - 竞品对照仍成立: 多数竞品按"监控面/席位/条数"收固定订阅费; vibedollar
     把入口价拉到 $19/5,000 条, 且评分不收钱
② 差异化绑定: "MCP 原生 + BYOK 评分免费 + 按领取量计费" 三者一起讲
   （MCP 已成标配——单讲 MCP 无差异; 绑定后无人能抄）
③ GEO 延伸: 不做"又一个 Peec/Profound/Otterly"（拼监测深度拼不过）
   → 主打 "Reddit 真实问题 → 官网内容策略 → AI 可见度" 闭环
   （纯监测工具词表靠手填——vibedollar 词表来自 Reddit 用户语言,
     与 lead gen 数据同源一体）
   → 定价 $49-149/月 add-on（$29 Otterly 与 €85 Peec 之间空档）
④ 黑名单修正: 竞品监控清单应更新——真正同类 = GummySearch/Reddibee/
   replyagent/reddapi/Linkeddit（非 RankedByAI/Scalestack/Zyncli/Nektr）
⑤ 风险: Reddit API 成本（LeadSleuth 弃源实证）——旧"按线索付费转嫁成本"
   的论证随计费口径改版失效; 新模型下成本侧要盯**入库量**（采集成本随
   监控面线性增长, 而收入按领取量), 已加条款级公平使用上限
   (free 5k / starter 25k / pro 50k 条/日) 兜底。
```

## 五、来源

```
子代理①（Reddit 监控类）: F5Bot/Syften/GummySearch/Brand24/Mention/Awario
  - f5bot.com（一手）/ syften.com（一手）/ gummysearch.com（一手 banner）
  - gummysearch.com/docs/gummysearch-is-now-closed-6533h（官方公告）
子代理②（lead gen 类）: LeadSleuth/RedLeads/Linkeddit/reddapi/LeadsFromURL
  - leads.zalize.com / redleads.app / linkeddit.com / reddapi.dev
  - voris.ai 纠正（AI 引用归因——非 lead gen）
子代理③（AI 可见度类）: RankedByAI/Scalestack/Zyncli/Nektr + Peec/Profound/Otterly
  - rank.zalize.com（域名死——一手确认）/ scalestack.ai / zyncli.com
  - nektr.dev / peec.ai/pricing / tryprofound.com/pricing
  - help.otterly.ai/pricing
方法说明: 美元/欧元价格为第三方 2026 定价汇总 + 官网抓取——以官网为准;
  该品类价格按季度变动
```
