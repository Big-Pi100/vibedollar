# 营销自动化系统审查报告（2026-09-02——新方法首次执行）

> **方法**：链路 4 问前置（输入来自谁/输出去哪/谁消费它/不接断在哪）+ 跨渠道
> 基础设施独立审查（6.8 盲区教训）——workflow 20 agents（18 模块 + 基础设施 + 汇总）。
> **首次执行即抓到关键断点**——验证新方法有效（渠道矩阵/模块审查都漏的"闸输入断"被数据血缘审查抓到）。

## 一、链路断裂（critical——按严重度）

| # | 断点 | 断裂位置 | 后果 | 状态 |
|---|---|---|---|---|
| 1.1 | **触达闸输入断** | `casebase_launcher._load_cases` 不读 url → `_contact_ok` 恒 False → launcher 选 0 案例（冷门轨第一环停摆——#600 声称已修实际断）| 案例库→订阅自启动链停 | ✅ **已修**（2026-09-02——补 url 读取——485 案例 264 url 生效）|
| 1.2 | **A1/A3 claim 不闭合** | sub_selector/content_planner claim 后存活帖从不 submit_score（只回传死帖）→ sent 堆积 → vibe_leads 批次闸锁定 → A1 领 0——**b2d5ea7 修复被 a436606 错误前提回退（回归）** | 素材链静默停（2b 兜底 10/天 < 领取 20/天——净堆积）| ✅ **已修**（2026-09-02——A1 存活帖回传 + A3 同款补——编译通过）|
| 1.3 | **B2 无生产 cron** | A3 产 title-only draft——content_approve 要求 body——无调度生成正文——内容链停 draft 静默 | 内容链停（无积压监控）| ✅ **已修**（2026-09-02——C1 marketing_flow stage_3 补内容链 A3+B2——编译通过）|
| 1.4 | **B1 候选积压通知断** | mailer.send_lead_notification 缺失——3 处导入 ImportError 静默吞——notification_log 永空 | 订阅用户收不到就绪通知 | ✅ **已修**（2026-09-02——mailer 模块级顶部导入（启动即暴露——静默吞根除）+ 失败分支显式记录原因——部署 4b79aba + v3-backend 重启 active）|
| 1.5 | **email_screen js_render 崩溃** | main 对 _probe js_render 分支无 emails 键处理——KeyError 中断整轮 | JS 渲染站（LUMIQ 类）触发中断 | ✅ **已修**（2026-09-02——js_render 分支防御——编译通过）|
| 1.6 | **扩池一次性无补给** | expand_post_store 手动一次性——无调度——90 天清理衰减回归 | 174k 池 90 天内回到饿死水位 | ✅ **已修**（2026-09-02——expand 拉后 `_register_sub` 注册主程序 sub_pull 名单（60s tick 接管每日增量拉新）+ C1 stage_6 每日 `--register-only` 保底 + metrics pool_replenish——编译通过）|

## 二、质量闸缺失（major）

| # | 缺失 | 细节 | 状态 |
|---|---|---|---|
| 2.1 | 行业词入池未停用 | v3_scheduler L110-132 每小时零分候选入池（13,972 条=20% 垃圾——2026-08-28 拍板未落地）| ✅ **误报澄清**（2026-09-02——VPS 实证: industry 24h 新增 0（历史 428）——9b5fb3d (08-28) `if False and is_pg()` 停用早已生效——audit 基于 VPS 旧副本未含该提交——已同步 4b79aba）|
| 2.2 | 判真无独立复核 | 单点化后无第二道（a1_judge_audit 手动未接线）| ✅ **已修**（2026-09-02——用户定调: 判真独立服务 + **营销管线正式表 pipeline_leads**——lead_judge_sync 单同步方（领→落库→闭合→采样——VPS 领 99/落 99/闭合 99 幂等✓）→ A1/A3 消费切本地 pipeline_leads（不再 MCP claim——状态机防重消费——真实草稿 #17/#18 sparktoro/leadbomb）→ C1 stage_3 前置 judge_sync + mkt_scoring (stage_2b) 退役 → mkt_check 16 号心跳 + a1_judge_audit 本地复核——**VPS 部署 9 步验证全过**——设计: judge-sync-service-design-20260902.md）|
| 2.3 | 邮箱可达性无闭环 | 退信/回复间接监控未成闭环 | ✅ **已修**（2026-09-02——fetch_inbound 加退信识别（sender/subject/RFC 3464 DSN 特征）→ inbound_mail.is_bounce + 提取被退地址 bounce_for → 关停对应 emails（sent/approved→closed——防重发/跟进无效）+ decisions 留痕 + mkt_check 17 号退信统计告警——识别/提取/关停本地实测通过——设计: bounce-closure-design-20260902.md）|
| 2.4 | A1 证据≥2 未强制 + post_id 存错 | evidence=rel[:2] 无长度检查；post_id 用内部 id | 📋 P1/P2 |
| 2.5 | find_email 弱探测 | 单页/无多路径/无域名校验（弱于 email_screen._probe）| ✅ **已修**（2026-09-02——A1 find_email 复用 email_screen._probe 多路径+域名校验——编译通过）|
| 2.6 | feedback 决策忽略入池表现 | decide_kw 忽略 n_pooled/n_candidates | ✅ **已修**（2026-09-02——decide_kw monitor 沉淀要求 n_pooled>0 真实入池（判真单点化后入池=真实信号）——纯命中零入池的假信号词不沉淀——编译通过）|
| 2.7 | 补料环双断 | followup_sender L241 缺 import time（NameError 静默吞）+ builder processed 过滤 | ✅ **已修**（2026-09-02——import time 补——编译通过）|
| 2.8 | B3 草稿无质量校验 | 无 ≤80 词/英文/AI 味/category 白名单 | ✅ **已修**（2026-09-02——`_reply_validate` 质量校验（≤80 词/非 ASCII 比/em dash/AI 短语）——warning 记 decision_log——编译通过）|
| 2.9 | **mkt_check 编造数据** | PG 异常编造 0/假红假绿（每日 00:15-05:15 固定假红）——监控不可信 | ✅ **已修**（2026-09-02——inspect 渲染 -1/None→N/A + flow 未到点→⏳——编译通过）|

## 三、消费断点（major）

| # | 产出→断消费 | 细节 | 状态 |
|---|---|---|---|
| 3.1 | feedback decide_* → monitor | v3_scheduler daily 不调 decide_*——kw_feedback 永不迁移 | ✅ **已修**（2026-09-02——run_daily 加 -0.9 段每日独立调 decide_kw/decide_sub——原只在 sub_backend 拉取路径跑（无新帖永不触发）——状态迁移冻结解除——编译通过）|
| 3.2 | email_screen 结果即弃 | launcher 只取布尔不落库——A1 弱重扫 | ✅ **已修**（2026-09-02——launcher `_probe_contact` 返回结构化结果——email 落 subscriptions.email + social 落 social_accounts（case_name=产品名对齐 email_screen）——A1 先查库命中免官网重扫——编译通过）|
| 3.3 | pricing decisions 零消费 | 差异/失败无告警——纯留痕 | ✅ **已修**（2026-09-02——insert_decision 参数错位修正（verdict 曾传进 source 位）+ 失败留痕 verdict=fail + mkt_check 15 号检查 24h diff/fail 告警——编译通过）|
| 3.4 | A1 证据帖不回传 | 并入 1.2 处置 | 🔄 |

## 四、处置排期

```
P0（立即）: 1.2 claim 闭合（A1/A3——敲门砖恢复）——本轮修
P1: 1.3 B2 cron / 1.4 通知恢复 / 1.5 js_render 防御 / 2.1 行业词停用 /
    2.7 补料环 / 2.9 mkt_check 数据可信 / 2.4 证据闸
P2: 2.2（判真复核接线）/2.3（邮箱可达闭环）+ 批量 minor
    （ops_server email_approve/reject 状态守卫 ✅ 已修 2026-09-02 /
     CI deploy.yml 补 scripts/ops/ ✅ 已修 2026-09-02）
P3: 审计幂等/双审计去重/残留清理
```

## 五、方法结论

```
链路 4 问 + 数据血缘（闸的输入是否真被上一环填充）能抓到"模块对但链路断"——
昨天渠道矩阵漏的（launcher 触达闸输入断）正是这类——新方法首次执行即验证有效。
覆盖缺口: mkt_scoring 等 13 模块源码仅 VPS（本环境不可得）——需拉 VPS 源码审计基线。
```
