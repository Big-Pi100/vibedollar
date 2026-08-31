# 营销自动化待办总览（2026-08-31）

> 整合任务清单（TaskCreate #584-595）——每项标注文档引用。

## A. 端到端验证（P1——候选到位后）

| # | 任务 | 文档引用 |
|---|---|---|
| 584 | **端到端验证全链**（A1→A2→用户审→B1——验收 6 项）| `docs/marketing/e2e-verification-and-manual-trigger-report-20260831.md`（验收标准节）+ 主文档 P1 |
| ⏳ | 前置：营销优先排序生效验证（v3-backend 30min pipeline——营销订阅先处理）| `vibedollar_v2/v3_scheduler.py`（ORDER BY 营销优先——4210469）|

## B. B3 跟进序列（P4）

| # | 任务 | 文档引用 |
|---|---|---|
| 585 | **Andrei 跟进发送**（草稿 #2 重写版——unblock-contact——用户审后 --send）| `docs/marketing/objection-kb-design-20260831.md`（B3 客服 agent）+ 主文档 B3 段 |
| ⏳ | followup_sender 挂 cron（每日检测 inbound 新回复）| 主文档 B3 + fetch_inbound（已 5min 跑）|

## C. objection_kb 实施（P4——内部话术库）

| # | 任务 | 文档引用（实施清单 1-9）|
|---|---|---|
| 586 | **表迁移**（objection_hash UNIQUE + source + effective_count）| objection-kb-design 表结构节（清单 1）|
| 587 | **builder**（4 端入料 + comments/tree + LLM 提炼 + cron 周跑）| objection-kb-design 架构节（清单 2/6）+ 附录 Arctic 证据 |
| 588 | **B3 客服 agent 增强**（知识库匹配 + 采纳率循环——≥5 门槛）| objection-kb-design 自身优化循环节（清单 3/8）|
| 589 | **种子**（Andrei 手工 + builder 首跑人工 verified）| objection-kb-design 首期种子节（清单 4）|
| 590 | **内部看板（消费 2）+ 内容供给（消费 4——B5/A3/A4/A2）**| objection-kb-design 内容供给出口节（清单 5/7）+ 主文档 D 部分 |

## D. 主程序 v2.3（P4b——主程序主导——原子变更）

| # | 任务 | 文档引用 |
|---|---|---|
| 592 | **双维打分 + 方案词 + API 变更 + 官网四用途**（verdict 迁移映射 + 兼容期——不可单独上方案词）| `docs/improvement-signals-v2.3-design-20260831.md`（实施清单 1-5 + 原子变更 + verdict 迁移）|

## E. 后续阶段（主文档阶段表）

| # | 任务 | 文档引用 |
|---|---|---|
| 591 | **P3 官网优化（B5 site_kw_optimizer）**——FAQ 素材取知识库 | 主文档 P3 + objection-kb 消费 4 + 首页事故报告（deploy_site.sh 部署）|
| 593 | **B4 订阅执行器升级**（选材自动接入 + 滚动替换）| 主文档 B4 段 |
| 594 | **P5 编排（Bd 控制台）+ P6 反馈闭环**（知识库 = D3/D5 素材层）| 主文档 P5/P6 + D 部分 |

## F. 并行/收尾

| # | 任务 | 文档引用 |
|---|---|---|
| 595 | **文案优化 P1**（pricing/about 正文 + 注册邮件模板——em dash 0）+ **素材采集收尾**（comp_01/StarterStory/邮箱关联）+ **运维双跑观察切换** | `docs/copy-optimization-todo.md` + 主文档 P0/P1 |

## 关键前置

- **候选积累**：营销优先排序已部署（4210469）——v3-backend 30min pipeline 优先处理营销订阅——候选到位后 #584 立即可跑
- **Andrei 回复**：inbound #23（08-23 异议）——草稿 #2 已重写待审（#585）
- **v2.3 依赖**：双维打分需主程序主导（服务端）——营销侧只做试点验证

## 文档体系

```
主文档: docs/marketing/marketing-automation-system-design-20260830.md（A0/B3/D/P4/P4b 全同步）
内部库: docs/marketing/objection-kb-design-20260831.md（消费层 1+2 + 入料 4 端 + 消费 4 + 自身循环）
产品版: docs/improvement-signals-v2.3-design-20260831.md（双维 + 迁移 + 原子变更——主程序主导）
报告:   docs/marketing/e2e-verification-and-manual-trigger-report-20260831.md（验收标准）
        docs/marketing/index-overwrite-incident-report-20260831.md（部署防复发）
```
