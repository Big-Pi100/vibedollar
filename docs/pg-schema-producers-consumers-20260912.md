# vibedollar PG 表结构 + 字段注释 + 生产者/消费者（2026-09-12 快照，含同日三轮清理）

> 权威来源：**线上 PostgreSQL `vibedollar` 库的 information_schema**（不是代码里的建表语句 ——
> 生产库经历过迁移/手工加列，代码不一定完整反映现状）。
> 逐表生成脚本：`scripts/schema_audit/dump_schema.py`（只读）；表→写入者/读取者 自动映射：
> `scripts/schema_audit/schema_map.py` → `_tools/schema_map.md`。
> **本文档反映清理后的状态**：快照时间 2026-09-12 23:1x —— 清理前 76 张 →
> 第一轮清理后 45 张 → 第二轮（词搜队列 + 行业词链）后 41 张 →
> **第三轮（优化域死表 + 词变更日志）后 38 张**
> （三轮清理的过程、备份与证据见 §4、§4.7、§4.9）。

## 0. 口径与复算

| 项 | 口径 |
|---|---|
| 表数 | **38**（76 → 45[§4] → 41[§4.7] → 38[§4.9]；共删除 39 张遗留/废弃表，新增 1 张 `kw_change_log`） |
| 行数 | `pg_class.reltuples` **估计值**（`-1` = 从未 ANALYZE，通常是空表或新建表）；关键表另有实测精确值 |
| 体积 | `pg_total_relation_size`（含索引） |
| 生产者 | 代码里对该表出现 `INSERT / UPDATE / DELETE / CREATE / ALTER` 的文件 + 所在函数 |
| 消费者 | 代码里 `FROM / JOIN` 该表的文件 + 所在函数 |
| 扫描范围 | 仓库内 `*.py` / `*.sh`，排除 `_tools/ backup/ docs/ site/ knowledge/ .workbuddy/`；**测试文件单独标注** `tests/` |
| 已知盲区 | ① 动态拼表名（f-string）扫不到；② 只读视图/手工 SQL（psql 直连）扫不到；③ `_srv_mcp.py`（仓库根）是**已停用的旧副本**，出现即标 legacy；④ **快照以应用角色 `vibedollar` 视角取** —— superuser 独有的表对它不可见（2026-09-12 就漏掉一张 `lead_pool_bak_20260827`，见 §4.4）→ 复核用 `sudo -u postgres psql -d vibedollar -c '\dt'` |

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
python scripts/schema_audit/doc_coverage_check.py    # → 校验 38 表无遗漏
```

## 0.1 2026-09-12 清理结果（owner 定调"先清理，清理后更新文档"）

| 项 | 结果 |
|---|---|
| 删除表数 | **32**（脚本批量 31 + 手工补 1 张 superuser 独有表，见 §4.4） |
| 表数 | **76 → 45**（应用角色视角与 postgres 视角一致） |
| 执行方式 | `scripts/schema_audit/cleanup_legacy_tables.py`（默认 dry-run；`--apply` 才动手；DROP 不带 CASCADE） |
| 备份 | `backup/legacy_tables_20260912_212320.sql`（21.6 MB，逐表校验覆盖 31 张）＋ `backup/lead_pool_bak_20260827_20260912_212628.sql`（22.3 MB） |
| 关键表校验 | `lead_pool` 105,224 / `delivered_log` 868 / `product_subs` 235 / `api_keys` 34 / `sub_catalog` 27,637 / `comment_store` 50,016 / `scoring_feedback` 20,944 —— **清理前后一致**；`post_store` 1,606,714 → 1,610,119（**实时采集写入**，判据改为"只要求不减少"） |
| 删后体检 | 服务 `mcp-server`/`v3-backend`/`internal_api`/`pool-phase` 全 active；MCP 工具 32 个在位；**PG 全文检索正常**（`post_store.tsv @@ 'saas'` 命中 527、`comment_store` 214）；真实读调用 `vibe_get_delivered` → `ok=true`、`body_src=snapshot`、正文正常；接力在跑（~840 请求/时）；服务日志无异常 |
| 防复发 | 去掉 `sub_system.init_tables` 里 `sub_optimize_log` 的建表（否则死表会复活）；去掉 `scripts/ops/backup.sh` 里无用且留残留的 `_tmp_runlog_export` 建表 |

## 0.2 2026-09-12 第二轮清理（owner 定调「都清理」：词搜队列 + 行业词链）

| 项 | 结果 |
|---|---|
| 删除表数 | **4**：`word_queue`（10,824 行 / 2.9 MB）、`industries`（57）、`industry_keywords`（3,065）、`product_industries`（261） |
| 表数 | **45 → 41** |
| 依据 | `word_queue`：词搜排期腿 2026-09-09 退役后**无决策读取者**（只有巡检读、加词时被写），且 `ref_count` 与真源 drift（表里 29 vs `product_keywords` 聚合最大 6）；行业词链：唯一生产消费方帖驱动 `post_driven_match` 自 2026-08-28 `if False`，83% 行业词 `hit_count=0` |
| 顺序 | **先部署代码再删表**（否则运行中的旧代码一写就崩） |
| 代码改动 | `word_pool`：删 `word_queue` 建表 + add/remove 联动 + 大段死注释，新增 `kw_ref_count(kw)`（真源聚合），`sync_ref_counts` 留兼容桩；`mcp_server`：3 处内联 SQL 去掉；`word_optimizer`：去掉 `sync_ref_counts` 调用；巡检 4 支 + schema 检查 2 支去掉相关数据项；行业脚本 5 支标注退役/重建路径；`deploy_to_ops.sh` 补同步 `ops_check.py`/`inspect_schema.py` |
| 备份 | `backup/legacy_tables_20260912_215410.sql`（888 kB，覆盖 4 张） |
| 停调度 | 业务机 crontab 去掉每周 `verify_mapping.py --sample 15`（审的是一张已删的映射表）；crontab 备份 `/tmp/crontab.bak_20260912_215434` |
| 验证 | 表数 41、被删 4 表不存在；**不复活测试**：触发 `word_pool._conn()` + `add_kw`/`remove_kw` 后 `word_queue` 仍为 0（新代码不再建表）；加词/删词链路实测通过（测试账号 sub375：add→active、remove→removed，测试词已彻底删行）；`ops_check.py` 完整 JSON（rc=0）、`health_check_pg.py`/`health_check_main.py`/`health_probe.py`/`health_probe_schema.py`/`export_runlog.py` 全 rc=0；`verify_mapping.py`/`words_to_pool.py` 按预期 rc=2 报"已退役"；4 服务 active、日志无异常 |
| 运维机 | 用 `deploy_to_ops.sh` 同步（含渲染冒烟"报告渲染成功"），`ops_check.py` 等 4 文件双端 md5 一致；`deploy_to_ops.sh` 自身已更新 FILES 清单 |

> **将来恢复整条链**（阶段 3）的步骤写在 `word_pool.py`/`post_driven_match.py`/
> `words_to_pool.py` 的 docstring 与 §4.7 里：行业侧跑
> `seed_words.py → map_products.py → optimize_industry_words.py` 重建表；
> 词搜侧需从 git 历史恢复 `run_word_searches` 与 `word_pool` 的 ref_count 联动。

## 0.3 2026-09-12 第三轮：优化域死表清理 + 新增词级变更日志（owner 两问驱动）

owner 两问：① `kw_feedback` 与 `kw_backup` 功能是否重叠？② agent 和 app 的词优化日志
有没有记录、能不能找回？审计结论与执行：

| 项 | 结果 |
|---|---|
| 表数 | **41 → 38**（删 4 张 / 新增 1 张 `kw_change_log`；净 −3） |
| 删除表 | `kw_feedback`（6,711 行 / 1.5 MB，停写 2026-08-29 02:06）、`kw_backup`（6,851 行 / 1.6 MB，停写 2026-09-08 10:07）、`optimize_log`（1,483 行 / 344 kB，停写 2026-09-05 12:13）、`eval_pool`（3,839 行 / 6.9 MB，停写 2026-08-19 16:42） |
| 重叠之辩 | 两表**列层面约 60% 重叠**（kw/avg_score/n_candidates/n_pooled），交集词 2,687 / 4,900（55%）；但**职责不重叠**：`kw_feedback` = 活词滚动累计（PK kw，原地累加），`kw_backup` = 废弃词冻结快照 + 状态机（PK id，追加）。关系是**派生**（退役时从 `kw_feedback` 拷一份），不是双写。清掉的理由是**两者都已停写且被取代**，且 `kw_backup` 的唯一用途（回滚依据）随 `rollback_pending` 停用而消失 —— 表内 1,916 行 `pending` 永远不会被处理 |
| 新增表 | `kw_change_log`（按词一行的变更流水：`action`(add/revive/update/remove) + `via` + `source` + `kw_type` + **`api_key`(actor)** + `sub_id` + `product_id` + `batch_id` + `prev_status` + `note`） |
| 根因 | 日志此前挂在**调用方自觉**上（`vibe_keyword_*` 只改 `product_keywords`，写不写日志取决于对方是否再调 `vibe_opt_log`）→ 三条写词路径里 **app UI 手动加停词**（`site/js/app.js:1328/1350`）与**营销 cron 补词**（`sub_operator.py → mkt_keyword_seed → vibe_keyword_add_batch`）**完全无记录** |
| 量化 | 近 14 天词表新增 5,101 vs `optimize_events` Σ`n_new_kw` 2,206 → **覆盖 43%**；09-10 起新增 175 词只留 1 条日志（8 词）；`optimize_events` 最后一条 2026-09-10 00:18 |
| 备份 | `backup/legacy_tables_20260912_230903.sql`（9.55 MB，md5 `9b512b42…`，逐表 COPY 行数 6711/6851/1483/3839 **与库内一致**） |
| 顺序 | **先部署代码（去掉 4 处 CREATE）再删表** —— 否则现役函数每天把表建回来（见 §4.9 复活点） |
| 验证 | 表数 38；**不复活测试**：逐个触发 4 个现役入口（`optimizer._conn` / `feedback._migrate` / `monitoring._migrate` / `word_optimizer._ensure_opt_tables`）+ 真实 `run_product_pipeline(367)` 一轮 → 4 表均未复活、`kw_change_log`/`optimize_events` 健在；`kw_change_log` 四态实测（add/revive/update/remove + batch_id 归组 + 批内重复不记）；`product_keywords.last_observed` 23:09:28 证明 `record_kw` 的 A'' 路径未被清理打断 |
| **顺带修复** | 巡检真跑的那份 `/opt/vibedollar/ops/ops_check.py` 是 **12:39 的旧版**（上一轮的行业清理只进了 `/opt/vibedollar/scripts/ops/`，**不是被执行的那个路径**）→ `quality` 段一直在报 `relation "industry_keywords" does not exist`；本轮一并更新，`quality` 恢复 `{kw_rate: 99.9, status: ✅}`，并把 `opt` 段数据源从死表 `optimize_log` 改为现役 `optimize_events` |

> 详细设计与证据：`docs/kw-change-log-and-opt-domain-cleanup-20260912.md`。
> **未做**：app 端仍只显示 `vibe_sub_health.last_opt` 一行，没有优化历史**列表** UI（独立前端事项）。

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
                    scoring_feedback → consume_feedback(词降权) → product_keywords
                    product_keywords(词表现真源) / sub_feedback(sub 表现) → agent/app 决策
                    kw_change_log(**按词**变更流水: 谁/何时/哪个词/做了什么 — 三个写词工具内部自动写)
                    optimize_events(**按次**决策叙事 + reason) / notification_log(汇总通知)
                    └──────────────────────────────────────────────────────────────────┘
                    ┌────────────────────────── 账号·计费·运维 ─────────────────────────┐
                    api_keys(账号+tier+钱包) subscriptions(计费周期) credit_logs(入账) usage_log(领取出账)
                    verification_codes/email_verifications(注册找回码) mcp_usage/llm_usage/run_log(用量与运行)
                    营销侧: startup_pipeline/outreach_queue/outreach_log/inbound_mail
                    └──────────────────────────────────────────────────────────────────┘
```

**按域的表清单**（清理后 38 张；★ = 核心表，详细注释在 §3）：

| 域 | 表 |
|---|---|
| 账号与计费 | ★`api_keys` ★`subscriptions` ★`credit_logs` ★`usage_log` `mcp_usage` `llm_usage` `verification_codes` `email_verifications` |
| 订阅与词表 | ★`products` ★`product_subs` ★`product_keywords` `product_sub_list` `sub_feedback` `feedback_trust` |
| 采集与语料 | ★`post_store` ★`comment_store` ★`sub_catalog` ★`sub_reserve` ★`sub_pull_state` `sub_pull_request` `sub_monitor` `sub_discovery_log` `comment_fetch_log` `source_health` `source_circuit` `scored_posts` `pd_cursor` |
| 候选与交付 | ★`lead_pool` ★`delivered_log` ★`scoring_feedback` |
| 优化与通知 | ★`kw_change_log`（按词变更流水，2026-09-12 新增） `optimize_events`（按次决策台账） `notification_log` `run_log` |
| 营销 | `startup_pipeline` `outreach_queue` `outreach_log` `inbound_mail` |

> 已删除的三批（§4 第一轮 32 张 + §0.2/§4.7 第二轮 4 张 + §0.3/§4.9 第三轮 4 张）见对应章节；
> §3.7/§3.8 与 §3.2 的 `word_queue` 段保留历史说明，便于对照。
> **行业词链（`industries`/`industry_keywords`/`product_industries`）与 `word_queue` 属第二轮**：它们是
> "阶段 3 可能重建"的表，重建入口保留在 `scripts/industry/*` 与 git 历史里。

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

#### ~~`word_queue`~~ — 全局词池调度（**2026-09-12 已删除**，见 §0.2/§4.7）

历史说明（表已不存在，字段留档供恢复时参考）：约 10,824 行 / 2.9 MB · 主键 `kw`

| 字段 | 含义（当时的语义） |
|---|---|
| `kw` | 词 |
| `ref_count` | 引用该词的活跃订阅数（**=0 即退队**，不再排期搜索） |
| `status` | `pending` / `done` / `failed` |
| `attempts` / `max_attempts` | 尝试次数 / 上限（4） |
| `next_run_at` | 下次可跑时间（退避） |
| `last_error` | 最近错误 |
| `last_searched_date` | 最近搜索日期（**当日去重**：同一天不重复搜） |
| `created_at` | 加入时间 |

- 它本是"一个词被多个订阅共用 → 全局按词搜一次"的排期账本；**词搜腿 2026-09-09 退役**后
  只被写、没有任何决策逻辑读（巡检读它、加词时 upsert 它），且 `ref_count` 与真源
  `product_keywords` 聚合已 drift（表里 29 vs 聚合最大 6）→ 已随第二轮清理 DROP。
- 现在问"这个词还有几个订阅在用" → `word_pool.kw_ref_count(kw)`（真源聚合）。

#### ~~`industries` / `industry_keywords` / `product_industries`~~ — 行业词与产品行业映射（**2026-09-12 已删除**，见 §0.2/§4.7）

历史说明（三张表已不存在；重建入口保留在 `scripts/industry/*`）：
`industries` 约 57 行（主键 `industry_id`，唯一 `name`）｜`industry_keywords` 约 3,065 行（主键 `(industry_id, kw)`）｜`product_industries` 约 261 行（主键 `(product_id, industry_id)`）

| 表.字段 | 含义（当时的语义） |
|---|---|
| `industries.name` / `created_at` | 行业名（如 "SaaS"/"宠物服务"） / 建立时间 |
| `industry_keywords.kw` / `source` | 行业词 / 来源（LLM 生成或人工） |
| `industry_keywords.hit_count` / `status` | 命中数 / `active`/`retired`（低效词由 `retire_ineffective` 退役） |
| `product_industries` | 产品 ↔ 行业 多对多（决定用哪些行业词扩词） |

- 删除依据：唯一生产消费方 `post_driven_match` 自 2026-08-28 起 `if False`（调度注释：
  "行业词入池违背 V2 复兴定调 — 需数据基础 ≥10万条评分-交付，阶段 3 重建"）；
  数据也印证——83% 行业词 `hit_count=0`、映射只有 47/261 条指向仍有活跃订阅的产品、
  472 行 `status` 是字面 `'active'`（带引号的脏值）。
- 恢复：`scripts/industry/seed_words.py → map_products.py → optimize_industry_words.py`。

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

#### `kw_feedback` — 词级效果汇总（**已删除 2026-09-12，§4.9**）
原约 **6,711** 行 / 1.5 MB · 主键 `kw` · 字段 `kw/angle/query_count/hit_count/avg_score/n_candidates/n_pooled/status/last_observed`

- **为什么删**：2026-08-29 的 A'' 方案把词表现列并入 `product_keywords`（按 `product_id` 隔离）
  后本表**停写**（最后写入 2026-08-29 02:06），消费者 `feedback.summary` 零活调用。
- **与 `kw_backup` 的关系**（owner 问的"是否重叠"）：列层面约 60% 重叠、交集词 2,687/4,900（55%），
  但职责不同 —— 本表是**活词的滚动累计**（一词一行、原地累加），`kw_backup` 是**废弃词的冻结快照**
  （一词多行、追加），且后者由本表**派生**（退役时拷一份），不是双写。
- **词表现现在的真源**：`product_keywords` 的 `query_count/hit_count/n_pooled/avg_score/last_observed`
  （`pipeline/feedback.py::record_kw(product_id>0)` 写）。
- 代码去向：`feedback._migrate` 的建表已去掉（**曾是每日复活点**：`product_match → record_kw → _conn`）；
  `record_kw` 的 `product_id<=0` 旧路径改显式 no-op（已核两个调用方恒传真实 product_id）。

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
| `sub` / `author` / `body` / `url` | 版块 / 作者 / 评论文本 / 评论链接（**各自独立列** —— 本节把同义短列合并成一行只是排版，不是 JSON 容器列） |
| `score` | 匹配分（写入恒 0；仅在显式 limit 时作确定性排序用） |
| `fetched_at` / `matched_at` | 采集 / 匹配时间（`matched_at` = 已入池去重水位） |
| `tsv` | 生成列全文检索（**仅由 `body` 生成**） |

> **2026-09-13 去掉 `kw` 列**（owner 定调）：该列建表时就有，但上游评论载荷
> （`fetch_subreddit_comments_roll` / `fetch_post_comments`）从不带 `kw`，`upsert_comments`
> 写入的**恒为空串**（线上 50,016 行 **全空**）→ 死列。词维度的评论表现由
> `lead_pool.kw` + `product_keywords` 表现列承载。备份
> `backup/comment_store_pre_dropkw_20260913_103649.sql`（20.9 MB，逐行校验 50,016 行一致）。
> 同批改掉：`post_store.init_tables` 的建表语句与 `upsert_comments` 的 INSERT、测试夹具。

- **生产者**：`post_store.py::upsert_comments` ← 两条采集腿：
  ① **按 sub 批量取货（现役）**：`sub_pull.run_bulk_pull_once` → `fetch_subreddit_comments_roll`
  （加 sub 到清单即入队；`enqueue_bulk_pull` 对**已在池**的 sub 直接跳过 → 只有新 sub 才有新评论）；
  ② 按帖富集 `comment_enrich.run_batch`（源 = `lead_pool` 近 N 天候选帖）——
  **2026-09-09 (v2.2) 已从调度退役**，现仅手动 CLI：`v3_scheduler --comments [--limit N]`。
  ⚠️ 实测：`comment_store` 最后写入 **2026-09-10 18:24** —— 两条腿一停一"只在新增 sub 时触发"
  → 评论语料 3 天未增长（而帖有接力增量）。owner 2026-09-13 定调：**评论也用 sub 做锚点**
  （按订阅搜索面清单里的 sub 刷新），待补。
- **消费者**：`product_match.py::_match_comments`（评论线索来源：**关键词 FTS + `LOWER(sub) IN
  订阅清单` + `matched_at=''`，`post_id` 不在匹配条件里**）、`mcp_server.py::vibe_leads`
  （按 `comment_id` 取正文）、`metrics.py::delivered_body`（第 4 来源：按 `post_id`+`url` 定位）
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

#### `optimize_log` / `optimize_events` — 优化动作台账（**2026-09-12 核过"还活着吗"**）

| 表 | 实测 | 结论 |
|---|---|---|
| `optimize_events` | **现役**（2026-09-12 23:08 仍有写入）；历史 2,739 行 | **活着**：`mcp_server.vibe_opt_log`（agent/app 的**按次**决策事件 + reason ≤800 字）是主写入方，`word_optimizer._record_opt_event` 亦写（规则退役，调度已停）。消费者：`vibe_sub_health.last_opt`、`scripts/ops/ops_check.py` 9a 段（2026-09-12 起，原来读死表 `optimize_log`）。**建表已迁到 `mcp_server._init_db`**（自持，不再依赖 `_ensure_opt_tables` 的调用时机） |
| `optimize_log` | 1,483 行，max **2026-09-05 12:13** | **已删除（§4.9）**：写入方（`optimizer.optimize_daily` 等）早已注释；曾经的读点 `commitment_guard._today_opt_count()` 是**零调用死代码**，已随表一起删除 |

字段（历史）：`date`/`api_key`/`tier`/`product`、`n_new_kw`/`n_new_sub`/`n_replaced`、
`optimize_events.outcome`/`reason`。`sub_optimize_log` 已于第一轮清理（§4）。

> **分工（2026-09-12 定稿）**：`optimize_events` = **按次**决策叙事；`kw_change_log` = **按词**
> 变更流水。两者**不合并**（粒度不同，混在一张表会让"谁改了这个词"和"为什么这一轮这么调"互相污染）。
>
> **消费者（2026-09-12 晚补）**：`mcp_server.vibe_kw_history(subscription_id, limit)` 把两者
> 合并成一条时间线 → **app 词表 tab「优化历史」/ skill agent / 营销自建 agent 共用同一读面**
> （见 `docs/marketing-client-alignment-and-kw-history-20260912.md`）。营销端补种现在也写
> `optimize_events`（`mkt_keyword_seed._log_opt`），故营销动作在健康查询与巡检 `opt` 段同样可见。

#### `notification_log` — 新线索邮件通知去重（**曾长期失效，2026-09-12 修复**）
0 行 / 16 kB · 唯一 `(api_key, sub_id, week)`
| 字段 | 含义 |
|---|---|
| `api_key` / `sub_id` | 收件账号 / 订阅 |
| `n_leads` | 本次通知条数 |
| `week` | 去重键（**实际写的是日期** `YYYY-MM-DD`） |
| `sent_at` | 发送时间 |

- 生产者/消费者：`v3_scheduler.py::check_lead_notifications`（每日；受 `api_keys.notify_leads` 控制，
  门槛 `NOTIFY_MIN_LEADS=100` 条未领取候选 `status='new'` 的订阅才进汇总）
- **去重口径 = 账号级**（2026-09-12 owner 定调）：`WHERE api_key=? AND week=?` 命中即整账号跳过，
  所以**每账号每天最多 1 封**；但记账仍**每个达标订阅一行**（保留明细，`UNIQUE(api_key,sub_id,week)` 不变）
- **0 行不是因为表没用，而是这个功能从未成功发过信** → 根因、证据与修复见 §4.8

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

#### `eval_pool` — 评估集（**已删除 2026-09-12，§4.9**）
原 3,839 行 / 6.9 MB；`max(ts) = 2026-08-19 16:42`（此后无写入）、`trained` 全为 0

| 字段 | 含义（历史） |
|---|---|
| `product` / `type` / `url` / `post_title` / `text_full` | 产品 / 类型 / 链接 / 标题 / 正文 |
| `llm_relevant` / `llm_is_signal` / `llm_score` / `llm_reason` | LLM 判定（相关/是否信号/分数/理由） |
| `judged_ts` / `trained` | 判定时间 / 是否已用于训练（0/1） |
| `ts` | 入集时间 |

- 读写代码已于 **2026-09-09 注释**（`monitoring.py::eval_add/eval_summary` — "P3 服务端零 LLM 后死链"）
- 唯一相关方是**离线蒸馏工具**（README: 阶段 3 `eval_pool → 规则蒸馏候选`，`vibedollar_v2/tools/distill.py`，人工审阅）
- **删除理由**：停写 + 零消费者；且 `monitoring._migrate` 的建表是**每日复活点**（现役 `update_circuit`
  熔断器每轮搜索都经 `_conn()` 走到）→ 已先去建表再删表。阶段 3 若要重建，脚本可从 git 恢复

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

### 3.7 其他/支撑表

| 表 | 行数·体积 | 状态与说明 |
|---|---|---|
| ~~`kw_backup`~~ | 6,851 行 / 1.6 MB | 词表改动备份（`retire_*`/`rollback_pending` 写）→ **已删（§4.9）**：回滚调度 2026-09-09 停用后，它的唯一用途（回滚依据）消失，1,916 行 `pending` 永不被处理；三个写它的函数（`rollback_pending`/`retire_sick_words`/`retire_zero_hit`）已按 `[废弃]` 惯例停用 |
| `pd_cursor`（见 §3.3） | 1 行 | 仍在用 |
| ~~`job_queue`~~ | 5 行 / 32 kB | **V2 后台任务队列，已停用**（2026-08-19 由 v3-backend 接管）→ **已删（§4）** |
| ~~`keyword_monitor`~~ | 0 行 | 被 `product_keywords` + `word_queue` 取代 → **已删（§4）** |
| ~~`search_cache`~~ / ~~`supply_demand_cache`~~ | 0 行 | 旧缓存，已被 `sd_json`/现役路径取代 → **已删（§4）** |
| ~~`_tmp_runlog_export`~~ | 40,915 行 / 4.7 MB | `backup.sh` 的临时表（建了不读）→ **已删（§4）**，并从脚本里去掉建表 |

### 3.8 备份与影子表（**已全部删除**，见 §4）

历史记录：`bak_20260910_*`（8 张，2026-09-10 评论线/候选线改造前备份）、
`delivered_log_bak_20260903`、`api_keys_wallet_snapshot_20260911_002313`、
`post_store_fts*` 与 `comment_store_fts*`（12 张 SQLite FTS5 影子表 —— PG 侧代码全在
`if not is_pg()` 分支，现役是 `tsv` 生成列）、`lead_pool_bak_20260827`（superuser 独有的
旧 schema 备份，见 §4.4）。

---

## 4. 清理（2026-09-12 已执行）

> 结论先说：**清理不是为了省空间**（全库约 2,562 MB，删掉的 32 张合计约 72 MB，剔除 25 MB 的
> superuser 备份后只占 2%），而是让"看表结构时 76 张里 32 张是噪音"变成一眼可读。
> 真正占空间的是 `post_store` 2,095 MB（82%）+ `lead_pool` 99 MB + `source_health` 96 MB + `comment_store` 89 MB。

### 4.1 删除清单（32 张）

| 组 | 表数 | 体积 | 依据 |
|---|---|---|---|
| 备份/快照表 | 10 | ~6.3 MB | `bak_20260910_*`（8）、`delivered_log_bak_20260903`、`api_keys_wallet_snapshot_20260911_002313` —— 改造均已稳定运行 ≥1 天，且已 pg_dump 留档 |
| FTS 影子表 | 12 | ~7.7 MB | `post_store_fts*`（6）+ `comment_store_fts*`（6）：PG 侧代码全部在 `if not is_pg()` 分支（`post_store.py` L225/243/750/872/898；`scripts/industry/*_fts_hit` 亦有 is_pg 分支），现役是 `tsv` 生成列 |
| 废弃表 | 8 | ~0.5 MB | `job_queue`(V2 停用) / `keyword_monitor`(被 product_keywords+word_queue 取代) / `search_cache` / `supply_demand_cache` / `distilled_rules` / `expansion_feedback` / `recall_trace` / `sub_optimize_log`(写入代码早已注释) |
| 临时导出表 | 1 | 4.7 MB | `_tmp_runlog_export`（`backup.sh` 建了不读） |
| superuser 独有备份 | 1 | 25 MB | `lead_pool_bak_20260827`（§4.4） |

**第一轮不动**：~~`kw_backup`（回滚依据）~~ → **已于第三轮删除（§4.9）**、`pd_cursor`（现役）。

### 4.2 怎么删的（安全三级）

1. **默认 dry-run**：只列清单/行数/体积；`--apply` 才动手。
2. **先备份再删**：`pg_dump` 这 31 张（结构+数据）→ `backup/legacy_tables_20260912_212320.sql`
   （21.6 MB），**逐表校验 dump 里出现该表名**，任一缺失即中止、绝不 DROP。
3. **DROP 不带 CASCADE**：有依赖会直接报错中止（宁可失败也不连带删别人）；删后打印
   before/after 表清单 + 关键表行数对照。

脚本：`scripts/schema_audit/cleanup_legacy_tables.py`。回滚：`psql -f backup/legacy_tables_*.sql`。

### 4.3 验证证据

- **表数 76 → 45**（应用角色与 postgres 视角一致）；
- 关键表行数清理前后一致（见 §0.1 表）；`post_store` 单调增长（采集在跑）；
- **PG 全文检索未受影响**：`post_store.tsv @@ 'saas'` 命中 527、`comment_store` 214；
- **服务与工具**：4 个服务 active、32 个 MCP 工具在位、`vibe_get_delivered` 真实调用
  `ok=true / body_src=snapshot`；
- **接力未受影响**：pool-phase 仍在跑（~840 请求/时），日志无错误。

### 4.4 审计盲区（本次踩到，已记入 §0）

`lead_pool_bak_20260827`（70,205 行 / 25 MB，2026-08-27 的旧 schema 备份）**归 postgres 所有，
应用角色 `vibedollar` 无 SELECT 权限** → 它既不出现在应用视角的 `information_schema` 里，
也不在我第一版 76 表快照里（因此第一轮清单漏了它）。处理：以 postgres 身份
`pg_dump -t lead_pool_bak_20260827` → `backup/lead_pool_bak_20260827_20260912_212628.sql`（22.3 MB）
→ `DROP TABLE`。**复核方法**：`sudo -u postgres psql -d vibedollar -c '\dt'`（superuser 视角）。

### 4.5 防复发（代码改动）

- `vibedollar_v2/pipeline/sub_system.py`：去掉 `init_tables` 里 `sub_optimize_log` 的 `CREATE TABLE`
  —— 否则每次 init 都会把删掉的死表建回来；
- `scripts/ops/backup.sh`：去掉无用的 `CREATE TABLE _tmp_runlog_export AS SELECT * FROM run_log`
  （建了不读，下面直接读 `run_log`）；
- 第二轮的四张表同理：`word_pool.init_tables` 去掉 `word_queue` 建表（**不复活测试**已验，
  见 §0.2）；行业三表只由离线脚本 `scripts/industry/*` 建，运行时不重建。

### 4.7 第二轮清理：`word_queue` + 行业词链（**已执行 2026-09-12**）

**为什么删**（owner 两问定调「都清理」）：

| 表 | 状态证据 | 结论 |
|---|---|---|
| `word_queue`（10,824 行 / 2.9 MB） | `last_searched_date` 最新 **2026-09-09**（词搜腿退役日）后再无搜索；`ref_count>0` 仅 440 行；**无决策读取者**（只有 `word_pool.sync_ref_counts` 自洽 + 4 支巡检读）；`ref_count` 与真源漂移（表里 29 vs `product_keywords` 聚合最大 6） | 排期账本，已空转 → 删 |
| `industries`(57) / `industry_keywords`(3,065) / `product_industries`(261) | 唯一生产消费方 `post_driven_match` 自 **2026-08-28** `if False`（`v3_scheduler.py:171`）；83% 行业词 `hit_count=0`；映射仅 47/261 指向仍有活跃订阅的产品；472 行 `status` 为字面 `'active'`（脏值） | 行业词链已死 → 删（保留重建入口） |

**执行顺序**（关键）：**先部署代码、再删表** —— 旧代码 `vibe_keyword_add` 会内联写
`word_queue`，先删表会让加词直接报错。

**代码改动清单**（同 commit）：

| 文件 | 改动 |
|---|---|
| `vibedollar_v2/pipeline/word_pool.py` | 删建表 + `add_kw`/`remove_kw` 联动 + 大段死注释；新增 `kw_ref_count(kw)`（真源聚合）；`sync_ref_counts()` 留兼容桩（返回 0 + `deprecated` 提示） |
| `vibedollar_v2/mcp_server.py` | `vibe_keyword_add` / `_add_batch` / `_remove` 三处内联 `word_queue` SQL 去掉（响应形状不变） |
| `vibedollar_v2/pipeline/word_optimizer.py` | 去掉 `sync_ref_counts()` 调用；docstring 更新 |
| `vibedollar_v2/pipeline/post_driven_match.py` | 停用状态 + 依赖表已删写明；`_match_batch` 加快速失败（比 `relation does not exist` 清楚） |
| `scripts/ops/{ops_check,health_check,health_check_pg,health_probe}.py`、`scripts/health_check_main.py` | 去掉 `word_queue` / `product_industries` / `industry_keywords` 数据项（否则删表后巡检崩） |
| `scripts/{health_probe_schema.py,ops/inspect_schema.py}` | 表清单去掉 `word_queue` |
| `scripts/industry/{words_to_pool,verify_mapping}.py` | 改**快速失败**（rc=2 + 说明），`words_to_pool` 保留重建步骤文档 |
| `scripts/industry/{seed_words,map_products,optimize_industry_words}.py` | 标注"已退役 · 可作重建入口" |
| `scripts/ops/deploy_to_ops.sh` | FILES 补 `ops_check.py` / `inspect_schema.py`（原先不同步 → 运维机留旧副本，正是它还在查 `word_queue` 的原因） |

**验证**：见 §0.2 表（表数 41、不复活测试、加删词实测、7 支巡检脚本 rc、4 服务 active、
运维机 `deploy_to_ops.sh` 渲染冒烟成功 + 双端 md5 一致）。

**回滚**：`psql -d vibedollar -f backup/legacy_tables_20260912_215410.sql`（恢复 4 张表）
＋ 从 git 历史恢复代码（commit 见 `git log --oneline | grep 词搜`）。

### 4.8 事故：线索积累通知邮件**从未送达**（2026-09-12 修复）

**现象**（owner 反馈）："我的几个账号从来没有收到过线索积累的通知邮件，只有注册时的邮件。"
`notification_log` **恒 0 行** = 该功能自上线以来一次都没成功发出。

**根因（两个，叠加）**：

| # | 根因 | 证据 |
|---|---|---|
| A | **`v3-backend.service` 缺 `EnvironmentFile=/opt/vibedollar/.env`** → 跑每日通知的进程环境里没有 `SMTP_*`/`MAIL_*` → `mailer` 返回 False（"未配置"），通知被跳过 | ①journal 近 14 天 **12 次** `mailer 未配置 (缺 SMTP_HOST/USER/PASS/MAIL_FROM), 跳过发送`（**2026-08-30 01:36 → 09-12 03:58**，每天一次），涉及 `baixu1986@qq.com`（8 次，真实客户）与 `vibe_b_line@test.com`（4 次）；②进程环境实测：`v3-backend` = **0** 个 SMTP/MAIL 变量，`mcp-server` = **7** 个；③unit 审计：`mcp-server`/`internal_api`/`ops-server`/`vibedollar-creem` 都有 `EnvironmentFile`，**只有 `v3-backend` 没有**（注册邮件从 mcp-server 发，所以那封能到） |
| B | **owner 主账号 `690861018@qq.com` 的 `notify_leads = 0`** → 循环在检查候选数之前就 `continue` 跳过 | 该账号 sub371/sub367 各有 **5,100 / 1,133** 条未领取候选（门槛 100），本该收到；`vibe_set_notify` 是**唯一**写入方，而 **app 里没有这个开关**（全仓 `site/js` 无引用）→ 是 agent 侧调用关掉的 |

**修复**：
1. `v3-backend` 加 drop-in `/etc/systemd/system/v3-backend.service.d/10-env-file.conf`
   （`EnvironmentFile=/opt/vibedollar/.env`，不改原 unit，可单文件回滚）→ 重启后进程 SMTP/MAIL 变量 **0 → 7**；
2. `mailer.py` 加 **`.env` 兜底**：配置取不到时读 `/opt/vibedollar/.env`（只补缺失项、不覆盖已有环境变量，
   路径可用 `VIBEDOLLAR_ENV_FILE` 覆盖）—— 从根上防止"新服务/新 cron 忘配 EnvironmentFile → 邮件静默失效"
   （这正是本次根因 A 的通用形态）；
3. 通知门槛/去重保持不变（≥100 条未领取候选 + 每订阅每天 1 封 + `notify_leads` 开关）。

**验证**：
- **裸环境发信**（`env -i`，最坏情况）：`_smtp_config` 靠 `.env` 兜底拿到完整配置，
  `send_mail(...) → True`（真发给 owner 邮箱作为验证信）；
- **dry-run 通知链路**（把真发信函数打桩）：`{'sent': 2, 'skipped': 4, 'failed': 0}`，
  应收到的是 `baixu1986@qq.com` 的 sub345(5,018)/sub355(5,076)；`notification_log` 在 dry-run 中
  写入 2 行（证明写台账链路通），随后清理回 0；
- 下次每日任务（03:00 前后）起真实发送；`v3-backend` 服务 active、日志无异常。

**残留（等 owner 决定）—— 2026-09-12 当晚已处理**：
- ✅ **主账号 `notify_leads` 已打开**（`0 → 1`，owner 明确要求）；
- ✅ **app 已加"邮件提醒"开关**：侧栏（健康入口下方）一行开关，读 `vibe_balance.notify_leads`
  （服务端新增该字段）、点一下调 `vibe_set_notify`、成功/失败都有 toast；i18n 键
  `notify.title/on/off/savedOn/savedOff`；无红绿（R1）、复用 `.side-healthbtn` 行样式（R6）。
  此前只有 agent 工具能改、用户在界面上看不到状态 —— 这正是 owner"以为没启动"的成因之一；
- ✅ **改为"每账号每天 1 封汇总"**（owner 定调）：`mailer.send_lead_digest(email, items)`
  把该账号当天达标的订阅汇总成一封（单订阅时沿用原文案）；`check_lead_notifications`
  的判重从"每订阅"改成**账号级**（`api_key + 当天`），记账仍每订阅一行保留明细。
  实测：5 个达标订阅 → **2 封**（`baixu1986@qq.com` 2 订阅合 1 封、`690861018@qq.com` 3 订阅合 1 封）；
- ⏳ 门槛 100 条不变：owner 的测试账号（`mr.bigpi100@qq.com`/`mr.bigpi@foxmail.com`）候选不足 100，
  修好后也收不到 —— 属预期，非 bug。

**过程披露（2026-09-12 22:4x）**：部署汇总版时 `v3_scheduler.py` 首次上传被网络中断，导致
"线上跑旧版(每订阅一封) + 我的 dry-run 打桩的是新函数名" → 旧版走了**真实发信**，**实际发出 5 封**
（owner 3 封 + 客户 `baixu1986@qq.com` 2 封；均为该客户已 opt-in 的通知，本应在次日 03:00 发出，
只是提前且按订阅分开发）。随后重新上传并加"部署前断言线上模块存在 `send_lead_digest`"的护栏，
再跑 dry-run 才是纯打桩（`sent=2 / subs=5`）。教训：**打桩名必须与线上实际被调用的函数一致，
且部署要先校验文件到齐再执行**。

### 4.6 清理中发现并**已修**：`backup.sh` 的 logs 模式（运维机备份曾静默失效）

**症状**（实测）：运维机 `backup/logs/<date>/runlog_export.tsv` **恒为 0 字节**，
时间戳停在 **2026-09-06 18:10**（此后再没更新），而同目录 `services.log` 每小时正常。

**根因**：`scripts/ops/backup.sh` 的 logs 分支内嵌 `python -c` 直连 **SQLite 老库**
`/opt/vibedollar/data/mcp_store.db`（2026-08-24 切 PG 后只剩 **4096 字节空壳**）→ 导出恒为空；
且调用处 `> /dev/null 2>&1` **把报错也吞了** → "空文件"看起来像成功。

**修法**（2026-09-12）：
- 新增 `scripts/ops/export_runlog.py`：走 **PG**（`run_log` 近 N 小时 → TSV，字段内制表/换行
  压成空格），成功打印行数、失败 **非零退出码**；
- `backup.sh` 改调该脚本，**去掉静默重定向**（保留 stderr），按 rc 判定 ✅/❌ 并打印行数；
- 顺带修 data 模式的**假成功**：原来每天 rsync 那个 4 KB 空壳还报 ✅ → 现在先查远端大小，
  小于 100 KB 就显式 `⏭️ 跳过 (SQLite 已停用, 生产在 PG)`。

**验证**（运维机真跑 `backup.sh logs` / `data`）：
- logs → `exported 11,860 rows (近 25h)` + `✅ run_log (25h)`，落盘 **785,631 bytes / 11,860 行**
  （改前 0 字节）；
- data → `⏭️ mcp_store.db 跳过 (4096 bytes …)`、`✅ creem_events.db`、
  `✅ pg dump vibedollar_20260912_0300.dump`、`✅ site/`；
- **证伪**（失败不再被吞）：输出指向不存在目录 → 远端 `rc=3` ＋
  `ERROR: 写 … 失败: PermissionError`，本地判定 `❌ run_log 导出失败 (rc=3)`；正常路径 `rc=0`。

**部署位置**：新脚本在业务机 `/opt/vibedollar/scripts/ops/export_runlog.py`；
`backup.sh` 在运维机 `/opt/vibedollar-ops/scripts/backup.sh`（旧版备份为 `.bak_20260912_213515`）——
注意运维机由 `agent/runner.mjs` 调用，**不在 CI 的 tar 目标里**，改动需手工 scp。

### 4.9 第三轮清理：优化域 4 张死表 + 新增 `kw_change_log`（**已执行 2026-09-12 23:0x**）

**触发**：owner 两问 —— ① `kw_feedback` / `kw_backup` 是否功能重叠？② agent 和 app 的词优化
日志有没有记录、能不能找回？审计详见 `docs/kw-change-log-and-opt-domain-cleanup-20260912.md`。

#### 4.9.1 四个"每日复活点"（第一/二轮只删表没删代码，会被每天建回来）

| 表 | 复活点（每日被调） | 现役调用链 |
|---|---|---|
| `kw_feedback` | `feedback._conn() → _migrate()` | `product_match._pool_raw → record_kw`（每轮管线） |
| `kw_backup` + `optimize_log` | `word_optimizer._ensure_opt_tables()` | **`consume_feedback`（现役，v3_scheduler 每日）** |
| `optimize_log` | 另加 `optimizer._conn()` | `check_all_users_commitment`（现役，每日） |
| `eval_pool` | `monitoring._conn() → _migrate()` | `update_circuit`（熔断器，每轮搜索后） |

> 这就是**第三轮与第一/二轮的关键差别**：先删代码里的 CREATE，**再** DROP 表。

#### 4.9.2 删除（4 张）

`pg_dump` → `backup/legacy_tables_20260912_230903.sql`（**9.55 MB**，md5 `9b512b429e0a51d2a5e2d8454c1bbf92`），
逐表 COPY 行数与库内一致：`kw_feedback` 6,711 / `kw_backup` 6,851 / `optimize_log` 1,483 /
`eval_pool` 3,839 → 然后 `DROP TABLE`（**不带 CASCADE**）→ 表数 **42 → 38**（41 + 新建的 `kw_change_log`）。

#### 4.9.3 新增 `kw_change_log`（**按词**变更流水）

根因：日志挂在**调用方自觉**上 —— `vibe_keyword_add` / `_add_batch` / `_remove` 只改
`product_keywords`，是否留痕取决于对方是否记得再调 `vibe_opt_log`。实测后果：

| 写词路径 | 此前 |
|---|---|
| agent（MCP） | ⚠️ 忘调 `vibe_opt_log` 即无 |
| **app UI 手动加/停词**（`site/js/app.js:1328/1350`） | ❌ **完全无** |
| **营销 cron 补词**（`sub_operator.py:148 → mkt_keyword_seed → vibe_keyword_add_batch`） | ❌ **完全无** |

对账：近 14 天词表新增 **5,101** vs `optimize_events` Σ`n_new_kw` **2,206**（覆盖 **43%**）；
09-10 起新增 175 词仅 1 条日志；`optimize_events` 最后一条 **2026-09-10 00:18**（此前 09-10~09-12
那 175 词里 108 个来自 9 个营销订阅的 06:1x 秒级批量、67 个来自 relay agent 轮次
（其中 sub 367/371 属 **owner 本人账号**，非测试账号）。

修法：三个写词工具**内部自动落一行/词**（`action` = add / revive / update / remove，含
`api_key`(actor) / `sub_id` / `product_id` / `batch_id` / `prev_status` / `note`）；
`vibe_keyword_remove` 与 `vibe_keyword_add_batch` 各加可选 `note` 补"为什么"；
**只记真实变更**（非法词 / 批内重复 / 重复 remove 不记）。`optimize_events` 保持**按次**决策叙事，两者不合并。

#### 4.9.4 代码改动

| 文件 | 改动 |
|---|---|
| `mcp_server.py` | `_init_db` 建 `kw_change_log` + 4 索引 + `optimize_events`（自持）；新增 `_log_kw_change()` / `_new_batch_id()`；三个词表工具内部自动落日志；`remove`/`add_batch` 加可选 `note` |
| `pipeline/feedback.py` | 去 `kw_feedback` 建表；`record_kw` 的 `product_id<=0` 旧路径改显式 no-op（两个调用方恒传真实 id）；`summary` 去 `kw_feedback` 兜底 |
| `pipeline/word_optimizer.py` | `_ensure_opt_tables` 去 `kw_backup` + `optimize_log` 建表；`rollback_pending` / `retire_sick_words` / `retire_zero_hit` 按 `[废弃 2026-09-12]` 惯例停用（原样注释留档，需时从 git 恢复） |
| `pipeline/optimizer.py` | `_conn()` 去 `optimize_log` 建表 |
| `pipeline/monitoring.py` | `_migrate` 去 `eval_pool` 建表 |
| `pipeline/commitment_guard.py` | 删 `_today_opt_count`（**零调用 + 读已删表**） |
| `v3_scheduler.py` | `_run_zero_hit_retire` 标注 `[废弃]`（两调用点早已注释） |
| `scripts/ops/ops_check.py` | 9a 段数据源 `optimize_log` → `optimize_events`（`opt.today` / `detail` / `starv` 的 `last_opt`） |

#### 4.9.5 验证

- **不复活**：逐个触发上表 4 个现役入口 + 真实 `run_product_pipeline(367)` 一轮 →
  4 表均未复活、表数稳定 **38**；
- **日志四态实测**（**owner 本人账号** sub 367，自测词跑完即清）：`add` / `revive`(prev=removed) /
  `update`(source auto→manual) / `remove`(prev=active, `[force]` 前缀)；batch 12 词 →
  同一 `batch_id` 归组、批内重复不记；
- **链路未断**：`product_keywords.last_observed` 更新到 23:09:28（证明 `record_kw` 的 A'' 路径正常）；
  `optimize_events` 新增一行（`vibe_opt_log` 未回归）；
- **顺带修复**：巡检真跑的那份 `/opt/vibedollar/ops/ops_check.py` 实为 **12:39 旧版**（上一轮的
  行业清理只部署到 `/opt/vibedollar/scripts/ops/`，**不是被执行的那个路径**）→ `quality` 段一直
  报 `relation "industry_keywords" does not exist`；本轮更新后 `quality = {kw_rate: 99.9, status: ✅}`，
  `opt.events = {optimized: 1}` 已读现役表。**教训：部署要核对"谁真正被执行"的路径**；
- 服务 `mcp-server` / `v3-backend` 重启后 active，MCP 端口 8769 在听。

## 5. 结构性风险与建议（按严重度）

| # | 风险 | 证据 | 建议 |
|---|---|---|---|
| 1 | **跨表 id 空间无约束、易混用** | `lead_pool.id` 百万级 vs `delivered_log.id` 千级；2026-09-12"弹窗正文全空"事故就是前端拿 lead id 查交付表；`vibe_export_leads.id` 也是 lead id | ①给"返回 id"的工具在 docstring/字段名上写清空间（`delivered_id` vs `lead_id`）；②前端只用服务端回的 `delivered_id` |
| 2 | **交付物正文曾只存在于会过期的临时表** | `lead_pool.body` 会被清理/重建；`post_store` 按 sub 分档过期（deep 90 天 / 其他 7 天+3000 条）→ 全库 868 条交付里 465 条正文已丢 | **已修**（2026-09-12：交付快照 + 多源回退 + 清理豁免）；后续交付自动带快照 |
| 3 | **`delivered_log.sub_id = 0` 的 417 行**（占 48%） | 历史写入未填 sub_id；按订阅过滤的视图看不到它们（app「相关线索」按 `sub_id` 查） | 按 url 可从 `lead_pool` 找回 **154** 行（owner 账号正好 154 行、其中 124 条已有正文）→ 建议一次性 UPDATE 回填 |
| 4 | **无外键、无 `NOT NULL` 约束** | 38 表只有主键/唯一键，无一条 FK；`api_key`/`sub_id` 全靠应用层维护 | 至少给高频关联列加索引（多数已有）；FK 需评估写入路径，不必强上 |
| 5 | **无清理/弱清理的时序表** | `source_health` 93 万行/96 MB（**无任何清理**）、`scored_posts` 33 万行/56 MB（**无清理**）；`run_log` 15.5 万行/54 MB（有清理：明细 7 天 / 汇总 30 天，`run_log.py::cleanup`） | 给 `source_health`/`scored_posts` 加保留窗（如 source_health 90 天；scored_posts 只留近 1 个月） |
| 6 | **时间列是字符串** | `ts`/`created_at`/`delivered_at` 都是 `text`（`'2026-09-12 18:34:10'`），比较靠字典序；历史脏值有字面 `''`（两个字面引号）导致 `::timestamp` 转换炸过 | 排序/比较统一走 `LIKE '2%'` 或长度校验；新表考虑 `timestamptz` |
| 7 | **`subscriptions` 命名误导** | 该表是**计费订阅**（当前只有 1 行），而 app 里"订阅"是 `product_subs`（235 行）；`sub_id` 指后者 | 文档/工具描述里明确两者；若有精力把 `subscriptions` 改名 `billing_subscriptions` |
| 8 | ~~FTS 影子表进 PG~~ | `post_store_fts*` / `comment_store_fts*` 12 张空转（7.7 MB） | **已修**（2026-09-12 清理，§4）；代码本就在 `is_pg()` 分支不建它们 |
| 8b | ~~`word_queue` 空转 + 行业词链已死~~ | `word_queue` 无决策读取者且 ref_count 漂移；行业三表唯一消费方 2026-08-28 `if False` | **已修**（2026-09-12 第二轮清理：4 表 DROP + 6 处代码去掉引用 + 停 verify_mapping 周 cron，§0.2/§4.7） |
| 8c | **"停用但未删"是本次两轮的共同模式** | 两轮清理的对象都是"代码里 `if False`/已停调、但表和数据还在"——它们不会被死表扫描发现（静态扫描看到 SQL 引用就算"活"） | 建议：停用功能时**同时**处理数据侧（删表或标注 `_deprecated_`），别只注释调用点；本仓已有两处先例（`post_driven_match`、词搜腿） |
| 12 | **服务环境不对称 → 功能静默失效**（通知邮件事故） | 5 个 systemd unit 里只有 `v3-backend` 缺 `EnvironmentFile=/opt/vibedollar/.env` → 它的 `mailer` 恒 False，通知邮件两周 12 次静默失败（§4.8） | **已修**（drop-in 补 EnvironmentFile + `mailer.py` 加 `.env` 兜底）；**通用建议**：新增/迁移服务时用 `systemctl cat` 对比同类 unit 的 Environment(File)，别默认"另一个服务能跑我也能" |
| 13 | **开关只有 agent 能改，用户看不见状态** | `api_keys.notify_leads` 唯一写入方是 MCP 工具 `vibe_set_notify`，app 无 UI；owner 主账号被关成 0 且自己不知情（§4.8） | 建议 app 设置区加"邮件提醒"开关（显示当前状态 + 可改）；或至少在诊断报告里暴露该字段 |
| 9 | **superuser 独有表对应用不可见（审计盲区）** | 本次漏掉 `lead_pool_bak_20260827`（70,205 行 / 25 MB，postgres 属主，应用角色无权限）—— 应用视角 `information_schema` 看不到 | 用 `sudo -u postgres psql -d vibedollar -c '\dt'` 复核；建议**不要再以 superuser 建业务备份表**（或建完即导出+删除） |
| 10 | ~~`scripts/ops/backup.sh` logs 模式已失效~~ | 曾按 SQLite 空壳取 `run_log` → 导出恒为空（0 字节卡在 09-06），错误被 `> /dev/null 2>&1` 吞掉 | **已修**（2026-09-12：`export_runlog.py` 走 PG + 去掉静默重定向 + data 模式不再对空壳报 ✅；运维机实跑 11,860 行，§4.6） |
| 11 | **无 `ANALYZE` 维护** | 多张 `reltuples = -1`（30 张清理后仍有多张），行数为估计值 | 定期 `ANALYZE`（可由 `run_daily` 顺带），让巡检/报表数字可靠 |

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
python scripts/schema_audit/doc_coverage_check.py     # → 38 表遗漏自查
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

### `kw_change_log` — 13 列，约 -1 行，96 kB

| 字段 | 类型 | 默认 | 可空 |
|---|---|---|---|
| `id` | bigint | nextval('kw_change_log_id_seq'::regclass) | NO |
| `ts` | text | — | YES |
| `kw` | text | — | NO |
| `action` | text | — | YES |
| `via` | text | '' | YES |
| `source` | text | '' | YES |
| `kw_type` | text | '' | YES |
| `api_key` | text | '' | YES |
| `sub_id` | integer | 0 | YES |
| `product_id` | integer | 0 | YES |
| `batch_id` | text | '' | YES |
| `prev_status` | text | '' | YES |
| `note` | text | '' | YES |

约束：`kw_change_log_pkey` PRIMARY KEY (id)

索引：`INDEX idx_kwcl_batch`；`INDEX idx_kwcl_kw`；`INDEX idx_kwcl_sub`；`INDEX idx_kwcl_ts`；`UNIQUE INDEX kw_change_log_pkey`

### `lead_pool` — 20 列，约 104174 行，100 MB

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

### `notification_log` — 6 列，约 -1 行，32 kB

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

### `post_store` — 12 列，约 1621864 行，2236 MB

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

### `product_keywords` — 12 列，约 12350 行，3096 kB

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

### `product_subs` — 15 列，约 235 行，416 kB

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

### `scoring_feedback` — 15 列，约 20018 行，7056 kB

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

### `sub_catalog` — 14 列，约 27637 行，10232 kB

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

### `sub_pull_state` — 10 列，约 396 行，1144 kB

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

### `usage_log` — 6 列，约 506 行，112 kB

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

<!-- END AUTO FIELD APPENDIX -->
