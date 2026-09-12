# vibedollar PG 表结构 + 字段注释 + 生产者/消费者（2026-09-12 快照）

> 权威来源：**线上 PostgreSQL `vibedollar` 库的 information_schema**（不是代码里的建表语句 ——
> 生产库经历过迁移/手工加列，代码不一定完整反映现状）。
> 逐表生成脚本：`scripts/schema_audit/dump_schema.py`（只读）；表→写入者/读取者 自动映射：
> `scripts/schema_audit/schema_map.py` → `_tools/schema_map.md`。
> **快照时间**：2026-09-12 21:0x（业务机 43.160.214.151）。

## 0. 口径与复算

| 项 | 口径 |
|---|---|
| 表数 | **76**（其中真实业务表 47、备份/影子表 29 —— 见 §4） |
| 行数 | `pg_class.reltuples` **估计值**（`-1` = 从未 ANALYZE，通常是空表或新建表）；关键表另有今天实测的精确值 |
| 体积 | `pg_total_relation_size`（含索引） |
| 生产者 | 代码里对该表出现 `INSERT / UPDATE / DELETE / CREATE / ALTER` 的文件 + 所在函数 |
| 消费者 | 代码里 `FROM / JOIN` 该表的文件 + 所在函数 |
| 扫描范围 | 仓库内 `*.py` / `*.sh`，排除 `_tools/ backup/ docs/ site/ knowledge/ .workbuddy/`；**测试文件单独标注** `tests/` |
| 已知盲区 | ① 动态拼表名（f-string）扫不到；② 只读视图/手工 SQL（psql 直连）扫不到；③ `_srv_mcp.py`（仓库根）是**已停用的旧副本**，出现即标 legacy |

复算命令（业务机拉结构 + 本地出映射；`_tools/schema_dump.json` 只是中转文件，可随时重生成）：
```sh
# 业务机 (只读)
cd /opt/vibedollar && set -a && . ./.env && set +a && export VIBEDOLLAR_DB_MODE=postgres
/opt/vibedollar/venv/bin/python scripts/schema_audit/dump_schema.py > /tmp/schema_dump.json
# 本地 (把 /tmp/schema_dump.json 取回 _tools/ 后)
python scripts/schema_audit/schema_map.py            # → _tools/schema_map.md (表→生产/消费)
python scripts/schema_audit/schema_health.py         # → 死表/只写不读
python scripts/schema_audit/cleanup_size.py          # → 可清理表体积
python scripts/schema_audit/append_field_appendix.py # → 刷新 §7 全字段清单 (幂等)
python scripts/schema_audit/doc_coverage_check.py    # → 校验 76 表无遗漏
```

## 1. 全景：一条数据从 Reddit 到客户手里的五层

```
                    ┌─────────────────────────── 采集层 (语料) ───────────────────────────┐
  Arctic Shift API → sub_pull_state(水位/间隔)   sub_pull_request(批量请求队列)  sub_monitor(sub 生命周期)
                     ↓ upsert_posts
                    post_store ──tsv/GIN──→ post_driven_match / fts_match ─┐
                    comment_store ─tsv/GIN─→ product_match._match_comments ┤
                     ↑ comment_fetch_log(评论去重水位)                      │
                    source_health / source_circuit / scored_posts(去重打分) │
                    sub_catalog(全量 sub 注册表) / sub_reserve(保留档)      │
                    └───────────────────────────────────────────────────────┘
                                             ↓ 命中产品词 → 打分
                    ┌────────────────────────── 生成层 (候选) ─────────────────────────┐
  vibe_subscribe → products + product_subs(订阅) → word_initializer/product_keywords(专属词表)
                     ↑ word_queue(全局词池 ref_count) ↑ industries/industry_keywords(行业词)
                     ↓ product_match.run_product_pipeline(零 LLM 规则打分)
                    lead_pool(status=new, 含 body 副本)  ← 领取(vibe_leads) → status=sent, claimed_by
                    └──────────────────────────────────────────────────────────────────┘
                                             ↓ 人工/agent 判定 (vibe_submit_score)
                    ┌────────────────────────── 交付层 (客户资产) ───────────────────────┐
                    lead_pool.status=delivered/rejected + scoring_feedback(判定留痕)
                    delivered_log(交付台账: body 快照 + post_id + outcome + 回访计数)
                     → app「相关线索」/ CSVMCP 导出(vibe_export_leads) / 健康度(vibe_sub_health)
                    └──────────────────────────────────────────────────────────────────┘
                                             ↓ 反馈闭环
                    ┌────────────────────────── 优化层 ─────────────────────────────────┐
                    scoring_feedback → consume_feedback(词降权/退役) → product_keywords/word_queue
                    kw_feedback / sub_feedback(词与 sub 表现) → optimizer(换词/换 sub) → analyze_log
                    feedback_trust(用户可信度) / eval_pool(评估集) / notification_log(周报)
                    └──────────────────────────────────────────────────────────────────┘
                    ┌────────────────────────── 账号·计费·运维 ─────────────────────────┐
                    api_keys(账号+tier+钱包) subscriptions(计费周期) credit_logs(入账) usage_log(领取出账)
                    verification_codes/email_verifications(注册找回码) mcp_usage/llm_usage/run_log(用量与运行)
                    营销侧: startup_pipeline/outreach_queue/outreach_log/inbound_mail
                    └──────────────────────────────────────────────────────────────────┘
```

**按域的表清单**（★ = 核心表，详细注释在 §3；其余为支撑/遗留）：

| 域 | 表 |
|---|---|
| 账号与计费 | ★`api_keys` ★`subscriptions` ★`credit_logs` ★`usage_log` `mcp_usage` `llm_usage` `verification_codes` `email_verifications` |
| 订阅与词表 | ★`products` ★`product_subs` ★`product_keywords` ★`word_queue` `industries` `industry_keywords` `product_industries` `product_sub_list` `kw_feedback` `sub_feedback` `feedback_trust` |
| 采集与语料 | ★`post_store` ★`comment_store` ★`sub_catalog` ★`sub_reserve` ★`sub_pull_state` `sub_pull_request` `sub_monitor` `sub_discovery_log` `comment_fetch_log` `source_health` `source_circuit` `scored_posts` `pd_cursor` |
| 候选与交付 | ★`lead_pool` ★`delivered_log` ★`scoring_feedback` |
| 优化与通知 | `optimize_log` `optimize_events` `sub_optimize_log` `notification_log` `run_log` `eval_pool` `distilled_rules` `expansion_feedback` `recall_trace` |
| 营销 | `startup_pipeline` `outreach_queue` `outreach_log` `inbound_mail` |
| 其他/遗留 | `job_queue` `keyword_monitor` `search_cache` `supply_demand_cache` `kw_backup` + 备份表 + FTS 影子表（§4） |

## 2. 公共字段字典（同名即同义，后面各表不再重复解释）

| 字段 | 含义 |
|---|---|
| `id` | 自增主键（各表独立序列；**跨表不可混用** —— 2026-09-12 的"弹窗正文空"事故就是 `lead_pool.id` 与 `delivered_log.id` 混用） |
| `api_key` | 账号标识（`vibedollar_<32hex>`），`api_keys.api_key` 为唯一真源；其他表里是外键语义但**无 FK 约束** |
| `sub_id` | **app 语义的"订阅"** = 用户建的一个产品监控（= `product_subs.id`），不是 `subscriptions`（计费行） |
| `sub` | Reddit 版块名（不带 `r/` 前缀），如 `SaaS`、`ChatGPTCoding` |
| `url` / `url_hash` | 帖子/评论原链接 / 其 `md5(url)`；**索引与关联走 `url_hash`**（url 全文索引 2026-09-11 已换 hash，见 C5） |
| `post_id` | Reddit 帖子 base36 id（如 `1vpv8tf`）；从 url 抽 `/comments/([A-Za-z0-9]+)`；**`post_store`/`comment_store` 的稳定键**（它们没有 `url_hash`） |
| `kw` | 关键词（产品词表里的词） |
| `kw_type` | 线索类型：`tail`(长尾需求) / `competitor`(竞品对比) / `comment`(评论线索) / `entity`(实体词) / `industry`(行业词) |
| `status` | 状态机（各表取值不同，见各表；`lead_pool` 为 `new→sent→delivered/rejected/expired/closed`） |
| `score` | 分数：`lead_pool.score` = 入池打分；`post_store.score` = Reddit 赞数；`scoring_feedback.user_score` = 人工分 |
| `reason` | 打分理由/判定依据（自然语言，人工判定 300→800 字符截断） |
| `body` | 正文：`post_store` 原帖、`comment_store` 评论、`lead_pool` 候选正文副本（≤40,000，2026-09-12 起 `delivered_log.body` 是**交付快照**） |
| `title` | 标题 |
| `created_at` / `ts` / `scored_at` / `judged_ts` | 写入时间（字符串 `YYYY-MM-DD HH:MM:SS`，非 timestamp 类型） |
| `fetched_at` / `matched_at` | 采集时间 / 匹配打分时间（用于水位去重） |
| `status='active'` | 在册/可用（`api_keys` 为账号有效；`sub_monitor` 为在采） |
| `attempts` / `max_attempts` / `next_run_at` / `last_error` | 队列退避三件套（`word_queue`、`job_queue`） |

---

## 3. 逐表详解

### 3.1 账号与计费域

#### ★ `api_keys` — 账号主表（唯一真源）
约 **34** 行 / 88 kB · 主键 `api_key`；唯一 `email`
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `api_key` | text | — | 账号 ID（`vibedollar_`+32hex），全库所有 `api_key` 列的根 |
| `email` | text | — | 注册邮箱（唯一；注册/找回发码用） |
| `credit_usd` | double | — | 美元钱包余额（**Creem/美元结算**用；与 `credit_cny` 分币种并存，2026-09-11 拆分） |
| `credit_cny` | double | 0 | 人民币钱包余额（微信结算用） |
| `billing_currency` | text | '' | 结算币种（`usd`/`cny`）—— 决定 app 侧栏显示哪个钱包 |
| `tier` | text | — | 档位 `free` / `starter` / `pro`（决定配额、限流桶、订阅数上限） |
| `status` | text | — | `active` = 可用；其它（如 `banned`）拒绝鉴权 |
| `account_kind` | text | 'customer' | 账号性质（`customer` / `test` / `marketing` 等；测试与营销账号隔离） |
| `is_marketing` | integer | 0 | 营销账号标记：**1 = 评分不写 `delivered_log`**（北极星指标隔离，2026-08-24） |
| `notify_leads` | integer | 1 | 是否接收"新线索"邮件通知（`vibe_set_notify`） |
| `last_active_at` | text | '' | 最近一次调用时间（鉴权/评分处顺带更新；用于活跃度统计） |
| `created_at` | text | — | 注册时间 |

- **生产者**：`vibedollar_v2/mcp_server.py::_init_db, vibe_register/verify/recover_key, vibe_leads, vibe_subscribe, vibe_submit_score, vibe_set_notify, vibe_set_currency`；`internal_api.py::add_credit, set_tier`（充值/改档）；`scripts/reconcile_creem.py`（对账降级）；`scripts/migrate_wallet_split.py`、`scripts/backfill_account_kind.py`（一次性迁移）
- **消费者**：`mcp_server.py::_rate_limit(Tier), vibe_balance, vibe_leads, vibe_list_subs`；`pipeline/commitment_guard.py`、`pipeline/optimizer.py`（配额与承诺）；`pipeline/sub_pull.py`（承诺映射）；`scripts/ops*`（巡检）；app 通过 `vibe_balance` 展示
- 生命周期：永久；`credit_*` 只由充值/对账改动（**不随领取实时扣**，2026-09-10 计费定稿）

#### ★ `subscriptions` — 计费订阅行（**≠ app 里的"订阅"**）
约 **1** 行 / 16 kB · 唯一 `(provider, provider_sub_id)`（见 `credit_logs` 侧）；无主键约束定义
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` | integer | — | 计费订阅 id（**不要**与 `sub_id`/`product_subs.id` 混用） |
| `api_key` | text | — | 归属账号 |
| `tier` | text | — | 该计费周期对应的档位 |
| `status` | text | — | `active` / 过期等（`reconcile_creem.py` 负责降级） |
| `provider` | text | — | 支付渠道（`creem` / `manual` / `wechat`…） |
| `provider_sub_id` | text | — | 渠道侧订阅 ID（对账幂等键） |
| `current_period_start` / `current_period_end` | text | — | 当前计费周期起止（到期判定用） |
| `plan_price_usd` | double | — | 该订阅价格（对账/报表） |
| `created_at` | text | — | 建立时间 |

- **生产者**：`creem_payment/webhook_service.py`+`subscriptions_store.py::mark_status`（支付回调）；`internal_api.py::set_tier`；`scripts/reconcile_creem.py`（对账）；`scripts/sub_operator.py`（营销侧订阅）；`scripts/casebase_launcher.py`、`scripts/sub_selector.py`（营销自助）
- **消费者**：`mcp_server.py::_settlement_currency`（决定结算币种）；`reconcile_creem.py`（找过期）；`scripts/ops_server.py`（运营总览）
- 注意：**这张表当前只有 1 行**（一个 active 计费行）→ 真实客户侧"订阅"都在 `product_subs`；命名容易误导

#### ★ `credit_logs` — 入账流水
约 **6** 行 / 32 kB · 唯一 `(provider, provider_sub_id)`（幂等）
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` / `api_key` | int/text | — | 流水号 / 账号 |
| `amount_usd` / `amount_cny` | double | 0 | 入账金额（按币种各记一列） |
| `currency` | text | 'usd' | 币种（2026-09-11 拆钱包时加） |
| `provider` / `provider_sub_id` | text | — | 渠道与渠道单号（**唯一键 = 防重复入账**） |
| `credit_type` | text | — | 入账类型（充值/赠送/welcome credit 等） |
| `ts` | text | — | 入账时间 |

- **生产者**：`internal_api.py::add_credit`（内部充值 API）；`mcp_server.py::vibe_leads`（领取扣费写流水，2026-09-10 定稿：计费点在**首次领取**）
- **消费者**：`ops_check.py`、`scripts/overage_e2e_test.py`（对账/超量测试）

#### ★ `usage_log` — 用量流水（领取计费）
约 **506** 行 / 104 kB
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` / `api_key` / `ts` | — | — | 流水号 / 账号 / 时间 |
| `tool` | text | — | 触发工具（目前口径=`vibe_leads`） |
| `leads_used` | integer | — | 本次领取条数（**月配额的口径来源**：`SUM(leads_used)`） |
| `cost_usd` | double | — | 对应金额（报表用） |

- **生产者**：`mcp_server.py::vibe_leads`
- **消费者**：`mcp_server.py::vibe_balance/vibe_leads/vibe_sub_health`（配额余量）；`tests/test_pending_model.py`（验收"首领即计费/另一端领回不计费"）

#### `mcp_usage` — MCP 调用计数（按小时聚合）
约 **1219** 行 / 224 kB · 主键 `(ts_hour, tool)`
| 字段 | 含义 |
|---|---|
| `ts_hour` | 小时桶（`YYYY-MM-DD HH`） |
| `tool` | 工具名（如 `vibe_leads`） |
| `req_count` | 该小时调用次数 |

- 生产者：`mcp_server.py::_count_usage`（每次工具调用累加）
- 消费者：`scripts/ops/ops_check.py`（用量巡检）

#### `llm_usage` — LLM 调用用量
约 **68,799** 行 / 8.6 MB
| 字段 | 含义 |
|---|---|
| `ts` / `model` / `caller` | 时间 / 模型名 / 调用方（模块名） |
| `prompt_tokens` / `completion_tokens` | 输入/输出 token |
| `cache_hit_tokens` / `cache_miss_tokens` | 缓存命中/未命中 token（成本核算） |
| `ok` / `err` / `err_ms` | 成功标记 / 错误信息 / 耗时 |

- 生产者：`pipeline/llm.py::_record_usage`
- 消费者：`pipeline/llm.py::llm_usage_summary`、`scripts/ops*`（成本巡检）
- 注意：服务端 2026-09-05 起"去 LLM"（P3），新写入会很少；历史行保留

#### `verification_codes` / `email_verifications` — 注册/找回验证码
约 0 行 / 32 kB（`-1` 估计=未 ANALYZE）· 主键 `email`
| 字段 | 含义 |
|---|---|
| `email` | 目标邮箱 |
| `code` | 6 位验证码 |
| `created_at` / `verified` | 生成时间 / 是否已验证 |
| `attempts`(email_verifications 为 `fail_count`) | 失败次数（防爆破） |
| `locked_until` | 锁定到期时间（超限锁定） |

- 生产者：`mcp_server.py::vibe_register/vibe_verify/vibe_recover_key/vibe_recover_verify`
- 消费者：同上（校验码）；`scripts/ops/health_probe.py`（巡检）
- 生命周期：一次性短周期数据，验证通过后即失效（无清理任务，行数本就很低）

### 3.2 订阅与词表域（"用户要什么"）

#### ★ `products` — 产品实体（去重表）
约 **217** 行 / 152 kB · 主键 `product_id`；唯一 `name`
| 字段 | 含义 |
|---|---|
| `product_id` | 产品 id（`product_subs.product_id`、`product_keywords.product_id`、`product_industries.product_id` 都指向它） |
| `name` | 产品名（用户订阅时写的 product 字符串，唯一 → 同一产品多账号共享词表/语料） |
| `created_at` | 建立时间 |

- **生产者**：`pipeline/post_store.py::ensure_product`（订阅时 upsert）；`mcp_server.py::vibe_subscribe`
- **消费者**：`product_match.py`（打分与入池）、`post_driven_match.py`、`word_pool/word_initializer`、`scripts/industry/map_products.py`
- 设计要点:**按产品名去重** → 同产品多客户共享采集与词表（成本摊薄）；副作用是"产品名写得太泛/太像"会互相污染

#### ★ `product_subs` — 用户订阅（app 里的"订阅"，`sub_id` 就是本表 id）
约 **235** 行 / 400 kB · 唯一 `(api_key, product)`
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` | integer | — | **`sub_id`**（`lead_pool.sub_id`、`delivered_log.sub_id`、`word_queue` 引用链都指它） |
| `api_key` | text | — | 归属账号 |
| `product` | text | — | 产品描述原文（用户输入；入库时做过长度校验：中文≥20 字或英文≥20 词） |
| `product_en` | text | '' | 官网抓到的英文简介（`desc_fetch.py`；打分上下文用） |
| `sd_json` | text | '' | 供需分析结构（四段：需求/供给/缺口/建议；`vibe_sd_edit` 可手改；LLM 生成已停用，旧值保留） |
| `product_id` | integer | 0 | → `products.product_id`（去重后的产品实体） |
| `domain` | text | '' | 产品官网域名（desc 抓取入口） |
| `track_type` | text | 'outreach' | 监控类型（外联/评论投放等） |
| `enable_competitor_kw` | integer | 1 | 是否生成竞品对比词（"X alternative" 类） |
| `signal_min_weight` | integer | 25 | 信号门槛（0=不过滤；20=含求建议；越高越严）—— `product_match._signal_min_weight` |
| `status` | text | — | `active` / 停用（退订写这里） |
| `total_leads` | integer | — | 累计入池线索数（`sync_total_leads` 维护，展示用） |
| `last_run_at` / `last_run_n` | text/int | — | 最近一次跑管线时间 / 本次产出数 |
| `created_at` | text | — | 订阅时间 |

- **生产者**：`mcp_server.py::vibe_subscribe`（创建）、`vibe_unsubscribe`（停用）、`_upd`；`pipeline/desc_fetch.py`（product_en/sd_json）；`v3_scheduler.py::run_pipelines`（last_run_*）；`pipeline/product_match.py::sync_total_leads`
- **消费者**：`product_match.py`（打分主链）、`pipeline/optimizer.py`/`commitment_guard.py`（承诺与配额）、`post_store.py::reserve_sync`（决定采哪些 sub）、`mcp_server.py::vibe_leads/vibe_keywords/vibe_list_subs`
- 生命周期：用户退订 → `status` 变更（行保留，交付历史仍可查）

#### ★ `product_keywords` — 专属词表（每个订阅一份）
约 **12,347** 行 / 3.1 MB · 主键 `(product_id, kw)`
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `product_id` / `kw` | — | — | 复合主键：哪个产品的哪个词 |
| `status` | text | — | `active`(在用) / `removed`(退役) / `monitor`(观察) |
| `kw_type` | text | 'tail' | 词类型：`tail`/`competitor`/`comment`/`entity`/`industry` |
| `source` | text | 'auto' | 来源：`auto`(LLM/规则生成) / `agent`(用户加词) / `industry`(行业词) |
| `query_count` | integer | — | 该词被搜过的次数 |
| `hit_count` | integer | — | 命中次数（帖/评论） |
| `n_pooled` | integer | — | 命中后真正入池的条数（质量口径） |
| `avg_score` | integer | — | 入池平均分（**降权/退役判据**，深负 → 退役） |
| `last_observed` | text | — | 最近一次观测时间 |
| `created_at` / `removed_at` | text | — | 加入 / 退役时间 |

- **生产者**：`word_pool.py::add_kw/remove_kw`（加词/退词，联动 `word_queue.ref_count`）；`mcp_server.py::vibe_keyword_add/_batch/vibe_keyword_remove`；`word_optimizer.py::consume_feedback/retire_sick_words/retire_zero_hit`（自动退役）；`feedback.py::record_kw/decide_kw`；`v3_scheduler.py::run_daily`
- **消费者**：`product_match.py::run_product_pipeline`（**搜索执行者**：拿 active 词去匹配语料）；`word_pool.py::get_product_kws/sync_ref_counts`；`mcp_server.py::vibe_keywords`（app 词管理页）；`scripts/site_kw_optimizer.py`、`scripts/mkt_keyword_seed.py`
- 生命周期：`active → monitor → removed`（`retire_*` 每日跑）；`removed` 行保留作审计

#### ★ `word_queue` — 全局词池调度（`ref_count` = 被几个订阅引用）
约 **10,570** 行 / 2.9 MB · 主键 `kw`
| 字段 | 含义 |
|---|---|
| `kw` | 词 |
| `ref_count` | 引用该词的活跃订阅数（**=0 即退队**，不再排期搜索） |
| `status` | `pending` / `done` / `failed` |
| `attempts` / `max_attempts` | 尝试次数 / 上限（4） |
| `next_run_at` | 下次可跑时间（退避） |
| `last_error` | 最近错误 |
| `last_searched_date` | 最近搜索日期（**当日去重**：同一天不重复搜） |
| `created_at` | 加入时间 |

- **生产者**：`word_pool.py::add_kw/remove_kw/sync_ref_counts`（引用数一致性由 `sync_ref_counts()` 全量重算防漂移）；`mcp_server.py::vibe_keyword_add*`；`scripts/industry/words_to_pool.py`
- **消费者**：`v3_scheduler.py::run_daily`（排期搜索）；`word_pool.py`；`scripts/ops*` 巡检
- 注意：**V2 时代的独立排期已停用**（2026-09-09 起 `v3_scheduler` 不再按队列搜词），表保留是因为 `ref_count` 仍是"词还有没有人用"的权威口径

#### `industries` / `industry_keywords` / `product_industries` — 行业词与产品行业映射
`industries` 约 **52** 行（主键 `industry_id`，唯一 `name`）｜`industry_keywords` 约 **2,988** 行（主键 `(industry_id, kw)`）｜`product_industries` 约 **261** 行（主键 `(product_id, industry_id)`）
| 表.字段 | 含义 |
|---|---|
| `industries.name` / `created_at` | 行业名（如 "SaaS"/"宠物服务"） / 建立时间 |
| `industry_keywords.kw` / `source` | 行业词 / 来源（LLM 生成或人工） |
| `industry_keywords.hit_count` / `status` | 命中数 / `active`/`retired`（低效词由 `retire_ineffective` 退役） |
| `product_industries` | 产品 ↔ 行业 多对多（决定用哪些行业词扩词） |

- **生产者**：`scripts/industry/seed_words.py`、`optimize_industry_words.py`、`map_products.py`、`words_to_pool.py`；`pipeline/word_optimizer.py::consume_feedback`
- **消费者**：`post_driven_match.py::_match_batch`（行业词驱动匹配）；`word_initializer`（扩词）；`scripts/ops*`

#### `product_sub_list` — 产品要盯的 subreddit 名单
约 **1,000** 行 / 200 kB · 主键 `(sub_id, sub)`
| 字段 | 含义 |
|---|---|
| `sub_id` | 归属订阅（`product_subs.id`） |
| `sub` | 版块名 |
| `added_at` / `source` | 加入时间 / 来源（`auto` 发现 / `manual` 手填 / `industry`） |

- **生产者**：`mcp_server.py::vibe_sub_list_update`（app 里增删）；`scripts/backfill_sub_list.py`
- **消费者**：`post_store.py::reserve_sync`（决定采集范围）；`sub_pull.py::account_daily_ingest`（按 this 名单拉）；`shallow_pool_sweep.py`
- 生命周期：退订/换 sub 时删除或替换（`sub_operator.py` 换血链）

#### `kw_feedback` — 词级效果汇总
约 **6,711** 行 / 1.5 MB · 主键 `kw`
| 字段 | 含义 |
|---|---|
| `kw` / `angle` | 词 / 角度（竞品/痛点/求推荐…） |
| `query_count` / `hit_count` | 搜索次数 / 命中数 |
| `avg_score` | 平均分（好坏判据） |
| `n_candidates` / `n_pooled` | 候选数 / 入池数 |
| `status` | `active` / `retired`（**低于阈值的词在此退役**） |
| `last_observed` | 最近观测 |

- 生产者：`pipeline/feedback.py::record_kw`；`pipeline/optimizer.py`
- 消费者：`feedback.py::summary`（换词决策）、`optimizer.py::check_all_users_commitment`

#### `sub_feedback` — 版块级效果汇总
约 **1,430** 行 / 936 kB · 主键 `sub`
| 字段 | 含义 |
|---|---|
| `sub` | 版块 |
| `query_count` / `hit_count` / `avg_score` | 搜索/命中/均分 |
| `n_candidates` / `n_pooled` | 候选/入池 |
| `top_kws` | 该版块最有效的词（JSON，`sub_system.record_top_kws` 写） |
| `status` / `last_observed` | 状态（active/retired，决定换 sub） / 最近观测 |

- 生产者：`pipeline/feedback.py::record_sub/decide_sub`；`sub_system.py::record_top_kws`；`optimizer.py`
- 消费者：`feedback.py`（换 sub 决策）、`optimizer.py`

#### `feedback_trust` — 用户判定可信度
约 0 行 · 主键 `api_key`
| 字段 | 含义 |
|---|---|
| `api_key` | 账号 |
| `trust_rate` | 可信度 0~1（默认 1.0；用户判定与系统判定偏离越大越低） |
| `checked_at` | 最近核算时间 |

- 生产者：`word_optimizer.py::retire_zero_hit`（抽检后写回）
- 消费者：`word_optimizer.py::consume_feedback`（**低可信账号的反馈权重打折**，防"恶意/误判污染词表"）

### 3.3 采集与语料域（"原始素材"）

#### ★ `post_store` — 帖子语料库（全库最大）
约 **1,476,282** 行 / **2,095 MB**（实测 1,549,097 行）· 主键 `post_id`；索引 `(sub, created_utc)` + `tsv` GIN
| 字段 | 类型 | 含义 |
|---|---|---|
| `post_id` | text | Reddit base36 帖 id（**唯一键，跨 sub 全局唯一**） |
| `sub` | text | 版块名 |
| `title` / `body` | text | 标题 / 正文（`body` 会被 `BODY_TRUNCATE=40000` 截断；**实测 1,107,716 / 1,549,097（72%）有正文**，空的是链接帖/纯图帖） |
| `author` / `score` / `comments_count` | text/int/int | 作者 / Reddit 赞数 / 评论数 |
| `created_utc` | integer | 帖子发布时间（epoch 秒；**保留期按它算**） |
| `fetched_at` | text | 采集时间 |
| `url` | text | 原帖链接 |
| `pid` | bigint | 采集序号（PG BIGSERIAL，增量匹配用 `pid > cursor`） |
| `tsv` | tsvector | 生成列 `to_tsvector(title || ' ' || body)`（PG 全文检索；SQLite 侧用 FTS5 影子表） |

- **生产者**：`post_store.py::upsert_posts`（`INSERT OR IGNORE`，**已存在不覆盖**）；调用方=`sub_pull.py`（采集主链）
- **消费者**：`post_driven_match.py::_match_batch`（帖驱动匹配）、`post_store.py::fts_match`、`product_match.py`、`mcp_server.py::vibe_leads/vibe_supply_status`、`pipeline/metrics.py::delivered_body`（**2026-09-12 起详情正文的第 3 来源**）
- **生命周期（重要）**：`post_store.py::cleanup_expired` 按 `sub_reserve.tier` 分档滚删 —— **deep 档删 >90 天；其余删 >7 天且不在该 sub 最新 3000 条内**；**2026-09-12 起"已交付帖子"（`delivered_log.post_id`）豁免**
- 设计后果：语料是"有保质期的原料"，**不能当客户资产的唯一副本**（这正是 2026-09-12 事故的结构性根源）

#### ★ `comment_store` — 评论语料库
约 **50,016** 行 / 89 MB · 主键 `comment_id`；索引 `post_id` + `tsv` GIN
| 字段 | 含义 |
|---|---|
| `comment_id` | Reddit 评论 id |
| `post_id` | 所属帖 id（2026-09-12 加索引，详情回退查它） |
| `sub` / `author` / `body` / `url` | 版块 / 作者 / 评论文本 / 评论链接 |
| `kw` | 命中该评论的关键词 |
| `score` | 匹配分 |
| `fetched_at` / `matched_at` | 采集 / 匹配时间（`matched_at` = 已入池去重水位） |
| `tsv` | 生成列全文检索 |

- **生产者**：`post_store.py::upsert_comments`（评论富集链 `comment_enrich.py` 拉取后写入）
- **消费者**：`product_match.py::_match_comments`（评论线索来源）、`mcp_server.py::vibe_leads`、`metrics.py::delivered_body`（**第 4 来源**）
- 生命周期：`post_store.py::cleanup_comments`（跟 sub_reserve 档位走，与帖同策略）

#### ★ `sub_catalog` — Reddit 版块全量注册表（数据资产）
约 **27,637** 行 / 10 MB（实测 27,637）· 主键 `id`；唯一 `display_name`
| 字段 | 含义 |
|---|---|
| `id` / `display_name` | 目录 id / 版块名（唯一） |
| `subscribers` / `active_users` / `num_posts` | 订阅数 / 活跃用户 / 帖总数（Arctic 快照，热度权威） |
| `public_description` | 版块简介（匹配相关性的文本依据） |
| `over18` | 成人内容标记 |
| `topic_kw` / `topic_score` | 主题标注与分数（**不挡入库**，仅浏览/筛选用） |
| `fetched` | 是否已试拉验证（0/1） |
| `posts_90d` | 90 天帖量实测（-1 = 未拉） |
| `created_utc` / `listed_at` / `updated_at` | 版块建立 / 入目录 / 最近更新 |

- **生产者**：`post_store.py::catalog_upsert`（目录扫描写入）、`catalog_mark_fetched`（试拉回填 `fetched/posts_90d`）、`scripts/sub_catalog.py::reannotate`
- **消费者**：`mcp_server.py::vibe_sub_catalog/vibe_sub_search`（app 找版块）、`post_store.py::catalog_search/catalog_top_heat`、`reserve_sync`、`scripts/backfill_sub_catalog.py`（C2/C6 接力按它枚举）
- 生命周期：永久（是"备选供给"资产）；`fetched/posts_90d` 是接力进度水位

#### ★ `sub_reserve` — 版块保留档（决定语料留多久）
约 **231** 行 / 344 kB · 主键 `sub`
| 字段 | 含义 |
|---|---|
| `sub` | 版块 |
| `tier` | `deep`(90 天) / `high` / `low` / `none`（`reserve_sync` 按价值自动升降） |
| `hit_products` | 命中几个产品 |
| `pooled_posts` | 入池帖数 |
| `heat_posts` | Arctic 热度（帖总数） |
| `updated_at` | 最近重算时间 |

- **生产者**：`post_store.py::reserve_sync`（每 8h；按 `delivered ≥10 → deep`、命中+热度 top-500 → shallow 自动升降级、复活、prune 出池 sub）
- **消费者**：`post_store.py::cleanup_expired/cleanup_comments`（**保留期判据**）、`sub_pull.py::tick_once`（分档间隔）、`mcp_server.py::vibe_sub_catalog`
- 注意：**语料"留多久"完全由这张表决定** → 交付物正文的可靠性不能再依赖它（2026-09-12 已加快照）

#### ★ `sub_pull_state` — 每个版块的采集水位与节奏
约 **234** 行 / 1.1 MB · 主键 `sub`
| 字段 | 含义 |
|---|---|
| `sub` | 版块 |
| `current_interval` | 当前采集间隔（秒；分层与自适应调整的结果） |
| `last_pull_at` | 上次采集时间 |
| `last_post_ids` | 上次拿到的帖 id 列表（JSON，算重复率） |
| `last_repeat_rate` | 重复率（重复高 → 拉长间隔） |
| `empty_streak` | 连续空轮次数（判"冷清"） |
| `repeat_full_streak` | 连续 100% 重复次数（**已不再用于判死**，2026-09-11 起保留字段） |
| `last_max_utc` | 上次见到的最大 `created_utc`（**增量水位**，`--after` 续拉） |
| `paused_at` | 暂停时间（`paused` 状态） |
| `created_at` | 首次登记时间 |

- **生产者**：`sub_pull.py::ensure_sub/tick_once/_defer_sub/pause_sub/apply_tier_intervals`；`scripts/backfill_sub_catalog.py`（登记）；`expand_sub_pool.py`
- **消费者**：`sub_pull.py`（取货前读水位）、`v3_scheduler.py::run_daily`、`scripts/ops*` 巡检

#### `sub_pull_request` — 批量取货请求队列
约 **27** 行 / 48 kB · 主键 `id`；唯一 `sub`
| 字段 | 含义 |
|---|---|
| `sub` / `req_sub_id` | 版块 / 发起方订阅 id |
| `status` | `pending` / `running` / `done` / `failed` |
| `created_at` / `started_at` / `finished_at` | 排队 / 开始 / 结束时间 |
| `n_posts` / `n_comments` | 本次取回帖/评论数 |
| `days` | 回看天数 |
| `err` | 失败原因 |

- 生产者/消费者：`sub_pull.py::enqueue_bulk_pull/run_bulk_pull_once`；`mcp_server.py::vibe_sub_list_update`（app 点"更新"时入队）

#### `sub_monitor` — 版块生命周期状态
约 **1,429** 行 / 256 kB · 主键 `sub`
| 字段 | 含义 |
|---|---|
| `sub` | 版块 |
| `avg_hit` / `query_count` / `last_observed` | 平均命中 / 查询数 / 最近观测（判断"值不值得采"） |
| `status` | `active`(在采) / `paused` / `retired`(退池) |
| `created_at` | 登记时间 |

- 生产者：`sub_pull.py::ensure_sub/pause_sub/retire_sub/_finalize_paused`；`sub_system.py::_activity_key`；`scripts/expand_sub_pool.py`
- 消费者：`post_store.py::reserve_sync`、`sub_discovery.py::_lookup_monitor`、`mcp_server.py::vibe_sub_catalog`、`scripts/retire_low_pool.py`

#### `sub_discovery_log` — 版块发现批次日志
约 **38** 行 / 32 kB · 主键 `sub_id`
| 字段 | 含义 |
|---|---|
| `sub_id` | 订阅 |
| `n_candidates` / `n_catalog` / `n_llm` / `n_pulled` | 候选/入库/LLM 产出/已采集数 |
| `pulled` | 已采版块列表（JSON） |
| `err` / `discovered_at` | 错误 / 批次时间 |

- 生产者/消费者：`sub_discovery.py::discover_one/run_for_new`

#### `comment_fetch_log` — 帖子评论拉取去重水位
约 **2,194** 行 / 272 kB · 主键 `post_id`
| 字段 | 含义 |
|---|---|
| `post_id` | 已拉过评论的帖 id（**去重键**，防跨产品/跨轮重复拉） |
| `n_comments` | 本次拉到评论数 |
| `fetched_at` | 拉取时间 |

- 生产者：`comment_enrich.py::run_batch`
- 消费者：`comment_enrich.py::pending_posts`（挑"还没拉过评论"的帖）

#### `source_health` — 采集源健康时序
约 **932,305** 行 / **96 MB**
| 字段 | 含义 |
|---|---|
| `id` / `source` | 自增 / 数据源名（如 arctic_shift） |
| `ok` / `n` | 本次成功与否 / 返回条数 |
| `t` / `ts` | 耗时 / 记录时间 |
| `product` | 关联产品（按产品统计源质量） |

- 生产者/消费者：`pipeline/monitoring.py::record_source_stats`
- 生命周期：**无清理任务**（93 万行 / 96 MB 纯增长）→ 见 §4 建议

#### `source_circuit` — 采集源熔断器
约 **3** 行 / 104 kB · 主键 `source`
| 字段 | 含义 |
|---|---|
| `source` | 数据源 |
| `state` | `closed`(正常) / `open`(熔断) / `half`(试探) |
| `fail_streak` | 连续失败次数 |
| `next_probe_at` | 下次试探时间 |

- 生产者：`monitoring.py::update_circuit`
- 消费者：`monitoring.py::circuit_state`（采集前检查，熔断期间不发起请求）；`mcp_server.py::vibe_supply_status`

#### `scored_posts` — 已打分帖子去重
约 **334,393** 行 / 56 MB
| 字段 | 含义 |
|---|---|
| `id` / `sub_id` / `url` | 自增 / 订阅 / 帖子链接 |
| `score` | 该帖在该订阅下的打分（**避免重复打分**） |
| `scored_at` | 打分时间 |

- 生产者：`product_match.py::_pool_raw`
- 消费者：`product_match.py::match_posts`
- 生命周期：无清理 → 见 §4

#### `pd_cursor` — 帖驱动匹配游标
约 **1** 行 / 64 kB · 主键 `key`
| 字段 | 含义 |
|---|---|
| `key` / `value` | 游标名 / 值（记录已扫描到的 `post_store.pid`，增量匹配） |

- 生产者：`post_driven_match.py::_save_cursor`
- 消费者：`post_driven_match.py::_load_cursor`

### 3.4 候选与交付域（"给客户的东西"）

#### ★ `lead_pool` — 候选线索池（app「待评分」+ 交付的主体）
约 **104,174** 行 / 99 MB（实测 105,224）· 主键 `id`；唯一 `(sub_id, url_hash)`
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` | integer | — | 候选 id（**注意：与 `delivered_log.id` 不是同一空间**） |
| `sub_id` | integer | — | 归属订阅（`product_subs.id`） |
| `api_key` | text | — | 归属账号 |
| `url` / `url_hash` | text | '' | 原帖/评论链接 / `md5(url)`（唯一键之一） |
| `title` / `subreddit` | text | — | 标题 / 版块名 |
| `body` | text | '' | **候选正文副本**（建候选时从 `post_store`/`comment_store` 抄来，≤40,000；2026-09-12 起交付时会再快照进 `delivered_log`） |
| `score` | integer | — | 规则打分（`product_match` 产出；≥阈值才入池） |
| `reason` | text | — | 打分理由（命中词/信号） |
| `intent` | text | — | 意图（high/low 等，早期字段） |
| `kw` | text | — | 命中它的关键词（**词级反馈的溯源依据**） |
| `kw_type` | text | 'tail' | `tail`/`competitor`/`comment`/`entity`/`industry` |
| `comment_id` | text | '' | 评论线索时指向 `comment_store.comment_id` |
| `status` | text | — | `new`(未领) → `sent`(已领未判) → `delivered`(判相关) / `rejected`(判无关) / `expired`(agent 领后 7 天未判) / `closed`(领取时语料已无正文，未交付未计费) |
| `claimed_by` | text | '' | 谁领的：`web`(app 人工) / `agent`(MCP 宿主) / 空(未领) —— **闸门只数 agent**（`PENDING_LOCK=50`） |
| `first_claimed_at` | text | '' | 首次领取时间（**计费时点**；另一端领回不改它=不重复计费） |
| `sent_at` | text | — | 最近一次领取时间（过期判据：agent 领的 7 天） |
| `delivered_at` | text | — | 判定时间（交付/回收都写它） |
| `created_at` | text | — | 入池时间 |

- **生产者**：`product_match.py::_pool_raw/_match_comments`（入池）、`post_driven_match.py::_match_batch`；`mcp_server.py::vibe_leads`（领取→`sent`/`claimed_by`/`first_claimed_at`）、`vibe_submit_score`（判定→`delivered`/`rejected`）、`vibe_recover_lead`（回收→`sent`）；`word_optimizer.py::consume_feedback`（**DELETE**：词降权连带清理未领候选）；`scripts/cleanup_lead_pool.py`（new 超 30 天/超 5000 条批量清理）
- **消费者**：`mcp_server.py::vibe_leads`（发放）、`vibe_keywords/vibe_export_leads/vibe_rejected`；`pipeline/assessment.py`（健康投影）、`commitment_guard.py`（配额承诺）、`metrics.py::delivered_body`（**正文第 2 来源**）；`post_store.py::reserve_sync`（版块价值）；`scripts/ops*` 巡检
- **生命周期**：`word_optimizer.py` 每日 —— `new` 超 30 天删、单 sub 超 5000 条删尾部、`rejected` 超 90 天删；**`delivered` 行永不自动删**（客户资产）
- 已知脏数据：`sub_id = 0` 的历史行（417 行，按订阅视图看不到）→ §5

#### ★ `delivered_log` — 交付台账（客户资产，app「相关线索」）
约 **868** 行 / 1.5 MB（精确 868）· 唯一 `(api_key, url)`
| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `id` | integer | — | **交付行 id**（详情/标记的唯一入口；`vibe_delivered` 返回的就是它） |
| `api_key` / `sub_id` | — | — | 归属账号 / 订阅 |
| `url` / `url_hash` | text | '' | 交付的帖/评论链接 / hash |
| `title` / `subreddit` | text | — | 标题 / 版块 |
| `ts` | text | — | **首次交付时间**（提交评分那一刻；月配额口径） |
| `outcome` | text | '' | 人工跟进结果：`valid`(成交/有效) / `contacted`(已触达) / `invalid`(无效) / 空(未处理) |
| `marked_at` | text | '' | 结果标记时间 |
| `revisit_count` | integer | 0 | 详情回访次数（**北极星之一**：打开详情弹窗即 +1，列表翻页不计） |
| `last_revisit` | text | '' | 最近回访时间 |
| `body` | text | '' | **交付正文快照**（2026-09-12 新增；交付时从 `lead_pool.body` 抄，历史行已回填 403/868） |
| `post_id` | text | '' | Reddit 帖 id（2026-09-12 新增；供 `post_store` 回退与**清理豁免**用，868/868 已回填） |

- **生产者**：`mcp_server.py::vibe_submit_score`（判定 relevant → INSERT，判 irrelevant 且覆盖 → DELETE）；`metrics.py::mark_leads`（改 `outcome`）、`get_delivered_detail`（改 `revisit_count`）；`scripts/backfill_delivered_body.py`（一次性回填 body/post_id）
- **消费者**：`metrics.py::list_delivered`（app 列表）、`get_delivered_detail`（详情多源正文）、`stats`（有效线索率/回访率）；`mcp_server.py::vibe_balance`（月配额）、`vibe_export_leads`、`vibe_sub_health`；`post_store.py::cleanup_expired`（**读取 `post_id` 做语料豁免**，2026-09-12）
- 生命周期：**永久**（交付账是月额度与北极星的数据源）；`rejected` 覆盖时删行让额度回正
- 关键契约：**详情/标记只能用 `delivered_log.id`**；`vibe_export_leads` 返回的 `id` 是 `lead_pool.id`（不同空间，见 §5）

#### ★ `scoring_feedback` — 判定留痕与反馈闭环
约 **20,018** 行 / 7 MB
| 字段 | 类型 | 含义 |
|---|---|---|
| `id` / `api_key` / `sub_id` / `lead_id` | — | 自增 / 账号 / 订阅 / **`lead_pool.id`** |
| `url` / `kw` | text | 链接 / 命中词（**降权的溯源键**） |
| `user_verdict` / `user_score` / `user_reason` | text/int/text | 人工判定（relevant/irrelevant）/ 分数 / 理由（≤800 字） |
| `sys_verdict` / `sys_score` | text/int | 系统（agent）判定，用于"两端不一致"分析 |
| `consumed` | integer | 是否已被优化链消费（0/1，防重复降权） |
| `reply` / `replied_at` | text | `vibe_score_discuss` 的解释回复与时间 |
| `scored_at` | text | 判定时间 |

- **生产者**：`mcp_server.py::vibe_submit_score`（每次判定一条，**override 也照记**，可审计）、`vibe_score_discuss`（写 reply）；`metrics.py::_enqueue_invalid_penalty`（交付后被标 invalid → 以"等效 irrelevant"入队）
- **消费者**：`word_optimizer.py::consume_feedback/retire_zero_hit`（**词降权/退役主链**：按 `kw` 聚合负反馈）、`mcp_server.py::vibe_keywords/vibe_rejected/vibe_score_discuss`、`scripts/kw_effect.py`
- 生命周期：永久（是"模型为什么被改"的证据链）

### 3.5 优化与通知域

#### `optimize_log` / `optimize_events` / `sub_optimize_log` — 优化动作台账
`optimize_log` 约 **1,391** 行（按天×订阅）｜`optimize_events` 约 **2,526** 行（事件粒度）｜`sub_optimize_log` 约 **51** 行（换 sub 专用，**写入代码已注释**）
| 表.字段 | 含义 |
|---|---|
| `date` / `api_key` / `tier` / `product` | 日期 / 账号 / 档位 / 产品 |
| `n_new_kw` / `n_new_sub` / `n_replaced` | 新增词 / 新增 sub / 替换数 |
| `optimize_events.outcome` / `reason` | 结果 / 原因（事件级审计） |
| `sub_optimize_log.n_replaced_sub` | 换掉的 sub 数 |

- 生产者：`word_optimizer.py::_record_opt_event`、`optimizer.py::check_all_users_commitment`
- 消费者：`commitment_guard.py::_today_opt_count`（**当日优化次数护栏**）、`mcp_server.py::vibe_sub_health`
- 注意：`sub_optimize_log` **只建表不写**（`sub_system.py` 里的 INSERT 已注释）→ 可清

#### `notification_log` — 新线索邮件通知去重
约 0 行 / 16 kB · 唯一 `(api_key, sub_id, week)`
| 字段 | 含义 |
|---|---|
| `api_key` / `sub_id` | 收件账号 / 订阅 |
| `n_leads` | 本次通知条数 |
| `week` | 周标识（**同一订阅一周只发一次**） |
| `sent_at` | 发送时间 |

- 生产者/消费者：`v3_scheduler.py::check_lead_notifications`（受 `api_keys.notify_leads` 控制）

#### `run_log` — 运行/管线日志
约 **154,969** 行 / 54 MB · 主键 `id`
| 字段 | 含义 |
|---|---|
| `ts` / `event` | 时间 / 事件名（如 `pipeline_done`、`material_hourly`） |
| `product` | 关联产品/订阅 |
| `ok` / `detail` / `err` | 成功标记 / 细节（JSON 文本） / 错误 |

- 生产者：`pipeline/run_log.py::log`
- 消费者：`run_log.py::latest/recent_errors/summary`、`v3_scheduler.py::_load_last_daily`（断点续跑）、`mcp_server.py::vibe_supply_status`、`scripts/health_check*`、`scripts/ops*`
- 生命周期：`run_log.py::cleanup`（按天清理，见代码默认窗口）

#### `eval_pool` — 评估集（打分质量抽检）
约 **3,839** 行 / 6.9 MB
| 字段 | 含义 |
|---|---|
| `product` / `type` / `url` / `post_title` / `text_full` | 产品 / 类型 / 链接 / 标题 / 正文 |
| `llm_relevant` / `llm_is_signal` / `llm_score` / `llm_reason` | LLM 判定（相关/是否信号/分数/理由） |
| `judged_ts` / `trained` | 判定时间 / 是否已用于训练（0/1） |
| `ts` | 入集时间 |

- 生产者/消费者：`pipeline/monitoring.py::record_source_stats`（同时写 `source_health`）

#### `distilled_rules` / `expansion_feedback` / `recall_trace` — **已废弃（代码零引用）**
`distilled_rules` 约 345 行（规则挖掘产物）｜`expansion_feedback` 约 178 行（扩词反馈）｜`recall_trace` 0 行（召回追踪，`monitoring.py` 注释里提到但无实现）
- 三个表**既无生产者也无消费者**（静态扫描）；行数是历史遗留 → 见 §4

### 3.6 营销域（内部增长，不进客户产品）

#### `startup_pipeline` — 创业公司线索（营销外联对象）
约 **111** 行 / 56 kB
| 字段 | 含义 |
|---|---|
| `name` / `domain` | 公司名 / 域名 |
| `source` / `source_url` | 来源（抓取渠道）/ 来源链接 |
| `founder` / `email` / `email_status` / `email_source` | 创始人 / 邮箱 / 邮箱有效性 / 来源 |
| `sub_id` / `sub_status` / `candidates` | 为其建的订阅 / 订阅状态 / 候选数 |
| `email_sent_at` / `reply_status` | 外联发送时间 / 回复状态 |
| `created_at` | 入库时间 |

- 生产者：`scripts/startup_pipeline/extract.py`（抽取）、`db.py::upsert_startup`、`subscribe.py`（自动建订阅）、`email_gen.py`
- 消费者：`email_gen.py`（生成外联邮件）、`subscribe.py`、`scripts/ops/ops_check.py`

#### `outreach_queue` / `outreach_log` — 外联队列与发送记录
`outreach_queue` 0 行（`top3` = 该公司的前三条线索）；`outreach_log` 0 行（`resend_id` = 邮件服务商回执 id）
- 生产者：`scripts/startup_pipeline/email_gen.py`（入队/审批发送）、`scripts/outreach_mail.py::_log_send`
- 消费者：`email_gen.py`、`scripts/ops/mkt_check.py`

#### `inbound_mail` — 收件箱（回复/退信）
约 0 行 / 136 kB · 主键 `id`；唯一 `uid`
| 字段 | 含义 |
|---|---|
| `uid` / `msg_id` | 邮箱 UID / Message-ID（幂等键） |
| `sender` / `subject` / `body` | 发件人 / 主题 / 正文 |
| `is_business` | 是否商务邮件（分类结果） |
| `processed` | 是否已处理 |
| `received_at` / `created_at` | 收件 / 入库时间 |
| `is_bounce` / `bounce_for` | 是否退信 / 对应原收件人 |

- 生产者：`scripts/ops/fetch_inbound.py::fetch`（IMAP 拉取，cron `*/5`）
- 消费者：`scripts/followup_sender.py`（跟进）、`scripts/objection_kb_builder.py`（异议知识库）、`scripts/ops/mkt_check.py`、`scripts/ops_server.py`

### 3.7 其他/遗留表

| 表 | 行数·体积 | 状态与说明 |
|---|---|---|
| `job_queue` | 5 行 / 32 kB | **V2 后台任务队列，已停用**（2026-08-19 由 v3-backend 服务接管；代码注释保留） |
| `keyword_monitor` | 0 行 / 32 kB | 被 `product_keywords` + `word_queue` 取代（`word_optimizer` 头部注明"V3 化"） |
| `kw_backup` | 6,793 行 / 1.6 MB | 词表改动备份（`retire_*`/`rollback_pending` 用；**回滚机制的一部分，别删**） |
| `search_cache` | 0 行 / 144 kB | 旧搜索结果缓存（`db.py` 里仅注释提及） |
| `supply_demand_cache` | 0 行 / 32 kB | 旧供需缓存（已被 `product_subs.sd_json` 取代） |
| `_tmp_runlog_export` | 40,915 行 / 4.7 MB | `scripts/ops/backup.sh` 导出用的**临时表**（**只写不读**，导出后应删） |
| `pd_cursor`（见 §3.3） | 1 行 | 仍在用 |

### 3.8 备份与影子表（§4 处理对象）

| 表 | 行数·体积 | 来源 |
|---|---|---|
| `bak_20260910_comment_store_reactive` | 1,581 / 2.3 MB | 2026-09-10 评论线改造前的备份 |
| `bak_20260910_comment_wave1` | 2,255 / 2.5 MB | 同上（lead_pool 备份） |
| `bak_20260910_post_store_reactive` | 172 / 640 kB | 同上（post_store 备份） |
| `bak_20260910_product_sub_list` | 1,022 / 120 kB | 同上 |
| `bak_20260910_sub_monitor` | 1,452 / 176 kB | 同上 |
| `bak_20260910_sub_pull_state` | 235 / 40 kB | 同上 |
| `bak_20260910_wet_shavers` | 0 / 16 kB | 同上（空备份） |
| `bak_20260910_wet_shavers_pullstate` | 0 / 16 kB | 同上（空备份） |
| `delivered_log_bak_20260903` | 644 / 264 kB | 2026-09-03 delivered_log 改造前备份 |
| `api_keys_wallet_snapshot_20260911_002313` | 0 / 16 kB | 2026-09-11 拆钱包（usd/cny）前的快照 |
| `post_store_fts`, `post_store_fts_config`, `post_store_fts_content`, `post_store_fts_data`, `post_store_fts_docsize`, `post_store_fts_idx` | 11,076 / ~7.6 MB | **SQLite FTS5 影子表**（历史迁移遗留：PG 里本该没有，现在 `tsv` 生成列替代） |
| `comment_store_fts`, `comment_store_fts_config`, `comment_store_fts_content`, `comment_store_fts_data`, `comment_store_fts_docsize`, `comment_store_fts_idx` | 0 / ~100 kB | 同上 |

---

## 4. 遗留表与清理建议（合计 25.2 MB = 全库 1.0%）

> 结论先说：**清理不是为了省空间**（全库 2,562 MB 里这些只占 1%），而是为了"看表结构时不至于 76 张表里 29 张是噪音"。
> 真正占空间的是 `post_store` 2,095 MB（82%）+ `lead_pool` 99 MB + `source_health` 96 MB + `comment_store` 89 MB。

| 组 | 表数 | 体积 | 建议 |
|---|---|---|---|
| 备份/快照表（`bak_20260910_*` ×8、`delivered_log_bak_20260903`、`api_keys_wallet_snapshot_*`） | 10 | ~6.3 MB | 确认改造已稳定 → **可 DROP**（保留一份 pg_dump 到 `/opt/vibedollar/backup/` 更省事） |
| FTS 影子表（`post_store_fts`、`post_store_fts_config`、`post_store_fts_content`、`post_store_fts_data`、`post_store_fts_docsize`、`post_store_fts_idx`、`comment_store_fts`、`comment_store_fts_config`、`comment_store_fts_content`、`comment_store_fts_data`、`comment_store_fts_docsize`、`comment_store_fts_idx`） | 12 | ~7.7 MB | PG 侧无人使用（`_rebuild_fts` 在 PG 直接 return；`tsv` 生成列才是现役）→ **可 DROP**，并确认 `init_tables` 在 PG 不再建它们 |
| 废弃/只写不读（`job_queue`、`keyword_monitor`、`search_cache`、`supply_demand_cache`、`distilled_rules`、`expansion_feedback`、`recall_trace`、`sub_optimize_log`） | 8 | ~0.5 MB | 功能已被替代/停用 → **可 DROP**；若想留证据先导出 JSON |
| 临时导出表 `_tmp_runlog_export` | 1 | 4.7 MB | `backup.sh` 的中间产物，**导出后应删**（当前 4 万行残留） |
| `kw_backup`（6,793 行） | 1 | 1.6 MB | **不要删** —— `rollback_pending` 的回滚依据 |

**不建议动**：`kw_backup`、`pd_cursor`、`sub_optimize_log`（若日后恢复换 sub 审计）、所有 `bak_*` 里的数据在 DROP 前先 dump。

## 5. 结构性风险与建议（按严重度）

| # | 风险 | 证据 | 建议 |
|---|---|---|---|
| 1 | **跨表 id 空间无约束、易混用** | `lead_pool.id` 百万级 vs `delivered_log.id` 千级；2026-09-12"弹窗正文全空"事故就是前端拿 lead id 查交付表；`vibe_export_leads.id` 也是 lead id | ①给"返回 id"的工具在 docstring/字段名上写清空间（`delivered_id` vs `lead_id`）；②前端只用服务端回的 `delivered_id` |
| 2 | **交付物正文曾只存在于会过期的临时表** | `lead_pool.body` 会被清理/重建；`post_store` 按 sub 分档过期（deep 90 天 / 其他 7 天+3000 条）→ 全库 868 条交付里 465 条正文已丢 | **已修**（2026-09-12：交付快照 + 多源回退 + 清理豁免）；后续交付自动带快照 |
| 3 | **`delivered_log.sub_id = 0` 的 417 行**（占 48%） | 历史写入未填 sub_id；按订阅过滤的视图看不到它们（app「相关线索」按 `sub_id` 查） | 按 url 可从 `lead_pool` 找回 **154** 行（owner 账号正好 154 行、其中 124 条已有正文）→ 建议一次性 UPDATE 回填 |
| 4 | **无外键、无 `NOT NULL` 约束** | 76 表只有主键/唯一键，无一条 FK；`api_key`/`sub_id` 全靠应用层维护 | 至少给高频关联列加索引（多数已有）；FK 需评估写入路径，不必强上 |
| 5 | **无清理/弱清理的时序表** | `source_health` 93 万行/96 MB（**无任何清理**）、`scored_posts` 33 万行/56 MB（**无清理**）；`run_log` 15.5 万行/54 MB（有清理：明细 7 天 / 汇总 30 天，`run_log.py::cleanup`） | 给 `source_health`/`scored_posts` 加保留窗（如 source_health 90 天；scored_posts 只留近 1 个月） |
| 6 | **时间列是字符串** | `ts`/`created_at`/`delivered_at` 都是 `text`（`'2026-09-12 18:34:10'`），比较靠字典序；历史脏值有字面 `''`（两个字面引号）导致 `::timestamp` 转换炸过 | 排序/比较统一走 `LIKE '2%'` 或长度校验；新表考虑 `timestamptz` |
| 7 | **`subscriptions` 命名误导** | 该表是**计费订阅**（当前只有 1 行），而 app 里"订阅"是 `product_subs`（235 行）；`sub_id` 指后者 | 文档/工具描述里明确两者；若有精力把 `subscriptions` 改名 `billing_subscriptions` |
| 8 | **FTS 影子表进 PG** | `post_store_fts*` 12 张 SQLite 影子表在 PG 里空转（7.7 MB） | §4 清理 + 在 `is_pg()` 分支彻底不建 |

## 6. 附录

### 6.1 复算与再生成

```sh
# ① 结构快照 (业务机, 只读)
cd /opt/vibedollar && set -a && . ./.env && set +a && export VIBEDOLLAR_DB_MODE=postgres
/opt/vibedollar/venv/bin/python scripts/schema_audit/dump_schema.py > /tmp/schema_dump.json
# ② 取回 _tools/schema_dump.json 后, 本地跑 (脚本都在 scripts/schema_audit/)
python scripts/schema_audit/schema_map.py             # → _tools/schema_map.md
python scripts/schema_audit/schema_health.py          # → 死表/只写不读 汇总
python scripts/schema_audit/cleanup_size.py           # → 可清理表体积
python scripts/schema_audit/append_field_appendix.py  # → 刷新 §7 (幂等)
python scripts/schema_audit/doc_coverage_check.py     # → 76 表遗漏自查
```
> 本文档的字段含义是**人工注释**（依据代码与线上数据），行数/体积是**机器快照**；两者可能随时间漂移，
> 复算命令如上。（`dump_schema.py` 需在业务机跑：它依赖 `/opt/vibedollar` 的 venv 与 `.env`。）

### 6.2 自动化映射全文

`_tools/schema_map.md`（每张表的"文件 + 函数"级写入/读取清单，含测试；由
`scripts/schema_audit/schema_map.py` 生成，属**中转产物不入库**）。本文各表下的"生产者/消费者"
是它的提炼；**测试文件里的写入/读取未列进正文**（如 `tests/test_pending_model.py` 会 DELETE/INSERT
多张表），排障时以附录原表为准。

### 6.3 领域名词对照（避免歧义）

| 叫法 | 实际表 | 说明 |
|---|---|---|
| "订阅"（app 里） | `product_subs`（`id` = `sub_id`） | 用户建的一个产品监控 |
| "订阅"（计费） | `subscriptions` | 支付渠道的计费行，当前 1 行 |
| "线索/候选" | `lead_pool` | 待评分与交付的主体 |
| "交付物/相关线索" | `delivered_log` | 判 relevant 后进台账（有 body 快照） |
| "回收" | `lead_pool.status='rejected'` | 没有单独表；app 回收页读它 |
| "语料/池" | `post_store` + `comment_store` | 有保留期的原料 |
| "目录" | `sub_catalog` | 全量版块注册表（供给侧资产） |

<!-- BEGIN AUTO FIELD APPENDIX -->

## 7. 附录：全字段清单（机器生成，含类型/默认/可空）

> 本节由 `_tools/append_field_appendix.py` 从线上 PG `information_schema` 快照生成，
> **不做人工解释**（字段含义见 §2 字典与 §3 逐表注释）。类型后的 `?` = 允许 NULL；
> 默认值原样列出（截断 60 字符）。

### `_tmp_runlog_export` — 7 列，约 40915 行，4680 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | YES |
| `ts` | text | — | YES |
| `event` | text | — | YES |
| `ok` | integer | — | YES |
| `detail` | text | — | YES |
| `err` | text | — | YES |
| `product` | text | — | YES |

### `api_keys` — 12 列，约 34 行，88 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `api_key` | text | — | NO |
| `email` | text | — | YES |
| `credit_usd` | double precision | '0' | YES |
| `created_at` | text | — | YES |
| `status` | text | ''active'' | YES |
| `tier` | text | ''free'' | YES |
| `last_active_at` | text | '' | YES |
| `notify_leads` | integer | 1 | YES |
| `is_marketing` | integer | 0 | YES |
| `account_kind` | text | 'customer' | YES |
| `credit_cny` | real | 0 | YES |
| `billing_currency` | text | '' | YES |

约束：`api_keys_pkey` PRIMARY KEY (api_key)；`uq_api_keys_email` UNIQUE (email)

索引：`UNIQUE INDEX api_keys_pkey`；`UNIQUE INDEX uq_api_keys_email`

### `api_keys_wallet_snapshot_20260911_002313` — 5 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `api_key` | text | — | YES |
| `credit_usd` | double precision | — | YES |
| `credit_cny` | real | — | YES |
| `billing_currency` | text | — | YES |
| `snap_ts` | timestamp with time zone | — | YES |

### `bak_20260910_comment_store_reactive` — 11 列，约 1581 行，2328 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `comment_id` | text | — | YES |
| `post_id` | text | — | YES |
| `sub` | text | — | YES |
| `author` | text | — | YES |
| `body` | text | — | YES |
| `url` | text | — | YES |
| `kw` | text | — | YES |
| `score` | integer | — | YES |
| `fetched_at` | text | — | YES |
| `matched_at` | text | — | YES |
| `tsv` | tsvector | — | YES |

### `bak_20260910_comment_wave1` — 17 列，约 2255 行，2520 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | YES |
| `sub_id` | integer | — | YES |
| `api_key` | text | — | YES |
| `url` | text | — | YES |
| `title` | text | — | YES |
| `subreddit` | text | — | YES |
| `score` | integer | — | YES |
| `reason` | text | — | YES |
| `intent` | text | — | YES |
| `status` | text | — | YES |
| `created_at` | text | — | YES |
| `delivered_at` | text | — | YES |
| `kw` | text | — | YES |
| `sent_at` | text | — | YES |
| `comment_id` | text | — | YES |
| `kw_type` | text | — | YES |
| `body` | text | — | YES |

### `bak_20260910_post_store_reactive` — 12 列，约 172 行，640 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `post_id` | text | — | YES |
| `sub` | text | — | YES |
| `title` | text | — | YES |
| `body` | text | — | YES |
| `author` | text | — | YES |
| `score` | integer | — | YES |
| `comments_count` | integer | — | YES |
| `created_utc` | integer | — | YES |
| `fetched_at` | text | — | YES |
| `url` | text | — | YES |
| `pid` | bigint | — | YES |
| `tsv` | tsvector | — | YES |

### `bak_20260910_product_sub_list` — 4 列，约 1022 行，120 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub_id` | integer | — | YES |
| `sub` | text | — | YES |
| `added_at` | text | — | YES |
| `source` | text | — | YES |

### `bak_20260910_sub_monitor` — 6 列，约 1452 行，176 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | YES |
| `avg_hit` | double precision | — | YES |
| `query_count` | integer | — | YES |
| `last_observed` | text | — | YES |
| `status` | text | — | YES |
| `created_at` | text | — | YES |

### `bak_20260910_sub_pull_state` — 10 列，约 235 行，40 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | YES |
| `current_interval` | integer | — | YES |
| `last_pull_at` | text | — | YES |
| `last_post_ids` | text | — | YES |
| `last_repeat_rate` | double precision | — | YES |
| `empty_streak` | integer | — | YES |
| `repeat_full_streak` | integer | — | YES |
| `paused_at` | text | — | YES |
| `created_at` | text | — | YES |
| `last_max_utc` | integer | — | YES |

### `bak_20260910_wet_shavers` — 6 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | YES |
| `avg_hit` | double precision | — | YES |
| `query_count` | integer | — | YES |
| `last_observed` | text | — | YES |
| `status` | text | — | YES |
| `created_at` | text | — | YES |

### `bak_20260910_wet_shavers_pullstate` — 10 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | YES |
| `current_interval` | integer | — | YES |
| `last_pull_at` | text | — | YES |
| `last_post_ids` | text | — | YES |
| `last_repeat_rate` | double precision | — | YES |
| `empty_streak` | integer | — | YES |
| `repeat_full_streak` | integer | — | YES |
| `paused_at` | text | — | YES |
| `created_at` | text | — | YES |
| `last_max_utc` | integer | — | YES |

### `comment_fetch_log` — 3 列，约 2194 行，272 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `post_id` | text | — | NO |
| `n_comments` | integer | 0 | YES |
| `fetched_at` | text | — | YES |

约束：`comment_fetch_log_pkey` PRIMARY KEY (post_id)

索引：`UNIQUE INDEX comment_fetch_log_pkey`

### `comment_store` — 11 列，约 50016 行，89 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `comment_id` | text | — | NO |
| `post_id` | text | '' | YES |
| `sub` | text | '' | YES |
| `author` | text | '' | YES |
| `body` | text | '' | YES |
| `url` | text | '' | YES |
| `kw` | text | '' | YES |
| `score` | integer | 0 | YES |
| `fetched_at` | text | — | YES |
| `matched_at` | text | '' | YES |
| `tsv` | tsvector | — | YES |

约束：`comment_store_pkey` PRIMARY KEY (comment_id)

索引：`UNIQUE INDEX comment_store_pkey`；`INDEX idx_comment_post_id`；`INDEX idx_comment_tsv_gin`

### `comment_store_fts` — 1 列，约 -1 行，8192 bytes

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `body` | text | — | YES |

### `comment_store_fts_config` — 2 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `k` | text | — | NO |
| `v` | text | — | YES |

约束：`comment_store_fts_config_pkey` PRIMARY KEY (k)

索引：`UNIQUE INDEX comment_store_fts_config_pkey`

### `comment_store_fts_content` — 2 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `c0` | text | — | YES |

约束：`comment_store_fts_content_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX comment_store_fts_content_pkey`

### `comment_store_fts_data` — 2 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `block` | bytea | — | YES |

约束：`comment_store_fts_data_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX comment_store_fts_data_pkey`

### `comment_store_fts_docsize` — 2 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `sz` | bytea | — | YES |

约束：`comment_store_fts_docsize_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX comment_store_fts_docsize_pkey`

### `comment_store_fts_idx` — 3 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `segid` | text | — | NO |
| `term` | text | — | NO |
| `pgno` | text | — | YES |

约束：`comment_store_fts_idx_pkey` PRIMARY KEY (segid, term)

索引：`UNIQUE INDEX comment_store_fts_idx_pkey`

### `credit_logs` — 9 列，约 6 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('credit_logs_id_seq'::regclass) | YES |
| `api_key` | text | — | NO |
| `amount_usd` | double precision | — | NO |
| `provider` | text | — | NO |
| `provider_sub_id` | text | — | NO |
| `credit_type` | text | '' | YES |
| `ts` | text | — | NO |
| `currency` | text | 'usd' | YES |
| `amount_cny` | real | 0 | YES |

约束：`uq_credit_provider_sub` UNIQUE (provider, provider_sub_id)

索引：`UNIQUE INDEX uq_credit_provider_sub`

### `delivered_log` — 14 列，约 868 行，1536 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('delivered_log_id_seq'::regclass) | YES |
| `api_key` | text | — | NO |
| `url` | text | — | NO |
| `ts` | text | — | NO |
| `title` | text | '' | YES |
| `subreddit` | text | '' | YES |
| `outcome` | text | '' | YES |
| `marked_at` | text | '' | YES |
| `revisit_count` | integer | 0 | YES |
| `last_revisit` | text | '' | YES |
| `sub_id` | integer | 0 | YES |
| `url_hash` | text | '' | YES |
| `body` | text | '' | YES |
| `post_id` | text | '' | YES |

索引：`UNIQUE INDEX uq_delivered_log`

### `delivered_log_bak_20260903` — 11 列，约 644 行，264 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | YES |
| `api_key` | text | — | YES |
| `url` | text | — | YES |
| `ts` | text | — | YES |
| `title` | text | — | YES |
| `subreddit` | text | — | YES |
| `outcome` | text | — | YES |
| `marked_at` | text | — | YES |
| `revisit_count` | integer | — | YES |
| `last_revisit` | text | — | YES |
| `sub_id` | integer | — | YES |

### `distilled_rules` — 6 列，约 345 行，64 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('distilled_rules_id_seq'::regclass) | YES |
| `phrase` | text | — | YES |
| `freq` | integer | — | YES |
| `category` | text | '' | YES |
| `status` | text | ''pending'' | YES |
| `ts` | text | — | YES |

### `email_verifications` — 6 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `email` | text | — | NO |
| `code` | text | — | YES |
| `created_at` | text | — | YES |
| `verified` | integer | 0 | YES |
| `fail_count` | integer | 0 | YES |
| `locked_until` | text | — | YES |

约束：`email_verifications_pkey` PRIMARY KEY (email)

索引：`UNIQUE INDEX email_verifications_pkey`

### `eval_pool` — 13 列，约 3839 行，6872 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('eval_pool_id_seq'::regclass) | YES |
| `product` | text | — | YES |
| `type` | text | — | YES |
| `url` | text | — | YES |
| `post_title` | text | — | YES |
| `text_full` | text | — | YES |
| `ts` | text | — | YES |
| `llm_relevant` | integer | — | YES |
| `llm_is_signal` | integer | — | YES |
| `llm_score` | integer | — | YES |
| `llm_reason` | text | — | YES |
| `judged_ts` | text | — | YES |
| `trained` | integer | 0 | YES |

### `expansion_feedback` — 7 列，约 178 行，64 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('expansion_feedback_id_seq'::regclass) | YES |
| `product` | text | — | YES |
| `kw` | text | — | YES |
| `angle` | text | — | YES |
| `avg_relevant` | double precision | — | YES |
| `n_posts` | integer | — | YES |
| `ts` | text | — | YES |

### `feedback_trust` — 3 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `api_key` | text | — | NO |
| `trust_rate` | double precision | '1' | YES |
| `checked_at` | text | '' | YES |

约束：`feedback_trust_pkey` PRIMARY KEY (api_key)

索引：`UNIQUE INDEX feedback_trust_pkey`

### `inbound_mail` — 12 列，约 -1 行，136 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('inbound_mail_id_seq'::regclass) | NO |
| `uid` | integer | — | YES |
| `msg_id` | text | — | YES |
| `sender` | text | — | YES |
| `subject` | text | — | YES |
| `body` | text | — | YES |
| `is_business` | integer | 1 | YES |
| `processed` | integer | 0 | YES |
| `received_at` | text | — | YES |
| `created_at` | text | — | YES |
| `is_bounce` | integer | 0 | YES |
| `bounce_for` | text | '' | YES |

约束：`inbound_mail_pkey` PRIMARY KEY (id)；`inbound_mail_uid_key` UNIQUE (uid)

索引：`UNIQUE INDEX inbound_mail_pkey`；`UNIQUE INDEX inbound_mail_uid_key`

### `industries` — 3 列，约 52 行，48 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `industry_id` | bigint | nextval('industries_new_industry_id_seq'::regclass) | NO |
| `name` | text | — | NO |
| `created_at` | text | — | YES |

约束：`industries_new_pkey` PRIMARY KEY (industry_id)；`industries_new_name_key` UNIQUE (name)

索引：`UNIQUE INDEX industries_new_name_key`；`UNIQUE INDEX industries_new_pkey`

### `industry_keywords` — 5 列，约 2988 行，432 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `industry_id` | integer | — | NO |
| `kw` | text | — | NO |
| `source` | text | ''seed'' | YES |
| `hit_count` | integer | 0 | YES |
| `status` | text | ''active'' | YES |

约束：`industry_keywords_pkey` PRIMARY KEY (industry_id, kw)

索引：`UNIQUE INDEX industry_keywords_pkey`

### `job_queue` — 12 列，约 5 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('job_queue_id_seq'::regclass) | YES |
| `sub_id` | integer | — | NO |
| `api_key` | text | — | NO |
| `product` | text | — | NO |
| `priority` | integer | 2 | YES |
| `status` | text | ''pending'' | YES |
| `attempts` | integer | 0 | YES |
| `max_attempts` | integer | 4 | YES |
| `next_run_at` | text | '' | YES |
| `last_error` | text | '' | YES |
| `created_at` | text | — | YES |
| `updated_at` | text | '' | YES |

索引：`INDEX idx_job_pick`

### `keyword_monitor` — 7 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `kw` | text | — | NO |
| `source_products` | text | '' | YES |
| `avg_hit` | double precision | '0' | YES |
| `query_count` | integer | 0 | YES |
| `last_observed` | text | '' | YES |
| `status` | text | ''active'' | YES |
| `created_at` | text | '' | YES |

约束：`keyword_monitor_pkey` PRIMARY KEY (kw)

索引：`UNIQUE INDEX keyword_monitor_pkey`

### `kw_backup` — 10 列，约 6793 行，1616 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('kw_backup_id_seq'::regclass) | YES |
| `kw` | text | — | NO |
| `avg_score` | double precision | '0' | YES |
| `n_candidates` | integer | 0 | YES |
| `n_pooled` | integer | 0 | YES |
| `hit_rate` | double precision | '0' | YES |
| `replaced_by` | text | '' | YES |
| `product` | text | '' | YES |
| `replaced_at` | text | '' | YES |
| `status` | text | ''pending'' | YES |

### `kw_feedback` — 9 列，约 6711 行，1520 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `kw` | text | — | NO |
| `angle` | text | '' | YES |
| `query_count` | integer | 0 | YES |
| `hit_count` | integer | 0 | YES |
| `avg_score` | double precision | '0' | YES |
| `last_observed` | text | '' | YES |
| `status` | text | ''active'' | YES |
| `n_candidates` | integer | 0 | YES |
| `n_pooled` | integer | 0 | YES |

约束：`kw_feedback_pkey` PRIMARY KEY (kw)

索引：`UNIQUE INDEX kw_feedback_pkey`

### `lead_pool` — 20 列，约 104174 行，99 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('lead_pool_id_seq'::regclass) | NO |
| `sub_id` | integer | — | NO |
| `api_key` | text | — | NO |
| `url` | text | — | NO |
| `title` | text | '' | YES |
| `subreddit` | text | '' | YES |
| `score` | integer | 0 | YES |
| `reason` | text | '' | YES |
| `intent` | text | '' | YES |
| `status` | text | ''new'' | YES |
| `created_at` | text | — | YES |
| `delivered_at` | text | '' | YES |
| `kw` | text | '' | YES |
| `sent_at` | text | '' | YES |
| `comment_id` | text | '' | YES |
| `kw_type` | text | 'tail' | YES |
| `body` | text | '' | YES |
| `claimed_by` | text | '' | YES |
| `first_claimed_at` | text | '' | YES |
| `url_hash` | text | '' | YES |

约束：`lead_pool_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX lead_pool_pkey`；`UNIQUE INDEX uq_lead_pool_sub_urlhash`

### `llm_usage` — 11 列，约 68799 行，8600 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('llm_usage_id_seq'::regclass) | YES |
| `ts` | text | — | NO |
| `model` | text | '' | YES |
| `caller` | text | '' | YES |
| `prompt_tokens` | integer | 0 | YES |
| `completion_tokens` | integer | 0 | YES |
| `ok` | integer | 1 | YES |
| `err` | text | '' | YES |
| `err_ms` | integer | 0 | YES |
| `cache_hit_tokens` | integer | 0 | YES |
| `cache_miss_tokens` | integer | 0 | YES |

### `mcp_usage` — 3 列，约 1219 行，224 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `ts_hour` | text | — | NO |
| `tool` | text | — | NO |
| `req_count` | integer | 0 | YES |

约束：`mcp_usage_pkey` PRIMARY KEY (ts_hour, tool)

索引：`UNIQUE INDEX mcp_usage_pkey`

### `notification_log` — 6 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('notification_log_id_seq'::regclass) | YES |
| `api_key` | text | — | NO |
| `sub_id` | integer | — | NO |
| `n_leads` | integer | 0 | YES |
| `week` | text | '' | YES |
| `sent_at` | text | '' | YES |

约束：`uq_notification_log` UNIQUE (api_key, sub_id, week)

索引：`UNIQUE INDEX uq_notification_log`

### `optimize_events` — 12 列，约 2526 行，632 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('optimize_events_id_seq'::regclass) | YES |
| `ts` | text | — | YES |
| `date` | text | — | YES |
| `api_key` | text | '' | YES |
| `tier` | text | '' | YES |
| `product` | text | '' | YES |
| `product_id` | integer | 0 | YES |
| `outcome` | text | ''optimized'' | YES |
| `reason` | text | '' | YES |
| `n_new_kw` | integer | 0 | YES |
| `n_new_sub` | integer | 0 | YES |
| `n_replaced` | integer | 0 | YES |

### `optimize_log` — 9 列，约 1391 行，344 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('optimize_log_id_seq'::regclass) | YES |
| `date` | text | — | NO |
| `api_key` | text | — | NO |
| `tier` | text | — | YES |
| `product` | text | — | YES |
| `n_new_kw` | integer | 0 | YES |
| `n_new_sub` | integer | 0 | YES |
| `n_replaced` | integer | 0 | YES |
| `ts` | text | — | YES |

### `outreach_log` — 7 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | bigint | nextval('outreach_log_id_seq'::regclass) | NO |
| `ts` | text | — | YES |
| `to_addr` | text | — | YES |
| `subject` | text | '' | YES |
| `ok` | integer | 1 | YES |
| `resend_id` | text | '' | YES |
| `note` | text | '' | YES |

约束：`outreach_log_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX outreach_log_pkey`

### `outreach_queue` — 9 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('outreach_queue_id_seq'::regclass) | YES |
| `startup_id` | integer | — | YES |
| `to_addr` | text | — | YES |
| `subject` | text | '' | YES |
| `body` | text | '' | YES |
| `status` | text | ''pending'' | YES |
| `top3` | text | '' | YES |
| `created_at` | text | '' | YES |
| `sent_at` | text | '' | YES |

### `pd_cursor` — 2 列，约 1 行，64 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `key` | text | — | NO |
| `value` | text | — | YES |

约束：`pd_cursor_pkey` PRIMARY KEY (key)

索引：`UNIQUE INDEX pd_cursor_pkey`

### `post_store` — 12 列，约 1476282 行，2095 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `post_id` | text | — | NO |
| `sub` | text | — | YES |
| `title` | text | '' | YES |
| `body` | text | '' | YES |
| `author` | text | '' | YES |
| `score` | integer | 0 | YES |
| `comments_count` | integer | 0 | YES |
| `created_utc` | integer | 0 | YES |
| `fetched_at` | text | — | YES |
| `url` | text | '' | YES |
| `pid` | bigint | nextval('post_store_pid_seq'::regclass) | NO |
| `tsv` | tsvector | — | YES |

约束：`post_store_pkey` PRIMARY KEY (post_id)

索引：`INDEX idx_post_sub_utc`；`INDEX idx_post_tsv_gin`；`UNIQUE INDEX post_store_pkey`

### `post_store_fts` — 2 列，约 11076 行，6472 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `title` | text | — | YES |
| `body` | text | — | YES |

### `post_store_fts_config` — 2 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `k` | text | — | NO |
| `v` | text | — | YES |

约束：`post_store_fts_config_pkey` PRIMARY KEY (k)

索引：`UNIQUE INDEX post_store_fts_config_pkey`

### `post_store_fts_content` — 3 列，约 11076 行，6792 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `c0` | text | — | YES |
| `c1` | text | — | YES |

约束：`post_store_fts_content_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX post_store_fts_content_pkey`

### `post_store_fts_data` — 2 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `block` | bytea | — | YES |

约束：`post_store_fts_data_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX post_store_fts_data_pkey`

### `post_store_fts_docsize` — 2 列，约 11076 行，704 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | — | NO |
| `sz` | bytea | — | YES |

约束：`post_store_fts_docsize_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX post_store_fts_docsize_pkey`

### `post_store_fts_idx` — 3 列，约 1203 行，168 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `segid` | text | — | NO |
| `term` | text | — | NO |
| `pgno` | text | — | YES |

约束：`post_store_fts_idx_pkey` PRIMARY KEY (segid, term)

索引：`UNIQUE INDEX post_store_fts_idx_pkey`

### `product_industries` — 2 列，约 261 行，56 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `product_id` | integer | — | NO |
| `industry_id` | integer | — | NO |

约束：`product_industries_pkey` PRIMARY KEY (product_id, industry_id)

索引：`UNIQUE INDEX product_industries_pkey`

### `product_keywords` — 12 列，约 12347 行，3096 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `product_id` | integer | — | NO |
| `kw` | text | — | NO |
| `status` | text | ''active'' | YES |
| `created_at` | text | — | YES |
| `removed_at` | text | '' | YES |
| `kw_type` | text | 'tail' | YES |
| `query_count` | integer | 0 | YES |
| `hit_count` | integer | 0 | YES |
| `n_pooled` | integer | 0 | YES |
| `avg_score` | real | 0 | YES |
| `last_observed` | text | (chr(39) || chr(39)) | YES |
| `source` | text | 'auto' | YES |

约束：`product_keywords_pkey` PRIMARY KEY (product_id, kw)

索引：`UNIQUE INDEX product_keywords_pkey`

### `product_sub_list` — 4 列，约 1000 行，200 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub_id` | integer | — | NO |
| `sub` | text | — | NO |
| `added_at` | text | '' | YES |
| `source` | text | 'agent' | YES |

约束：`product_sub_list_pkey` PRIMARY KEY (sub_id, sub)

索引：`UNIQUE INDEX product_sub_list_pkey`

### `product_subs` — 15 列，约 235 行，400 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('product_subs_id_seq'::regclass) | YES |
| `api_key` | text | — | NO |
| `product` | text | — | NO |
| `status` | text | ''active'' | YES |
| `created_at` | text | — | YES |
| `last_run_at` | text | '' | YES |
| `last_run_n` | integer | 0 | YES |
| `total_leads` | integer | 0 | YES |
| `sd_json` | text | '' | YES |
| `product_id` | integer | 0 | YES |
| `product_en` | text | '' | YES |
| `enable_competitor_kw` | integer | 1 | YES |
| `track_type` | text | ''outreach'' | YES |
| `domain` | text | '' | YES |
| `signal_min_weight` | integer | 25 | YES |

约束：`uq_product_subs_key_prod` UNIQUE (api_key, product)

索引：`UNIQUE INDEX uq_product_subs_key_prod`

### `products` — 3 列，约 217 行，152 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `product_id` | integer | nextval('products_product_id_seq'::regclass) | NO |
| `name` | text | — | YES |
| `created_at` | text | — | YES |

约束：`products_pkey` PRIMARY KEY (product_id)；`uq_products_name` UNIQUE (name)

索引：`UNIQUE INDEX products_pkey`；`UNIQUE INDEX uq_products_name`

### `recall_trace` — 10 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('recall_trace_id_seq'::regclass) | YES |
| `product` | text | — | YES |
| `m3_kws` | text | — | YES |
| `used_kws` | text | — | YES |
| `db_hits_before_exclude` | integer | — | YES |
| `source_status` | text | — | YES |
| `returned_posts` | text | — | YES |
| `returned_count` | integer | — | YES |
| `delivered_count` | integer | — | YES |
| `ts` | text | — | YES |

### `run_log` — 7 列，约 154969 行，54 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | bigint | nextval('run_log_id_seq'::regclass) | NO |
| `ts` | text | — | NO |
| `event` | text | — | NO |
| `product` | text | '' | YES |
| `ok` | integer | 1 | YES |
| `detail` | text | '' | YES |
| `err` | text | '' | YES |

约束：`run_log_pkey` PRIMARY KEY (id)

索引：`UNIQUE INDEX run_log_pkey`

### `scored_posts` — 5 列，约 334393 行，56 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('scored_posts_id_seq'::regclass) | YES |
| `sub_id` | integer | — | NO |
| `url` | text | — | NO |
| `score` | integer | 0 | YES |
| `scored_at` | text | '' | YES |

### `scoring_feedback` — 15 列，约 20018 行，7024 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('scoring_feedback_id_seq'::regclass) | YES |
| `api_key` | text | — | NO |
| `sub_id` | integer | 0 | YES |
| `lead_id` | integer | 0 | YES |
| `url` | text | '' | YES |
| `user_verdict` | text | '' | YES |
| `user_score` | integer | 0 | YES |
| `user_reason` | text | '' | YES |
| `kw` | text | '' | YES |
| `sys_verdict` | text | '' | YES |
| `sys_score` | integer | 0 | YES |
| `scored_at` | text | '' | YES |
| `consumed` | integer | 0 | YES |
| `reply` | text | '' | YES |
| `replied_at` | text | '' | YES |

### `search_cache` — 3 列，约 -1 行，144 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `keyword` | text | — | NO |
| `results_json` | text | — | YES |
| `ts` | text | — | YES |

约束：`search_cache_pkey` PRIMARY KEY (keyword)

索引：`UNIQUE INDEX search_cache_pkey`

### `source_circuit` — 4 列，约 3 行，104 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `source` | text | — | NO |
| `state` | text | ''closed'' | YES |
| `fail_streak` | integer | 0 | YES |
| `next_probe_at` | text | '' | YES |

约束：`source_circuit_pkey` PRIMARY KEY (source)

索引：`UNIQUE INDEX source_circuit_pkey`

### `source_health` — 7 列，约 932305 行，96 MB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('source_health_id_seq'::regclass) | YES |
| `source` | text | — | YES |
| `ok` | integer | — | YES |
| `n` | integer | — | YES |
| `t` | double precision | — | YES |
| `product` | text | — | YES |
| `ts` | text | — | YES |

### `startup_pipeline` — 15 列，约 111 行，56 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('startup_pipeline_id_seq'::regclass) | YES |
| `name` | text | — | YES |
| `domain` | text | — | YES |
| `source` | text | '' | YES |
| `source_url` | text | '' | YES |
| `founder` | text | '' | YES |
| `email` | text | '' | YES |
| `email_status` | text | ''pending'' | YES |
| `email_source` | text | '' | YES |
| `sub_id` | integer | 0 | YES |
| `sub_status` | text | ''pending'' | YES |
| `candidates` | integer | 0 | YES |
| `email_sent_at` | text | '' | YES |
| `reply_status` | text | '' | YES |
| `created_at` | text | '' | YES |

### `sub_catalog` — 14 列，约 27637 行，10224 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | bigint | nextval('sub_catalog_id_seq'::regclass) | NO |
| `display_name` | text | — | NO |
| `subscribers` | integer | 0 | YES |
| `active_users` | integer | '-1' | YES |
| `num_posts` | integer | '-1' | YES |
| `public_description` | text | '' | YES |
| `created_utc` | integer | 0 | YES |
| `over18` | integer | 0 | YES |
| `topic_kw` | text | '' | YES |
| `topic_score` | integer | 0 | YES |
| `fetched` | integer | 0 | YES |
| `posts_90d` | integer | '-1' | YES |
| `listed_at` | text | — | NO |
| `updated_at` | text | — | NO |

约束：`sub_catalog_pkey` PRIMARY KEY (id)；`sub_catalog_display_name_key` UNIQUE (display_name)

索引：`UNIQUE INDEX sub_catalog_display_name_key`；`UNIQUE INDEX sub_catalog_pkey`

### `sub_discovery_log` — 8 列，约 38 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub_id` | integer | — | NO |
| `n_candidates` | integer | 0 | YES |
| `n_catalog` | integer | 0 | YES |
| `n_llm` | integer | 0 | YES |
| `n_pulled` | integer | 0 | YES |
| `pulled` | text | '[]' | YES |
| `err` | text | '' | YES |
| `discovered_at` | text | — | YES |

约束：`sub_discovery_log_pkey` PRIMARY KEY (sub_id)

索引：`UNIQUE INDEX sub_discovery_log_pkey`

### `sub_feedback` — 9 列，约 1430 行，936 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | NO |
| `query_count` | integer | 0 | YES |
| `hit_count` | integer | 0 | YES |
| `avg_score` | double precision | '0' | YES |
| `last_observed` | text | '' | YES |
| `status` | text | ''active'' | YES |
| `n_candidates` | integer | 0 | YES |
| `n_pooled` | integer | 0 | YES |
| `top_kws` | text | '' | YES |

约束：`sub_feedback_pkey` PRIMARY KEY (sub)

索引：`UNIQUE INDEX sub_feedback_pkey`

### `sub_monitor` — 6 列，约 1429 行，256 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | NO |
| `avg_hit` | double precision | '0' | YES |
| `query_count` | integer | 0 | YES |
| `last_observed` | text | '' | YES |
| `status` | text | ''active'' | YES |
| `created_at` | text | '' | YES |

约束：`sub_monitor_pkey` PRIMARY KEY (sub)

索引：`UNIQUE INDEX sub_monitor_pkey`

### `sub_optimize_log` — 7 列，约 51 行，64 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('sub_optimize_log_id_seq'::regclass) | YES |
| `date` | text | — | YES |
| `api_key` | text | '' | YES |
| `product` | text | '' | YES |
| `n_new_sub` | integer | 0 | YES |
| `n_replaced_sub` | integer | 0 | YES |
| `ts` | text | — | YES |

### `sub_pull_request` — 11 列，约 27 行，48 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | bigint | nextval('sub_pull_request_id_seq'::regclass) | NO |
| `sub` | text | — | NO |
| `req_sub_id` | integer | 0 | YES |
| `status` | text | 'pending' | YES |
| `created_at` | text | '' | YES |
| `started_at` | text | '' | YES |
| `finished_at` | text | '' | YES |
| `n_posts` | integer | 0 | YES |
| `n_comments` | integer | 0 | YES |
| `err` | text | '' | YES |
| `days` | integer | 7 | YES |

约束：`sub_pull_request_pkey` PRIMARY KEY (id)；`sub_pull_request_sub_key` UNIQUE (sub)

索引：`UNIQUE INDEX sub_pull_request_pkey`；`UNIQUE INDEX sub_pull_request_sub_key`

### `sub_pull_state` — 10 列，约 234 行，1144 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | NO |
| `current_interval` | integer | 600 | YES |
| `last_pull_at` | text | '' | YES |
| `last_post_ids` | text | ''{}'' | YES |
| `last_repeat_rate` | double precision | '0' | YES |
| `empty_streak` | integer | 0 | YES |
| `repeat_full_streak` | integer | 0 | YES |
| `paused_at` | text | '' | YES |
| `created_at` | text | — | YES |
| `last_max_utc` | integer | 0 | YES |

约束：`sub_pull_state_pkey` PRIMARY KEY (sub)

索引：`UNIQUE INDEX sub_pull_state_pkey`

### `sub_reserve` — 6 列，约 231 行，344 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `sub` | text | — | NO |
| `tier` | text | 'shallow' | YES |
| `hit_products` | integer | 0 | YES |
| `pooled_posts` | integer | 0 | YES |
| `heat_posts` | integer | 0 | YES |
| `updated_at` | text | — | YES |

约束：`sub_reserve_pkey` PRIMARY KEY (sub)

索引：`UNIQUE INDEX sub_reserve_pkey`

### `subscriptions` — 10 列，约 -1 行，16 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('subscriptions_id_seq'::regclass) | YES |
| `api_key` | text | — | YES |
| `tier` | text | — | YES |
| `status` | text | ''active'' | YES |
| `provider` | text | — | YES |
| `provider_sub_id` | text | — | YES |
| `current_period_start` | text | — | YES |
| `current_period_end` | text | — | YES |
| `plan_price_usd` | double precision | — | YES |
| `created_at` | text | — | YES |

### `supply_demand_cache` — 3 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `product` | text | — | NO |
| `sd_json` | text | — | YES |
| `ts` | text | — | YES |

约束：`supply_demand_cache_pkey` PRIMARY KEY (product)

索引：`UNIQUE INDEX supply_demand_cache_pkey`

### `usage_log` — 6 列，约 506 行，104 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | integer | nextval('usage_log_id_seq'::regclass) | YES |
| `api_key` | text | — | YES |
| `tool` | text | — | YES |
| `cost_usd` | double precision | — | YES |
| `ts` | text | — | YES |
| `leads_used` | integer | 0 | YES |

### `verification_codes` — 6 列，约 -1 行，32 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `email` | text | — | NO |
| `code` | text | — | YES |
| `created_at` | text | — | YES |
| `verified` | integer | 0 | YES |
| `attempts` | integer | 0 | YES |
| `locked_until` | text | — | YES |

约束：`verification_codes_pkey` PRIMARY KEY (email)

索引：`UNIQUE INDEX verification_codes_pkey`

### `word_queue` — 9 列，约 10570 行，2896 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `kw` | text | — | NO |
| `ref_count` | integer | 0 | YES |
| `status` | text | ''pending'' | YES |
| `attempts` | integer | 0 | YES |
| `max_attempts` | integer | 4 | YES |
| `next_run_at` | text | '' | YES |
| `last_error` | text | '' | YES |
| `last_searched_date` | text | '' | YES |
| `created_at` | text | — | YES |

约束：`word_queue_pkey` PRIMARY KEY (kw)

索引：`UNIQUE INDEX word_queue_pkey`

<!-- END AUTO FIELD APPENDIX -->
