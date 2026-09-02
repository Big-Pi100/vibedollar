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
| 1.4 | **B1 候选积压通知断** | mailer.send_lead_notification 缺失——3 处导入 ImportError 静默吞——notification_log 永空 | 订阅用户收不到就绪通知 | 📋 P1（主程序侧）|
| 1.5 | **email_screen js_render 崩溃** | main 对 _probe js_render 分支无 emails 键处理——KeyError 中断整轮 | JS 渲染站（LUMIQ 类）触发中断 | ✅ **已修**（2026-09-02——js_render 分支防御——编译通过）|
| 1.6 | **扩池一次性无补给** | expand_post_store 手动一次性——无调度——90 天清理衰减回归 | 174k 池 90 天内回到饿死水位 | 📋 P1/P2 |

## 二、质量闸缺失（major）

| # | 缺失 | 细节 | 状态 |
|---|---|---|---|
| 2.1 | 行业词入池未停用 | v3_scheduler L110-132 每小时零分候选入池（13,972 条=20% 垃圾——2026-08-28 拍板未落地）| 📋 P1 |
| 2.2 | 判真无独立复核 | 单点化后无第二道（a1_judge_audit 手动未接线）| 📋 P2 |
| 2.3 | 邮箱可达性无闭环 | 退信/回复间接监控未成闭环 | 📋 P2/P3 |
| 2.4 | A1 证据≥2 未强制 + post_id 存错 | evidence=rel[:2] 无长度检查；post_id 用内部 id | 📋 P1/P2 |
| 2.5 | find_email 弱探测 | 单页/无多路径/无域名校验（弱于 email_screen._probe）| 📋 P2 |
| 2.6 | feedback 决策忽略入池表现 | decide_kw 忽略 n_pooled/n_candidates | 📋 P2 |
| 2.7 | 补料环双断 | followup_sender L241 缺 import time（NameError 静默吞）+ builder processed 过滤 | ✅ **已修**（2026-09-02——import time 补——编译通过）|
| 2.8 | B3 草稿无质量校验 | 无 ≤80 词/英文/AI 味/category 白名单 | 📋 P2 |
| 2.9 | **mkt_check 编造数据** | PG 异常编造 0/假红假绿（每日 00:15-05:15 固定假红）——监控不可信 | ✅ **已修**（2026-09-02——inspect 渲染 -1/None→N/A + flow 未到点→⏳——编译通过）|

## 三、消费断点（major）

| # | 产出→断消费 | 细节 | 状态 |
|---|---|---|---|
| 3.1 | feedback decide_* → monitor | v3_scheduler daily 不调 decide_*——kw_feedback 永不迁移 | 📋 P2 |
| 3.2 | email_screen 结果即弃 | launcher 只取布尔不落库——A1 弱重扫 | 📋 P2 |
| 3.3 | pricing decisions 零消费 | 差异/失败无告警——纯留痕 | 📋 P2/P3 |
| 3.4 | A1 证据帖不回传 | 并入 1.2 处置 | 🔄 |

## 四、处置排期

```
P0（立即）: 1.2 claim 闭合（A1/A3——敲门砖恢复）——本轮修
P1: 1.3 B2 cron / 1.4 通知恢复 / 1.5 js_render 防御 / 2.1 行业词停用 /
    2.7 补料环 / 2.9 mkt_check 数据可信 / 2.4 证据闸
P2: 2.2/2.3/2.5/2.6/2.8/3.1/3.2 + 批量 minor（ops_server NameError/
    email_approve 守卫/CI deploy.yml 补 scripts/ops/）
P3: 审计幂等/双审计去重/残留清理
```

## 五、方法结论

```
链路 4 问 + 数据血缘（闸的输入是否真被上一环填充）能抓到"模块对但链路断"——
昨天渠道矩阵漏的（launcher 触达闸输入断）正是这类——新方法首次执行即验证有效。
覆盖缺口: mkt_scoring 等 13 模块源码仅 VPS（本环境不可得）——需拉 VPS 源码审计基线。
```
