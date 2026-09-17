# vibedollar 文档中心

> 最后整理：2026-09-15。**读完本页再进任何文档。**
> 旧文档已归档到 `docs/archive/`，**归档 ≠ 权威**，很多结论已被推翻（见 §三）。

## 一、核心文档（先读这 8 份）

| # | 文档 | 一句话 |
|---|---|---|
| 01 | `docs/core/01-architecture.md` | 产品形态、三台机器、7 个服务、数据流、巡检链 |
| 02 | `docs/core/02-data-model.md` | 表结构、水位线、保留策略、DDL 不变量 |
| 03 | `docs/core/03-product-billing.md` | 计费口径（**首次领取**）、套餐、支付链、领取闸门 |
| 04 | `docs/core/04-pipeline-corpus.md` | 语料接力 5 阶段、sub_catalog、分带轮转、C6 预算 |
| 05 | `docs/core/05-outreach-marketing.md` | 营销红线、营销巡检、内容站、外部渠道 |
| 06 | `docs/core/06-ops-runbook.md` | 日常巡检、部署、发布门禁、故障处置 |
| 07 | `docs/core/07-security.md` | 凭据边界、DSN、扫描规则、支付安全 |
| 08 | `docs/core/08-incidents-conventions.md` | 事故复盘、工程约定、踩坑清单 |

## 二、目录约定

| 目录 | 性质 | 说明 |
|---|---|---|
| `docs/core/` | **权威** | 上面 8 份，唯一"现行口径"来源。**与其它文档冲突时以 core 为准** |
| `docs/*.md`（顶层 101 份） | 现行·专题 | **取货吞吐口径见 `docs/fetch-throughput-efficiency-20260917.md`（A1/A2/A3/B1/B2-a 已上线）**； 9 月专题记录（计费 / DDL / 事故 / UI / 支付 / 架构图…）。**不是**归档，但也不是"唯一口径"；其中 **28 份被代码按路径引用，不可移动/改名** |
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

## 三、⚠️ 已被推翻的结论（**读旧文档前先看这里**）

| 旧文档里的说法 | 现实 | 出处 |
|---|---|---|
| 定价 `$39/800`、`$79/3000` | 已作废。现价 **Starter $19/5,000**、**Pro $79/30,000** | `core/03` |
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

## 四、改文档的规矩

1. **先 grep 引用，再动**（`git grep <文件名>` 看有没有代码/脚本引用）。
2. **归档而非删除** —— 移到 `docs/archive/<年><月>/`，提交信息写清原因。
3. **归档 ≠ 免责** —— 若归档文档里有被推翻的结论，**必须在本文档 §三 登记一行**。
4. **核心文档只保留一份现行口径**；旧口径要么改掉，要么进 §三 表格。
5. 文档里**不得出现连接串形态**（写 `postgre` + `://` 都算违规字面量）—— 仓库有扫描规则（prepush 第 9 项规则组 ④）拦截。
