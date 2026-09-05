# 架构清理执行记录（2026-09-05——P0/P1/P2）

> 依据：`docs/architecture-panorama.md`（2026-09-05 盘点 + review §5）——执行 P0-P2 清理。
> 原则：git rm 归档（历史完整保留可恢复）——未跟踪备份后删——删除前引用实证——CI/服务器无副作用。

---

## P0 完成（安全清理——2 类 5 提交）

| 提交 | 内容 | 量 |
|---|---|---|
| `6e7e349` | ops/ 时间戳探针 39 个（health_extra* 24 + health_link* 15——git NEVER 从未提交）——备份 `backup/panorama-p0-20260905/` 后删 + git rm 根 `mcp_server.py` v1/`server.py`/`pipeline.py` + tools auto_iterate/judge_eval_pool | 5 tracked + 39 untracked |
| `a279cf6` | tools 评估工具（batch_test/build_testset/llm_cross_eval——working tree 已删残留——一次性）| 3 |
| `9c80027` | tools 迁移/探针（v3_migrate_m7+switch/probe_prowlo×2/ph_customer_test/score_parallel_test/vd_self_full——迁移完成/一次性）| 7 |

**P0 删除总**: 17 tracked 文件（~4800 行）+ 39 未跟踪探针——全部可恢复（git 历史 / 备份目录）。

**安全实证**: CI 无 pytest（deploy.yml）；collector 仅注释引用根 mcp_server；根 pipeline/ 目录保留（V3 config 依赖）；服务器文件不受影响（部署单向）。

---

## P1 完成（权威源定案 + 服务器备份——重大方向修正）

### ⚠️ 关键实证（_srv_mcp.py 权威源——review 误判纠正）

```
vibe_sd_update/orch 功能（9-4/9-5）只加在 _srv_mcp.py（本地 vibedollar_v2/
mcp_server.py 0 处）→ 服务器 vibedollar_v2/mcp_server.py 含 vibe_sd_update
（grep 2 + mtime 09-05 14:46）→ 生产实际内容 = _srv_mcp 线
→ 09-05 早期 review 曾误判"唯一源 = vibedollar_v2/mcp_server.py"——服务器
  实证后撤销（83c7958 恢复原论断）
教训: 双副本判断必须查【服务器实际内容 + 功能在哪份】——不能只看 systemd 路径
```

| 提交 | 内容 |
|---|---|
| `83c7958` | 文档 §1/§5.2 二次修正（_srv_mcp 权威源恢复——review 误判撤销）|
| `f0f9fcf` | 本地 vibedollar_v2/mcp_server.py 对齐 _srv_mcp.py（cp——diff 0——双副本恢复一致）|

**部署流定稿**: 改 `_srv_mcp.py` → cp 同步 vibedollar_v2/mcp_server.py → scp 服务器 → 重启 mcp-server。

**#601 核验**: _srv_mcp.py 含 threading/信号量修复（6 处——未丢）。

**双副本 blob 核实（2026-09-05 最终——git blob hash 可靠）**: 工作区
_srv_mcp.py = vibedollar_v2/mcp_server.py = HEAD 中两者 = f0f9fcf 提交时
两者——全部同一 blob `6508aed`（含 B1/B2/vibe_sd_update 完整最新版）。
**双副本已完全一致且已入 HEAD**——权威源之争（systemd 路径 vs 功能线）
已无实际影响——今后改任一副本 cp 同步即可（建议锚定 _srv_mcp.py 为
编辑源——cp 到 v2 版——部署到服务器）。

**服务器备份**: 103 关键文件全量备份（服务器 `/opt/vibedollar/backup/vps-drift-20260905/` 1.6M——漂移保底不丢）。

**重启验证**: mcp-server active + initialize OK + tools/list 含 vibe_sd_update（生产功能在位）。

---

## P2 完成（疑似废弃归档——2 提交 + 1 待决）

| 提交 | 内容 | 引用实证 |
|---|---|---|
| `efc0717` | v2 providers 3（anysearch/prowlo/kevsosmooth）+ word_cleaner + monitor.py | kevsosmooth/word_cleaner 零引用；monitor 无运行时 import（sub_pull 仅注释对齐）；v2 anysearch/prowlo 仅废弃 sub_backend + 手动 run_pipeline 引用——生产用根 pipeline/providers（get_providers 实证）|
| `351feaa` | tests 7（test_cors_web_selfservice/test_mcp_security/test_mcp_server/test_qa_independent_security/test_search_parser/test_usage_log_single_write/test_vibe_reddit_clamp）| 硬 import 已删 v1 根 mcp_server（6e7e349 后）——pytest 收集挂——测试目标消失 |

**V1 内容管线链**（pipeline/loop/evaluate/grill/benchmark/domain_subs + modules benchmark_analyzer/grill_validator/solution_generator/need_inverter/cli）: 无 cron（实证）+ 无 V3 引用 + 案例链核心（enrich_cases）不依赖——**完整自循环子系统——归档需人工确认"无手动运营"——待决（文档 B 类）**。

**scripts 旧链**: casebase_launcher 06:30 cron 在跑（保留）+ email_screen_cases 被它 import（保留）——gen_queue/gen_emails_by_sub/material_pick/fetch_competitor_leads 无 cron（孤立——手动使用待确认）。

---

## ⚠️ 待决事项（用户裁决——未擅动）

### 1. tests/ 处置（已收敛——2026-09-05 最终核实）

```
现状（最终）: tests 24 文件 = 31 - 7（7 归档 = 引已删 v1 根 mcp_server——351feaa
   合理）——保留项正确（test_internal_api/test_mailproxy/test_phase2_commitment/
   test_reconcile_creem 等都在）——【tests 处置已收敛——无待办】
注: 早前文档"57/64 D"数字 = 并行会话 working tree 删除的中态——恢复后消失
   （vibedollar_v2 40 = HEAD 一致——tests 24 = 正确状态）
```

### 2. V1 内容管线链归档 —— ✅ 已完成（f90e393——用户确认无手动运营——19 文件 + modules/__init__ 重建 488c0a3）

### 3. scripts 旧链 gen_queue 等 —— ✅ 已完成（f90e393——gen_queue/gen_emails_by_sub/material_pick/fetch_competitor_leads/cmp_m3_m2/test_m3 已归档；casebase_launcher/email_screen_cases 因 cron 保留）

### 4. 漂移 50 个方向甄别（ops/ 双份 = 本地 scripts/ops/ 映射——非漂移；服务器一次性残留 mtr/pdm_r13 等——服务器无 git 调试文件；真漂移多数 = 本地领先——服务器备份已保底）

---

## ⚠️ Review 补充（2026-09-05 进度复核——新增遗漏项）

### 5. pipeline/ 根 13 个废弃文件遗漏（计划标废弃/零引用——未在任何清理 commit 覆盖）

复核发现（引用实证——git grep 全仓，排除自身）：

| 文件 | 判定 | 证据 |
|---|---|---|
| `multi_collector.py` | DEPRECATED 头标 | v1 旧采集（docs 审计 20260828 已列死代码）；零引用 |
| `daily_collect.py` | DEPRECATED 头标 | 同上；零引用（仅 arctic_round 引用它——死链）|
| `arctic_round.py` | DEPRECATED 头标 | 同上；仅被 daily_collect 引用（死链）|
| `context.py` | 零引用 | — |
| `demand_analyze.py` | 零引用 | 仅 demand_schema 互引（死链）|
| `demand_schema.py` | 零引用 | 仅 demand_analyze 互引（死链）|
| `extract_knowledge.py` | 零引用 | — |
| `persistence.py` | 零引用 | 仅被已删 loop/cli 引用 |
| 根 `feedback.py` | 零引用 | v2 有同名副本（vibedollar_v2/pipeline/feedback.py 在用）|
| 根 `metrics.py` | 零引用 | v2 有同名副本 |
| 根 `monitoring.py` | 零引用 | v2 有同名副本 |
| `fabricate.py` | 仅 tests 引用 | round2_regression_check / run_invert_product_check / test_invert_product_prompt（3 个旧 tests——V1 验证链）|
| `vibe_product_demo.py` | ✅ 活跃（非废弃）| 被 batch_fetch_starter + test_enrich_batch_callback 引用——enrich 案例链组件，**保留** |

**处置建议（待用户裁决——未擅动）**：以上归入 P2 后续批次——前 11 个（DEPRECATED + 零引用）可归档；fabricate 连带 3 个旧 tests 一并评估；vibe_product_demo 已核属 enrich 链保留。
**核验**：modules/__init__ 重建正确（只留 keyword_expander/knowledge_service/case_discoverer 3 活跃 import——488c0a3）；pipeline/ 现存 30 py 均为保留或待决项。

---

## 清理总览

```
P0: ✅ 17 tracked + 39 探针归档（6e7e349/a279cf6/9c80027——backup/panorama-p0-20260905/）
P1: ✅ _srv_mcp 权威源定案 + 双副本一致（blob 6508aed）+ 服务器 103 备份
P2: ✅ 12 tracked 归档（efc0717/351feaa——providers 5 + tests 7）
V1链: ✅ 19 文件 + modules/__init__ 重建（f90e393/488c0a3——用户确认无手动运营）
scripts旧链: ✅ gen_queue 等 6（f90e393——casebase_launcher/email_screen_cases cron 保留）
遗漏批1: ✅ pipeline 11（f6dbd44 废弃 8 + 659df20 feedback/metrics/monitoring 3）
遗漏批2: ✅ tests 4 + fabricate（8a4242b/b00b5af——共 16 文件）
待决剩余: tests 额外方向（24-4=20 保留合理）+ 漂移方向（服务器备份保底）
P3 ⏳: 生成物/垃圾（node_modules 86MB + 服务器 .bak/data 堆积）——未动
```

## 批 1+2 复核（2026-09-05 review——引用实证确认无误删）

- 16 文件删除 commit 逐一核验（8+3+4+1）与声称一致
- **关键验证：根 feedback/metrics/monitoring 删除安全**——全仓 grep 确认无 `from pipeline.feedback/metrics/monitoring import`（V3 全用 vibedollar_v2.pipeline.* 副本——product_match L393/402、mcp_server L682/693/713 实证）
- pipeline/context 无关（payment tests 的 context = contextlib 标准库）
- V3 核心全存活：v2/mcp_server/v3_scheduler/product_match/sub_pull + pipeline/llm/config/signal_lexicon/geo_site_generator ✓
- modules/__init__ 稳定（keyword_expander/knowledge_service/case_discoverer 3 活跃）✓
- 工作区 D=0，pipeline/ 剩 18 py 全活跃

## 恢复路径

```
git rm 文件:  git checkout HEAD~N -- <path>  (历史完整)
未跟踪探针:  backup/panorama-p0-20260905/<name>
服务器内容:  服务器 /opt/vibedollar/backup/vps-drift-20260905/
```

---

## LLM 前端化执行记录（2026-09-05 晚 — P1b/P3/P3b/P3c/P4 全链完成）

> 目标架构：docs/backend-data-service-architecture.md §7/§8.5 待执行阶段全落地。
> 服务器备份：backup/p3-deploy-20260905_225646/（6 服务文件 + 4 营销脚本 + lead_judge_sync）。

| 阶段 | commit | 内容 | 验证 |
|---|---|---|---|
| P1b | a837154 + e9e86c8 | skill 契约修订：publish/vibedollar-skill 子模块 fcd55b1（9 管理工具表 + 交付健康循环叙事 + 回收复核 + en/zh SKILL+README）；根 08-30 旧版归档 | submodule pointer 更新 |
| P3 | 8d07ee1 | 后端去 LLM 7 点：product_match 删空词自愈+batch_score(一律 raw)/guard 只报告/daily 停 map_products+audit+optimize_daily+换血/sub_discovery 停 LLM 腿/desc_fetch 停 sd/mcp 去 sub_backend 复活口 | run_daily word=P3 disabled blood=0 零 LLM；product_match 344 PG raw scored:0；服务 active |
| P3b | c0c785b | lead_judge_sync 自备 judge（不再 import pipeline.llm_scorer）+ 营销 key VIBEDOLLAR_MKT_DEEPSEEK_KEY 优先 | 服务器编译 OK |
| P3c | 66515d0 | email_drafter._get_deepseek_key 统一通道营销 key 优先；competitor_pricing/followup 复用；site_kw_optimizer 独立同优先 | 4 脚本服务器编译 OK |
| P4b | 2eb6c7a + 8dcfab7 | mcp_server 文件头 10→24 工具分组 + 纯数据架构说明；双副本同步 | blob fb0780 一致 |

**服务器端零 LLM 最终验证**：product_match batch_score 仅注释(3)；guard optimize_product 0；v3_scheduler LLM 调度 0；sub_discovery expand 0；mcp sub_backend import 0；近 30min 调度日志无 optimize/audit/扩词触发。

**待用户配置**：~~VIBEDOLLAR_MKT_DEEPSEEK_KEY 加入 /opt/vibedollar/.env~~ ✅ 已完成（22:5x 配置，email_drafter + lead_judge_sync 均已实证读到营销 key sk-ecf1…与产品默认 sk-5b1c… 隔离）。

## P3 回归修复（2026-09-05 深夜 — 营销订阅词表断供）

**回归成因链（实证）**：P3 停服务端 word_initializer 空词自愈后——营销订阅（vibedollar_mkt_*，SD_EMPTY 无 Web 编排器）**无任何补词方**：marketing_flow/sub_operator/casebase_launcher 均不调 sd_update/keyword_add → 新订阅词表空 → product_match 空词跳过 → 0 候选 → 营销获客断。历史订阅另受"优化器停用劣词 → active 词长期衰减"侵蚀（348 曾 0 active / 313-328 段 0-4 active 实证）。

**修复（入口点）**：订阅成功即补词——`scripts/mkt_keyword_seed.py`（营销自备 LLM 生成初词 8-14 → vibe_keyword_add source=auto 批量，营销 key 归属分治，复用 email_drafter._get_deepseek_key 通道），sub_operator._subscribe_chain 在 `vibe_subscribe` 成功回写后调用（懒加载；补词失败不影响订阅）。product_id 在 vibe_subscribe 内同步已挂 → 立即可加词。mkt key 全部 pro 档（20 req/60s 实证）——12 词 0.5s 间隔 + subscribe/list 不撞窗。

**服务器部署**：backup/p3fix-keyseed-20260905/（原 sub_operator.py）；双文件 scp + venv 编译 OK；sub 348（0 active 词）真实种子 +12 验证（source=auto 落库）；治愈回填 339/340/343/337/334（各 +12，读 PG 真实 product 描述 + 归属 key）。

**待决（设计决策，未擅动）**：营销订阅词表**长期保活**问题——优化器仍会随表现停用词，无 word_initializer 后旧订阅（313-328 段 0-4 active）会继续衰减至 0。

### ✅ 词表保活 (a)+(b) 已执行（用户裁决 (a)+(b) 组合）

- **(a) 存量回填**：`mkt_keyword_seed.py --sweep` 一次性全舰队执行——扫 6 个 active 词 <5 的营销订阅（321/323/324/326/327/328，各 +3~12 词；313 ChatSEO status=cancelled 已退订正确排除）。核验：**27 个 active 营销订阅全部 ≥5 active 词**。
- **(b) 周期保活**：sweep 模式并入 mkt_keyword_seed（PG 默认模式 + DSN 兜底，lead_judge_sync 同模式——cron 最小 env 可跑；同 key 连续补种 14s 间隔防撞 pro 20 req/60s 窗）；cron 每日 08:30 `--sweep`（阈值 5，扫描只查库、空闲零 LLM 调用）→ marketing/logs/kw_seed.log。健康态 no-op 实证 scanned:0。
- 补词只对 `vibedollar_mkt_%` + status=active + product_id>0（web 用户订阅由前端编排器自理——归属分治不越界）；source=auto 与词库优化语义一致。
