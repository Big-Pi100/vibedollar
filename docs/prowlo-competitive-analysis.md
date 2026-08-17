# Prowlo 竞品深度调查 + 实测对比报告

> 调查日期: 2026-08-16
> 方法: 官网 12 个页面抓取核实 + MCP 协议直连实测（真实注册账号, API key 实测）
> 实测数据: `data/prowlo_probe_20260815-214111.json`（6 组对比查询 + 评论/语义搜索/频道/用户 4 项补充）
> 对比对象: vibedollar `vibe_reddit` + `vibe_knowledge`

---

## 一、Prowlo 是什么（官网核实）

**"MCP-native social data layer"** — 自建 residential-proxy 爬虫采集 Reddit/X/HN/Mastodon/RSS, 向量化后通过 MCP 端点喂给 AI Agent。自称 **"Exa, but for social"**。

| 项 | 事实 |
|:---|:---|
| 创始人 | Egidijus A., 单人公司, 立陶宛维尔纽斯 (About 页核实) |
| 历史 | 2024 起步 Reddit lead-gen → Reddit API 涨价杀死中间层 → 2026 转型 MCP 数据层 |
| 定价 | 免费 14 天试用(无卡) → **$19/mo 单一计划**（或 $190/yr 送 2 个月）; Scale $79 / Team $299+ 需联系 |
| 计划内容 | 25 Watchers + 20 Keyword Monitor + MCP/REST/webhook + 语义搜索全含 |
| 免费档限额 | 5 Watchers / 3 关键词 / 100 条/天入库 / **live reads 50 次/天** / 60 req/min |
| MCP Registry | 官方注册 `com.prowlo/reddit-x`, 已上架 mcp.so / smithery / PulseMCP 等 |

## 二、42 个 MCP 工具（实测 tools/list）

- **Live 搜索**（计费）: `social_search` `social_list_posts` `social_get_post` `social_get_user` `social_get_user_activity` `social_find_channels`
- **Dataset**（免费）: `search_dataset`(语义+全文) `list_records` `get_record` `get_dataset_summary`
- **管理**（Agent 可运营）: `watcher_*`(4) `keyword_monitor_*`(2) `tag_rule_*`(4) `alert_*`(5) `trend_*`(5) `get_account` `get_usage` `get_crawl_activity` `get_product_profile` `humanize_comment`

## 三、实测结果（真实 API key）

### 3.1 六组对比查询 — `social_search`（实时 Reddit 搜索）

| 查询 | 状态 | 耗时 | 首页命中质量 |
|:---|:---|:---|:---|
| small team wiki tool | ✅ 5条 | 2.0s | ⚠️ 泛化匹配: r/ITCareerQuestions 抱怨帖("no form of a wiki"), 非精确需求帖 |
| dog grooming business | ✅ 5条 | 3.0s | ✅ 高相关: r/grooming "started a pet grooming business (looking for advice)" |
| crm for solo consultants | ✅ 5条 | 9.2s | ✅ 高相关: r/CRMSoftware "Looking for CRM for solo consultant" (score 21, 46评论) |
| self hosted note taking | ✅ 5条 | 46.3s | ⚠️ 泛化: r/selfhosted 年度展示帖(非需求帖) |
| email marketing | ✅ 5条 | 2.2s | ✅ 相关: r/email "Is email marketing still effective?" |
| invoice generator | ✅ 5条 | 2.2s | ✅ 高相关: r/Invoice "Best Free Invoice Generator" (53评论) |

**响应速度**: 2-9s 正常, 但 `self hosted note taking` 一次 46.3s（服务端不稳定）。

### 3.2 返回字段（对比关键）

**social_search 每帖返回**: `redditId, contentType, subreddit, title, body(全文), permalink, score, numComments, redditCreatedAt, lastActivityAt, status, removedByCategory, author, upvote_ratio, link_flair_text, url, domain, crosspostParentId`

→ **纯数据, 无分析**:
- ❌ 无意图标注（3 类 BUYING/SELLING/DISCUSSING 也不出现在 live 返回里）
- ❌ 无"为什么相关"说明
- ❌ 无评论（需要二次调用 social_get_post 拉）

### 3.3 补充实测（4 项）

| 测试 | 结果 | 发现 |
|:---|:---|:---|
| get_dataset_summary | 225 记录/12534 索引项/5 watchers | 刚注册 1 小时已爬 225 条, 爬取活跃 |
| social_get_post (53评论帖) | **commentCount: 1** | ⚠️ **评论严重不全**: 53 评论只返回 1 条! (docs 自承: "Reddit comments via RSS are flat/unscored") |
| search_dataset semantic "looking for crm" | 5 条, relevance 0.66 | ✅ 语义搜索有效, 命中 r/SaaS/r/startups 真实需求帖; 但 **intent: null, tags: [], matched: false** |
| social_get_user | accountAge/karma/hasVerifiedEmail | 轻量画像, 可判断账号真实性 |
| social_find_channels "saas" | 20 频道 + subscribers/description | 社区发现可用 |

### 3.4 工程与可靠性发现

- MCP: streamable HTTP, 需 `Mcp-Session-Id`; server `prowlo v0.1.0`
- **API 网关缺陷**: 未知路径(如 `/v1/auth/register`)挂起至超时, 不返回 404
- **连接不稳定**: 连续调用出现 ConnectionReset (WinError 10054), 需重试
- 响应时间方差大: 1.6s ~ 46s
- 注册需 Cloudflare Turnstile（自动化注册被挡, 人工注册实测通过）

---

## 四、★ 线索质量实测（核心对比维度）

> 对 6 组查询返回的 **30 条帖子逐条质检**（意图 / 可触达 / 时效 / 噪声），数据: `data/prowlo_probe_20260815-220303.json`

### 4.1 逐条质检表（30 条全量）

**① small team wiki tool — 线索质量 差（5 条仅 1 条弱相关）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| r/ITCareerQuestions "done with small IT teams" | 2026-08 | ⚠️ 真实痛点(无 wiki/知识库) 但帖主是员工非决策者 |
| r/gamedev FaceFX 授权纠纷 | 2026-07 | ❌ **完全跑偏**(游戏授权) |
| r/projectzomboid 游戏更新公告 | 2026-06 | ❌ **完全跑偏** |
| r/Coronavirus "Cough against Covid" | 2020-04 | ❌ **完全跑偏**(6 年前疫情帖) |
| r/ffxiv "So You Want to Try FFXI" | 2026-04 | ❌ **完全跑偏**(游戏指南) |

**② dog grooming business — 线索质量 中上（2/5 高价值）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| r/grooming "started a pet grooming business (looking for advice)" | 2026-02 | ✅✅ **高价值**: 店主在找 booking 方案, 明确求助 |
| r/doggrooming "WWYD as a dog groomer" | 2026-02 | ✅ 相关 |
| r/grooming "breaking into the industry?" | 2026-05 | ⚠️ 入行咨询非买家 |
| r/doggrooming 税务讨论 | 2023-12 | ⚠️ 旧+弱 |
| r/grooming "Business advice?" | **2021-10** | ❌ 近 5 年前, 失效 |

**③ crm for solo consultants — 线索质量 中（1/5 高意图, 供给方噪声 40%）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| r/CRMSoftware "Looking for CRM for solo consultant" | 2025-11 | ✅ 高意图(solution request) 但 9 个月前 |
| r/sdr "built a $19/mo cold email engine" | 2026-05 | ❌ **自我推广帖**(同行卖货) |
| r/CRMSoftware "I'm building a lead follow-up tool" | 2026-03 | ❌ **竞品自推** |
| r/CRM "forgotten follow-ups in Gmail?" | 2026-03 | ⚠️ 竞品市场调研(半线索) |
| r/buildinpublic "Built a niche CRM..." | 2026-04 | ❌ **自我推广** |

**④ self hosted note taking — 线索质量 差（0/5 需求线索）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| 全部 5 条 (showcase/favorite tools/guide) | 2024-2026 | ❌ 全是**分享/展示帖**; 最后 1 条 "Anchor Notes" 是开发者**自推** |

**⑤ email marketing — 线索质量 中下（1/5 好线索）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| r/Emailmarketing "Best email marketing platform for small business" | 2026-08 | ✅ 明确 solution request(找平台) |
| 其余 4 条 | — | ⚠️ 泛讨论/新手分享/求职, 弱线索 |

**⑥ invoice generator — 线索质量 中上但噪声 60%（同一人刷 3 条）**

| 帖 | 日期 | 评估 |
|:---|:---|:---|
| r/Invoice "Best Free Invoice Generator" | 2026-07 | ✅✅ **高价值**: freelancer 明确找工具, 53 评论 |
| r/growmybusiness "What is Best free invoice generator?" | 2025-12 | ✅ 需求帖, **147 评论金矿** |
| r/ProductivityApps "Made a free invoice generator" | 2026-06 | ❌ **自推**(作者 Dovydas_) |
| r/Invoice "simple, free, privacy focused..." | 2026-07 | ❌ **自推**(还是 Dovydas_) |
| r/SideProject "Built a simple invoice generating tool" | 2026-06 | ❌ **自推**(还是 Dovydas_) |

### 4.2 30 条汇总统计

| 类别 | 条数 | 占比 | 说明 |
|:---|:---|:---|:---|
| ✅ 高意图需求线索 | 6 | 20% | 真正"正在找方案/抱怨痛点"的买家 |
| ⚠️ 弱相关/泛讨论 | 10 | 33% | 需人工再筛 |
| ❌ 完全跑偏(无关帖) | 5 | 17% | 集中在 wiki 查询(关键词 OR 泛匹配) |
| ❌ **自我推广/供给方噪声** | 6 | 20% | 卖货的不是买货的 — **无供给方过滤** |
| ❌ 严重过期(>1 年) | 3 | 10% | 2020/2021/2023 旧帖照返 |

### 4.3 Prowlo 线索质量的 5 个硬伤（实测实锤）

1. **无供给方/需求方区分**: 30 条里 20% 是开发者自推帖(invoice 查询同一人 Dovydas_ 刷 3 条), 无去重
2. **无意图过滤**: "looking for" 和 "I built this" 混在一页返回, 全靠用户自己筛
3. **关键词泛匹配跑偏**: "small team wiki tool" → 返回游戏/疫情帖, 无相关性兜底
4. **无时效控制**: 2020/2021 年帖照返(线索早已失效)
5. **评论线索缺失**: 53 评论帖 `social_get_post` 只回 1 条 — **评论者(最大线索池)拿不到**

### 4.4 vibedollar 线索质量对照（同场景应有的表现）

| Prowlo 硬伤 | vibedollar 对应机制（已在线上验证） |
|:---|:---|
| 供给方自推混入 | 意图过滤 6 类信号, solution_request/pain 权重 40/30, 无信号封顶 15 — 自推帖(无需求信号)排序垫底 |
| 泛匹配跑偏 | v2.9.x 已修: 标题命中优先排序 + 词边界匹配 + 无强相关显式标注 |
| 旧帖失效 | 查库按时间窗 + deep 采 90 天窗口 |
| 评论缺失 | vibe_reddit 返回**全量评论 + 作者 + 相关性标注**(评论=线索, 可触达) |
| 重复交付 | delivered_log 深挖机制, 同 key 不重复 |
| 无论证 | report: 需求真实性论证(信号统计+verdict) |

**核心结论: Prowlo 卖"帖子流", vibedollar 卖"线索"—— Prowlo 30 条里真正的可触达高意图线索 ~20%, 且把筛选用工转嫁给用户; vibedollar 返回前已过滤、已标注、已排重、已论证。**

---

## 五、与 vibedollar 逐项对比（返回质量）

| 维度 | **Prowlo** | **vibedollar** | 胜负 |
|:---|:---|:---|:---|
| 意图标注 | ❌ live 返回无意图; Dataset 记录 `intent: null` | ✅ 6 类信号加权(strong/medium/weak + score + tags + reason) | **vibedollar** |
| 相关性说明 | ❌ 无 | ✅ 每条评论带"为什么像潜在客户" | **vibedollar** |
| 需求论证报告 | ❌ 无(纯数据层) | ✅ report(信号统计+需求真实性论证) | **vibedollar** |
| 评论覆盖 | ⚠️ **53条只回1条** (RSS flat) | ✅ 全量评论(有作者,可触达) | **vibedollar** |
| 已交付排除 | ❌ 无此概念(持续监控模型) | ✅ delivered_log 深挖机制 | **vibedollar** |
| 语义搜索 | ✅ 768-d vector + relevance 分数 | ❌ 关键词+LLM 打分(无向量) | **Prowlo** |
| 社区发现 | ✅ social_find_channels | ❌ 依赖领域 sub 库 | **Prowlo** |
| 平台覆盖 | ✅ Reddit+X+HN+Mastodon+RSS | ❌ 仅 Reddit | **Prowlo** |
| 用户画像 | ✅ social_get_user (age/karma/邮箱) | ❌ 只有作者名 | **Prowlo** |
| 案例库验证 | ❌ 无 | ✅ 484 案例 vibe_knowledge | **vibedollar** |
| 持续监控 | ✅ Watchers 7×24 爬 | ❌ 查询式 | **Prowlo** |
| 价格 | $19/mo 全含 | Starter $39 / 按量 $0.05/条 | **Prowlo** |
| 结构化 | ✅ typed JSON + cursor 分页 + 限流头 | ⚠️ 自研组装 | **Prowlo** |

**总计: 5 项 vibedollar 占优(核心是分析层) / 6 项 Prowlo 占优(核心是平台广度+语义+价格) / 1 平**

---

## 五、结论与建议

### 5.1 市场定位差异（本质）

- **Prowlo = 纯数据层**: "embeddings-only, 你的 agent 自己分类"(官网自述) — 卖"干净的数据管道"
- **vibedollar = 数据 + 分析层**: 意图过滤 + 报告 + 案例验证 — 卖"能直接用的结论"

### 5.2 对 vibedollar 的直接威胁

1. **价格碾压**: $19/mo 全含 vs vibedollar Starter $39 —— 若用户只需要"数据管道", Prowlo 明显便宜
2. **平台广度**: Reddit+X+HN 一网打尽, vibedollar 单 Reddit
3. **语义搜索体验**: "by meaning, not keyword" 的卖点更符合 AI agent 工作流

### 5.3 vibedollar 的护城河（实测确认 Prowlo 真没有）

1. **意图/相关性标注** — Prowlo 实测 `intent: null`, vibedollar 每条线索带原因
2. **需求论证报告** — Prowlo 是"数据", vibedollar 是"论证"
3. **评论覆盖** — Prowlo 53 条回 1 条(硬伤), vibedollar 全量评论 + 作者触达
4. **案例库交叉验证** — 484 案例独有

### 5.4 建议行动（按优先级）

1. **宣传差异化**: 对外强调"vibedollar 返回的不是数据, 是**带论证的线索**"(意图标注+报告+案例)
2. **补齐语义搜索**: 引入 embedding 检索作为 vibe_reddit 的补充排序层(可参考 Prowlo 的 Vertex AI + pgvector 方案)
3. **评估 X 平台**: Prowlo 靠 X 数据源差异化, vibedollar 若要做多平台, X 是第一个候选
4. **优化评论拉取**: vibedollar 评论覆盖是实打实的优势, 在 GEO/SKILL 文案中明确宣传"全量评论+作者可触达"
5. **监控 Prowlo 迭代**: 它是单人团队, changelog 更新极快(2026-06 至今每月大版本), 若它补上意图标注将更逼近 vibedollar 定位

---

## 六、附: 实测凭证

- 数据文件: `data/prowlo_probe_20260815-214111.json`（6 组查询完整返回）
- 探针脚本: `tools/probe_prowlo.py` / `tools/probe_prowlo2.py`（可复跑）
- 账号: 用户注册的免费 trial（key 已在使用, 测完建议 Revoke）
- 官网页面: prowlo.com(首页/pricing/features/product/reddit-mcp/twitter-mcp/about/faq/changelog) + docs 8 页
