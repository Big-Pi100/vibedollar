# vibedollar 项目架构全景 + 废代码盘点（2026-09-05）

> 目标：全目录/模块盘点 → 区分 活跃 / 废弃 / 一次性 / 生成物 → 给出整理建议。
> 方法：目录实测 + git 历史 + gitnexus 图谱 + 5 路并行代码扫描 + 服务器对照。
> 状态：盘点完成（5 区全并入），**整理动作未执行**——本文档供审阅。

---

## 0. 项目总体形态

- **产品**：vibedollar —— Reddit 需求发现 SaaS（MCP 数据服务 + Web 工作台 + 内容站）。
- **git**：本地 E:\vibedollar 是唯一 git（origin github Big-Pi100/vibedollar，1041 commits，main↔origin/main）。
- **服务器**：/opt/vibedollar **无 git**，代码由本地 scp 部署；热修直接在服务器改 → 13 个文件漂移未回传。
- **生产服务**（systemd）：mcp-server(v2) / v3-backend / internal-api / vibedollar-creem / vibedollar-pay(disabled) / ops-server / mailproxy / cloudflared。
- **cron（ubuntu）**：marketing_flow 每日 06:00 调度链 + 若干日/周任务 + v3_scheduler --once 30min。

## 1. 目录地图（顶层 20 目录 + 根散落）

| 目录 | 文件 | git | 定性 |
|---|---|---|---|
| vibedollar_v2/ | 167 | 45 | **V3 生产主程序**（v3-backend/mcp-server 都跑它）+ data/ 97 个 .db 快照 |
| pipeline/ | 65 | 54 | **V3 运行时依赖**（llm/llm_scorer/config/signal_lexicon/models/collector/providers 被 vibedollar_v2 import）+ 旧内容管线 |
| site/ | 530 | 44 | 静态站核心 44 tracked；cases/ 483 = CI 生成产物（有意 untracked）|
| scripts/ | 219 | 133 | 运维/工具/营销调度（133 py + 大量 .pyc）|
| knowledge/ | 948 | 948 | **内容资产库**（vibe_knowledge 收费接口消费）|
| docs/ | 441 | 259 | 文档（archive 77 / marketing 53 / reports 181 / 根 md）|
| social-pipeline/ | 306 | 28 | 社媒文章生成器；**87MB 中 ~86MB 是 node_modules 垃圾** |
| payment/ | 50 | 28 | **微信支付网关**（国内 VPS，现行）|
| creem_payment/ | 24 | 23 | **Creem 国际卡**（现行，与 payment 并存互补）|
| mailproxy/ | 5 | 4 | 邮件代理（现行，国内 8200）|
| tests/ | 45 | 31 | pytest 三套之一（指向根 mcp_server 的部分过时）|
| case_sources/ | 32 | 16 | 案例采集 provider → 写 knowledge/cases（16 pyc 垃圾）|
| prompts/ | 36 | 36 | LLM 提示词（V3 依赖）|
| tools/ | 12 | 12 | 迁移/评测/一次性（2 废弃 + 9 一次性）|
| data/ | 18 | 13 | 本地 db/log |
| skills/ | 35 | 35 | agent 技能 |
| 其余 | — | — | deploy(3)/ops(1)/reports(10)/publish(子模块)/vibedollar-skill(子模块) |

**根散落 16 tracked**：README/.gitignore/.gitmodules/pytest.ini/requirements.txt + 生产入口（internal_api.py/mailer.py/**_srv_mcp.py**）+ **旧遗留**（mcp_server.py v1 废弃/server.py 旧 HTTP/pipeline.py 旧验证/sync_nav.py 旧导航/site-nav-template.html/根 index.html 与 site 重复/根 nginx.conf 双份/test_resume_feature.py）

> **`_srv_mcp.py` 澄清（修正注 2026-09-05——最终定论）**：~~它不是临时残留，而是"权威部署源"~~（此原论断先被 09-05 review 误判否定、经服务器实证后**恢复成立**）。**最终实证**：`_srv_mcp.py` = **权威部署源**（本地根镜像 → scp 服务器 `vibedollar_v2/mcp_server.py`；systemd 跑后者但内容来自 _srv_mcp 线）。证据：vibe_sd_update/orch 系列（9-4/9-5 f945e99 等）只加在 `_srv_mcp.py`——服务器 vibedollar_v2/mcp_server.py 含 vibe_sd_update（grep 2 处 + mtime 09-05 14:46）→ **生产内容 = _srv_mcp 线**。本地 `vibedollar_v2/mcp_server.py`（无 vibe_sd_update——落后 ~3362 行）才是**滞后副本**。部署流：改 `_srv_mcp.py` → scp 到服务器 vibedollar_v2/mcp_server.py。注意：9-02 #601 的 threading/信号量修复曾改本地 vibedollar_v2 版——若 9-4/9-5 从旧 _srv_mcp 续写会丢该修复——需在 _srv_mcp.py 核验 #601 修复存在（_DESC_FETCH_SEM/threading import）。

> **数字修正（代理最终报告）**：site/cases = **483 目录**；docs/ = 442（archive **77** / marketing **53** / reports 181）；social-pipeline 87MB 大头 = **node_modules ~86MB**（common/ + social-image-gen/ 两套），output/ 仅 1MB（tracked 20）。

## 2. 核心架构（当前真实运行）

```
【用户侧】site/js/app.js (前端编排器 Phase1: sd/词表/评分全走用户 key)
   │ vibe_* MCP 工具
【MCP 服务】vibedollar_v2/mcp_server.py (v2, :8769) ← _srv_mcp.py 是本地同步镜像
   ├ internal_api.py (set_tier 内部接口)
   ├ mailer.py → mailproxy (邮件)
   ├ creem_payment (国际卡) + payment (微信, 国内)
【调度】v3_scheduler.py (v3-backend):
   60s sub_pull.tick_once → post_store (411k 帖)
   30min run_pipelines (product_match: 全库 FTS + [冷启动 batch_score]) / 词搜 / guard / discover
   24h run_daily (扩词/换血/审计/清理)
【数据】postgres vibedollar + SQLite 兼容桥 (db.py 双后端)
```

## 3. 废弃/冗余总览（按清理风险分级）

### 0. 根 pipeline/ 真实定位（代理 cf8fd4e0 结论，53 文件全分类）
- **V3 运行必需（~12 个，绝不可动）**：config / llm / llm_scorer / signal_lexicon / models / collector / providers/__init__(BaseProvider) / providers anysearch+arctic_shift+xpoz+redditapis / modules/hypothesis_generator
- **活跃 — 案例库 enrich 链（经 CI/脚本仍活，非废弃）**：enrich_common / enrich_cases / story_writer / vibe_product_demo / batch_fetch_starter（scripts backfill_categories/fix_bad_taglines/run_batch.bat 引用）+ search / posts（案例库链 gen_sitemap 依赖，删会连带断）+ geo_site_generator + geo_store（**deploy.yml 生产入口**，knowledge/** 变更即重建 site）+ modules(knowledge_service/case_discoverer/keyword_expander/need_inverter) + fabricate / store / cli / prowlo_provider
- **明确废弃（头标 DEPRECATED 或零引用）**：multi_collector / daily_collect / arctic_round（v1 旧采集，docs 审计 20260828 已列"死代码残留"）/ extract_knowledge / vibe_opportunity / demand_analyze / demand_schema / 根 feedback / 根 monitoring / 根 metrics / modules/grill_validator / context / persistence
- **V1 内容管线自循环（需确认是否还有 CLI 运营）**：loop / evaluate / grill / benchmark + modules(benchmark_analyzer/solution_generator) + domain_subs —— 内部文档 demand-library-growth-plan 自标废弃被 V3 替代
- **内部文档印证**：docs/knowledge-data-quality-audit-20260828.md 明列 multi_collector/arctic_round/daily_collect = "v1 旧管线…死代码残留"建议删；docs/marketing/old/demand-library-growth-plan.md 头标"已废弃(2026-08-26)已被 V3 替代"

### 0b. vibedollar_v2/ 分类（代理 a59545c9 结论，41/41 全分类）

- **核心生产活跃 20**：mcp_server / v3_scheduler / pipeline(db, product_match, sub_pull, post_store, word_pool, word_optimizer, word_initializer, sub_system, commitment_guard, comment_enrich, feedback(decide_* 每日接线), run_log, monitoring(sub_pull 熔断), metrics(mcp:678), desc_fetch(mcp:845), kw_utils) / modules/sub_expander / providers/arctic_shift_provider
  （原文 21 含 `pipeline/sub_discovery` —— **2026-09-21 已删**：选 sub 只能是 agent 从目录里搜或客户手动指定）
- **独立工具 7**：tools/ 全部（bench_providers, e2e_http_test, e2e_sub_test, e2e_test, run_pipeline, optimize, distill）
- **一次性可归档 1**：migrate_sqlite_to_pg.py（线上已 PG）
- **废弃/建议删 8**：sub_backend.py（V3_SWITCH=0 才启）/ post_driven_match.py（if False 停用）/ pipeline/distill.py（头标废弃 P3）/ monitor.py（v2 池冻结）/ providers kevsosmooth（零引用）/ anysearch（通道移除）/ prowlo（仅回退）/ modules/reddit_collector（V3 主链不用）
- **需确认 3**：optimizer.py（活跃函数 check_all_users_commitment/llm_optimize_kw_subs/_optimize_available 被 V3 调用，但 maybe_optimize/replace_low_value/rollback_check 三件套标【废弃 F1】→ 函数级清理）/ providers/__init__.py（get_providers 引用缺失模块会 ImportError，仅 scripts/expand_post_store.py 调用）/ word_cleaner.py（全仓无引用，疑一次性）

### 0c. 根散落服务端文件与生产入口的引用实证
- `vibedollar_v2/mcp_server.py` 引用**根 mailer.py**（4 处 send_mail）→ 根 mailer.py 是生产依赖
- `internal_api.py`（根）由 internal_api.service 跑（uvicorn internal_api:app）→ 生产入口
- deploy/mcp-server.service → vibedollar_v2/mcp_server.py；v3-backend.service → vibedollar_v2.v3_scheduler → **根 server.py/pipeline.py/mcp_server.py 均不在生产路径**

### 0d. scripts/ 分类（代理 87c7b80e 结论，133 py）

**保留 — 现行运维（cron/营销链/站点/QA）**：
- 营销 C1 链：marketing_flow / lead_judge_sync / content_planner / content_publisher / email_drafter / mail_sender / followup_sender / sub_selector / sub_operator / feedback_loop / approve_drafts / marketing_db / outreach_mail / objection_kb_builder+export / kw_effect / a1_judge_audit / competitor_discovery / site_kw_optimizer / gen_competitor_page
- 站点链：gen_blog_index / gen_sitemap / push_indexnow / crawl_daily / check_ai_crawlable
- 运维：ops/inspect.py → ops_check.py + mkt_check + fetch_inbound（canonical 巡检）
- 支付：reconcile_creem / reconcile_orders
- 其他：ops_server / expand_post_store / sub_catalog / probe_candidate_pool
- QA：qa_billing_auth / qa_round1_bypass_check / e2e_creem_smoke / mcp_client_example / tests/test_compat_bridge

**归档（一次性/事故调查/被取代）**：
- backfill_* 全部 7 个；p0b/p0/p1b/p1 事故调查 8 个；debug_whyq / cmp_m3_m2 / test_m3
- 根层 health_check_main/extra/focus + health_probe_schema/timecols
- **ops/ 时间戳探针 health_extra_*(13) + health_extra2_*(6) + health_check_1744 + h1714_extra*（23 个 git NEVER 从未提交，可直接删）** + health_probe / health_check / health_check_pg / inspect_schema / empty_sub_probe + 两个 send_health_report（被 inspect→ops_check 取代）
- fix_* / find_kommodo_sub / casebase_url_fill / cleanup_test_accounts / batch_unsub_invalid / migrate_* / pg_sync_posts / pg_spotcheck_score / industry/candidate_relevance_audit+map_products
- mcp_smoke* + mcp_reddit_retest + mcp_material + stress_mcp

**明确废弃**：expand_sub_pool(.py/_v2/_v4)（盲猜扩池，被 sub_catalog+expand_post_store 取代）/ mkt_scoring（docstring 自述退役 09-02）/ startup_pipeline/ 全部 5 个（引不存在的 email_send.py，被案例库→B4 链取代）

**需人工确认**：① 根层 health_check_main 与 ops/health_probe、ops/health_check 是否仍有 VPS cron（现行 canonical=inspect.py→ops_check）；② industry/ 的 seed_words/optimize_industry_words/verify_mapping/words_to_pool 是否在 cron（注意：crontab 实证 **candidate_relevance_audit + verify_mapping 周日 cron 在跑**，map_products 不在）；③ gen_queue/email_screen_cases/gen_emails_by_sub/material_pick/fetch_competitor_leads/competitor_pricing_check/merge_case_to_sub/casebase_launcher 是否仍手动使用

### A. 明确废弃（文件头自标或已被替代，可安全删/归档）
- 根 `mcp_server.py`（111KB v1 计费版 — 头标"废弃 2026-08-25，生产跑 v2"）
- `vibedollar_v2/sub_backend.py`（V2 引擎，V3_SWITCH=0 才启）
- `vibedollar_v2/pipeline/post_driven_match.py`（调度 `if False` 已停）
- `vibedollar_v2/pipeline/distill.py`（文件头标废弃）、`pipeline/modules/reddit_collector.py`（V2 回退）
- `tools/auto_iterate.py`、`tools/judge_eval_pool.py`（头标废弃 P3）
- `scripts/mkt_scoring.py`（docstring 自述退役）
- `scripts/expand_sub_pool(.py/_v2/_v4)`（盲猜扩池，被真实枚举取代）
- `scripts/startup_pipeline/` 全部 5 个（引用不存在模块）
- 根 `server.py` / `pipeline.py`（旧 HTTP/旧验证管线，被 vibedollar_v2 取代）
- pipeline/ 头标 DEPRECATED：multi_collector / daily_collect / arctic_round

### B. 疑似废弃（需人工确认）
- `vibedollar_v2/pipeline/providers/`：kevsosmooth（零引用）/ anysearch（通道移除）/ prowlo
- `vibedollar_v2/pipeline/word_cleaner.py`（无引用，疑一次性）
- `vibedollar_v2/pipeline/monitor.py`（V2 词表体系）
- **tests/ 中指向根 mcp_server/根 pipeline 的 ~15 个**（test_mcp_server/test_mcp_security/test_qa_independent_security/test_usage_log_single_write/test_signal_lexicon/test_search_parser/test_run_synthetic/test_phase2_guard/test_story_writer/test_story_json_parse/test_enrich_*/test_geo_site/invert_product 系列）——pytest.ini testpaths 三套：payment/tests + tests + creem_payment/tests；**例外 test_phase2_commitment 已 import vibedollar_v2.pipeline（跟 V3）**；test_internal_api/test_mailproxy/test_reconcile_creem/test_cors_web_selfservice 对应现行生产应保留
- 根 `_srv_mcp.py` vs `vibedollar_v2/mcp_server.py`（同文件双副本，同步混乱根源）
- ops-server（systemd 清单有、本仓库 deploy/ 无对应 unit，未核实）
- pipeline/ V1 内容管线链（loop/evaluate/grill/benchmark + domain_subs 等）——是否仍手动运营
- scripts 旧邮箱-案例链：gen_queue / email_screen_cases / merge_case_to_sub / casebase_launcher（部分 cron 在用，需甄别）
- 备注：vibedollar-pay.service is-enabled=disabled 是 P2 运维项（重启不自启），**非废弃信号**

### C. 一次性（已完成使命，可归档）
- `tools/v3_migrate_m7.py` / `v3_migrate_switch.py`
- `vibedollar_v2/pipeline/migrate_sqlite_to_pg.py`（线上已 PG）
- scripts: 7 backfill_* + 8 p0/p1 事故调查 + ~20 ops/ 时间戳探针（**23 个 git NEVER 从未提交可直接删**）+ fix_*/migrate_* + mcp_smoke*/stress_mcp
- 根 test_resume_feature.py 等

### D. 生成物/垃圾（可清，非代码）
- **social-pipeline node_modules ~86MB**（untracked）
- **服务器 83 个 .bak + data/ 839MB 含 .db.bak-***（服务器无 git，纯堆积）
- 各目录 __pycache__/*.pyc（142 个）、.pytest_cache
- 服务器根散落 _kw_full.py/_opt_check345.py 等 5 个临时脚本 + vibedollar.db 0 字节 + knowledge.bak*/site.bak*
- site/ cases 483 与根 index.html：CI 生成产物（`pipeline/geo_site_generator.py` 读 knowledge/cases → site/；`.github/workflows/deploy.yml` 在 push knowledge/**|geo*.py|site/** 时重建 → rsync → IndexNow）→ untracked 是有意设计，git clean 前确认 CI 输出一致
- site-nav-template.html + sync_nav.py（旧导航同步遗留，已被 gen_blog_index/CI 取代）
- 根 index.html（21KB）与 site/index.html（28KB）重复；根 vibedollar.nginx.conf 与 site/deploy 版双份

## 4. 待用户决策的整理方向
（见下一步——需要你圈定哪些动、哪些留、整理深度）

---

## 5. Review 记录（2026-09-05——主理人核对结论）

> 针对本全景文档的独立 review（对照近期实际部署流/开发记录），结论如下：

### 5.1 一致性核对（与近期开发事实交叉验证）

| 文档声称 | 实证 | 判定 |
|---|---|---|
| 服务器无 git——scp 部署 | ✓（全程 scp + systemctl restart）| ✅ |
| mcp-server.service → vibedollar_v2/mcp_server.py | ✓（部署/重启均此路径）| ✅ |
| knowledge/cases 483 | launcher 读 485 yaml（±2——483 目录 vs 485 文件，核对口径后以 485 文件为准）| 微差——下轮核实 |
| cron 营销链活跃 | ✓（marketing_flow/sub_operator/fetch_inbound/mkt_check 实证）| ✅ |
| sub_catalog 新 + expand_sub_pool 废弃 | ✓（09-03 游标翻页版部署）| ✅ |
| mkt_scoring 退役 / post_driven_match if False | ✓（09-02/08-28 实证）| ✅ |
| feedback decide_* 每日接线 | ✓（v3_scheduler run_daily 接线）| ✅ |
| ~~sub_discovery 新增~~ | ⛔ **2026-09-21 已删除**（自动腿 09-09 退役；选 sub 归 agent/客户）| — |

### 5.2 关键修正（2026-09-05 二次实证后更新）

- **`_srv_mcp.py` 权威源论断（二次修正——恢复原论断）**：09-05 review 曾误判"_srv_mcp.py 非权威源"——经服务器实证（vibe_sd_update 只在 _srv_mcp.py + 服务器含之 + mtime 09-05）——**原论断正确：_srv_mcp.py = 权威部署源**——本地 vibedollar_v2/mcp_server.py 是滞后副本。见 §1 最终定论。
- **knowledge/cases 计数口径**：483（目录）vs 485（yaml 文件）——统一按 485 文件计
- **P0 清理待补核**：9-02 #601 threading/信号量修复在本地 vibedollar_v2 版——需确认 _srv_mcp.py 含 _DESC_FETCH_SEM（若 9-4/9-5 从旧 _srv_mcp 续写——该修复可能丢失——核验后补）

### 5.3 清理前置（执行 A/B/C 前必须先做）

1. **回传服务器 13 个热修漂移文件**（服务器 /opt/vibedollar 无 git——热修直接在服务器改——清理本地前先 scp 回传——否则丢服务器修复）
2. **确认 site/cases CI 重建一致**（deploy.yml push knowledge/**|geo*.py|site/** 重建——git clean 前验证）
3. **ops/ 探针清理含 health_extra2_***（工作树新探针——与文档列的 health_extra_* 23 个 git NEVER 一并处理）

### 5.4 清理优先级建议

```
P0（安全——git NEVER 未跟踪/明确废弃自标）: ops/ health_extra_*(23) + health_extra2_*
   + 根 mcp_server.py v1 + server.py/pipeline.py + tools/ 废弃 2 ——直接删/归档
P1（需先回传服务器漂移 + 定唯一源）: _srv_mcp.py 归档 / 13 漂移文件回传
P2（逐项人工确认——B 类疑似废弃）: providers kevsosmooth/anysearch/prowlo +
   word_cleaner + monitor + tests/ 指向旧根 ~15 + V1 内容管线链
P3（生成物/垃圾——服务器清理）: social-pipeline node_modules 86MB + 服务器 .bak 83
   + data/ 839MB 堆积 + 根散落临时脚本
```


## 附录 A. cron 全量清单（服务器 ubuntu crontab 实证）

| 时间 | 命令 | 角色 |
|---|---|---|
| */30min | v3_scheduler --once | v3 底座候选+词积累（2026-09-02 补）|
| 06:00 日 | scripts/marketing_flow.py | C1 营销主调度（A1选材→A2草稿→B1发送→B3跟进）|
| 06:20 日 | scripts/sub_operator.py | B4 订阅执行器 |
| 06:30 日 | scripts/casebase_launcher.py --run --n=3 | 案例库→订阅启动器 |
| 07:00 日 | scripts/followup_sender.py --process 50 | 跟进检测 inbound 新回复 |
| 07:00 周 | scripts/feedback_loop.py | P6 反馈闭环 |
| 08:00 日 | objection_kb_builder.py --limit 10 | P4 知识库入料 |
| 09:30 日 | content_planner.py --min-evidence 20 | A3 选题 |
| 09:40 日 | objection_kb_builder.py --comp-only | comp 端消费 |
| 周一 09:00 | competitor_pricing_check.py | 竞品定价周核对 |
| 每小时 | case_sources.material.scheduler | 案例素材 |
| 每5min | ops/fetch_inbound.py | inbound 拉取 |
| 每15min | ops/mkt_check.py | 营销巡检器 10 项 |
| 周日 03:00 | industry/candidate_relevance_audit.py | 候选相关性审计 |
| 周日 03:30 | industry/verify_mapping.py --sample 15 | 映射校验 |
| 00:10 日 | scripts/crawl_daily.py | 每日爬取 |
| 06:00 日 | scripts/vps_collect.sh | VPS 采集 |
| 03:00 日 | ops/pg_backup.sh | PG 备份 |

**推论**：营销链（marketing_flow/sub_operator/casebase_launcher/followup_sender/content_planner/objection_kb_builder/fetch_inbound/mkt_check/feedback_loop）是**现行活跃**；scripts/ 里这些配套（含它们 import 的工具）必须保留。其余无 cron 引用的多为一次性。

## 附录 B. 生产服务 import 链（判断"核心依赖"的依据）
- mcp_server.py (v2) import: 全部 vibe_* 工具 + mailer + pipeline.config/llm 等
- v3_scheduler import: pipeline.config + vibedollar_v2.pipeline.* (product_match/sub_pull/post_store/word_*/feedback/monitor/sub_system/commitment_guard/desc_fetch/comment_enrich/run_log/monitoring/providers)
- 根 pipeline/ 被 V3 import 的文件 = **运行必需**：config/llm/llm_scorer/signal_lexicon/models/collector/providers(BaseProvider)/modules.hypothesis_generator

