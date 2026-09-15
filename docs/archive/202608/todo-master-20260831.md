# 营销自动化待办总览（2026-08-31）

> 整合任务清单（TaskCreate #584-595）——每项标注文档引用。
> **2026-08-31 补充完成**：巡检体系（mkt_check 14 节点 + inspect 营销节/全链节点行 + 日志规范化 + logrotate + mkt_daily KPI——bb60db0/b6f4e2a/e02b70c/4861195/ee10a12）+ 内容审批闸设计（cf6f1c4——实施待批）+ 退订 17 条旧订阅 + comp 交付豁免（2936241）+ **案例库→订阅启动器**（ff6e45f/6da7c23——管线自启动首次成功——8 订阅）+ sent 229 归档 + 手动触发自动订阅链修 4 bug（de2ceeb）。
> **2026-09-02 批量完成**：系统审查 16 项处置（`system-audit-20260902.md`——1.1/1.2/1.3/1.4/1.5/1.6/2.2/2.3/2.5/2.6/2.7/2.8/2.9/3.1/3.2/3.3 已修 + 2.1 误报澄清）+ **判真独立服务全落地**（judge-sync-service-design-20260902.md——pipeline_leads 管线表 + A1/A3 切本地消费 + mkt_scoring stage_2b 退役）+ **退信闭环**（bounce-closure-design-20260902.md）+ **扩池补给**（audit 1.6——stage_6）——提交链 668d4e3/abc8397/a395c38/4b79aba/4b485f2——VPS 部署验证 9 步全过（vps-deploy-verification-checklist-20260902.md）+ 运行态自查 8 项全过（post-deploy-health-check-20260902.md）。
> **编号说明**：编号 = TaskCreate 创建顺序，**非执行顺序**——执行优先级见各组排列（A/B/C/D/E/F）。

## A. 端到端验证（P1——候选到位后）

| # | 任务 | 文档引用 |
|---|---|---|
| 584 | **端到端验证全链** ✅（2026-09-02——真实草稿 #17/#18 产出 support@sparktoro.com/support@leadbomb.io——A1 切 pipeline_leads 本地消费——见 post-deploy-health-check-20260902.md）| `docs/marketing/e2e-verification-and-manual-trigger-report-20260831.md`（验收标准节）+ 主文档 P1 |
| ⏳ | 前置：营销优先排序生效验证（v3-backend 30min pipeline——营销订阅先处理）| `vibedollar_v2/v3_scheduler.py`（ORDER BY 营销优先——4210469）|

## B. B3 跟进序列（P4）

| # | 任务 | 文档引用 |
|---|---|---|
| 585 | **Andrei 跟进发送**（草稿 #2 重写版——unblock-contact——用户审后 --send）| `docs/marketing/objection-kb-design-20260831.md`（B3 客服 agent）+ 主文档 B3 段 |
| ⏳ | followup_sender 挂 cron（每日检测 inbound 新回复）| 主文档 B3 + fetch_inbound（已 5min 跑）|

## C. objection_kb 实施（P4——内部话术库）

| # | 任务 | 文档引用（实施清单 1-9）|
|---|---|---|
| 586 | **表迁移** ✅（5d4fa6a）（objection_hash UNIQUE + source + effective_count）| objection-kb-design 表结构节（清单 1）|
| 587 | **builder** ✅（7f809a1 + 915d219）（4 端入料 + comments/tree + LLM 提炼 + cron 周跑）| objection-kb-design 架构节（清单 2/6）+ 附录 Arctic 证据 |
| 588 | **B3 客服 agent 增强** ✅（942f33b + 63b8673）（知识库匹配 + 采纳率循环——≥5 门槛）| objection-kb-design 自身优化循环节（清单 3/8）|
| 589 | **种子**（Andrei 手工 + builder 首跑人工 verified）| objection-kb-design 首期种子节（清单 4）|
| 590 | **内部看板（消费 2）** ✅（6bb8778 + dcab534）+ 内容供给（消费 4——B5/A3/A4/A2）**——素材文件已产出；**消费端接入随各模块排期**（A3 读 topics 并入 #591/A3 迭代——review 标注）| objection-kb-design 内容供给出口节（清单 5/7）+ 主文档 D 部分 |

## D. 主程序 v2.3（P4b——主程序主导——原子变更）

| # | 任务 | 文档引用 |
|---|---|---|
| 592 | **双维打分 + 方案词 + API 变更 + 官网四用途**（verdict 迁移映射 + 兼容期——不可单独上方案词）| `docs/improvement-signals-v2.3-design-20260831.md`（实施清单 1-5 + 原子变更 + verdict 迁移）|

## E. 后续阶段（主文档阶段表）

| # | 任务 | 文档引用 |
|---|---|---|
| 591 | **P3 官网优化（B5 site_kw_optimizer）**——FAQ 素材取知识库 + **词表净化**（⓪ LLM 相关性过滤——命中但判不相关剔除——2026-09-01 用户定调——入口层——与效果环④有效性指标归因两维度）+ **效果反馈环**（sitekw_applied 基线 → mkt_check 效果项 → 归因 → 词表反馈）| 主文档 B5 段（词表净化 + 效果环——06477b2）+ objection-kb 消费 4 + 巡检方案第 11 项 + 首页事故报告（deploy_site.sh 部署）|
| 593 | **B4 订阅执行器** ✅（62a99ed + 63fe8fc）（轨道感知——cold 自动滚动退订 / hot 保留仅词表归零退 / comp 永不自动退——A1 写 subscriptions 表 + 负载分配 + 补位——阈值 creation_params）| 主文档 B4 段（2026-08-31 轨道感知补充）+ 订阅池分布查证 |
| 594 | **P5 编排（Bd 控制台）+ P6 反馈** ✅（C1 fd6ad1d / P6 9bb2b14 / Bd 78b6dcc 起 10+ 轮）+ P6 反馈闭环**（知识库 = D3/D5 素材层）| 主文档 P5/P6 + D 部分 |
| 596 | **B6 案例复盘器**（case_study_gen.py——转化事件 → 匿名案例草稿 → 人工确认发布）| 主文档 B6 段（**悬空项**——2026-08-31 盘点: 阶段表 P5 含 B6 但 todo/代码均无——低优先——转化数据少（33 用户）——P5 阶段做（低优先）——需排期或标注延期）|

## F. 并行/收尾

| # | 任务 | 文档引用 |
|---|---|---|
| 595 | **文案优化 P1**（pricing/about 正文 + 注册邮件模板——em dash 0）+ **素材采集收尾**（comp_01/StarterStory/邮箱关联）+ **运维双跑观察切换** + **无斜杠 301 补**（/blog/f5bot-alternatives 等旧 URL 无尾斜杠 404 边角——下次部署顺手补——记忆 2026-08-30 跟进项）| `docs/copy-optimization-todo.md` + 主文档 P0/P1 |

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
```

## post_store 扩池（2026-09-02 用户定调——数据底座——营销试点受益）
| # | 任务 | 状态 |
|---|---|---|
| **#597** | post_store 扩池——sub 全量拉（L1 27 sub——174,615 帖——2026-09-02 实施并行 3）——池从"词交集"变"sub 全集"——候选供给根治——**补给闭环**（audit 1.6——expand 拉后 _register_sub 注册主程序 sub_pull + stage_6 每日保底）| ✅ 已实施（expand_post_store.py——VPS 验证）+ 补给守护（marketing_flow stage_6）|
| #598 | 巡检加 post_store 容量项（接近预算告警——8GB/133万帖 起步）| 📋 随 L2/L3 扩层（容量监控——ops_check 已有 post_store 计数）|
| **#599** | 案例库官网 url 补全（敲门砖重建前置——2026-09-02）——485 案例 221 无 url（官网不可得→邮箱探测无输入→14 cold 全退订）——`casebase_url_fill.py`（域名候选 + HTTP 验证——宁缺勿猜——本地 3/5 验证通过——Cloudflare 拦需 VPS）——含后缀 18 优先 | 🔄 工具就绪（已提交）——**VPS 批量（--limit 20）→ 全量 221 排期**——回填后 launcher 前置探测重建可触达 cold |
| **#600** | **launcher 触达闸**（2026-09-02 用户指正——无 url/邮箱/社媒不该进订阅）——`_contact_ok` 已修 → **`_probe_contact` 结构化落库**（audit 3.2——email 落 subscriptions.email + social 落 social_accounts——A1 先查库免重扫）| ✅ 已修 + VPS 验证（launcher 探测落库——audit 3.2）|
| **#601** | **服务端 PG 连接池耗尽**（2026-09-02 诊断——订阅重建唯一阻塞）——MCP vibe_subscribe 失败 = psycopg PoolError——**根因: desc_fetch 连接泄漏** | ✅ 已修（ea0dc59/0638c25——P0-① try/finally close + P0-② 池 20→40 + P1-③ Semaphore(3) + P1-④ pg_conn 巡检——VPS 验证订阅重建恢复）|

**#601 详细修复方案（2026-09-02 落——✅ 已实施 ea0dc59/0638c25——VPS 验证订阅重建恢复）**:
```
根因（代码实证）:
  连接池 ThreadedConnectionPool(1, 20)（db.py L260）——getconn 阻塞（L270）
  fetch_and_save_desc（desc_fetch.py L117-155）:
    ① 自建 db_conn()（L122）——函数体含网络抓取 fetch_product_desc
       （L129——HTTP 12s+）+ LLM _gen_sd_json（L148——30s）
    ② 【无 try/finally close】——成功 L153 return 前不关——异常 L154 也不关
       → 每次 desc-fetch 泄漏 1 连接（占 10-40s 阻塞期）
    ③ 订阅时并发触发（mcp_server L817 线程非阻塞）→ 多个 desc-fetch 占满 20
修复 5 项:
  P0-① desc_fetch 连接归还（根因）: fetch_and_save_desc 改 try/finally——
     自建连接（conn is None）用完必 close（成功/异常路径都关）——
     外部传入不关（调用方负责）——一行级
  P0-② 连接池扩容 + 超时（缓冲）: ThreadedConnectionPool(1,20) → max 40
     （2核8GB 可行）+ getconn timeout（如 5s——池满快速失败可诊断非悬挂）
  P1-③ desc-fetch 并发限流: mcp_server L817 触发处信号量/锁（全局并发 ≤3
     ——防批量叠加占池）——或串行触发
  P1-④ 池占用巡检: ops_check 加 pg_stat_activity 计数（active+idle >15 告警
     ——池健康可见——防再发）
  P2-⑤ 泄漏审计: 203 处 db_conn 全量查（异常路径 return 前漏 close 的——
     desc_fetch 同类）——建「连接归还审计」
验证: 并发 20+ desc-fetch → 池不耗尽 / 单测成功+异常都 close / 巡检 <15 /
      营销 launcher 订阅重建恢复
最小集（立即解阻塞）: P0-① + P0-②
```

**实施注意（2026-09-02 review）**: ①验证在 VPS 跑（本地 urllib 被 Cloudflare 拦——误判未通过）②多词名（~106）需搜索/Reddit 源（排期）③验证不通过不填（宁缺勿猜——Truebase 错配教训）

**实施注意（review 2026-09-02）**: ①采集限额/耗时（L1 ≈2700 请求——分批拉——多轮）②FTS 插入量（增量优先——首次全量后增量维护）③磁盘确认（80GB——L1+L2 可行——L3 看余量）
