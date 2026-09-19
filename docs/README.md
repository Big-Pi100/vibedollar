# vibedollar 文档中心

> 最后整理：**2026-09-17**。**读完本页再进任何文档。**
> 旧文档已归档到 `docs/archive/`，**归档 ≠ 权威**，很多结论已被推翻（见 §三）。

## 一、核心文档（先读这 8 份）

| # | 文档 | 一句话 |
|---|---|---|
| 01 | `docs/core/01-architecture.md` | 产品形态、三台机器、7 个服务、数据流、巡检链 |
| 02 | `docs/core/02-data-model.md` | 表结构、水位线、保留策略（上限语义 + 分档帽）、**清理后 VACUUM 回收**、评论**交付保护**、DDL 不变量 |
| 03 | `docs/core/03-product-billing.md` | 计费口径（**首次领取**）、套餐、支付链、领取闸门 |
| 04 | `docs/core/04-pipeline-corpus.md` | 语料接力 5 阶段、sub_catalog、分带轮转、C6 预算、**尾巴切片 / P2 切片 / 取货节奏自适应阶梯**、**吞吐现状** |
| 05 | `docs/core/05-outreach-marketing.md` | 营销红线、营销巡检、内容站、外部渠道 |
| 06 | `docs/core/06-ops-runbook.md` | 日常巡检、部署、发布门禁、故障处置 |
| 07 | `docs/core/07-security.md` | 凭据边界、DSN、扫描规则、支付安全 |
| 08 | `docs/core/08-incidents-conventions.md` | 事故复盘、工程约定、踩坑清单 |

## 二、目录约定

| 目录 | 性质 | 说明 |
|---|---|---|
| `docs/core/` | **权威** | 上面 8 份，唯一"现行口径"来源。**与其它文档冲突时以 core 为准** |
| `docs/*.md`（顶层 95 份；2026-09 归档批次移出 9 份 → `docs/archive/202609/`） | 现行·专题 | **取货吞吐口径见 `docs/fetch-throughput-efficiency-20260917.md`（A1/A2/A3/B1/B2-a 已上线）**； 9 月专题记录（计费 / DDL / 事故 / UI / 支付 / 架构图…）。**不是**归档，但也不是"唯一口径"；其中 **28 份被代码按路径引用，不可移动/改名** |
| `docs/marketing/` | 现行 | 营销自动化 16 份设计（2026-08-30 ~ 09-02） |
| `docs/*.mermaid` + `bench_providers_result.json` | 现行 | 11 份类图/时序图 + 1 份压测结果 |
| `docs/process/` | 现行 | 工作流/评审流程（`scripts/workflows/system_review.js` 引用） |
| `docs/reports/` | **gitignored** | 巡检报告输出目录（`scripts/check_sub_desc_alignment.py` 默认输出） |
| `docs/archive/202608/` | 只读 | **118 份**（本次归档的主体：v1/v2 早期设计、方案、复盘） |
| `docs/archive/debug/` | 只读 | 42 份调试留档 |
| `docs/archive/pipeline-enrich-chain-20260905/` | 只读 | 14 份（富化链时代） |
| `docs/archive/sqlite-legacy-20260906/` | 只读 | 6 份（SQLite 时代） |
| `docs/archive/marketing-old/` | 只读 | 1 份旧营销物料 |
| `docs/archive/*.md `（散落） | 只读 | 38 份历史日志/分析（`phase2_log_*`、`hypothesis_*`、中文名方案等） |

> `docs/archive/` 合计 **219 个 tracked 文件**。该目录**只读**：不要再往里加新文档，新归档按 `docs/archive/<年><月>/` 建子目录。

**引用约束**：有 28 份文档被代码（`.py/.sh/.js` 的注释/docstring）按路径引用。**移动或改名 = 断链**，动之前必须先 `grep` 引用。

### 2026-09 归档批次（已完结专题 → `docs/archive/202609/`）

**判定口径**：逐文件 `git grep` 校验 —— ① 无代码引用（`.py/.sh/.js/.json/.service` 全 0）；② `core/` 与 README 均无引用；③ 无其他顶层文档引用。三项全过才移动，移动一律用 `git mv`（保留历史，可 `git log --follow`）。

| 归档文档（`docs/archive/202609/`） | 完结形态 |
| --- | --- |
| `architecture-cleanup-execution-20260905.md` | P0/P1/P2 架构清理**执行记录**（已完成） |
| `p3-cleanup-plan-20260905.md` | P3 生成物/垃圾清理方案（已执行） |
| `scorer-context-fix-design-20260903.md` | 打分上下文修复设计（已落地） |
| `pipeline-quality-loop-design-20260906.md` | 管线质量闭环设计（已实施） |
| `pipeline-quality-loop-fix-record-20260906.md` | 同上：诊断 → 修复 → 验证记录 |
| `kw-lifecycle-zero-hit-retire-design-20260907.md` | 词表零命中淘汰 定稿方案（M3 已做） |
| `agent-loop-tool-gaps-record-20260908.md` | Agent 决策循环工具缺口记录（字段化建议已交后端） |
| `subscription-notification-design-20260901.md` | 订阅候选就绪通知设计（已落地） |
| `account-scoring-queue-design-20260906.md` | **已废弃**方案（app 端零 LLM/零编排后整体移除）；指针已更新于 `app-data-ui-refactor-design-20260911.md` |

**归档 ≠ 免责**：归档只表示「不再演进」，不表示结论免检 —— 被推翻项仍须登记在 §三（本批登记见 §三）。
### 本轮（2026-09-17）新增/更新的专题（按层归纳，**都不动 core 的权威性**）

| 层 | 文档 | 内容 |
|---|---|---|
| **core（权威口径）** | `core/02-data-model.md` | 保留上限语义**已部署**+首轮实测；**清理后 VACUUM**；**评论交付保护 P0-1/P0-2** |
| **core（权威口径）** | `core/04-pipeline-corpus.md` | 尾巴切片 / P2 切片 / C2 选目标在用优先；**取货节奏自适应阶梯**（A1→A2→A3）；速率段改写 |
| 顶层·专题 | `fetch-throughput-efficiency-20260917.md` | **本轮吞吐总账**：瓶颈定位（画像：SSL read 79s vs DB 2.6s）、A/B/C 三档方案与实测（C2 4,300+/h）、B1/B2-a 省请求、未做的 C |
| 顶层·专题 | `post-comment-unified-pull-design-20260916.md` | 帖评统一口径；状态已更新为"绝大多数已实施"（P0-1…P0-4/P1-1/P1-2/P2-3/P3 ✅） |
| 顶层·专题 | `post-comment-data-lifecycle-20260916.md`、`full-catalog-comment-pull-cap300-20260916.md` | 生命周期 / cap-300 计划：量纲与目标侧的现状同步 |
| 运维口径 | `scripts/ops/README.md`、巡检 `store_alerts.py` | 巡检新增：上游错误率+节奏档位、量纲覆盖、评论广度、C2 待补+ETA、B1/B2-a 省请求、备份分层、死元组/水位/删除量/超窗 |

## 三、⚠️ 已被推翻的结论（**读旧文档前先看这里**）

- **2026-09-18「评论时间基准未拍板 / 用 created_utc 判评论覆盖」**：已定并已上线 —— 读路径统一走 `post_store.comment_ts_expr`（`COALESCE(NULLIF(created_utc,0), epoch(fetched_at))`），唯一读腿是 `shallow_pool_sweep.plan().oldest_utc`；旧写法 `WHERE created_utc>0 + MIN(...)` 会把「时间列全 0」的 sub 判成**从未覆盖 → 每轮白翻 40 页**（实测 2,003 个有评论 sub 里 266 个 oldest 变值、227 个从「未知」救回）。被动回填写在 `upsert_comments`（**只填 0**、幂等、零额外请求）。**水位与保留窗刻意不兜底**：评论水位用 `MAX(fetched_at)`（语义＝我们上次何时到达），`cleanup_comments` 保留窗同理。可判伪名单由 `tests/test_comment_ts_fallback.py` G1/G6 自动守着（5 处白名单 + 1 处功能读 + 2 条不适用）。

- **2026-09-18「P0-4 评论交付保护已部署（清理侧会保住已交付评论）」**：推翻 —— 交付侧接错线（comment_id 只挂在**永不执行**的空正文分支里），生产 `delivered_log.comment_id` **全表 0 行**，14 条真实评论交付**全部落空**，清理侧因此从未保护过任何评论（live 实测：主链路交付的评论被真实 cleanup 删掉）。已修 + 已回填 14 条历史行 + live 23/23 复跑 → `docs/core/02-data-model.md` §5、`docs/core/04-pipeline-corpus.md`。

- **2026-09-18「C6 预算到点是偶发（09-16 起已 2 次）」**：推翻 —— 09-17 起**每循环都触发**（21:43 `elapsed=769s max=600s stale_bands=8`），两层根因：① 单片 `--band auto` 吞掉 600s 预算；② **清窗实测**最旧带 `10k-50k`@2017-12-04 上游**全程 422**（90s/7 次/零推进）→ auto 每片都把它再喂上来，其它带永远喂不到。已修：单片时间片 `C6_BAND_SECONDS=60` + 开片前判预算 + **一遍内每带最多试一片**（片间换 `--band <名字>`）+ 四条出路都留可见戳；逆测 C6-D0..D4。残留：该带 2017-12 区间跳段与否 = **待拍口径**→ `docs/core/04-pipeline-corpus.md` §5、`docs/core/08-incidents-conventions.md`。
- **2026-09-17 归档批次（`docs/archive/202609/`，9 份）**：唯一被推翻项 —— 「账号级评分队列（浏览器内 LLM 引擎 + 限流排期 + 多标签互斥）」方案：随 app 端定位重构**整体移除**（app 端零 LLM、零编排），设计稿自标「已废弃」并归档 → `docs/archive/202609/account-scoring-queue-design-20260906.md`；现行口径见 `docs/app-data-ui-refactor-design-20260911.md`。其余 8 份为已完结的执行/核对/修复记录，无对外口径结论被推翻。

| 旧文档里的说法 | 现实 | 出处 |
|---|---|---|
| 定价 `$39/800`、`$79/3000` | 已作废。现价 **Starter $19/5,000**、**Pro $79/30,000** | `core/03` |
| 限流「写桶 5 / 10 / 20、管道桶 10 / 20 / 40 req/min」 | **两个桶均已 ×3**：写 free **15** / starter **30** / pro **60**，管道 free **30** / starter **60** / pro **120**（`read` 120/240/480 **未动**）。仍写旧值的是**当时的快照**，不作为当前声明：`vibedollar-product-decisions.md:81`、`vibedollar-marketing-plan.md`、`billing-public-copy-inventory-20260910.md`、`starter-reprice-runbook-20260910.md`（`573324b` 当时漏改了 5 个面，2026-09-2x 已全部对齐） | `core/03 §11.2`、`mcp-service-guide.md:185`、`tests/test_doc_contract_guards.py`、`tests/test_rate_usage_success.py` |
| `VIBEDOLLAR_INTERNAL_TOKEN` 三处不一致，"下次支付必爆" | **已修复**，三处 md5 相同（`997d3531`，64 字符）。旧文档的"必爆"结论作废 | `core/07` |
| `PAY_TEST_TOKEN` 非空是风险 | 生产环境**已不存在**该变量 | `core/07` |
| `VIBEDOLLAR_DB_MODE` 是死配置，可清理 | **仍是活开关**，3 处生产路径读它 → **绝不能删** | `core/01 §6` |
| `cleanup_expired` 单条大 DELETE 会锁库 | 现已**分批**（`CLEANUP_BATCH=20000` + `NOT EXISTS`） | `core/02` |
| "接口有深翻页硬上限" | **误判**。422 `{"error":"Timeout. Maybe slow down a bit"}` 是**上游超时**，不是页数上限 | `core/04` |
| `module-architecture.md` 是当前架构 | 是 **v1** 架构（M1–M8 + 双 SQLite），已归档 | `core/01 §7` |
| `_tools/*` 不进 git | **130 个文件已 tracked** | `core/08` |
| 支付服务 `vibedollar-pay` 从未启用 | **2026-09-11 已启用** | `core/03` |
| 长期运行的老代码进程 | 2026-09-15 **已全部重启** | `core/08` |
| `CREATE INDEX IF NOT EXISTS` 是安全的幂等写法 | **危险**：PG 先取锁再判断存在性 → 09-13 曾因此停摆 4.5h。必须走 `_pg_try_ddl` | `core/02` |
| 取货速率上限 ~1,400 请求/小时是**上游**限制 | **错**：那是我们自设的闸（`--min-interval 2.5` + provider 全进程 1 在途）。2026-09-17 实测生产 IP 2 在途 + 0.5s → **C2 4,300+/h**（4.3×），429=0 | `core/04 §6`、`fetch-throughput-efficiency-20260917.md` |
| P0-4 保留语义"已实现、**未部署**" | **已部署 + 已实测**（首轮删 帖 2,147,106 / 评 291,164 行 / 199.5s） | `core/02` |
| 评论**没有**交付保护（P0-2 未做） | **已做**（`delivered_log.comment_id` + `cleanup_comments` 反连接） | `core/02 §5` |
| `plan_left()==0` 时阶段1 就不发请求（尾巴靠 bug 顺带量掉） | **已显式补回**：`c2_tail_slice`（每循环 16 批，owner 2026-09-17 定 8→16） | `core/04 §5.2` |
| 删了不用管，autovacuum 会回收 | **错**：autovacuum 触发线 ≈ `50+0.2×活元组`（4.4M 行 ≈ 88 万死元组）→ 清理收尾**必须自己 VACUUM**（实测 79,212 → 0，49s） | `core/02 §5` |
| 评论量纲要靠 C2 把 5.98 万行**再量一遍** | **大部分可免**：取货腿用同一份回包**顺带回写**（B1，只填 -1、只写"窗口已覆盖"样本） | `fetch-throughput-efficiency-20260917.md §4-B1` |
| 帖取货只是"慢"，没有浪费 | **错**：实测 5,380 次帖取货里 **91% 的行是重复的、41% 的取货入库 0**（缺的在更老一侧）→ B2-a 改成"只拉更老那段缺口"，现在 ~100% 新行 | 同上 §4-B2 |
| 巡检的"游标无推进"对**每条**游标判 | **错**：P2 改全目录后旧键 `hot:both` 永不更新 → 假 🔴；现只认**当前阶段在写的那条** | `core/04 §5.2`、`tests/test_sweep_cursor_alert.py` |

## 四、改文档的规矩

1. **先 grep 引用，再动**（`git grep <文件名>` 看有没有代码/脚本引用）。
2. **归档而非删除** —— 移到 `docs/archive/<年><月>/`，提交信息写清原因。
3. **归档 ≠ 免责** —— 若归档文档里有被推翻的结论，**必须在本文档 §三 登记一行**。
4. **核心文档只保留一份现行口径**；旧口径要么改掉，要么进 §三 表格。
5. 文档里**不得出现连接串形态**（写 `postgre` + `://` 都算违规字面量）—— 仓库有扫描规则（prepush 第 9 项规则组 ④）拦截。
