# 营销系统二次完整审查报告（2026-09-02 架构大改后——workflow 8 agents）

> **方法**：链路 4 问前置（输入来自谁/输出去哪/谁消费它/不接断在哪）+ 跨渠道
> 基础设施独立审查（6.8）——workflow 8 组并行（判真领取链/邮件触达链/订阅
> launcher 链/编排巡检链/内容知识库链/主程序侧/post_store 补给链/基础设施）。
> **时机**：2026-09-02 大架构更新后（判真独立服务/pipeline_leads/A1A3 切本地/
> stage_2b 退役/退信闭环/扩池补给）——重点 = 新架构引入的新断点 + 旧修复真闭环验证。
> **发现**：81 项（0 critical / 26 major / 30 minor / 25 observation）——代码级核实 5 条关键 major 全部属实。

## 一、新架构引入的新断点（major——本次 review 核心价值）

| # | 断点 | 位置 | 后果 |
|---|---|---|---|
| R-1 | **A1 状态 UPDATE 无 sub_id 限定** | sub_selector 全部 5 处 `WHERE post_id IN (...) AND status='new'` | 同 Reddit 帖入多订阅（多产品/多轨命中）→ 先处理 sub 把另一 sub（含 hot）同 post 行一并流转——轨道独立语义破坏——候选被偷/饿死 |
| R-2 | **judge_sync 告警用 stored 非闭合语义** | mkt_check 16 号 `claimed>0 AND stored==0` | 失败日 stored>0 但 closed=0 无告警；恢复日（全 pending 重复）stored=0 → 假 🔴；err_subs 写而不消费 |
| R-3 | **pipeline_leads.product[:300] 截断 → A1 邮箱查库落空** | lead_judge_sync vs subscriptions.case_name（全文 ≤4000）| desc>300 时 A1 精确等值查 subscription.email 落空 → 3.2 弱重扫仍在 + 重复登记第二行（sub_id=0 无法 B4 退订联动）|
| R-4 | **content_publisher 每日重生成待审稿覆盖 body** | `WHERE status='draft' AND title!=''` 无 body 过滤 | 人审内容被次日 06:00 静默替换（审批闸漂移——审 A 发 B）+ 每篇 ~6000 token/日 |
| R-5 | **decide_kw monitor 语义反向（主程序侧）** | feedback monitor 词 vs 词源 `WHERE status='active'` | 真实好词标 monitor → 次日被 active-only 取词源摘除（效果同 retire）——候选量收缩 |
| R-6 | **退信无持久黑名单** | fetch_inbound 只关现存行 | A1 仍从 subscriptions.email 取同邮箱 draft 新候选 → B1 重发硬退地址周而复始（域名信誉损害）|
| R-7 | **hot 轨自增殖循环** | content_publisher `_register_hot_subscription` product='{title}. Topic...' | 发布后注册 hot 订阅 → lead_judge_sync 领 → A3 对 hot 证据新建重复文 → 发布再注册——`_blog_exists` 永远判不存在（product 名错位）——A3b 滚动更新全代码无实现 |
| R-8 | **stage_6 补给指标零消费** | metrics pool_replenish 只写无读 | expand 注册连败/停跑 → 174k 池静默衰减无告警（audit 1.6 防的场景）|
| R-9 | **inspect 部署路径 vs CI 目标疑异** | inspect SSH `/opt/vibedollar/ops/` vs CI 同步 `/opt/vibedollar/scripts/ops/` | 巡检可能消费旧副本（15-17 号改动不生效）——需 VPS 核实 symlink |

## 二、旧断点真闭环验证（部分未闭环——代码级）

| audit 项 | 声称 | 代码级实况 |
|---|---|---|
| 2.7 补料环双断 | ✅ 已修 | **未真闭环**——objection_kb_builder `_fetch_inbound` 仍 `WHERE processed=0`（B3 06:00 先置 1 → builder 08:00 饿死）——review 注释称改用 source_id 但谓词未去掉 |
| 3.2 email_screen 落库 | ✅ 已修 | **部分未闭环**——product 截断致 A1 查库落空（R-3）|
| 1.6 扩池补给 | ✅ 已修 | **半闭环**——stage_6 写 pool_replenish 但零消费（R-8）|
| 2.2 判真复核 | ✅ 已修 | **数据源漂移**——a1_judge_audit docstring 仍写 materials（已切 pipeline_leads）；采样无当日窗口——每日抽全史 top-N 高分帖（FP 天然低——假阳性率系统性低估）|
| 2.3 退信闭环 | ✅ 已修 | **半闭环**——无持久黑名单（R-6）；B3/builder 未排除 is_bounce=1；DSN 诊断码未提取留痕 |
| 2.8 回复质量校验 | ✅ 已修 | 在位但 warn-only（设计如此——OK）|

## 三、旧系统遗留断点（非 09-02 引入——本次新抓到）

| # | 断点 | 后果 |
|---|---|---|
| R-10 | **followup_sender --send 用 `sender=` 参数** | outreach_mail.send 签名 from_addr——TypeError 必崩——B3 人工发送死路径（架构 2.2 测试节奏以此为准）——跟进只能绕道 B1（计配额无 Re: 语义）|
| R-11 | **emails replied/followed 状态零写入方** | 全仓只有读方——D2 回复率恒 0（hot 选材/D5 参数永不触发）——B4 把已回复产品当无回复释放——C2 状态机半实现 |
| R-12 | **stop_contact 表恒空（add_stop_contact 零调用）** | B1 is_stop_contact 检查空转——'退订/ unsubscribe' 回复被 followup 当 irrelevant 跳过——退订合规红线失效 |
| R-13 | **B1 发送幂等缺口** | curl 超时/响应失败后 Resend 可能已收 → ok=False 保持 approved 重试 → 同收件人双封——get_sent_message_ids 死代码（幂等键无人查）|
| R-14 | **B4 cold 退订最新行压制** | `ORDER BY id DESC LIMIT 1` 取最新任意行（多为 draft/approved 堆积）→ sent 无回复 N 周判定被压制 → cold 几乎不释放 → 额度不回收 → launcher 新订阅失败（容量死锁复发）|
| R-15 | **社媒-only cold 订阅永久占额度** | 闸允许社媒即订阅但只走 cold（邮件轨）——A1 无邮箱永 draft 不出 → B4 无 emails 行永不退 → 永久占额度每日白领 |
| R-16 | **feedback D4 把退信/拒绝 closed 当转化** | 2.3 修复引入反馈污染——closed 含退信（不可达）→ D4 写"扩大订阅"决策方向相反 |
| R-17 | **D3 内容表现反馈缺失** | feedback_loop 只有 D2/D4/D5——blog_perf 数据采集但零消费——内容链"发布→表现→优化"开环 |
| R-18 | **ops_check biz 硬编码 '2026-08-22'** | 6 处今日指标永远统计上线日数据——inspect '今日注册 0 获客停滞' 告警永久失效 |
| R-19 | **发送时间用 created_at（无 sent_at）** | 老草稿跨周发送逃逸当周配额（超 5/周红线）——mkt_daily sent_today 偏低——口径不一致（Sunday 窗口 vs 滚动 7 天）|
| R-20 | **casebase_url_fill 域名验证弱** | 只验 HTTP+品牌词——同名他司/目录站命中（Truebase 同类）——回填 yaml 成永久官网输入——错配发信风险 |
| R-21 | **decide_sub 每轮回显历史行** | 无 status='active' 过滤——M/R 计数含历史虚高（观测误导）|

## 四、minor / observation 摘要（55 项——代表性）

- **状态机文档漂移**（多文件）：pipeline_leads claimed/sent 无写入方、claimed_at 恒空；sub_operator docstring 状态流过时
- **词效剔除帖不流转**：A1 kw_effect 剔除候选永留 new——每次重读重滤（计数 inflate）
- **A1 草稿写入与状态标记非原子**：崩溃 → 同批帖重产重复草稿（emails 无去重键）
- **采样无当日窗口/重跑覆盖**：audits/judge_{date}_{sub}.md 同日重跑丢已标注
- **comp 轨双领取 + 零消费**：lead_judge_sync 领 comp 写 pipeline_leads（A1/A3 不读）——fetch_competitor_leads 仍直连 MCP——objection_kb comp 端未实现
- **A3 证据门槛失效**：--min-evidence SQL 无 7 天窗口（恒过阈值）；C1 内调用不带参数（默认 0 关闸）；文档称 09:30 cron 但 cron 表无此项
- **D5 参数 write-only**：d5_priority_product_* 无消费方；creation_params 唯一读者 sub_operator 只读 b4_* 键
- **expand --register-only 恒 exit 0**：全失败也成功退出 → stage_6 ok 恒真
- **ensure_sub 不复活 paused L1**：补给空窗最长 7 天 + 死 sub retire→复活→拉空→pause 无效循环
- **expand scroll 429 不 break**：限流窗口帖子永久缺失
- **content_publisher 索引管线失败仅 print**：published 仍置——blog 索引缺篇静默
- **ops_check c/c10 db_conn 未 close**
- **inspect 渲染缺 15/16/17 统计行**；mkt_check JSON 解析失败不发邮件
- **C1 docstring 说每阶段独立 try 实际 main 无兜底**（stage_5 异常连带跳过 stage_6）
- **跟进经 B1 发送语义漂移**（计配额、无 Re: 语义）
- **audits/ 无清理策略**（27 文件/日）
- **a1_judge_audit docstring 数据源漂移**
- **ops_check mkt_scored_24h 文案过时**（stage_2b 时代）
- **launcher url 键重复两次**（dict 字面量）
- **launcher _probe_contact 宽 except 静默 skip**（无 decisions/metrics——系统性探测故障不可见）
- **objection_kb_export.competitor 恒输出占位**（builder 从不写 source='comp'）
- **followup --send 幂等键字段错位**（message_id vs resend_id——本地永不落）
- **outreach_log 双写失败静默吞**（audit 1.4 同型）
- **订阅额度上限静默失败**（error 不透传——告警分支死代码——采集中滞留无监控）
- **B4 decision_log LIKE 子串跨订阅误判**（%123% 命中 1123）
- **pipeline_leads.intent 存 dict-repr 非 'strong'**（服务端 intent 是 dict）
- **退信匹配 BINARY 精确等值**（大小写/显示名变体漏关）
- **sub_operator 竞态：B4 先跑把 objection 回复产品提前释放**（06:00 同窗）

> **处置状态 (2026-09-03 P3 收口 — 逐项)**: ✅=已修(含提交) / ⏳=核实陈旧(无需改) /
> 📋=仍开(观察/排期) — 原文保留为历史记录
> - 状态机文档漂移: ⚠️ 部分 — claimed_at 已补 (P3-3 sub_selector drafted 写);
>   docstring 漂移剩余 (文档批 — 排期)
> - 词效剔除帖不流转: ✅ P3-3 (剔除帖标记 closed — sub_id 限定)
> - A1 草稿非原子: ✅ P3 (27570b3 emails.dedup_key 去重键 — 崩溃恢复复用不重产)
> - 采样当日窗口/重跑覆盖: ✅ (当日窗口 P3 择要 + audits 45 天清理 P3-2)
> - comp 轨双领取+零消费: ✅ (aed31dd — builder comp 端读 pipeline_leads —
>   fetch_competitor_leads 双领源弃用 — 每日 07:40 comp-only cron)
> - A3 证据门槛失效: ✅ P3-1 (7 天窗口 + C1 stage_3 传 --min-evidence 5;
>   独立 09:30 cron --min-evidence 20 实证存在)
> - D5 write-only: ✅ 93ce0b1 (D5-v2 文案对照组 — 按风格归因+最小样本守卫调权;
>   v1 d5_priority_product 弃用停写)
> - expand --register-only 恒 exit 0: ✅ R-8 (失败非零退出)
> - ensure_sub 不复活 paused L1: ✅ (A3 复活机制 5a0fe76 — retire 前供给复活检查)
> - expand scroll 429 不 break: 📋 仍开 (限流窗口帖缺失 — 观察/排期)
> - content_publisher 索引失败仅 print: ✅ P3-1 (rc 检查 + 失败记 decisions)
> - ops_check c/c10 db_conn 未 close: ⚠️ c 已 close (R32 finally) — c10 待核
> - inspect 缺 15/16/17 行 + mkt JSON 静默: ✅ P3-2 (渲染补全 + 解析失败告警)
> - C1 docstring 独立 try 实无兜底: ✅ P3-1 (main 每阶段 try — 失败不连带跳过)
> - 跟进经 B1 发送语义漂移: ⏳ 设计语义 (followup --send 直发 — Re: 不计周配额)
> - audits/ 无清理策略: ✅ P3-2 (_prune_audits 45 天)
> - a1_judge_audit docstring 数据源漂移: ✅ (P3 择要 — materials→pipeline_leads)
> - ops_check mkt_scored_24h 文案过时: ✅ P3-3 (stage_2b 块移除 — judge_sync 覆盖)
> - launcher url 键重复: ✅ P3-1
> - launcher _probe_contact 宽 except 静默: ✅ P3-1 (decisions 留痕)
> - objection_kb_export.competitor 恒占位: ✅ comp 端入料 (aed31dd — 真数据供导出)
> - followup --send 幂等键字段错位: ⏳ 核实一致 (outreach 返 id → resend_id;
>   去重双键读) — 观察陈旧
> - outreach_log 双写静默: ✅ P3-1 (失败打印)
> - 订阅额度上限静默: ✅ P3-1 (sub_operator decisions 留痕)
> - B4 decision_log LIKE 跨订阅误判: ⏳ 核实 R-14 json_extract 等值已修 — 观察陈旧
> - pipeline_leads.intent dict-repr: ✅ P3-1 (_intent_of 归一)
> - 退信 BINARY 匹配: ✅ P3-2 (bounce 地址归一 + LOWER 等值)
> - sub_operator 竞态 (06:00 同窗): ✅ P3-3 (cron 错峰 — sub_operator 06:20 —
>   flow stage_4 B3 replied 回写后)
> - expand scroll 429 不 break: ✅ b395a25 (限流 flag 检测 → 滚动中断 — 不丢窗口)
> - ops_check c/c10 db_conn 未 close: ✅ c (R32 finally) + c10 (b395a25 双路径 close)
> - sub_operator docstring/cron 错峰: ✅ b395a25 (06:20 标注 — 同窗竞态已修 P3-3)
> - 📋 observation 段收口完毕 (2026-09-03) — 无代码级仍开项
>   (剩余: 排期项 B6/社媒抓取/comp Phase-2 — 见 architecture 断点表 — 非观察断点)

## 五、处置建议（按严重度——用户定优先级）

```
P0（立修——链路断/合规/预算）:
  R-10 followup --send sender→from_addr（TypeError 必崩——一行）
  R-11 emails replied 回写（B3 处理回复时标原邮件——D2/D4/B4 数据源）
  R-4 content_publisher body 过滤（防重生成覆盖待审稿——审批闸红线）
  R-1 sub_selector UPDATE 加 sub_id（轨道独立——防偷候选）
P1（新架构闭环——防静默失效）:
  R-5 decide_kw monitor 语义（词源纳入 monitor 或改不落状态）
  R-6 退信持久黑名单（bounce_suppress——A1/B1 排除）
  R-8 pool_replenish 消费（mkt_check 18 号）+ R-2 告警改 closed 语义
  R-3 product 全文/匹配修正（3.2 真闭环）
  R-7 hot 轨防自增殖（A3 排除 hot 新建 / product 名继承）
  R-12 stop_contact 接线（退订识别→写表）
  R-14/15 B4 cold 释放修正（最新 sent/replied 行 + 社媒-only 不占 cold）
P2（数据正确性/巡检）:
  R-16 D4 排除退信 closed / R-17 D3 接线 / R-18 ops_check 动态日期
  R-19 sent_at 列 / R-13 发送幂等 / R-20 url_fill 双源校验
  R-21 decide_sub status 过滤 / R-9 inspect 路径 VPS 核实
P3（文档/卫生——observation 批量）:
  状态机文档对齐实现 / docstring 数据源同步 / 采样当日窗口 + 清理策略 /
  词效剔除帖流转 / 原子性 / 审计文档 2.4/2.5/2.8 状态刷新
```

## 七、处置状态（按优先级逐批——2026-09-02 用户批准后执行）

> **部署验证 ✅（2026-09-02 — rereview-deploy-verification-20260902.md 11 步全过）**:
> 主程序重启 v3-backend active（R-5/R-21 生效）→ bounce_suppress 建表 → judge_sync
> 领 233/闭合 233 → A1 6 草稿 dry-run（R-1/R-3/R-6 工作）→ B3 跑通不崩（R-10）→
> B1 配额 2/5 → 内容链新建只 cold（R-4/R-7）→ 订阅链逻辑加载（R-14/R-15）→ 巡检
> judge 16/bounce 17/issues 0（R-2/R-8/R-16/R-18）→ C1 4 阶段全 ok（R-8 stage_6）。
> 观察点: R-11 replied 回写后 D2 回复率积累 1-2 天确认 B4 不误释放; R-15 存量
> 社媒-only cold 待清理。

```
P0 ✅ 全部完成 (代码+编译):
  R-10 followup sender→from_addr (TypeError 必崩 — 一行) — followup_sender.py
  R-11 emails replied 回写 (B3 处理真实回复时 — 原邮件 decision_log 合并) — followup_sender.py
  R-4  content_publisher body 过滤 (只生成 title-only — 防重生成覆盖待审稿) — content_publisher.py
  R-1  sub_selector 5 处 UPDATE 加 sub_id (轨道独立 — 防跨轨偷候选) — sub_selector.py
P1 ✅ 全部完成:
  R-5  word_pool 取词源/ref 聚合纳入 status='monitor' (沉淀=保留强化) — word_pool.py
  R-6  bounce_suppress 表 + add_bounce/is_bounced + fetch_inbound 写 + A1/B1 排除
  R-8  expand --register-only 失败非零退出 + mkt_check 18 号 pool_replenish 消费
  R-2  mkt_check 16 号告警改 closed 语义 + err_subs 参与
  R-3  A1 邮箱查库/dup 检查改前缀匹配 (product 截断 vs case_name 全文)
  R-7  content_planner 新建只查 cold (hot 轨防自增殖 — A3b 未实现待补)
  R-12 followup 退订意图识别 → add_stop_contact + 关停 (合规红线)
  R-14 sub_operator cold 退订查最新 sent/replied/closed 行 + json_extract 等值
  R-15 launcher 社媒-only 不注册 cold (只落 social_accounts 目录)
P2 ✅ 全部完成:
  R-16 feedback D2/D4 只计 replied/followed (排除退信 closed 污染)
  R-18 ops_check biz 6 处硬编码日期 → 动态 (inspect '今日 0' 告警恢复)
  R-19 mail_sender 配额/同域去重改 updated_at (发送时刻 — 原 created_at)
  R-21 decide_sub 加 status='active' 过滤 (对齐 decide_kw)
  R-20 casebase_url_fill 回填加 url_source=http_verify 标记 (下游两源校验待接线)
  R-13 mail_sender 同地址历史去重 (防 Resend 响应丢失双发)
P3 择要 ✅:
  a1_judge_audit docstring 数据源同步 (materials→pipeline_leads)
  lead_judge_sync 采样加当日窗口 (created_at — 防全史高分重复标注)
  followup_sender 清理 range(0) 死代码
📋 待续状态 (2026-09-03 复评收口):
  ✅ R-9  inspect 部署路径 — 2026-09-03 运维机直连实证 (sg_key):
      拓扑 = 运维机 (43.160.194.26 /opt/vibedollar-ops/scripts/inspect.py —
      巡检渲染+邮件) → SSH 业务机 (214.151) 跑 /opt/vibedollar/ops/ops_check.py
      + /opt/vibedollar/ops/mkt_check.py (cron: mkt_check 每小时 15 分用 ops/ 路径)
      — /opt/vibedollar/ops 是独立目录【非 symlink】到 scripts/ops — 关闭
      部署路径映射 (2026-09-03 实证):
        inspect.py        → 运维机 /opt/vibedollar-ops/scripts/
        ops_check/mkt_check → 业务机 /opt/vibedollar/ops/
        fetch_inbound      → 业务机 /opt/vibedollar/scripts/ops/ (cron 路径)
        marketing 脚本     → 业务机 /opt/vibedollar/scripts/
      ⚠️ 业务机 ops/ 内有陈旧 fetch_inbound/mkt_check 副本 (未用 — cron 走
      scripts/ops/ 与 ops/) — 后续部署按上表路径勿混
      ⚠️ A3 独立 cron 09:30 content_planner --min-evidence 20 (用户定调 —
      7 天窗口化后生效); C1 flow 06:00 stage_3 亦跑 A3 (min-evidence 5 —
      二道 — 幂等)
  ✅ R-17 D3 内容表现反馈接线 — 2315f36: blog_perf (nginx bot 被爬) → content_planner
      滚动更新优先级 (用户定稿 — 表现好先刷)
  ✅ A3b 滚动更新实现 — 2315f36: 需求文同产品新证据≥5 → 追加 evidence + 回 draft
      (B2 重生成→审批→重发布 — A3B_MIN_NEW=5/BUDGET=2)
  ✅ 2.7 objection_kb_builder processed=0 谓词去除 — 7e34125: 去 processed 依赖
      (B3 即置 1 → builder 周跑恒空 — 饿死) — 独立消费回复流 (90 天窗 +
      is_bounce 排除) — source_id 幂等 (含 B3 补料行防重)
  ✅ objection_kb comp 端入料 — 6be114b: builder _fetch_comp (comp_01 竞品讨论
      JSON → LLM 抱怨判 → source='comp' — A4 弱点素材链补齐) — 部署 09-03
  ✅ R-20 url_source 下游两源校验 — 6be114b: email_screen_cases _identity_check
      (http_verify 源官网首页须含 tagline 身份特征 — 同名他司/目录站拦截 +
      decisions 留痕 — 人工源豁免) — 部署 09-03
  ✅ R-15 存量社媒-only cold — 09-03 清单分析: 现网几乎无 (09-02 后走修复 launcher);
      内容证据 feed 321-329 (A3b 需 — 保留) / 年轻真实案例 333-343 (保留);
      错配官网 331 BBCS (domain-for-sale) 已关停 — 后续同类由 R-20 复核闸拦截
  📋 rereview 断点清单全部收口 (R-1~R-21 + A3b/2.7/comp/R-20/R-15 — 代码级验证)
```

> **编译验证**: P0-P3 全部改动 18 文件 py_compile 通过 + AST 全局名检查无真 NameError。

## 六、方法结论

- 二次审查有效：**新架构引入 9 项 major 新断点**（R-1~R-9——多为 09-02 快速落地
  未闭环）+ **旧修复 4 项未真闭环**（2.7/3.2/1.6/2.3——代码级验证打脸文档标注）
  + **旧系统遗留 12 项 major**（R-10~R-21——早于 09-02 但上次 audit 未覆盖）
- 教训：**"已修"必须代码级验证**（2.7 声称 source_id 去重但 processed=0 谓词未去——
  本轮 agents 抓到）；**快改引入新断点**（content_publisher body 覆盖 = 1.3 修复副作用）
- 覆盖：8 组全链路 + 基础设施独立审查——0 critical 说明主干健康，major 多为闭环/边界
