> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 docs/archive/。

# 03 产品与商业模型（vibedollar）

标签约定：【设计意图】= 计划/方案文档所述；【实测现状】= 有线上实测/部署记录或对外定稿条款；⚠️ 已被推翻 = 旧结论被后续文档明确取代。

## 0. 口径优先级（本文的取舍规则）

1. 计费条款以 `docs/billing-spec-20260910.md`（owner 定稿 v1）为准。
2. 对外可写口径以 `docs/mcp-service-guide.md` + `docs/public-copy-redline-checklist.md` 为准。
3. 价格/部署真值以 `docs/starter-reprice-runbook-20260910.md`（含 2026-09-10 实测执行记录）为准。
4. 名单内的 `docs/vibedollar-产品重构方案-v1.md`、`docs/system_design.md`、`docs/vibedollar-geo-architecture.md` 含大量**已废价格/已废定位**，引用时一律标注。

---

## 1. 产品是什么

**一句话【实测现状】**：vibedollar 是托管在 MCP 上的 **Reddit 需求线索持续监控 API**——客户用一句话描述产品建订阅，后台持续采集+匹配 Reddit 帖/评论，客户（或其 agent）从候选池**领取条目**，用自己的 LLM 判定相关性（`docs/mcp-service-guide.md:42-43,61-69`；`docs/starter-reprice-runbook-20260910.md:120`）。

- 交付形态：远程 MCP 服务 `https://mcp.vibedollar.net/mcp`（FastMCP HTTP transport）；注册两步 `vibe_register` → `vibe_verify` 拿 api_key，之后所有数据工具走请求头鉴权（`Authorization: Bearer <key>` 或 `Api-Key`）（`docs/mcp-service-guide.md:42-56,155-156`）。
- 标准闭环：`vibe_subscribe(product)` → **`vibe_keyword_add`（补关键词词表）+ `vibe_sub_list_update`（定 sub 搜索面清单）** → 后台采集匹配、候选自动积累 → `vibe_leads(subscription_id, limit)` **领取（此刻计费）** → 客户 LLM 评分 → `vibe_submit_score(scores)` → `relevant` 进交付列表（`docs/mcp-service-guide.md:61-69,122-123`）。
  - ⚠️ **2026-09-18 补正（P1 — 原文漏了中间两步）**：服务端**零 LLM、不代生成**词表与 sub 清单；这两步**缺任一步 = 该订阅永不出候选**（不是"慢"，是永远不会）。
    - 词表空（`product_keywords` 无 active/monitor 词）或 sub 清单空（`product_sub_list` 无行）时，`pipeline/product_match.run_product_pipeline` 每轮在闸门处直接返回（零匹配），并落一条 `run_log: pipeline_blocked`（`gate=no_keywords` / `gate=no_sub_list`）。
    - 三个入口据此**必须**给出可区分的状态（不再一律"正在搜索"）：`vibe_subscribe` 返回 `setup` + 下一步工具名；`vibe_leads` 0 候选且配置为空 → `source_status="config_missing"`（配置齐全才叫 `waiting`）；`vibe_sub_health` → `gap_reason="config_empty"` + `gap_missing` / `setup`。
- 定位原文（Creem 商品描述，2026-09-10 替换后）："Demand-discovery data for indie developers, delivered as a remote API over the Model Context Protocol (MCP) … A lead is billed when you first claim it; scoring, re-reading and exporting are free. … BYOK — relevance judging runs on your own model."（`docs/starter-reprice-runbook-20260910.md:120,125,130`）
- 真实客户样本：订阅 **#367**（dog walking，窄垂直）与 **#371**（SaaS，热垂直）（`docs/delivery-assessment-implementation-20260910.md:47-48`）。
- 网页自助链路（可选）：`https://vibedollar.net/account.html` 完成注册/验证/支付/充值，与 agent 链路共用同一套后端接口（`docs/mcp-service-guide.md:58-59`；`docs/vibedollar-web-selfservice-design.md:6`）。
- GEO 内容站（vibedollar.net）定位为**获客面**（被动被 AI 引用），不是付费产品；GEO 自身的计费端点（per-page / per-site-build / per-snapshot）只见于设计稿（`docs/vibedollar-geo-architecture.md:767-773`）——是否上线**文档未覆盖**。

### 1.1 已被推翻的产品定位

- ⚠️ **已被推翻**：卖「知识库/案例库数据 + BYOK 零 LLM 端点」。旧表述见 `docs/vibedollar-geo-architecture.md:25-26`（D4 双形态 SKILL+MCP、D5 BYOK）、`docs/vibedollar-产品重构方案-v1.md:95,109`（`vibe_knowledge`）。**现结论**：knowledge 已独立成 vibedollar_knowledge 项目，`vibe_knowledge` 已从线上工具面移除，主站不得出现"案例库/知识库/Database of N+ products/Starter Story/483+/480+/470+"（`docs/public-copy-redline-checklist.md:71-76`）。
- ⚠️ **已被推翻**：注册送 $1 钱包（`FREE_CREDIT_USD = 1.0`）。**现结论**：`FREE_CREDIT_USD = 0.0`，注册不送钱，改为 Welcome Credit「付 $0.01 得 $1」（`docs/vibedollar-welcome-credit-design.md:13-18,207`）。
- ⚠️ **已被推翻**：「服务端 LLM 打分、不是 BYOK」的定案（`docs/vibedollar-产品重构方案-v1.md:36-40` #6）。**现结论**：2026-08-20 起为**纯用户评分**（用户 agent 用自己的 LLM 评分），对外**可**讲 BYOK，反而**禁写**"分析由服务端完成 / 无需你配置任何模型"（`docs/public-copy-redline-checklist.md:59-61`）。

---

## 2. tier / 配额表（现行口径）

出处：`docs/mcp-service-guide.md:183-188`（条款原文 `docs/billing-spec-20260910.md:19-23`）

| 档位 | 价格 | 月领取额度 | 每日上限 | 超出单价 | 请求限流（三桶独立，2026-09-11） |
|---|---|---|---|---|---|
| Free | $0 | **1,000 条/月** | 1,000 条/日 | 无（用完即停，可升级） | 读 120 · 管道 30 · 写 15 req/min |
| Starter | **$19/mo**（中国微信 **¥99**） | **5,000 条/月** | 1,000 条/日 | **$5 / 千条**（USD 钱包）· **¥25 / 千条**（CNY 钱包） | 读 240 · 管道 60 · 写 30 |
| Pro | **$79/mo**（中国微信 **¥399**） | **30,000 条/月** | 3,000 条/日 | **$3.50 / 千条**（USD 钱包）· **¥18 / 千条**（CNY 钱包） | 读 480 · 管道 120 · 写 60 |
| Wallet Top-up | $1–$200（¥1–¥1000，任意次） | — | — | 支付超出月额度的领取；充 $1 = $1（USD）/ 充 ¥1 = ¥1（CNY） | — |

- 计费单位 = **账号当月「首次领取」的候选条目数**（1 帖 = 1 条；1 评论 = 1 条，评论作者同样算潜在客户）（`docs/billing-spec-20260910.md:11`；`docs/mcp-service-guide.md:164`）。
- 单次领取上限 `limit`：Free 20 / Starter 30 / Pro 50（超出按上限返回）（`docs/mcp-service-guide.md:194`）。
- 月额度按**自然月**重置（每月 1 日 00:00 +08）（`docs/billing-spec-20260910.md:36`）。
- 折算单价：Starter $3.80/千条 · Pro $2.63/千条；硬性定价规则 **超出单价 > 含额度折算单价**（防倒挂）（`docs/billing-spec-20260910.md:22-33`）。
- 公平使用（条款级、不计费）：账号每日拉取/匹配上限 Free 5,000 / Starter 25,000 / Pro 50,000 条，超出顺延次日（`docs/billing-spec-20260910.md:61-65`；`docs/mcp-service-guide.md:198-199`）。
- 面/关键词**不计费、不设额度**；技术上限：单订阅清单 ≤100 sub（`_SUB_LIST_MAX`）、参与匹配词表 帖 top-30 / 评论 top-15（`docs/billing-spec-20260910.md:38-44`）。
- 字段：`mcp_server.TIER_LIMITS` 增 `claimed_quota` / `over_price_per_1k` / `over_price_per_1k_cny` / `daily_delivery_cap` / `daily_ingest_cap`；`delivered_scope` 退役为展示（`docs/billing-spec-20260910.md:94`）。
- 实现落点：`vibedollar_v2/pipeline/billing.py`（`plan_claim()` / `split_charge()`，金额用"毫"整数运算规避浮点误差）（`docs/billing-implementation-20260910.md:11`）。

### 2.1 已废价格（禁写）

| 旧口径 | 出处 | 现结论 |
|---|---|---|
| Starter $39 / 800 线索，Pro $79 / 3000 | `docs/vibedollar-产品重构方案-v1.md:18,52-53`；`docs/billing-spec-20260910.md:85` | $19/5,000 与 $79/30,000 |
| Starter $39 / 500 线索，按量 $0.05/条 | `docs/vibedollar-topup-design.md:205`；`docs/pricing-inversion-investigation.md:12-13` | 超出 $5/$3.5 每千条（`docs/billing-spec-20260910.md:87`） |
| free 档 30 条/月 / 3 线索/月 | `docs/public-copy-redline-checklist.md:52`；`docs/vibedollar-welcome-credit-design.md:17` | Free 1,000 条/月（`docs/mcp-service-guide.md:185`） |
| 微信 ¥136.8 / ¥568.8（USD×7.2） | `docs/starter-reprice-runbook-20260910.md:227,297-300` | 定档 ¥99 / ¥399，与汇率解耦 |
| Starter $29（草案） | `docs/billing-spec-draft-20260910.md:103` | 未采用，定稿 $19 |

- ⚠️ **已被推翻**："按相关线索付费 / 通过才计费 / candidates free / $0.05 每条 / pay-per-outcome"（`docs/billing-spec-20260910.md:80-88`；`docs/public-copy-redline-checklist.md:45,52`）。**现结论**：首领即计费，评分不计费。
- ⚠️ **已被推翻**：`v3.1-user-scoring.md:156` 的 free 档"demo / relevant 不计配额、通过才扣配额"。**现结论**：free 也有 1,000 条/月领取额度、用完即停（`docs/mcp-service-guide.md:185`；`docs/billing-spec-20260910.md:158`）。

---

## 3. 双钱包与结算币种

- 两个钱包：`api_keys.credit_usd`（Creem 充值，$1 = $1）与 `api_keys.credit_cny`（微信充值，¥1 = ¥1，**不再 ÷7.2**）（`docs/billing-spec-20260910.md:111-119`；`docs/wallet-split-design-20260910.md:104-111`）。
- 结算币种字段 `api_keys.billing_currency`（`'usd' | 'cny' | ''`=自动）；工具 `vibe_set_currency(currency)`；自动规则 = 单边有钱取该币种 → 最近订阅渠道（wechat→cny / creem→usd）→ 兜底 usd；解析函数 `_settlement_currency()` / `_wallet_of()`（`docs/wallet-split-design-20260910.md:101,107`；`docs/billing-spec-20260910.md:113-115`）。
- 超量从**结算币种对应钱包**扣；该钱包不足 → 卡量交付（只交付买得起的条数）或停止交付，条目不丢（`docs/billing-implementation-20260910.md:29`；`docs/billing-spec-20260910.md:116-117`）。
- 流水跨币种分列：`credit_logs.currency` + `credit_logs.amount_cny`（对账/退款不被汇率绑架）（`docs/billing-spec-20260910.md:118`）。
- 充值单次上限：**USD 200 / CNY 1000**（`internal_api.add_credit`）（`docs/wallet-split-design-20260910.md:108`）。
- 汇率 `CNY_PER_USD = 7.2` **已不参与计价**（档位定档；钱包 ¥1=¥1），仅作历史换算常量保留（`docs/billing-spec-20260910.md:107,119`）。
- 存量迁移【实测】：18 个账号 $146.45 → **¥1054.44**（按 7.2 折算），快照表 `api_keys_wallet_snapshot_20260911_002313`（`docs/starter-reprice-runbook-20260910.md:358`；`docs/wallet-split-design-20260910.md:102`）。
- 真金端到端【实测，2026-09-11 02:10】：¥1 微信充值，`out_trade_no=VDdffad77e96cd8d9c650f`；`credit_cny` 0.36 → 1.36，`credit_usd` 保持 0；`credit_logs(amount_cny=1, currency=cny, provider=wechat, amount_usd=0)`（`docs/wallet-split-design-20260910.md:119-133`）。
- 超量扣费真链路【实测，事务回滚】：pro + CNY、月额度用满、领 5 条 → `charge=0.09`（¥18/千条×5），钱包 1.36 → 1.27；额度剩 2 条、领 5 条 → 免费 2 + 超额 3、`charge=0.054`；强制 usd 结算 → `charge=0.0175`（$3.5/千条×5）。流水 `provider='wallet-claim'`、`credit_type='claim-over'`（`docs/wallet-split-design-20260910.md:145-153`）。

### 3.1 已推翻/已废止

- ⚠️ **已被推翻**：单一美元余额 + 微信充值按 ÷7.2 折算（`docs/wallet-split-design-20260910.md:13-24` "现状"）。**现结论**：双钱包 + ¥1=¥1。
- ⚠️ **已被推翻**：Welcome Credit「付 $0.01（或 ¥0.01）得 $1」，每人一次、跨渠道合计一次（`docs/vibedollar-welcome-credit-design.md:13-18,158-164`）。**现结论**：**已取消**——2026-08-30 入口禁用，下单 400；Creem 侧 Welcome Credit 产品已归档（`docs/starter-reprice-runbook-20260910.md:78,247,279-282`）。
- ⚠️ **已被推翻**：Top-up v1.0 的 5 个固定档位 `topup_5 ~ topup_100`。**现结论**：单一订单类型 `'topup'` + 自由金额（微信 ¥1~¥1000 / Creem PWYW $1~$200）（`docs/vibedollar-topup-design.md:3-7,37-52`）。

---

## 4. 扣费时机：首领即计费

- **何时扣**：客户调用 `vibe_leads` **首次领取**条目时，服务端在交付时记账（`usage_log.leads_used`，tool=`'vibe_leads'`），先扣月含额度、后扣钱包；**可核验、不可自报**（`docs/billing-spec-20260910.md:11-12`；`docs/billing-implementation-20260910.md:13,24-29`）。
- **按什么扣**：条数 × 档位单价；超出部分按 `over_price_per_1k`（USD）或 `over_price_per_1k_cny`（CNY）从**结算币种**钱包扣（`docs/billing-spec-20260910.md:34-35`；`docs/wallet-split-design-20260910.md:106`）。
- **不计费**：评分回传（`vibe_submit_score`）、重复查看、导出、恢复（`vibe_recover_lead`）；同一订阅同一线索**只首次领取扣一次**，回收（判 `irrelevant`）后恢复重评不再收费（`docs/billing-spec-20260910.md:14-15`；`docs/mcp-service-guide.md:167-169`）。
- **入库 ≠ 交付 ≠ 计费**：`ingest`（我方后台拉帖/评论 + 跑匹配）由我方承担成本、不计费；`claim`（客户从池里领走）才是计费单位；风险是客户"提货少、要货多"（配 100 个超大版只领 100 条），故设入库上限（`docs/billing-spec-20260910.md:48-59`）。
- **每日节流**：当日领取达 `daily_delivery_cap` → 返回"今日额度已满，剩余条目已保留，明日 00:00 继续"，不丢货（`docs/billing-spec-20260910.md:74`；`docs/billing-implementation-20260910.md:14`）。
- **记账可视化**：`vibe_leads` 每次返回 `billing` 块 `{claimed_batch, free_items, billable_items, charge_usd, claimed_this_month, claimed_quota, over_price_per_1k, daily_used, daily_cap, wallet_usd}`（`docs/mcp-service-guide.md:173-179`）。
- 用量视图 `vibe_balance`：`billing_model="claimed_items_v1"` + `claim_quota{month_used, month_limit, currency, over_price_per_1k, overage_items, daily_used, daily_cap, wallet, wallet_usd, policy}`；旧 `quota`（delivered）保留兼容（`docs/billing-implementation-20260910.md:17`；`docs/mcp-service-guide.md:55-57`）。
- **实测解耦证明**：领 3 条 → 把这 3 条评分（irrelevant）→ 再查 `vibe_balance`：`month_used` 仍 3、钱包仍 0.05、`delivered_month` 增加 → **评分不再计费**（`docs/billing-implementation-20260910.md:84`）。
- 事务/精度：`pipeline/billing.py` 用"毫美元/毫元"整数运算（USD 用 mills、CNY 用 1/1000 元）（`docs/wallet-split-design-20260910.md:77`）。
- 语义不变量：`credit_*` 只由充值/对账改动、**不随领取实时扣**（2026-09-10 计费定稿后）（`docs/pg-schema-producers-consumers-20260912.md:190`）。

### 4.1 计费相关的已推翻项与已知缺陷

- ⚠️ **已被推翻**：计费点挂在 `vibe_submit_score`（verdict=relevant 才扣配额/钱包，超额 $0.05/条）（`docs/billing-spec-20260910.md:86-87`；`docs/billing-implementation-20260910.md:15`）。**现结论**：计费点移到 `vibe_leads` 领取；`vibe_submit_score` 只写 `scoring_feedback` / `delivered_log`（纯反馈）。
- ⚠️ **已被推翻**：`PENDING_LOCK = 10`（`docs/billing-implementation-20260910.md:16`）。**现结论**：50。
- ⚠️ **已被推翻（2026-09-15 查库 + 读码）**：`usage_log` 超量双写（`_charge()` 写一行 + `_log_usage()` 又写一行 → `SUM(cost_usd)` 虚增）是 **SQLite 时代的真实缺陷，不是现行状态**：实测 2026-09 的 560 行全部是 `vibe_leads` 且 `leads_used>0`、**0 组重复**；现存仅 **08-15/16 两组残留**，且两组 `cost` 合计 **0.0**（金额未虚增）。
  **权威口径与完整证据见 `docs/core/02-data-model.md` §3.6 —— 本文不重复维护。**（旧出处 `docs/review-core.md` / `docs/review-ops.md` 均已归档）
- 【实测现状 · 审计缺口】15/18 个 key 的 `credit_usd` 与流水 diff≠0：13 个 pre-v1.3 key 的初始 $1 无 `credit_logs` 流水（建议回填 `credit_type='legacy_free'`），至今未做（`docs/review-ops.md:59-62,125-126`；`docs/review-status-20260911.md:56`）。
- 【设计意图未落地】公平使用的 `daily_ingest_cap` **只落参数、未强制**（第 2 阶段未做），其取值"starter 25,000 / pro 50,000 条/日"仍标待确认（`docs/billing-implementation-20260910.md:59-60`；`docs/billing-spec-20260910.md:124-127`）。
- ⚠️ **已被推翻（2026-09-15 读码）**：~~【设计意图未落地】"7 天未评分条目的回收策略"现无~~。
  **该策略早已实现**：`word_optimizer.consume_feedback()` 每日把 **agent 领走**且超 7 天未评的 `sent`
  置 `expired`（`SENT_EXPIRE_DAYS=7`），`vibe_submit_score` 对 `expired` 直接拒收。
  **唯一"没有"的是 web 端**，而那是 owner 定调的"不过期"，**不是遗漏** —— 详见本节上面的「过期兜底」条。

---

## 5. 「交付（delivered）」的两套语义

⚠️ **文档间存在冲突，无单一权威定义**；下文把两套语义分列，不合并。

### 5.1 语义 A：计费/额度口径 = 领取（claim）

- 服务端在 `vibe_leads` **交付时**记账；"交付上限" `daily_delivery_cap` 指的也是**领取条数**（Free/Starter 1,000、Pro 3,000 条/日）（`docs/billing-spec-20260910.md:11-12,22-23,88`；`docs/mcp-service-guide.md:170`）。
- 超出顺延次日、不丢货；降级档位时超出新档的**未领取条目**保留 30 天；取消订阅后**已交付条目**保留可导出（`docs/billing-spec-20260910.md:74,77-78`）。

### 5.2 语义 B：数据模型口径 = 评分 relevant 后的 delivered_log

- `vibe_submit_score` 判定 `relevant` → `lead_pool.status='delivered'` + 写 `delivered_log`；`irrelevant` → `rejected`（`docs/app-data-ui-refactor-design-20260911.md:145,448,486`）。
- 读面：`vibe_delivered`（列表，字段只有 id/url/title/subreddit/delivered_at/outcome，**不带 body**）、`vibe_get_delivered(lead_id)`（详情，按需取正文）、`vibe_mark_leads(lead_ids, outcome)`（写 `delivered_log.outcome/marked_at`）、`vibe_export_leads(status="delivered")`（`docs/mcp-service-guide.md:127-129,131`；`docs/delivered-detail-id-mismatch-20260912.md:44-45`）。
- **id 空间不变量**【实测】：`lead_pool.id` 1 ~ 4,201,839；`delivered_log.id` 10 ~ 3,459；`vibe_get_delivered` / `vibe_mark_leads` 收的是 **`delivered_log.id`**；`vibe_export_leads` 返回的却是 **lead id**（历史遗留，未修）（`docs/delivered-detail-id-mismatch-20260912.md:10-16,145-147`）。
- ⚠️ **已被推翻**：交付物正文"住在" `lead_pool.body`（临时副本，会随语料清理消失）。**现结论**：`delivered_log` 新增 `body` / `post_id` 两列，详情取正文改**多源回退**（snapshot → lead_pool → post_store → comment_store，返回 `body_src`），`post_store.cleanup_expired` 两条 DELETE 加 `AND post_id NOT IN (SELECT post_id FROM delivered_log …)` 豁免已交付帖（`docs/delivered-detail-id-mismatch-20260912.md:99-123`）。
- ⚠️ **2026-09-15 已回填 + 真因已修**（原：868 条交付行中 465 条正文缺失；`sub_id=0` 417 行在"按订阅"视图里不出现）：
  - `body` 空 **465 → 404**（回填 61 行）；`sub_id=0` **417 → 263**（回填 154 行）。
    余下不可恢复：`post_store` 已按分档过期 / `lead_pool` 行已清理 —— 语料保质期的设计后果。
  - **真因**：交付快照只取 `lead_pool.body`，而 `status='new'` 候选按 C5 **不存正文** → 快照永久留空。
    已改为多源回退。**完整口径与证据见 `docs/core/02-data-model.md` §3.5，本文不重复维护。**
  - owner 账号 188 条为历史存量（不追溯）。
- ⚠️ **已被推翻**：「交付物正文取不到 = 显示（无正文）」。**现结论**：显式显示"正文没取到（记录未命中或网络失败）" + "同步后重试"（`docs/delivered-detail-id-mismatch-20260912.md:57-59`）。

### 5.3 明确算 / 不算「交付」

| 动作 | 是否计费 | 是否算语义 A 交付 | 出处 |
|---|---|---|---|
| `vibe_leads` 领取 | **是** | 是 | `docs/mcp-service-guide.md:122,168` |
| `vibe_submit_score` 评分回传 | 否 | 是（→ 语义 B 的 delivered_log） | `docs/billing-spec-20260910.md:14-15` |
| 重复查看 / 导出 / `vibe_recover_lead` 恢复 | 否 | 否 | `docs/billing-spec-20260910.md:14`；`docs/mcp-service-guide.md:153,169` |
| 后台 ingest（拉取+匹配） | 否（我方成本） | 否 | `docs/billing-spec-20260910.md:50-56` |
| monitor 预沉淀线索 | 否（不入客户配额，归全局候选池） | 否 | `docs/vibedollar-产品重构方案-v1.md:208-211`【设计意图】 |

---

## 6. 未判定闸门（`PENDING_LOCK`，默认 50）与它的刻意副作用

- **机制**【实测现状】：已领未评分（`lead_pool.status='sent'`）累计 ≥ `PENDING_LOCK` 时，`vibe_leads` 返回 `source_status:"locked"` + pending 列表（含 id/正文），**锁下一批**；把 pending 评完即解锁（`docs/app-data-ui-refactor-design-20260911.md:121,131`；`docs/mcp-service-guide.md:81-83,270-271`）。
- 常量值：`PENDING_LOCK`（从 10 提到 **50**）（`docs/billing-implementation-20260910.md:16`）。
  - **2026-09-19 起为可配置**：唯一真源 `vibedollar_v2/pipeline/lead_release.py::pending_lock()`，
    环境变量 `VIBE_PENDING_LOCK`（默认 50）/ `VIBE_WEB_PENDING_CAP`（默认 100，web 回吐上限）/
    `VIBE_UNJUDGED_WARN_RATIO`（默认 0.8，用到 80% 起预警）。响应字段 `unjudged_limit` 即实时值。
- 归属维度：闸门**只数 `claimed_by='agent'`** 的 `sent` 行，web-pending 不计入（web 侧由 `WEB_PENDING_CAP=100` 单独约束）（`docs/sub-catalog-capacity-pull-plan-20260911.md:865-877`；`docs/pg-schema-producers-consumers-20260912.md:630`）。
- 过期兜底（2026-09-15 读码精确化）：`lead_pool.status='sent'` 且超 **7 天**未评 →
  自动置 `status='expired'`。常量 `word_optimizer.SENT_EXPIRE_DAYS = 7`（`word_optimizer.py:322`），
  每日由 `v3_scheduler` 调 `word_optimizer.consume_feedback()` 执行（`word_optimizer.py:431-437`）。
  - ⚠️ **只对 `claimed_by='agent'` 生效；`claimed_by='web'` 明确豁免** ——
    owner 2026-09-11 定调「web pending 不过期」（人什么时候判都算），代码里是 `AND COALESCE(claimed_by,'') != 'web'`。
    这**不是**遗漏，是设计。
  - 过期后再评分会被拒：「该候选已过期 (超 7 天未评分, 不再处理)」（`mcp_server.py:1973-1974`）。
  - 相邻保留期：`rejected` 终态保留 **90 天**后清理（`REJECTED_RETENTION_DAYS = 90`）。
  - ⚠️ **2026-09-19 修正**：这条 7 天兜底**确实在跑**（库里已有 294 行 `expired`，最近一批 2026-09-19 12:29），
    但它是**日更 + 7 天**，门槛太高 —— 实测 2026-09-19 21:12 全库仍有 **206** 条 `sent`，最早 `sent_at=2026-09-13 06:03`（6.6 天），
    **一条都还没到期**。它置 `expired` 后 pending 名额**确实释放**（闸门只数 `status='sent'`），但"一周才放一次"等于没有出口。
    现新增 **24 小时自动回池**（见 §6.3），7 天 `expired` 降为兜底。
- **共享不变量**：app 人工端与 agent 端**共用同一把服务端闸门与同一份额度**；"谁先领谁评"；一端囤到 50 条，另一端拿不到新货、只会拿到"待评分"清单（`docs/app-data-ui-refactor-design-20260911.md:110,163,470`）。

### 6.1 刻意副作用清单（设计上就要这样）

1. **未评分 → 锁后续领取**（防白嫖/防囤积）。这是**有意**的产品行为，且被允许对外表述为"先处理再取下一批"、"未评分累积到 50 条暂停领取"（`docs/public-copy-redline-checklist.md:43,46`）。
2. **Free 档日上限 = 月额度 = 1,000 是有意的**：额度可当天用尽 → 尽早产生升级动力，同时 1,000 条候选 ≈ 200–350 条相关（实测相关率 17–35%）保证 free 有有效产出（`docs/billing-spec-20260910.md:21,162-163`）。
3. **超出单价刻意高于含额度折算单价**（starter $3.80→$5；pro $2.63→$3.5；CNY ¥19.8→¥25、¥13.3→¥18）：否则客户会故意买小档走超额、升级激励失效。升级算例：starter 当月领 60,000 条 = $19+55×$5 = **$294**；换 pro = $79+30×$3.5 = **$184** → 应升级（`docs/billing-spec-20260910.md:25-31`；`docs/wallet-split-design-20260910.md:46-49`）。
4. **每日硬上限 + 顺延次日不丢货**（Free/Starter 1,000、Pro 3,000 条/日）（`docs/billing-spec-20260910.md:74,88`）。
5. **钱包不足即卡量/停交付**，条目不丢、提示 `Insufficient credit — please top up`（`docs/billing-implementation-20260910.md:29`；`docs/mcp-service-guide.md:196-197`）。
6. **降级到期生效**，超出新档的未领取条目保留 30 天（`docs/billing-spec-20260910.md:77`）。
7. **不按用量诱导**：监控多少 sub / 用多少词由客户决定，不按监控面收费；pro 30,000/月**维持不改**，即使实测窄垂直用不完（`gap_reason=supply_ceiling`）也不借机下调额度换超额收入（`docs/billing-spec-20260910.md:129-135,200-201`）。
8. **Welcome Credit 的 $0.01→$1 是 100 倍杠杆**，因此**刻意限每人一次**（跨渠道合计）——文档明写原风险"不限则 $0.01→$1 100 倍杠杆囤额度"（`docs/vibedollar-welcome-credit-design.md:647`）。该产品现已取消（见 §3.1）。
9. **超量套利止血的硬顶**：`OVERQUOTA_MAX_RESULTS = 5`、单次线索上限 30（5 帖 + 5×5 评论）；目标是"单次成本封顶可控 + 文档可承诺"，**不**追求对齐订阅单价（`docs/vibedollar-topup-design.md:174-176,208`）。
10. **限额与免费额不发流水**导致审计缺口是已知代价（见 §4.1）。

### 6.2 闸门相关的已知失效

- 【事故】160 条 claim 后全部变 `sent` → `vibe_leads` 闸门锁死、订阅停摆，用户以为产品坏了/服务故障 → 弃用；报告结论："闸门锁死是最糟体验"（`docs/usage-pitfalls-report-20260830.md:23,35,47`）。
- 【缺口】闸门**可被自动评分绕过**：drain 类脚本用 judge() 自动提交评分即可持续解锁、**领完全池**（555 条全量实证）（`docs/sub138-comprehensive-fix-plan-20260828.md:91-97`）。
- 【坑】闸门满（50）时曾对 web 端同扣 → app 点领取返回 0 条、文案只说"暂无可领取的候选"（真实原因是 agent 闸门，**文案误导**）；后改为只约束 agent（`docs/app-data-ui-refactor-design-20260911.md:569-572`；`docs/sub-catalog-capacity-pull-plan-20260911.md:865-877`）。
- 【事故】老缓存 JS 领取不带 `source` → 记成 agent-pending，条目"掉进人对面看不见的地方"（owner 报障"昨天领的帖子不显示"）（`docs/app-data-ui-refactor-design-20260911.md:572,622-623`）。
- 【事故·2026-09-19 实清】验证脚本把"领取"当被测对象（计费点 / 排序 / 跨端可见性），断言走完却不判定；两轮还为验排序与够门槛**批量领取**（~122 + 20 条）→ 全库 pending 累积到 **206 条**（agent 203 + web 3）。
  这就是"没有出口"的直接后果：闸门只在**评完**时解锁，而"我不判了"这条路在 2026-09-19 之前**不存在**。见 §6.3。

### 6.3 未判定 pending 的出口（2026-09-19 新增，owner 批「同意」）

**缺口**：`status='sent'` 的行原先**只有"判完"与"7 天 expired"两条出路**，没有"交还/放弃"。既有的
`vibe_recover_lead` 只处理 `rejected → sent`（恢复误杀），`scripts/cleanup_lead_pool.py` 只碰 `status='new'` ——
**"已领取未判定"没有任何释放入口**（本轮核实结论）。

**修法**：新增唯一释放入口 `vibedollar_v2/pipeline/lead_release.py::release_stale()`，三处共用（领取路径懒执行 / 调度器 10min 兜底 /
运维脚本 `scripts/release_unjudged_leads.py`）。语义：

```sql
UPDATE lead_pool SET status='new', sent_at='', claimed_by=''
 WHERE status='sent' AND <时间列> < cutoff
   AND COALESCE(claimed_by,'') <> 'web'      -- web 人工待判永不释放（§13 既定语义）
```

| 项 | 口径 | 依据 |
|---|---|---|
| 阈值 N | **24 小时**，`VIBE_UNJUDGED_RELEASE_HOURS`（0 = 关闭） | 闸门自己的注释写的就是"防 **24h** 内连拿空池" → 同窗；实测 agent/编排器判定闭环在分钟级（E2E 一轮 41 条 14:53→15:21），24h 宽松到不可能误伤；7 天实测不够（一周积 206 条） |
| 目标 | `status='new'`（**回池**），不是 `expired` | 名额还给订阅；与"仍要能判 / 仍能交付"的产品意图一致 |
| web 行 | **永不释放** | owner 2026-09-11「web pending 不过期」，代码谓词 `claimed_by <>'web'` |
| 计费 | **不动 `first_claimed_at`** → **不重复计费** | 计费点 = `first_claimed_at`（首领即计费）；`lead_order.claim_sql` 只在它为空时才写它并计 `usage_log.leads_used` |
| 审计 | 行内 `first_claimed_at` 原样保留 + 每次真跑写 `run_log(event='unjudged_release')` | 实测留痕：`released=124 … reason=scheduler@10min`（21:20:35）、`released=79 … reason=script:release_unjudged_leads`（21:21:51） |
| 不碰 | `delivered_log` / `usage_log` / `credit_logs` 一行不动 | 实测清理前后 `delivered_log` 恒 879 行；`credit_logs` 无新增行 |

**"是否可能被再次领取并重复计费"的结论：不会。** 两条可能的重复计费路径都被结构挡住：

1. **重领**：释放**保留** `first_claimed_at`；领取语句 `claim_sql` 把旧值作为 `fca0` 回传，计费判定 `n_bill = Σ(fca0 = '')` → 重领的那批 `billable_items = 0`、`charge = 0`。
   而且领取作用域恒为 `sub_id=? AND api_key=?` —— **只有同一个订阅主人**能再领到它（不会"换个账号再买一次"）。
   【线上实测 2026-09-19 21:26】释放后重领 5 条：`billing.billable_items=0 / takeover_items=5 / charge=0.0`，
   `source_detail="… 免费条目 5 条不计费（他端未评领回 / 已计费回池重领）"`。
2. **行被删后 URL 重新入池**：入池语句是 `INSERT ... ON CONFLICT DO NOTHING` + `UNIQUE(sub_id, url_hash)`（`uq_lead_pool_sub_urlhash`），
   行还在（`new`/`sent`/`expired`…）就不会被当成新候选重新插入 → 不产生新的 `first_claimed_at`。

**对 pending 名额与闸门的影响**：释放后 `status` 离开 `sent` → `pending_counts()` 立刻不数它 → 名额即刻归还（领取路径是"**先释放再计数**"，
所以不存在"计数说 0 却仍被卡"）。同时 `unjudged_count/limit/remaining/level` 与闸门判定**同源**（`lead_release.unjudged_gate()` 一个纯函数同时喂计数展示与拒发判定）。

**实测（2026-09-19 21:12 → 21:27，线上真库）**：

| 时点 | `sent` 合计 | agent | web | `new` | 动作 |
|---|---|---|---|---|---|
| 21:12（改动前） | **206** | 203 | 3 | 86,711 | 基线 |
| 21:20:35 | 82 | 79 | 3 | 86,846 | 调度器 24h 规则自动释放 **124** 条（新功能上线即生效） |
| 21:21:51 | 3 | 0 | 3 | 86,925 | 脚本 `--hours 0 --apply` 释放余下 **79** 条（today E2E 残留） |

**未动的那 3 条**是 sub #345（付费 starter 客户）**web 人工待判** —— 按既定语义不过期、不自动释放，属于合法的"人在待评分"。
（owner 派单里说"206 条全部 `claimed_by=agent`"，实测有 3 条是 `web`，已按语义保留。）

**运维入口**（禁手工批量 UPDATE）：

```bash
# 只报数（默认 dry-run）
PYTHONIOENCODING=utf-8 venv/bin/python -m scripts.release_unjudged_leads --hours 0
# 真跑（--hours 0 = 不限年龄，清历史积压；不加则按 24h 阈值）
PYTHONIOENCODING=utf-8 venv/bin/python -m scripts.release_unjudged_leads --hours 0 --apply
```

**守卫测试**：`tests/test_lead_release.py`（57 条断言，纯 sqlite、零 PG/网络，跑线上同一份 `release_stale` 与 `lead_order.claim_sql`）：
时间边界（25h 释放 / 23h 不释放 / 阈值 26h 的**逆测**）、web 豁免、`dry_run` 不写、作用域精确、`target=expired` 分支、
★ **释放→重领 `n_bill=0`** 端到端、以及**逆测**"全新候选仍计费 `n_bill=1`"（防 `n_bill` 口径被写死成 0）、
闸门边界（49/50 warn、50/50 blocked、可配置阈值）、计数与判定一致、mcp_server 接线静态断言。

---

## 7. 支付三渠道与 webhook 要点

### 7.1 角色

| 渠道 | 角色 / 覆盖 | 出处 |
|---|---|---|
| **微信支付**（国内） | 国内 CNY；Native 统一下单 → `code_url` 二维码；`subscriptions.provider='wechat'`；域名 `pay.keyievolution.fun`（粤ICP备2026061557号-1），`notify_url=https://pay.keyievolution.fun/api/pay/notify` | `docs/vibedollar-payment-gateway-design.md:17,33-42,55,70,202-204` |
| **Creem**（境外 MoR） | 海外 USD 卡；MoR 承担税/合规/发票/退款；提现：支付宝 CNY（单次 ≤5 万）+ USDC via Polygon（2%）；服务 `creem_payment`（127.0.0.1:8780，Cloudflare 隧道 `mcp.vibedollar.net/creem/*`）；`provider='creem'` | `docs/vibedollar-creem-payment-design.md:19,42,60,63,74,95` |
| **Lemon Squeezy** | ⚠️ **从未上线**（纯设计稿）。Creem 方案"架构骨架 100% 沿用 LS 方案，仅替换平台差异" | `docs/vibedollar-creem-payment-design.md:7,26,44,623` |

- ⚠️ **已被推翻**：`internal_api` provider 白名单 `{wechat, lemon_squeezy}`。**现结论**：`ALLOWED_PROVIDERS = frozenset({"wechat", "creem"})`，因 LS 未上线**无需存量迁移**（`docs/vibedollar-creem-payment-design.md:44,358,623`）。
- 入口链路【实测】：官网 `account.html` → `POST https://mcp.vibedollar.net/pay/native` → 境外 `creem_payment`(8780) **反代** `WECHAT_PAY_BASE_URL=https://pay.keyievolution.fun` → 国内 `vibedollar-pay`(8100) → 微信。**金额由国内网关决定**（`docs/starter-reprice-runbook-20260910.md:27-29`）。
- 置 tier 唯一收敛点：`internal_api.py` `POST /internal/set_tier`（`ALLOWED_TIERS={starter,pro}`，**无 free**）；降级（置 free）**不走 internal_api**，由 `scripts/reconcile_creem.py` 直连 DB（`docs/vibedollar-creem-payment-design.md:77,357-368,570`）。
- 加额度唯一收敛点：`internal_api.py` `POST /internal/add_credit`（充值 `credit_type=""`、限次福利 `credit_type="welcome_credit"`）（`docs/vibedollar-topup-design.md:239-240,448`）。

### 7.2 webhook 要点

- **微信**：验签（微信支付公钥 pub_key.pem，签名串 `timestamp\nnonce\nbody\n`）→ AES-256-GCM 解密 `resource` → 校验 `mchid/appid` + **金额 `total_cents == order.amount_cents`** → 幂等门闩 `NOTPAY→SUCCESS(claimed)` → 调 internal → 订单 `tier_applied=1` → 应答 `{"code":"SUCCESS"}`；失败返回非 2xx 让微信重试（默认 24h 内退避）（`docs/vibedollar-payment-gateway-design.md:206-217,320-328`；`docs/vibedollar-welcome-credit-design.md:542-553`）。
- **Creem**：header `creem-signature` = **HMAC-SHA256(secret, raw_body)**，**无时间戳拼接**（与 LS 的 `X-Signature: t=…,v1=…` 不同）→ 必须取 `raw = await request.body()` 验签，**严禁用已解析 JSON 验签** → 解析 `object.metadata{api_key, plan}` 分流（`docs/vibedollar-creem-payment-design.md:31,304,322-342`）。
- Creem 事件集 **13 类**：`checkout.completed` / `subscription.active·paid·canceled·scheduled_cancel·past_due·unpaid·expired·update·trialing·paused` / `refund.created` / `dispute.created`；未处理事件只记录 `summary='unhandled'` 并回 200（防重试风暴）（`docs/vibedollar-creem-payment-design.md:33,104-110,385-404`）。
- 首单**双事件**（`checkout.completed` + `subscription.active`）靠 `provider_sub_id` 幂等；`provider_sub_id` = **Creem subscription id**（非 checkout id / 事件 id），续费才能幂等顺延 `period_end`（`docs/vibedollar-creem-payment-design.md:34,45,567`）。
- 状态类事件**只标状态、不实时降级**：`scheduled_cancel/canceled` → `status='cancelled'` 保留 period_end；`past_due/unpaid` 保留 tier；`refund.created/dispute.created` **只告警不降级**（dispute 告警级别最高）；降级统一由每日 reconcile 执行（`docs/vibedollar-creem-payment-design.md:36-38,77,392-401`）。
- 重试与错误语义：Creem 非 200 → **30s→1m→5m→1h 渐进退避**；`duplicate=true`（幂等 `idempotent` / 限次 `already_used`）一律视为成功 `ok=true`，绝不触发渠道重试——否则告警风暴（`docs/vibedollar-creem-payment-design.md:40`；`docs/vibedollar-welcome-credit-design.md:636`）。
- 错误码语义（两渠道 + internal 对齐）：200=成功，400=业务错误不重试，401=验签/鉴权失败不重试，404=`api_key not found` → 告警 + 人工核查退款 + 终止重试，500=可重试（`docs/vibedollar-creem-payment-design.md:569`；`docs/vibedollar-welcome-credit-design.md:636`）。
- 幂等两把独立键（`credit_logs`）：`UNIQUE(provider, provider_sub_id)` 防"同支付单重复回调加两次钱"；`UNIQUE(api_key, credit_type)` 防"跨单/跨渠道多次购买"。事务铁律：`INSERT credit_logs` + 限次检查 + `UPDATE api_keys` 必须在同一 `BEGIN IMMEDIATE` 事务；`UPDATE` 0 行必须 ROLLBACK；限次命中同样必须 ROLLBACK（"未加钱就不留流水"）（`docs/vibedollar-welcome-credit-design.md:176-201,631-633`）。
- `orders.tier` 列**复用承载订单类型**（`starter/pro/welcome_credit/topup`），零迁移；`tier_applied` 列名保留、语义扩展为"业务动作已执行"（`docs/vibedollar-topup-design.md:449`；`docs/vibedollar-welcome-credit-design.md:634`）。
- Creem 状态事件对 onetime（`welcome_credit` / `topup`）一律跳过（`_is_onetime` 泛化）（`docs/vibedollar-topup-design.md:230,450`）。
- Cloudflare 侧：Creem **无 IP 白名单**，必须禁用 Bot Fight Mode 或为 `/creem/webhook` 配 WAF skip rule，否则 webhook 被边缘拦截（`docs/vibedollar-creem-payment-design.md:81,98-102,574`）。

### 7.3 支付相关的已推翻/已知问题

- ⚠️ **已被推翻**：`GET /creem/checkout` 明文 `api_key` 直链。**现结论**：该端点**已下线 → 405**；一律用 `POST /creem/checkout`（body 传 key）。原因：生产已泄漏 7 条（journalctl 记录完整 key）（`docs/vibedollar-web-selfservice-design.md:16,49,350`；`docs/review-pay.md:116-124`）。
- 【实测事故】`VIBEDOLLAR_INTERNAL_TOKEN` 三处 md5 各不相同 → 重启后新支付/回调**必然 401**（"下一次支付即爆"）（`docs/review-ops.md:95-99`）。
- 【实测事故】`PAY_TEST_TOKEN` 生产非空（32 字符），且存在 1 笔 ¥0.01 买断 starter 的 SUCCESS 订单（`deploy-verify2`，`tier_applied=1`）（`docs/review-ops.md:101-104`）。
- 【缺口 P1-5】`api_keys.tier` 单值被多渠道无条件覆盖：微信买 pro 后再在 Creem 买 starter → tier 被降为 starter，但 pro 仍在扣费；建议"只升不降"或由 reconcile 到期降级（`docs/review-pay.md:105-112`）。
- 【缺口】`add_credit` 当时**无业务金额上限**（建议 ≤200 USD）（`docs/review-pay.md:100-101`）；回调**不校验时间戳新鲜度**（`docs/review-pay.md:132`）；轮询路径 `mark_paid(out_trade_no, "")` 空 transaction_id 且 `query_order` 不核对金额（`docs/review-pay.md:134`）。
- 【对账缺口】微信侧回调原文**只有 stdout 日志、无结构化事件表**；退款/拒付**无处理、无留痕**；时间戳用本地时间非 UTC。Creem 侧 `creem_events.db.payload` 全量留痕（但含完整 api_key 明文落库）（`docs/review-pay.md:137,141,169-171`）。
- 【实测偏差】站点长期写 $39/$79，Creem 实收 **$39.99/$79.99**，2026-09-10 才一并对齐为 $19.00/$79.00（`docs/starter-reprice-runbook-20260910.md:11,80-81`）。

### 7.4 对账（reconcile）机制

- `scripts/reconcile_creem.py`：每日扫描 `provider='creem' AND period_end < now` 的订阅 → `api_keys.tier='free'` + `subscriptions.status='expired'`；cron 在 `0 3 * * *` 清单（`docs/vibedollar-creem-payment-design.md:168,500-504,573`）。
- **坑**【实测】：该 cron 默认走 SQLite，连生产库必失败（`no such table: subscriptions`）→ 必须显式 `VIBEDOLLAR_DB_MODE=postgres` 并加载 `/opt/vibedollar/.env`；已改并手工跑通（`expired_count: 0`）（`docs/review-status-20260911.md:16`）。
- `scripts/reconcile_orders.py`（微信卡单补偿）：扫 `status='SUCCESS' and tier_applied=0` 超时订单自动重试/告警；国内此前**只在文档写了 cron、并未挂**，2026-09-11 才挂上（每 5 分钟，`scanned:0 / exit 0`）（`docs/review-pay.md:64`；`docs/review-status-20260911.md:15,68`）。
- 流水串联：订单（`payment/payments.db.orders` / `creem_payment/creem_events.db`）→ 入账 `credit_logs` → 消费 `usage_log`（`docs/review-pay.md:162-168`）。
- Creem 可选增强：用 `GET /v1/subscriptions` 与本地 `subscriptions` 交叉核对（文档列为可选、未做）（`docs/vibedollar-creem-payment-design.md:573,605`）。

---

## 8. 达标线 / 交付评估投影口径

- **承诺线语义定稿**：**只做累计核算，不是每日门槛**——因首日存量爆发（实测 246 → 次日 ~30）用"`pooled_today < line`"判 gap 会永远误判（`docs/delivery-assessment-design-20260910.md:7`；`docs/agent-run-simulation-20260907.md:55,180`；`docs/frontend-agent-refactor-design-20260907.md:16,175-178`）。
- 旧口径（delivered 配额时代）字段：`quota = TIER_LIMITS[tier]["delivered_scope"]`（starter 800/mo、pro 3000/mo）；`line = 2 × (quota // 30)`（pro 200/天，入池供给线）；交付目标 = `quota / 30`（pro 100/天）；`commitment_remaining = quota − delivered_month`（`docs/delivery-assessment-design-20260910.md:67-74`；`docs/delivery-assessment-367-worked-example-20260910.md:13-16`）。
- ⚠️ **已被推翻**：`commitment` 锚 `quota`（delivered 配额）。**现结论**：`commitment_remaining = 月含领取额度 − 已领取`（计费口径对齐），`commitment` 改为"当前面 + 节流下的可交付预期"，与额度并列展示（`docs/billing-implementation-20260910.md:94`；`docs/billing-spec-20260910.md:100,120`）。
- 展示面：扩展 `vibe_sub_health`（不新增工具），**始终并存**返回承诺口径与现实投影（评估）；缺口时给归因、不撤承诺（`docs/delivery-assessment-design-20260910.md:36-45`）。
- 投影公式【实测实现】：`月预期交付 = 存量清面 + 增量预期 × 本月剩余天数`；`存量清面 = backlog_stock × pass_rate`；`increment_per_day = supply_per_day × pass_rate`；`supply_per_day = 近 7d 新建候选 ÷ 7`；`pass_rate = delivered ÷ (delivered + rejected)`（近 7d；已评分 <5 条回落全量）；`days_left_month` 不含今天（`docs/delivery-assessment-implementation-20260910.md:17-25,69`）。
- 字段规格：`assessment.status`（`committed_ok/shortfall/unavailable`）、`basis`（`rolling`）、`backlog_stock`、`backlog_pass_rate`、`backlog_sweep`、`supply_per_day`、`increment_per_day`、`days_left_month`、`increment_projection`、`projected_month`、`commitment_remaining`、`gap`、`gap_reason`、`assessed_at`（`docs/delivery-assessment-implementation-20260910.md:28-37`）。
- `gap_reason` 判定顺序：`collecting`（采集断）→ `no_data`（无评分样本）→ `word_face`（通过率 <15%）→ `supply_ceiling`（供给予 < 入池线）→ `capacity`（供给够、瓶颈在配额/评分侧）→ `ok`（`docs/billing-implementation-20260910.md:95-97`；`docs/delivery-assessment-implementation-20260910.md:39-41`）。
- 核验口径原文（给客户的问法）："当前搜索面能不能填满这个账号的月领取额度？"，口径与计费单位一致 = **候选条目**（`docs/mcp-service-guide.md:239-246`）。
- 【实测 #367（dog，窄）】`status=shortfall` · `gap_reason=supply_ceiling` · `backlog_stock 1084` · 通过率 0.284 · 清面 308 · 供给 188.0/天 · 增量 53.5/天 · 投影 1378 · 剩余 2934 · **gap −1556**（`docs/delivery-assessment-implementation-20260910.md:85`）。
- 【实测 #371（SaaS，热）】`status=committed_ok` · 存量 8665 · 通过率 0.2 · 清面 1733 · 供给 1242.1/天 · 投影 6701 · 剩余 2994 · **gap +3707**（`docs/delivery-assessment-implementation-20260910.md:86`）。
- 【实测业务含义】pro 的"100 条/天"对 dog 类窄垂直**不可承诺**：干净配置（5 从业者 sub + 15 从业者侧评论词）实测 173.4 候选/天 × 34% 相关率 ≈ **59/天**（=承诺的 59%），且扩面/词面两侧杠杆均已封顶（`docs/delivery-assessment-367-worked-example-20260910.md:18-24,48-60`）。
- 【实测】30,000 条/月 ≈ 需日均 1,500 条供给：dog 5-sub 面 188/天**填不满**（`supply_ceiling`）；SaaS 12-sub 面 1,242/天 ≈ 33.5k/月**刚好填满**；即"30,000/月"约等于 12–15 个 SaaS 量级 sub 的月产出（`docs/billing-implementation-20260910.md:102-106`）。
- 【已知局限，如实记录】`supply_per_day` 用 `lead_pool.created_at` 统计，**首拉 7d backlog 波会放大它**（#371 的 8,695 条一次性入池 → 1,242/天），需滚动一轮后收敛；`days_left_month` 不含今天，月末当天为 0；评估**不落库**，每次实时算（`docs/delivery-assessment-implementation-20260910.md:65-73`）。
- 【已知误导】订阅创建时立即触发的 `_v3_immediate` 运行只 print 不写 `run_log` → #371 的 8,695 大波在轮次日志里显示 `pooled=0`（易误判"没匹配到"）；已补写（`trigger=subscribe`）（`docs/delivery-assessment-implementation-20260910.md:94-95`；`docs/billing-spec-20260910.md:122`）。

---

## 9. 对外文案红线（可说 / 禁写）

权威清单：`docs/public-copy-redline-checklist.md`；本文件属对外可见文档，改动前须过该清单（`docs/mcp-service-guide.md:311-317`）。

### 9.1 可说（允许）

- 结果描述（"分析 Reddit 内容找客户"、"线索自动积累"）、公开术语（已交付/线索/订阅）（`docs/public-copy-redline-checklist.md:21`）。
- "线索在**首次领取**时计费"；档位与单价（Free 1,000/月 · Starter $19 含 5,000、超出 $5/千条 · Pro $79 含 30,000、超出 $3.50/千条）；每日上限（Free/Starter 1,000、Pro 3,000）与"超出顺延次日不丢货"；"评分 / 重复查看 / 导出免费"；钱包 $1–$200；条款级公平使用上限（free 5k / starter 25k / pro 50k 条/日，**仅限 terms.html 这类条款位置**，不写进首页卖点）（`docs/public-copy-redline-checklist.md:51`）。
- 允许的对外行为字段：`locked` / `pending` / `source_status`、系统参考分（`score`）、"7 天自动过期释放"、"领取后需评完才解锁下一批"、"未评分累积到 50 条暂停领取"（用户规则 = 可公开）（`docs/public-copy-redline-checklist.md:46`）。

### 9.2 禁写（旧口径，已失效）

"按相关线索付费" / "pay-per-outcome" / "通过才计费" / "候选免费" / "$0.05 每条" / "Starter $39" / "800 条/月" / "免费 30 条/月"（`docs/public-copy-redline-checklist.md:52`）。

### 9.3 禁写（内部实现）

- 计量表名（`usage_log`、`leads_used`）、顺延实现手法（改写 `created_at` 到次日 00:00）、常量名 `PENDING_LOCK=50`、超量判定与钱包扣费代码路径（`docs/public-copy-redline-checklist.md:53`）。
- 内部状态词 `sent` / `expired` / `new`；"候选池 / 池中剩余 / 评分处理"；"批次闸门 / 闸门 / grace"（对外改说"先处理再取下一批"）；`scoring_feedback` / `feedback_trust` / `sys_verdict` / 一致率 / 抽检（`docs/public-copy-redline-checklist.md:41-45`）。
- 方法论词：扩词 / 关键词扩展 / keyword research / 翻译成 / 客户的语言 / 方法保密 / 内部环节 / signal / lexicon / 词库 / 信号词 / 阈值（20/60/5/2 等）/ 产品词-痛点表达对照示例（`docs/public-copy-redline-checklist.md:31-36`）。
- 基础设施：Cloudflare / 隧道 / tunnel / 托管节点 / VPS IP / 端口号（8769/8770 等）/ 服务状态反馈行 / 内部日志格式（`docs/public-copy-redline-checklist.md:64-68`）。
- 案例库相关：案例库 / 知识库 / Database of N+ products / indie hacker products / founder interviews / case-study / Starter Story / `vibe_knowledge` / 483+ / 480+ / 470+（`docs/public-copy-redline-checklist.md:71-76`）。
- 密钥与实现：API key / 密钥 / provider key；`mcp_server.py` / 计费逻辑 / 配额内部实现（`docs/public-copy-redline-checklist.md:80-82`）。
- ⚠️ **方向反转**：`BYOK` / `Bring Your Own Key` **不再是禁词**；**反而禁写**"相关性/需求分析服务端完成 / 无需你配置任何模型"（与纯用户评分模式矛盾、误导用户）（`docs/public-copy-redline-checklist.md:59-61`）。
- 部署提示：`mcp-service-guide.md` 附录要求不得使用"Starter $39"等旧价目（`docs/mcp-service-guide.md:311-317`）。
- 文案红线补充（Creem 商品描述）：不再提案例库数量（470+/480+ 禁写）、不再提 knowledge/cases 工具、不再用 "over-quota per call / pay-per-outcome" 措辞；"no LLM dependency" 已改为 "relevance judging runs on your own model"（只陈述客户侧事实）（`docs/starter-reprice-runbook-20260910.md:133-137`）。

### 9.4 已修的两处不实文案【实测】

1. 把 `over_price=0` 无条件当单价印出（与紧邻表格 `no overage` 自相矛盾，暗示"超出还能 0 元继续领"）→ 改为按档位分支，无超量时明说"额度用尽即暂停至次月、不产生费用"；并给 "Charge overage in" 加注"免费档该设置仅在付费档生效"（`docs/billing-spec-20260910.md:165-169`）。
2. "Upgrade to unlock more leads, **full detail views**, and higher rate limits." 属**不实付费承诺**（代码里没有任何按档位限制明细查看的逻辑）→ 改为只讲额度与限流，并声明"评分、重看、导出在每个档位都免费"（`docs/billing-spec-20260910.md:170`）。

---

## 10. 文档未覆盖（不推测）

- 获客指标（CAC / 渠道转化 / 注册→付费转化率）与收入指标（MRR / ARR / churn / 留存 / 续费率）：所读文档**无任何定义或实测数字**。
- SLA / 赔偿条款 / 退款政策文本：只见"取消后档位保留到当期结束"与"已交付条目保留可导出"，**无 SLA 条款**。
- 「交付（delivered）」**没有单一权威定义文档**：计费口径（领取）与数据模型口径（评分 relevant 后的 `delivered_log`）并存，冲突未在文档层面收敛（本文 §5 只做分列，不做合并）。
- 空结果率的采集实现：明确标注"待新增"，当前 `count=0` 无法区分"池耗尽空"与"真无结果空"（`docs/vibedollar-产品重构方案-v1.md:72`）。
- 北极星指标"有效线索率"依赖新增工具 `vibe_mark_leads`、"回访率"依赖 `vibe_get_delivered(id)` 详情级埋点——均为**设计意图**，未见指标口径的实测数据（`docs/vibedollar-产品重构方案-v1.md:67-76`）。
- 公平使用每日入库上限的最终定稿值（文中仍标"待确认"）（`docs/billing-spec-20260910.md:124-127`）。
- 跨渠道 tier 聚合/只升不降的落地方案（review-pay P1-5 只给建议）（`docs/review-pay.md:105-112`）。
- GEO 模块对外计费端点（per-page / per-site-build / per-snapshot）是否上线（`docs/vibedollar-geo-architecture.md:767-773`）。
- MCP 工具条数口径不一致：`docs/mcp-service-guide.md:7` 写"33 个工具"，同文件 `:109` 标题写"工具清单（31 个）"——文档未给出一致口径。

## 触达建议（vibe_outreach_advice）生成链路与接口契约（2026-09-18 补记）

**链路（服务端零 LLM）**：`rules_view(rules_json, submit_text)` → `build_verdict(l1, l2, l3, l4, rules=rv)` → `draft_prompt(lead, l1, verdict, reasons, rules)` → **客户侧**模型按任务书自己写回复。代码：`vibedollar_v2/pipeline/outreach_advice.py`，MCP 入口 `vibe_outreach_advice`（`mcp_server.py`）。

**函数契约（跑实物验证必须照调用方的方式传参，否则会得到假的"bug"）**：
- `draft_prompt(lead, l1, verdict, reasons, rules)`：
  - `lead` **必须带 `subreddit`**（`outreach_advice.py:255` 读的就是它）；传 `sub`/`sub_id` 会渲染成 `sub: r/?`。
  - `reasons` 必须是 `build_verdict(...)["reasons"]`（`[{"code": …}]`）；把草稿列表塞进来会渲染出 `判定理由(code): None, None, None`（`:262-264` 取的是 `r["code"]`）。
  - `rules` 是 `rules_view(...)` 的返回；**8 条硬约束与 12 句范例由函数内部生成**（签名里没有 drafts 入参）。
- `rules_view` 返回键（实测）：`available / raw_available / available_note / bans /
  enforcement_notes / fetched_at / gate_evidence / gates / gates_stated /
  gates_unavailable / gates_unavailable_note / missing / scope / selfpromo_policy /
  source / url`（`raw_available` 与 `gates_unavailable` 为 2026-09-19 增补，见下）。
- `draft_prompt(lead, l1, verdict, reasons, rules, publish=None)`：新签名多一个 `publish`
  （= `publish_verdict(...)` 的返回），用于渲染「该不该发 / 发在哪」段；不传则显示"未评估"。

**四层判定与优先级（`build_verdict`）**：L2 帖子/评论本身（removed/locked/archived/dup/stale）**一票否决** → L1 社区政策门槛 → L1 移除率（≥15% 谨慎、≥30% 谨慎(强)）→ **数据缺失一律降级为 `careful` 并写进 `unknowns`**（不许拿未知当安全）→ L4 门槛（gates）→ **规则门槛**（`rules` 是归档快照，**只有 L4 已填时**才允许产生规则类 blocker，否则仅作 reason/unknown，防止用旧版规误杀）。

**数据依赖（与本轮数据层工作直接相关）**：规则 code 已 canonical（`no_selfpromo` 等不再有旧名）→ 判定分支不再失效；`scope.text`（13,189 行、复核脏值 0）会在任务书里多一行「话题范围」；`gates`/`gate_evidence` 提供门槛证据（截断 `DRAFT_RULE_EXCERPT=300`）；`content_form` 等**缺键按空处理**（见 `docs/sub-rules-schema-v1-20260914.md` §2.11）；`submit_text` **上游没有就不补**（实测该字段常为 0，任务书相应缺行属正常）。

**实测样例（`delivered_log id=3477`，sub=SaaS）**：`verdict=careful`、`reasons=[{"code":"rule_selfpromo_conditional"}]`、`blockers=[]`、`unknowns=[l1_missing, l4_missing]`、任务书 **2,398 字**（含「话题范围」与 `no_selfpromo=remove` 后果）。

### 触达契约增补（2026-09-19：G1–G8 + 数据质量三处）

**G1 限流与冷启动写路径**（`mcp_server.py` 的 `_rate_limit` / `_VibedollarMCP.call_tool`）
- free 档 write 桶 = **15 req/60s**、pipeline 桶 = **30 req/60s**（read 120；三桶独立计数）。
  2026-09-2x owner 拍板：**write 桶额度一律 ×3**（free 5→15 / starter 10→30 / pro 20→60），
  "一次加 6 个词、第 6 次必撞"这条**正常操作**被解掉（旧值 5 已作废，见 §11.2）。
- 超限**不再是** FastMCP 默认的 `Error calling tool 'x': <人话>` 纯文本，而是
  **纯 JSON** 响应体：`{ok:false, code:"rate_limited", bucket, tier, limit, window_s, used, retry_after_s, hint}` —— 客户端可直接 `sleep(retry_after_s)` 后重试。
  **isError 按调用方分语义**（2026-09-2x，见 §11.4b）：`source='web'`（app）不置 isError
  （body 原样交回 app）；agent / 脚本 / MCP 通用调用置 `isError=true`。
- 新订阅的 `setup.next_steps` **只推** `vibe_keyword_add_batch`（一次调用补齐整批），
  不再推逐词 `vibe_keyword_add` —— 改前它在 free 档 5/60s 下第 6 次必撞；×3 后逐词连发
  6 次可**全部成功**（第 16 次才撞）。
  新建订阅的写调用因此从 6+ 次降到 3 次（subscribe + batch + sub_list_update）。
- 「新建订阅一次性写配额」**未做**（batch 已消除冲突），列为后续项。

**G7 三套状态词表的映射表**（单源：`product_match.STATE_LEGEND`）
- 三套词表回答**三个不同问题**，不要互相翻译：
  `setup{config_missing,missing[]}` = 你还没配好（永久）；`source_status` = 这次调用为什么不给你货（本次）；
  `gap_reason/pool_gap_*` = 库存为什么不够（滚动）；`commitment_assessment.gap_reason` = 本月承诺能否交满（与前者可合法不一致）。
- 唯一一份映射在 `STATE_LEGEND`（`schema="vibedollar.state_legend/1"`），由 `vibe_subscribe` / `vibe_leads`（非 ok 路径）/ `vibe_sub_health` 以 `state_legend` 原样带出；本节即其文档侧口径。守护测试 `tests/test_g1_g8_guards.py` 同时断言两边。

**G2/G3 发布判定 `publish_verdict`（go|hold|no）**
- 与 `verdict` **并列**、回答不同问题：`verdict` = 「这条线索能不能回」；`publish_verdict` = 「我这个账号在**这个社区**发得出去吗」（账号 × 该 sub 门槛）。两者可以合法不一致（线能回、但新号发出去会被 AutoMod 拦 → hold）。
- 来源：`api_keys.reddit_karma / reddit_account_age_days`（`vibe_outreach_profile` 自填）× `rules.structured.gates`（`gate_karma` / `gate_account_age`）。
- **平台级先验（启发式）**：账号年龄 < 30 天 或 karma < 50 → `hold`，响应里 `prior.heuristic=true` 且 `prior.label` 写明「**不是**该社区的归档规则」。先验**只降级到 hold，绝不单独否决成 no**（规则类硬否决的唯一来源仍是「归档给数值且不达标」）。
- 任务书新增「【该不该发 / 发在哪】」段（`_add_publish_brief`）。

**G4 模板草稿**：`drafts[]` 只回**为该 (形态, sub) 分过桶**的模板（`_DRAFT_BUCKETS` / `drafts_for_lead`）；没有桶就**回空**，不再拿 12 句通用范例充数（通用句与线索无关，实测两条不相干线逐字相同）。12 句只作任务书的 few-shot 范例。

**G5 预评分**：`lead_pool.score = 0` 是「未预评分」哨兵 → 响应里归一成 `score: null` + `prescored: false`；`score_note` 按**本批真实情况**二选一（无预评分时直说没有）。

**G6 peek 术语**：peek 响应的池库存字段从 `stats` 改名 `pool_stats`（`vibe_leads` 其余分支保留 `stats` 作兼容别名，app.js 读它），message 同时给「可领取 N / 已领取未判定 M」。

**G8 字段级**
- `draft_written`（本次调用是否写入草稿）为权威名；`draft_stored` = 该交付行当前是否存有草稿；`draft_saved` 保留一版作兼容别名（deprecated，下版删除）。
- `vibe_keywords.last_observed`：读面 `clean_ts()` 把 PG 迁移期的**引号字面量**归一成 `null`；数据面由 `scripts/repair_pg_quote_literals.py` 清存量 + **DROP DEFAULT**（否则复发）。
- `vibe_export_leads`：`lead_id`（lead_pool.id）/ `delivered_id`（delivered_log.id）都显式回，`id` 保留为 `lead_id` 的兼容别名，语义写在 `id_note`。
- **列表记录数组的键（2026-09-2x 统一）**：`vibe_leads` / `vibe_delivered` 的 `data.posts` 是**同义统一键**
  （新客户端读它即可覆盖两者）；`vibe_delivered.data.delivered` 是**历史键，保留兼容**（`site/js/app.js:2768` 在读，
  改名 = 打断在跑的 app），与 `data.posts` 指向**同一个数组**。同族另两个工具的历史键：
  `vibe_rejected` → `data.rejected`、`vibe_export_leads` → `data.leads`（带 `include_body` 时单条可达 40k 字，
  故**不**再加副本键，只写在各工具 docstring 里）。守卫 = `tests/test_doc_contract_guards.py`。
- `pending_count` 在 `vibe_leads` 的**所有**分支都存在且恒为 int（空 = 0），由 `pending_counts()` 一次 GROUP BY 给出（另带 `pending_count_agent/web`）。
- `evidence_level.source_disposition` 按线索真实来源生成：服务端**从不打分**，人工判定（`claimed_by='web'`）不再被写成「服务端评分」；新增 `judged_by` / `prescored`。
- `vibe_balance.quota_note` 显式说明 `quota`（旧「本月交付」口径）与 `claim_quota`（**现行计费口径** = 本月首次领取条目）是两个不同问题。

**G9 领取排序（缺口#1，2026-09-19）** —— 单一真源 `vibedollar_v2/pipeline/lead_order.py`（`claim_sql()` / `LEAD_ORDER_SQL` / `ORDER_BY`）。
- **口径**：`round_robin(subreddit by id) ASC, score DESC, lower(btrim(subreddit)) ASC, id ASC`。轮转号 = `row_number() OVER (PARTITION BY lower(btrim(subreddit)) ORDER BY id)`。
- **轮转基集必须是「在飞池」 `status IN ('new','sent')`**（最容易被"优化"掉的一行）：领取把 `new→sent` 后行**仍占名次** → 名次跨批稳定，轮转才真能跨 sub 轮着给。若只对 `status='new'` 算名次，每领一批名次前移，字母序靠前的 `limit` 个 sub 批批霸占 —— 实测 sqlite 装置里末位 sub 反而要**第 17 批**才到（比旧排序的第 21 批只是"换了种饿死"）。终态 `delivered/rejected/closed` 不进基集（已出货，不再占轮转名额）。
- **为什么公平层在 score 之前**：原排序 `score DESC` 在 new 候选（`score` 恒 0，G5 哨兵）上没有 tiebreak → 顺序由物理序/计划决定，某些 sub 被整体沉底（上一轮实测够到 `r/Entrepreneur` 风格场景多花 ~100 条领取，`leads_used` 34→156）。保留 `score DESC` 领衔的话，只要一个 sub 独占高分候选，别的 sub 照样无界饿死；当前数据 score 对 new 恒 0，两种写法结果相同，有分时本写法严格更优。
- **确定性**：末键 = 主键 `id` → **全序**，同参数两次调用顺序逐字节一致（可判伪）。PG 的 `UPDATE ... RETURNING` **不保证**与 CTE 同序 → 响应数组由 `order_rows()` 复排（`rr` 随 RETURNING 第 14 列回传，第 0–12 列序不变）。
- **响应**（仅 `source_status='ok'` 分支）：`order_by`（人类可读口径）/ `order_by_keys`（四层机器可读拆解 + 每层 why）/ `order_note`（本批覆盖几个社区、为什么先给这些）。
- **守卫**：`tests/test_lead_order_fairness.py` —— 静态 + 便携 sqlite 跑**与线上同一份** `claim_sql`；逆测三种错误写法（旧 `score DESC` / 回退 `score DESC, sub, id` / "只对可领行算轮转号"）都让末位 sub 饿死，本排序 3 批内到。真库 PG 端到端（事务回滚，真实 `vibe_leads`）另有远程脚本实测。
- **边界**：`lead_pool.subreddit` 的 `r/` 前缀漂移（缺口#4，本轮不修）会让 `r/Foo` 与 `Foo` 落进两个轮转分区；不影响饿死防护。

**数据质量三处（2026-09-19）**
1. `structured.gates` 的 `min_link_karma` / `min_comment_karma` / `negative_karma_moderated` **全库 0 行有值**（158,676 行全 NULL，数据源抽不到，`merge_sub_rules.py` 硬编码 None）→ 新增 `rules.gates_unavailable` + 任务书显式一行「不可得的门槛（归档抽不到数值，**不等于没有**）」。不把它们当数值门槛宣传。
2. `r/petsitting` 的 `rule_flags='no_selfpromo,read_the_faq'` 与 `structured.bans=[]` 互相矛盾：`rules_json.raw=[]`（规则 API 没返回）而 `submit_text` 里确有禁自我推广条款。修法 = **补进 canonical 的 structured**：`merge_sub_rules.build_structured` 在 raw 没给出条目时用分析腿的 canonical flags 兜底（`by='submit_text'`，`policy='unknown'` → 任务书出「有禁自我推广规则，按保守写」）；`rules_view.available` 同步改为「raw 非空 **或** structured 有可判定内容」（另出 `raw_available` 保留原语义）。
3. `sub_catalog.display_name` 与 `lead_pool.subreddit` 的大小写/前缀漂移（`dogwalking` vs `Dogwalking`、`r/cursor` 这类带前缀）→ `scripts/fix_sub_catalog_case.py` 按真源（lead_pool 同键投票）归一，含 `r/` 前缀剥离与「目标名已是另一行」守卫；实测归一 74 + 3 行，残留 0（`sub_catalog` 侧 0 个 `r/` 前缀）。⚠️ `lead_pool.subreddit` 自身仍有 `r/xxx` 污染（上游采集写法），未在本轮改写。

---

## 11. 请求限流（三桶滑动窗口）—— 实现口径与 UX 影响分析（2026-09-19）

本节是对 §触达契约增补 G1 的**完整化**：G1 只写了 free 档 write 桶与错误体，这里补齐桶划分、三档全部额度、
窗口算法、工具→桶全清单，以及"会不会影响使用体验"的逐场景分析。实现真源 = `vibedollar_v2/mcp_server.py`
的 `_RATE_LIMIT*` / `_RATE_WINDOW` / `_RATE_BUCKETS` / `_rate_limit()` / `_require_auth{,_read,_pipeline}()`，
以及 `_VibedollarMCP.call_tool`（限流异常 → 结构化响应体的唯一转换点；**成功响应挂 `rate` 用量**也在这一个出口，见 §11.4c）、
`_RATE_SINK`（把 `_rate_limit()` 算出的 used 传回该出口的 ContextVar）。

### 11.1 桶怎么分（按**成本**分，不是按工具名分）

2026-09-11 owner 定调「按推荐」：原先一个 5/10/20 的总额度同时管住纯 SQL 读、计费管道与写操作 ——
结果是"打开订阅的 5~7 次读"就把 agent 的感知轮挤没了（实测客户端要自我限流 60s，页面看起来卡死）。
现拆成**三个独立计数**的桶（内存键 `(api_key, bucket)`，互不挤占）：

| 桶 | 语义 | 为什么单独给额度 | 入口函数 |
|---|---|---|---|
| `read` | 纯 SQL（FTS / 聚合 / 列表），毫秒级、不触外部、不计费 | 读不该和写抢额度，否则"看一眼"就挤死 agent | `_require_auth_read()` |
| `pipeline` | 计费 + 行锁（领取 / 评分回传 / 误杀回收） | 计费动作要可审计、可限速，但比写宽松（是主路径） | `_require_auth_pipeline()` |
| `write` | 其余写（订阅 / 词表 / 供需 / 标记 / 触达 profile …） | 最保守 —— 这些是"配置态"，本就不该高频 | `_require_auth()` |

未在工具上显式声明桶的**默认落到 `write`**（保守优先）。

### 11.2 各档位限额（次数 / 窗口）

窗口 `_RATE_WINDOW = 60` 秒（三桶共用同一窗口长度）。

| 档位 | `write` | `pipeline` | `read` |
|---|---|---|---|
| **free** | **15** / 60s | **30** / 60s | 120 / 60s |
| **starter** | **30** / 60s | **60** / 60s | 240 / 60s |
| **pro** | **60** / 60s | **120** / 60s | 480 / 60s |

- **write 与 pipeline 两个桶 2026-09-2x owner 拍板「一律 ×3」**（write 原 5/10/20，
  pipeline 原 10/20/40）。write 的理由：写是"配置态"，5/min 会在"加 6 个词"这种**正常操作**上
  直接失败（batch 只是绕过，不是消除）。pipeline 的理由：它是**计费主路径**（领取 / 评分回传 /
  误杀回收），10/min 时 free 档"领 20 + 评 20"只够 5 轮 —— 批量入参（§11.8-5 (b)）把"逐条调用"
  那层浪费解掉了，但**桶本身仍偏紧**（一次窗口只放 5 个领取+回传对），owner 因此追加同幅 ×3。
  **read 桶刻意不动**：毫秒级纯 SQL，从来不是瓶颈（§11.1）。
  真源 = `_RATE_LIMIT` / `_RATE_LIMIT_PIPELINE`；本表与代码常量由
  `tests/test_doc_contract_guards.py`（逐档逐桶 + 旧值逆测）与
  `tests/test_rate_limit_caller_semantics_guards.py`（动态滑窗）**两处**守卫断言 —— 只改一边会红。

- 档位取自 `api_keys.tier`，**60s 缓存**（`_RATE_TIER_CACHE`）→ 升级后最多 1 分钟生效；查不到/异常一律按 `free`。

**桶再按调用方分离：`agent` 与 `web`（2026-09-21，owner：「agent 端的桶不被 app 端占用，保证 agent 流畅运行」）**

桶键 = `(api_key, kind, channel)`；channel ∈ `agent`（MCP 客户端）/ `web`（app 工作台）。
上表是 **agent** 的值；**web 侧独立计数**，`pipeline`/`write` 与 agent 同值（计费与写入语义不变），
只有 `read` 更宽 —— 因为 app 一屏就可能几十上百次读（相关线索面板**渲染多少行就取多少条建议**，
实测 sub 355 一屏 100 行 = 100 次 read；starter 读桶 240/分钟会被一次吃 42%）。

| channel | read (free / starter / pro) | pipeline | write |
|---|---|---|---|
| `agent` | 120 / 240 / 480 | 同上表 | 同上表 |
| `web` | **480 / 960 / 1920** | 同 agent | 同 agent |

身份怎么认：app 是**浏览器跨源**调 `mcp.vibedollar.net`（页面在 `vibedollar.net`）→ 必带 `Origin`/`Referer`；
MCP 客户端不带。另有历史信号 `source='web'`（只对 `vibe_leads` 生效，见 `_caller_is_web` 注释）。
⚠️ `Origin` **可伪造** —— 这不是安全边界，只是「谁在用」的尽力判定；伪造收益仅是给自己的同一个 key
多拿一份独立 web 读桶。回执 `rate` 里带 `channel`，调用方看的是**自己那一份**。
真源 = `_RATE_BUCKETS_WEB` / `_caller_channel`；守卫 = `tests/test_rate_channel_split.py`。
- 额度是**账号级**（按 api_key），不是订阅级、也不是 IP 级（无鉴权接口才按 email/IP，见 §11.6）。
- 三个桶**各自独立计数**：write 撞限流不影响 read / pipeline（错误体里的 `hint` 就是这么提示的）。

### 11.3 窗口算法：**滑动窗口**（不是固定窗口）

```python
h = _RATE_HIST[(key, bucket)]               # deque[epoch, ...]
while h and now - h[0] > 60: h.popleft()    # 先淘汰窗口外
if len(h) >= limit: raise RateLimited(...)  # 再判定
h.append(now)                               # 通过才占位
```

- 判定依据是**窗口内已发生的调用数**（`len(h)`），所以不会出现固定窗口那种"整点双倍突发"。
- `retry_after_s` = 窗口内**最早**那次调用过期所需秒数，**向上取整 + 至少 1s**，再钳到 `[1, 60]`：
  `int(h[0] + 60 - now) + 1`。客户端拿到 0 会立刻重试再撞一次，所以刻意不返回 0。
- **失败放行（fail-open）**：`_rate_limit` 自身的任何异常都被吞掉（`except Exception: pass`）——
  限流器故障不能阻塞主流程。这是**有意的取舍**，代价是"限流器坏了就完全不限"。
- **惰性清理**：每 600s 一次（`_clean_rate_dicts`），删空 deque / 10 分钟无活动的键 / 过期的档位缓存 —— 防内存无界增长。

### 11.4 超限行为：**纯 JSON** 错误体 + `isError` 按调用方（HTTP 仍 200）

`_VibedollarMCP.call_tool` 捕获异常链里的 `RateLimited`（FastMCP 会包一层 `ToolError`，原异常挂在 `__cause__`），
转成 `_limit_result(...)`：**agent/脚本 → `ToolResult(is_error=True, content=[TextContent(json)])`；
web → `ToolResult(is_error=False, content=同 JSON, structured_content=body)`**（见 §11.4b）。
⚠️ web 路径必须带 `structured_content`：`is_error=False` 时 FastMCP 会按工具 outputSchema 校验，
只给 content 会被拒 —— 线上原始返回就是 `Output validation error: outputSchema defined but no structured output returned`
（本服务 37 个工具 schema 均为 `{"type":"object","additionalProperties":true}`，body 必过；`is_error=True` 跳过校验）。
字段（2026-09-19 G1① 定稿）：

| 字段 | 含义 |
|---|---|
| `ok` | 恒 `false` |
| `code` | 恒 `"rate_limited"` |
| `error` | 人话：`rate limit exceeded (5 req/60s for free tier, write bucket)` |
| `bucket` | `read` / `pipeline` / `write` —— 判断"换个桶 / 换 batch 工具能否继续" |
| `tier` | 实时档位（含 60s 缓存的影响） |
| `limit` | 该桶该档的次数上限 |
| `window_s` | 窗口长度（当前恒 60） |
| `used` | 窗口内已用次数（`used == limit` 时被拒） |
| `retry_after_s` | **还要等几秒**（可直接 sleep 后重试） |
| `hint` | 建议：批量化少占窗 + read/pipeline 是独立桶可继续调 |

【线上实测 2026-09-19 21:2x，free 档测试 key，写桶第 6 次被拒 —— **write ×3 之前的旧值，留作对照**】

```json
{"ok": false, "code": "rate_limited",
 "error": "rate limit exceeded (5 req/60s for free tier, write bucket)",
 "bucket": "write", "tier": "free", "limit": 5, "window_s": 60, "used": 5,
 "retry_after_s": 60,
 "hint": "retry after 60s; 批量化可少占窗 (vibe_keyword_add_batch 一次一批); read/pipeline 是**独立**桶, 可继续调用"}
```

【线上实测 2026-09-2x（write ×3 + 按调用方分语义 上线后），free 档测试 key `vibedollar_cfbd8771…`】

写桶（**agent** 调用，无 `source`）：`vibe_keyword_add_batch` 连发 **16** 次 —— 前 **15** 次
`isError=false`（body `ok:false,"keywords 不能为空"`，即正常业务错误），**第 16 次** `isError=true`：

```json
{"ok": false, "code": "rate_limited",
 "error": "rate limit exceeded (15 req/60s for free tier, write bucket)",
 "bucket": "write", "tier": "free", "limit": 15, "window_s": 60, "used": 15,
 "retry_after_s": 58,
 "hint": "retry after 58s; 批量化可少占窗 (vibe_keyword_add_batch 一次一批); read/pipeline 是**独立**桶, 可继续调用"}
```

**同一次超限、两条调用方**（pipeline 桶用 `vibe_leads(peek=true, subscription_id=…)` 填满额度，只读零计费，各再调一次）。
**线上实测 2026-09-2x（pipeline ×3 上线后，free 档测试 key，`used` 从 1 单调走到 30、第 31 次被拒）**：

| 调用 | MCP 结果层 | body |
|---|---|---|
| agent（不带 `source`） | `isError=true`（result 只有 `content`+`isError`，无 structuredContent） | `{"ok":false,"code":"rate_limited","bucket":"pipeline","tier":"free","limit":30,"window_s":60,"used":30,"retry_after_s":56,"hint":…}`（**实测值**） |
| `source='web'`（app 工作台） | **`isError=false`**（result = `content`+`isError:false`+`structuredContent`） | **与上逐字段相同** |

即：同一份结构化 body，agent 拿到的结果**在 MCP 层就是失败**，app 拿到的是**可解析的非错误结果**
（`site/js/mcp-client.js` 不会 throw）—— 这正是"按调用方分语义"要的效果。

⚠️ 旧版是 FastMCP 默认的 `Error calling tool ...` **不可解析文本** —— 客户端拿不到"等几秒"与"哪个桶"，
只能整体 sleep 60s，看起来就是"随机卡顿"。

### 11.4b 超限响应**按调用方分语义**（2026-09-2x owner 定调）

同一个超限事实，两条调用路径要**不同语义**（真源：`_limit_result` / `_caller_is_web` /
`CallerFailure` / `_WEB_CALLER_TOOLS`，转换点仍唯一 = `_VibedollarMCP.call_tool`）：

| 调用方 | 怎么判 | MCP 结果层 | body | 为什么 |
|---|---|---|---|---|
| `source='web'`（app 工作台） | `vibe_leads` 传 `source='web'` | **`isError=false`**（`unjudged_limit` 走工具内 `return body`；`rate_limited` 走 `is_error=False` 的 ToolResult，JSON 同一份） | 原样保留 | `site/js/app.js:993` 是 `if (!r \|\| !r.ok) return {error}`；且 `site/js/mcp-client.js:151` 在 `result.isError` 时 **throw** —— 置错会让 body（`unjudged_limit` 的**待评分清单**）直接丢失，"交还清单"救回通道失效 |
| 其余（agent / 脚本 / MCP 通用） | 默认 | **`isError=true`** | 原样保留（同样含 code/bucket/retry_after_s/清单） | agent 必须能把"被限流 / 未判定超限只交还清单"当**失败**处理，否则会以为领取成功而继续空跑 |

- **`unjudged_limit`**（body `ok:true` + pending 清单）：web → `return dict`；
  非 web → `raise CallerFailure(body)`，由 `call_tool` 转成 `ToolResult(is_error=True)`。
  **body 一字不改**，所以 agent 解析到的清单与字段与 web 完全一致。
- **`rate_limited`**（body `ok:false` + 结构化字段）：`_rate_limited_result(rl, is_web=...)`。
  web 路径不置 isError → 结构化 body 能到达 app（app 侧由 `mcpCallOnce` 按
  `code=rate_limited` + `retry_after_s` 退避重试一次，见 §11.8-3）；agent 路径置 isError。
  ⚠️ web 路径的 body 仍是 `ok:false`（限流毕竟不是成功）—— "app 保留 ok:true"指的是
  `unjudged_limit` 那条**带清单**的响应，不是这一条。
- **防伪**：只有把 `source` 当"调用方身份"用的工具才认 web
  （白名单 `_WEB_CALLER_TOOLS = {"vibe_leads"}`）—— `vibe_keyword_add(_batch)` 的
  `source` 是 `manual|auto`，传 `source='web'` **不会**被误判成 app。
- **守卫 + 逆测**：`tests/test_rate_limit_caller_semantics_guards.py` 断言
  `_limit_result(body, is_web=True)` 返回**原对象**（不是 ToolResult）、
  非白名单工具 `_caller_is_web` 恒 False、web 路径绝不 `is_error`。

### 11.4c **成功响应也带本桶用量**（2026-09-2x owner 拍板）

背景：调用方此前**只在撞限流时**才知道自己用了多少（§11.8-4 的判伪条件正是"成功响应里没有这个字段"）——
agent 无法在"再评一批"之前判断还剩几个名额，只能撞了再退避。

- **出口唯一**：`_VibedollarMCP.call_tool`（与 `RateLimited` 的转换点是同一个）。**37 个工具一个都没改** ——
  37 个工具、37 个返回点，逐个改必然漏。
- **传值方式**：`_RATE_SINK`（`ContextVar`）在 `call_tool` **调用之前** set 一个空 dict，工具里的
  `_rate_limit()` 命中后**原地 update** 它。为什么不是"回来后读 ContextVar"：FastMCP 可能把同步工具
  丢进线程池、异步工具丢进 Task，两者的 context 都是**拷贝** —— 子 context 里 set 的新值回不到父 context；
  但**拷贝的引用指向同一个 dict**，原地 update 一定可见（唯一跨这两种执行方式都成立的传法）。
- **形状**（顶层一个 `rate` 对象，**不混进 `data`**）：

```json
{"ok": true, "data": {...},
 "rate": {"bucket": "pipeline", "tier": "free", "limit": 30,
          "used": 2, "remaining": 28, "window_s": 60}}
```

| 字段 | 含义 |
|---|---|
| `bucket` / `tier` / `limit` / `window_s` | 与**错误体同名字段同义**（`used == limit` 时**下一次**会被拒） |
| `used` | 窗口内调用数，**含本次**（`used=1` = 这是窗口内第 1 次） |
| `remaining` | `limit - used`；**只对这条调用所在的桶成立** —— 三桶独立，别当成全局余量 |

**线上实测 2026-09-2x（free 档测试 key，`mcp.vibedollar.net`）**：

```json
// ① read 桶未动 (vibe_balance)
{"ok": true, "rate": {"bucket": "read", "tier": "free", "limit": 120, "used": 2, "remaining": 118, "window_s": 60}}
// ② pipeline 桶 ×3 生效 (vibe_leads peek=true 连发)
{"ok": true, "rate": {"bucket": "pipeline", "tier": "free", "limit": 30, "used": 1, "remaining": 29, "window_s": 60}}
// used 随后单调走到 30；第 31 次 → isError=true + code=rate_limited / limit=30 / used=30 / retry_after_s=56
// （错误体里**没有** rate 键 —— 不重复挂）
```

- **一致性**：`content` 文本与 `structured_content` **同时**带 `rate`（app 侧 `site/js/mcp-client.js`
  与 agent 侧各读一种）。形态不符时（返回值非 dict / content 不是单个 text 块）**原样返回、宁可不挂**，
  不让两份数据打架。
- **不改变**：错误体（`rate_limited` / `unjudged_limit` 的字段）**一个字都没动**；`is_error` 语义未动（§11.4b）。
- **消费者**：app 侧栏的"接口余量"格 + 警戒/超限提示（`site/js/app.js`，口径与判伪见 §11.8-4）；
  agent 侧可直接读同一个字段决定"这一批还发不发"。
- **守卫**：`tests/test_rate_usage_success.py`（动态：dict 返回的工具经 FastMCP **全链路** → `used` 递增、
  文本 == `structured_content`、限流路径不重复挂）。

### 11.5 哪些工具落在哪个桶（2026-09-19 逐工具核对）

| 桶 | 工具 |
|---|---|
| `pipeline`（3） | `vibe_leads` · `vibe_submit_score` · `vibe_recover_lead` |
| `write`（13） | `vibe_subscribe` · `vibe_unsubscribe` · `vibe_set_currency` · `vibe_set_notify` · `vibe_mark_leads` · `vibe_score_discuss` · `vibe_keyword_add` · `vibe_keyword_add_batch` · `vibe_keyword_remove` · `vibe_opt_log` · `vibe_sd_update` · `vibe_outreach_sent` · `vibe_outreach_profile` |
| `read`（19） | `vibe_balance` · `vibe_list_subs` · `vibe_delivered` · `vibe_get_delivered` · `vibe_rejected` · `vibe_rejected_body` · `vibe_export_leads` · `vibe_keywords` · `vibe_kw_history` · `vibe_subs` · `vibe_sub_health` · `vibe_supply_status` · `vibe_sub_catalog` · `vibe_sub_search` · `vibe_sub_corpus`(2026-09-21) · `vibe_sub_safety` · `vibe_outreach_advice` · `vibe_pair_exclude`（**仅 `mode=list`**） · `vibe_sub_list_update`（**仅 `mode=list`**） |
| 无鉴权（注册桶，见 §11.6） | `vibe_register` · `vibe_verify` · `vibe_recover_key` · `vibe_recover_verify` |

易错点两个：

1. **`vibe_sub_list_update` 是"双桶"工具**：`mode=list`（纯 SELECT）走 `read`，`replace/add/remove` 走 `write`。
   2026-09-19 刚把 `list` 从 write 挪到 read —— 原先 app「词表 / Sub」tab 每次渲染都吃一个 free 写额度，
   与用户"加词 / 停词"抢同一份额度（2026-09-2x ×3 前是 5/60s，现 15/60s），实测 Sub 表曾因 429 只剩 `Loading…`。
2. **`vibe_keyword_add_batch` 仍在 write 桶**（它确实写库），但它是**一次调用补一批** —— 这是避开 free 写桶的正确姿势（见 §11.7-①）。
3. **`vibe_submit_score` 的批量入参 = 一次调用 1 个 token（2026-09-2x 明确）**：
   它的签名**从 v3.1 起**就是 `scores: list[dict]`，一次可传 N 条（**上限 100**；
   `id` 是权威字段名，`lead_id` 是**兼容别名**），
   而 pipeline 桶**按调用**计数 —— 所以「领 20 条 + 一次评 20 条」= **2 次** pipeline 调用
   （"1 + 20 = 21 次"只在**逐条调用**时成立）。超限返回结构化 `code="batch_too_large"`
   （`max_batch` / `got` / `suggested_calls` / `partial:false`），**整单拒绝**
   （在开库之前 return，不存在部分落库）；单条非法只进 `errors`（带 `index` + `code`），
   不影响其余条目。真源 = `pipeline/score_batch.py`，守卫 = `tests/test_submit_score_batch_guards.py`。

### 11.6 无鉴权接口限流（与账号桶**无关**的独立计数）

`_REG_LIMIT = {"email": 1, "ip": 5, "verify": 5}`，同样是 60s 滑动窗口（`_reg_limit`）：
`vibe_register` 按 **email 1/min** + **IP 5/min**（IP 取 `CF-Connecting-IP`，回落 `X-Forwarded-For` 首段）；验证码校验 5/min。
超限抛 `ValueError("too many requests (N/min) — try later")` —— 这条**没有**结构化错误体（与账号桶不同）。

另有一个与限流无关的并发闸：`_DESC_FETCH_SEM = Semaphore(3)`（订阅描述抓取并发不超过 3，防占池）。

### 11.7 会不会影响使用体验？逐场景分析

#### ① 新建订阅后的配置流程（订阅 → 补词 → 定 sub 清单）

- **现在**：`vibe_subscribe` 的 `setup.next_steps` **只推** `vibe_keyword_add_batch`（一次调用补齐整批），不再推逐词 `vibe_keyword_add`。
  一次新建订阅的写调用 = **3 次**（`vibe_subscribe` + `vibe_keyword_add_batch` + `vibe_sub_list_update`），free 档 15/60s **还剩 12 次余量**。
- **撞不撞**：按推荐路径**不撞**，逐词加**也不撞**了 —— write ×3 后 free 档 15/60s，
  一次加 6 个词（6 次调用）**全部成功**；第 16 次才撞（旧版 5/60s 时第 6 次必撞，已实测复现）。
  万一撞到，用户看到的是**可解析的 JSON 错误体**（不再是一句不可读的报错），按 `retry_after_s` 退避即可自愈。
- **是否可自愈**：**是** —— 错误体自带 `retry_after_s` 与"改用 batch"的 `hint`，且 read/pipeline 桶不受影响。

#### ② agent 循环里批量调用（领取 / 评分）—— 2026-09-2x 改判：**推荐路径不撞**

- 领取走 `pipeline` 桶（free 30 / starter 60 / pro 120 每分钟，2026-09-2x 追加 ×3）。桶**按调用**计数，
  所以吞吐取决于**客户端怎么调**，不取决于桶多大：
  - **推荐路径**（`vibe_leads(limit=N)` 一次领 + **一次** `vibe_submit_score(scores=[N 条])`）
    = **2 次** pipeline 调用 → free 档 30/min 一次能跑 **15 轮（300 条）**，**不撞**。
    对外口径：**free 档批量评分 ≈ 300 条/分钟**（15 轮 × 20 条）。
  - **逐条调用**（每次只传 1 条）= 1 + N 次调用 → 20 条要 21 次 → 30/min 下**窗口内刚好放行一批**
    （21 ≤ 30），稳态 ≈ **20 条/分钟**（受 60s 窗口限制）—— 仍比推荐路径低一个数量级。
    旧口径的"每批必被拒至少一次 / ≈ 9 条/分钟"是 **10/min 时代**的形态，现已不成立。
- **单次上限 100 条**（`pipeline/score_batch.py::MAX_SCORES_PER_CALL_DEFAULT`，env
  `VIBE_MAX_SCORES_PER_CALL` 可覆盖）：与"待评分"清单上限（`WEB_PENDING_CAP = 100`）对齐
  —— 一次调用能把一整捆清完；且 ≥ 任何档位单次领取上限（free 20 / starter 30 / pro 50）
  → "领一批 → 一次回传"**永不触顶**。
- **超限会怎样**：**整单拒绝**（在开库/写库之前 return，**一条都不写**），返回结构化
  `{"ok":false,"code":"batch_too_large","max_batch":100,"got":137,"suggested_calls":2,
    "partial":false,"bucket":"pipeline","bucket_note":…,"hint":…}`
  —— 注意这次调用**仍然**吃掉 1 个 pipeline token（限流在进工具时就已计数）。
- **单条非法会怎样**：只让**那一条**进 `errors`（带 `index` 0 基位置 + `code` + `err`），
  其余条目**照常落库** —— 部分成功是**逐条**粒度。`code` 值域：`bad_item` / `bad_id` /
  `bad_verdict` / `not_yours` / `not_claimed` / `already_scored` / `expired` /
  `closed` / `internal`。客户端按 `index`/`id` 挑出坏条目单独重发，**不要**因为
  `errors` 非空就当整批失败。
- **是否可自愈**：**是** —— 走推荐路径基本不会撞；万一撞了，错误体自带 `retry_after_s`。

#### ③ app 端交互（点 tab 重拉 / 加词删词 / Sub 清单读取）

- **读路径**（Sub 清单 `mode=list`、`vibe_keywords`、`vibe_list_subs`、库存类）现在全落 `read` 桶 = **free 120/min**，
  正常点 tab 重拉（每次 1~3 个调用）**远够**。今天刚把 `mode=list` 从 write 挪到 read 正是为这个。
- **写路径**（`vibe_keyword_add` / `vibe_keyword_remove`）走 write 桶 free **15/min**（2026-09-2x ×3）：
  连续手工加删超过 15 次/分钟才会撞（旧版 5/min）。**用户看到**：操作报错（结构化 JSON，`bucket:"write"`）。
- **是否可自愈**：读路径**不会撞**；写路径现在**服务端不置 isError + 客户端按 body 退避**双保险 ——
  `site/js/app.js::mcpCallOnce` 已按 `code=rate_limited` + `retry_after_s` **原样重试一次**
  （2026-09-2x 补，见 §11.8-③）。

#### ④ 多标签页 / 多 agent 并发

- 额度是**账号级**、不是会话级 → 同一账号开 3 个标签页、或一个账号跑 2 个 agent，**共用同一份 15/30/60（write）与 30/60/120（pipeline）**。
  三条独立流各点一次 tab = 3 次 read（read 桶 120 够用）；但两条 agent 循环**并发评分**时，pipeline 桶会更快耗尽。
- **撞了看到什么**：谁先到第 N 次谁被拒（先到先得，无优先级），错误体里 `used == limit`、`retry_after_s` 是最早腾位的秒数。
- **是否可自愈**：**是**，但**无法区分"是我自己挤自己"还是"被别人挤"** —— 错误体里没有"同账号其它会话"的信息。

### 11.8 建议（每条都可判伪）

1. **free 档 write 桶是否该提高？** —— **已采纳（2026-09-2x）：一律 ×3 → 15/30/60**；
   **同一轮 owner 追加：pipeline 桶同幅 ×3 → 30/60/120**（见 §11.2 / §11.8-5）。
   （原建议是"提到 10 与 starter 对齐"；owner 拍的是三档统一 ×3，starter/pro 同比放大，保持档位梯度）。
   判伪：free 账号逐词 `vibe_keyword_add` 连发 6 次 —— 改前第 6 次必被拒，改后 6 次全过、第 16 次才拒；
   同时 **read 桶**额度**不受影响**（三桶独立，可当场对照）；pipeline 桶的判伪见 §11.8-5 末条。
2. **是否该给批量工具独立桶？** —— **暂不建议新增桶**（会把"写"的成本拆散、更难解释）。
   **替代做法**：让 `vibe_keyword_add_batch` 对 write 桶**只计 1 次**（"一次批量 = 一次写"），与产品语义一致。
   判伪：同一分钟内先调 batch（1 批 50 词）再调单写 —— batch 免计时第 6 次才被拒；batch 计 1 时第 5 次就被拒（`used` 字段直接可读）。
3. **客户端如何退避？** —— 要求所有客户端：收到超限 body（`code == "rate_limited"`）时，
   `sleep(retry_after_s)` 后**原样重试一次**（指数退避只在连续第 2 次失败后叠加）。
   **已做（2026-09-2x）**：`site/js/app.js::mcpCallOnce` 在 `res.ok===false && res.code==='rate_limited'`
   时按 `retry_after_s`（钳到 ≤60s）sleep 后递归重试一次。原来只有"异常文本含 rate limit exceeded"
   才重试，而 web 路径现在**不再抛异常**（isError=false，见 §11.4b），所以必须补这条 body 判定，
   否则会丢掉原有的单次退避。
   判伪：静态断言 `mcpCallOnce` 里有 `res.code === 'rate_limited'` 与 `retry_after_s` 的重试分支；
   `claimBatch` 仍是 `if (!r || !r.ok) return {error}`（它不该自己重试 —— 重试在更下层）。
4. **app 是否该在接近上限时提示？** —— **闸门侧已先做了**（`unjudged_level ∈ {ok,warn,blocked}` + `unjudged_remaining`，见 §6.3）；
   限流侧的**前半已做（2026-09-2x owner 拍板）**：**成功响应顶层带 `rate` 对象**（§11.4c）。
   **后半也已做（2026-09-2x owner 拍板「读 `rate.remaining` 做 UI 提示」）** —— app 侧全部落在
   `site/js/app.js`，**服务端一行都没改**：
   - **侧栏多一格"接口余量"**：显示**最快会挡住你**的那个桶（余量比例最小；并列按 pipeline→write→read），
     值为"剩余/上限"；悬停列出三桶完整余量 + 一句口径说明。**这是服务端真值，不是客户端估算**
     （客户端自己的 `Q_SCORE_CAP` 是另一件事：那是"给同账号的 agent 留位"的自我节流）。
   - **警戒线**：余量 ≤ `max(2, ceil(limit×20%))`（15→3 / 30→6 / 60→12 / 120→24）→ 数字转 warn 色。
     用「比例 + 下限」双条件，是为了小额度档位不被天天误报。
   - **提示一次，不刷屏**：每个桶只在**首次**进入警戒区弹一条 warn toast（8s 自动收，不是 err 的常驻），
     回到安全区后复位；撞限流那条带 **30s 冷却** —— 因为 `mcpCallOnce` 的自动退避**曾经是静默的**
     （用户只看到"点了没反应"），现在明确说"已达 X 调用上限，N 秒后自动重试一次"。
   - **不假装实时**：读数只在它那个 60s 窗口内有意义 → **TTL 90s**（1.5 窗口），过期读数不参与显示、
     不进悬停清单，靠 30s 心跳自己变回 `–`（否则用户会盯着几分钟前的旧数字当"实时值"）。
   - 守卫 = `tests/test_app_rate_hint.py`（44 项静态：数据源 / 显示 / 判级 / 不刷屏 / i18n / TTL / 样式 / 服务端口径）；
     另有**真浏览器**验证（Playwright：真站点 + MCP 打桩）三组用例全过，截图 `docs/reports/rate-hint-{live,warn,blocked}.png`。
   判伪：把免费档写桶用到警戒线以下 → 侧栏该格变 warn 色并弹**一次**提示；此后 90s 不做任何调用 →
   该格自己变回 `–`（而不是继续显示旧数字）。
5. **free 档 pipeline 桶与"领一批 20 条"不匹配** —— **已解（2026-09-2x owner 选 (b)）**。
   原文（保留作对照）："一个'领 20 条、领完逐条评分'的 free 档 agent 每轮要 1 + 20 = 21 次
   pipeline 调用，窗口只给 10 → 每批必被拒至少一次，有效评分吞吐 ≈ 9 条/分钟。"
   **裁定 (b)：给 `vibe_submit_score` 批量入参** —— **不动任何桶额度**。
   - **诚实事实（先说清，别读成"新加了一个本来没有的功能"）**：
     `vibe_submit_score` **从 v3.1 起签名就是 `scores: list[dict]`，一次传 N 条一直支持**；
     app 端（`site/js/app.js::pendSubmitClick`）也一直是一次调用回传整批。所以
     "1 条 1 次调用"**不是服务端缺能力，而是 agent 客户端用法** —— 旧文档没把批量写成
     推荐路径，LLM 客户端就逐条调了。这也是"每批必被拒一次"真正的来源：**逐条调用才会发生**。
   - **本轮的真正交付（补的是"缺的那三件事"）**：
     ① 明确**单次上限 100 条** + 结构化超限错误 `batch_too_large`（**整单拒绝**，不部分落库）；
     ② **逐条归因** `errors[{index, id, code, err}]`（不吞错，一条坏不拖垮整批）；
     ③ **显式契约**：一次调用 = **1 个 pipeline token**（与条数无关），响应带
        `batch:{submitted, calls:1, bucket_tokens:1}` 回执。
     真源 = `vibedollar_v2/pipeline/score_batch.py`（纯模块）+
     `tests/test_submit_score_batch_guards.py`（守卫 + 逆测）。
   - **新口径（可判伪）**：free 档「领 20 条 + 一次评 20 条」= **2 次** pipeline 调用 →
     30/min（2026-09-2x 追加 ×3，见 §11.2）可跑 **15 轮 = 300 条/分钟**；
     旧的"≈ 9 条/分钟"**只在逐条调用时**成立。
   - **(a) 后来也做了（2026-09-2x owner 拍板）**：本条原文写"(a) pipeline 桶 ×3 **不需要了** ——
     桶额度从来不是瓶颈"。这条判断在批量路径上线后**仍被 owner 推翻**：批量解掉的是"逐条调用"那层浪费，
     但 free 档一次窗口只放 **5 个"领取 + 回传"对** —— 桶本身仍是主路径上的紧箍，故与 write 同幅 ×3。
     这是**口径变更**（不是 bug 修复），两侧数字已同步（§11.2 表 + 代码常量 + 文档 5 面 + 公开定价页），
     守卫见 §11.2 末。
   - **判伪**：free 档同一窗口内 `vibe_leads(limit=20)` + `vibe_submit_score(scores=20 条)`
     —— 桶内只占 **2** 个位（成功响应的 `rate.used == 2`，见 §11.4c），第 3 次 pipeline 调用仍放行；
     连发 **30** 次 `vibe_leads(peek=true)`（只读零计费）全过、**第 31 次**被拒且
     `limit=30, used=30` —— **线上实测**（free 档测试 key），见 §11.4 的两条调用方对照表。
     传 20 条时 `errors=[]`、`delivered_log` 新增行数 = 20 条里 relevant 的条数。

### 11.9 已知局限（按代码事实，不推测）

- **单进程内存**：`_RATE_HIST` 是进程内 dict。多 worker（gunicorn `-w N`）时**有效额度约等于 N × 表值**，各 worker 互不知情。
  当前 `mcp-server.service` 的 `ExecStart` 是单进程（无 `-w`）→ 表值即真值；一旦扩多 worker，§11.2 的数字都要乘 worker 数。
- **多实例 / 横向扩容**同理（架构 N2 规划的 Redis 共享计数**未实现**）。
- **限流器故障 fail-open**（§11.3）：取舍而非 bug，但意味着"限流是否生效"不能用"错误率"来观测。
- **无鉴权桶与账号桶不可互推**：`vibe_register` 的 email/IP 限流是独立实现，错误体也不结构化。



