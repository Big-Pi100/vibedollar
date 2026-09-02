# 营销自动化巡检与日志体系方案 — 2026-08-31

> 用户指令：为营销自动化系统建立完整的巡检和日志体系。方案类——先落文档，实施待批。
> **2026-09-02 更新**：mkt_check 已实施并扩展至 **17 项**（15 pricing 消费 / 16 judge_sync 心跳 /
> 17 退信统计——见 §A 表）——对应巡检设计落地 + 判真独立服务（lead_judge_sync）心跳监控 +
> 退信闭环（fetch_inbound bounce 识别）监控——详见 `judge-sync-service-design-20260902.md` 与
> `bounce-closure-design-20260902.md`。

## 一、现状盘点（实证——VPS cron/logs）

### 营销相关 cron（6 条营销 + 3 条关联）

| 频率 | 任务 | 日志位置 | 现状 |
|---|---|---|---|
| `*/5` | fetch_inbound（inbound 捕获 + 退信识别 2026-09-02）| **`marketing/logs/fetch_inbound.log`**（已迁入——2026-09-01）| 退信 → PG inbound_mail.is_bounce |
| 每日 06:00 | **C1 marketing_flow**（主调度——阶段 3/4/5/6——stage_2b 已退役 2026-09-02）| marketing/logs/flow.log | 阶段 3 前置判真同步 |
| 每日 06:00 | **B4 sub_operator**（订阅执行器）| marketing/logs/sub_operator.log | 轨道感知订阅/退订 |
| 每日 08:00 | objection_kb_builder（知识库入料——稳定前每日——稳定后降周跑）| marketing/logs/objection_kb.log | 4 端入料 |
| 每日 07:00 | feedback_loop（P6 反馈——稳定前每日——稳定后降周跑）| marketing/logs/feedback_loop.log | D2/D4/D5 |
| 每日 09:00 | competitor_pricing_check（2026-08-31 起每日——价格变动时效）| marketing/competitor_pricing.log | 差异/失败 → decisions（2026-09-02 修复参数错位）|

### 巡检现状

- **ops_check.py**（业务机每小时）——只管**主程序**（v3/mcp 服务、订阅、站点、邮件链路、付款、资源、成本）——营销模块提及 18 处但**零系统检查**（无 C1/B4/builder/发送失败/积压监控）
- **inspect.py**（运维机每小时渲染 → QQ 邮件 690861018@qq.com）——消费 ops_check 输出——**营销无对应巡检器**

### 日志缺口（实证）

1. **fetch_inbound.log 在 /tmp**——临时目录，重启即丢
2. **无 logrotate**——marketing/*.log 无轮转（长期膨胀）
3. **日志格式不统一**——各脚本自由输出，无 [ts]/[level]/[module] 规范
4. **无失败标记**——cron 失败只在 stdout 尾部，无人查看

## 二、缺口清单（营销系统"裸奔"项）

| # | 缺口 | 后果 |
|---|---|---|
| 1 | **C1 未跑无人知** | 每日 06:00 全链断——候选/草稿/发送全部停摆——发现时已滞后一天 |
| 2 | **B4 退订/订阅失败无告警** | 订阅池死锁（额度耗尽）无人发现 |
| 3 | **builder 周跑失败无告警** | 知识库断料——客服 agent 失去新障碍来源 |
| 4 | **B1 发送失败无监控** | 邮件发不出去用户不知道（SMTP/代理异常）|
| 5 | **审批积压无监控** | draft/needs_human 堆积——Andrei 类真实客户等待无期 |
| 6 | **日志无轮转/临时目录** | fetch_inbound 日志丢失 + 长期膨胀 |
| 7 | **营销无告警通道** | 主程序巡检走 QQ 邮件——营销异常静默 |
| 8 | **指标单一** | 仅 flow_daily——无营销 KPI（发送/回复/积压/配额/知识库增量）|

## 三、方案设计

### A. mkt_check.py（营销巡检器——独立脚本，对齐 ops_check 模式）

**触发**：每小时 `15 * * * *`（错开 ops_check 的 05 分）

**检查项（17 项——2026-09-02 扩至 17）**：

| # | 检查 | 判定 |
|---|---|---|
| 1 | ops_server 存活 | curl 127.0.0.1:8788/ops.html → 200 |
| 2 | fetch_inbound 心跳 | marketing/logs/fetch_inbound.log 最近 10min 有写入 |
| 3 | **C1 flow 今日已跑** | metrics flow_daily date=今日 → 缺失 🔴 |
| 4 | **B4 sub_operator 今日已跑** | sub_operator.log 最新行时间=今日 → 缺失 🔴 |
| 5 | **builder 今日已跑** | objection_kb.log 今日有成功标记 → 缺失 🟡（08:00 前豁免——稳定前每日——2026-09-01）|
| 6 | **B1 发送失败 24h** | outreach_log **ok=0** 24h 计数（2026-08-31 review 修正: 表结构无 status 列——ok INTEGER 0/1——对齐 ops_check fail_total L448——与 ops_check mail 健康同源——分工: ops_check 看总量、mkt_check 看 24h 窗口）→ >0 🔴 |
| 7 | 审批积压 | emails draft+needs_human 数 + 最长停留天数 → >N 天 🟡 |
| 8 | 营销配额 | 本周已发 vs 5 上限 → ≥4 🟡 |
| 9 | 订阅池健康 | active 订阅数 + comp 余量（10 上限）→ 余量 ≤2 🟡 |
| 10 | 知识库增量 | objection_kb 本周新增 vs 上周 → 0 且未验证堆积 🟡 |
| 11 | **B5 sitekw 效果** | sitekw_applied 基线回读——AI 爬虫抓取 vs 基线 → 无变化且基线存在 🟡（实现落 ops_check 7.7——与 blog_perf 7.6 同源）|
| 12 | **案例库规模** | knowledge/cases yaml 数（启动器输入源）→ 异常 -1 🟡 |
| 13 | **订阅来源统计 + hot 轨道** | product_subs 按轨分组（cold/hot/comp）→ hot 0 + 启动器未跑 🟡 |
| 14 | **sent 堆积** | lead_pool sent 未评分 → ≥50 🟡（全链断裂证据——判真单点化后应趋零）|
| 15 | **pricing 决策消费**（2026-09-02——audit 3.3）| decisions action=competitor_pricing_check 24h verdict=fail → 🔴；diff → 🟡 |
| 16 | **judge_sync 心跳**（2026-09-02——audit 2.2）| metrics judge_sync_daily 今日——领取>0 但落库=0 → 🔴；06:00 后未跑 → 🟡 |
| 17 | **退信统计**（2026-09-02——audit 2.3）| PG inbound_mail is_bounce=1 24h 计数 + 去重地址 → ≥1 🟡（域名信誉）|

**输出**：JSON（对齐 ops_check `OUT` 结构——`{"mkt": {...}, "ts": ...}`）→ 供 inspect.py 渲染

### B. 日志体系规范化

| 项 | 方案 |
|---|---|
| **统一目录** | `marketing/logs/`——fetch_inbound 从 /tmp 迁入（cron 改路径）|
| **logrotate** | `/etc/logrotate.d/vibedollar-marketing`——marketing/logs/*.log + marketing/*.log 7 天×7 份压缩 |
| **格式规范** | 各脚本统一 `[ts] [LEVEL] [module] msg`（C1/B4/builder/feedback 补一行头）|
| **审计** | decisions 已覆盖审批——补 ops_server 操作日志（approve/reject/verify 记 access.log）|

### C. 告警分级

| 级别 | 条件 | 动作 |
|---|---|---|
| 🔴 严重 | C1 未跑 / B1 失败 / ops_server 挂 / fetch 心跳断 | 巡检邮件 `## 营销系统` 节标红 + 控制台红点 |
| 🟡 注意 | 积压超时 / 配额告急 / 知识库断料 / 订阅余量低 | 巡检邮件报告行（不打扰）|

### D. 营销 KPI 指标（metrics 扩展）

flow 阶段 5 扩展写 `mkt_daily`（date 维度）：
```json
{"sent": n, "replied": n, "draft": n, "needs_human": n,
 "kb_new_week": n, "subs_active": n, "quota_left": n, "llm_cost_est": n}
```
2026-09-02 新增 metrics 键（巡检 16/17 号消费）：
```json
{"judge_sync_daily": {"claimed": n, "stored": n, "closed": n, "err_subs": n},   // lead_judge_sync 每日
 "pool_replenish": {"code": n, "sec": n},                                        // stage_6 池补给守护
}
```
Bd 控制台仪表盘加"营销健康"卡组（读 mkt_daily + mkt_check 输出）。

## 四、实施清单（1-6）

| # | 项 | 说明 | 依赖 |
|---|---|---|---|
| 1 | **mkt_check.py** | 巡检器（17 项检查 → JSON——2026-09-02 扩至 17）| 无 |
| 2 | **inspect.py 渲染营销节** | 消费 mkt_check JSON——🔴 告警 + 报告行 | 1 |
| 3 | **日志规范化** | logs/ 目录 + fetch_inbound 迁移 + 各脚本日志头 | 无 |
| 4 | **logrotate 配置** | vibedollar-marketing 轮转 | 3 |
| 5 | **营销 KPI** | flow 阶段 5 写 mkt_daily + judge_sync_daily/pool_replenish + 控制台营销健康卡 | 3 |
| 6 | **cron 挂载** | mkt_check 每小时 15 分 | 1-5 |

**验收**：每小时巡检邮件含"营销系统"节（C1/B4/发送/积压/配额/知识库/判真同步/退信状态）；营销任一 🔴 项 1 小时内暴露。

## 五、边界

- mkt_check 只读（marketing.db + PG 只读查询 + curl）——不写生产
- 巡检邮件沿用现有 QQ SMTP 通道（inspect.py——运维机）
- 与 ops_check 关系：**并行不重叠**——ops_check 管主程序、mkt_check 管营销系统——共用 inspect 渲染 + 邮件通道

## 待确认

1. 巡检频率：每小时（对齐主程序）还是每 30min？
2. 审批积压告警阈值：draft 停留 >7 天？
3. 营销 KPI 成本估算：需要 LLM token 统计（DeepSeek API 账单）还是估算（调用次数×单价）？
