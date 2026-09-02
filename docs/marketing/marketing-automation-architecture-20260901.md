# vibedollar 营销自动化架构总览（目标—编排层—数据层）— 2026-09-01

> **定位**：架构视图（先整体后细节）——按「目标 → 编排层 → 数据层」三层组织。
> **详细模块设计**：见 `docs/marketing/marketing-automation-system-design-20260830.md`（A0-A6/B1-B6/C/D 逐模块——本总览与其互链，不重复细节）。
> **原则**：底座已自动化 90%——本系统补「数据→动作」决策 + 编排层——不重造底座，在其上建系统。
> **2026-09-02 架构更新**：判真独立服务 + 营销管线正式表 **pipeline_leads**
> （领取→判真→选材中间产物正式建表——lead_judge_sync 单同步方 + A1/A3 本地
> 消费——不再直接 MCP claim——单点领取消除多消费方竞争）+ C1 **stage_2b
> mkt_scoring 退役** + **stage_6 池补给** + **退信闭环**（fetch_inbound bounce
> 识别）+ 系统审查 16 项处置（2.1 误报澄清）。详见 §2.3 C1 段批注、
> `judge-sync-service-design-20260902.md`、`bounce-closure-design-20260902.md`、
> `system-audit-20260902.md`——VPS 部署验证 9 步 + 运行态自查 8 项全过
> （vps-deploy-verification-checklist-20260902.md / post-deploy-health-check-20260902.md）。

---

## 一、目标层（为什么建——vibedollar 获客）

### 1.1 核心目标：vibedollar 获客

**本系统的目标 = 为 vibedollar 获取客户**（线索 → 试用 → 付费）。"每日 06:00 全链自动运转"是**手段**（支撑获客高效运转的机制），不是目标本身——一切机制设计（数据锚定/审批闸/反馈优化）都服务于：**让获客手段以真实数据驱动、可持续、可量化地运转**。

### 1.2 获客手段（渠道矩阵——适用产品 + 权重——2026-09-01 修正）

> ⚠️ **hot 需求文 = 蹭流量本质**（2026-09-01 用户指正）：需求文内容针对
> 【本身有流量的产品/话题】（用户本来就搜这些词——写它们的需求文被搜索
> 命中）。**冷门产品（PH 新品）无流量——写需求文无人搜 = 零意义**——冷门
> 产品不走 hot 需求文。冷门产品主力 = 社交分发（社区直接触达——无邮箱
> 无流量限制）。

| 渠道（获客手段）| **适用产品** | 权重 | 系统支撑 |
|---|---|---|---|
| **Outreach 邮件**（敲门砖）| **邮箱可得的冷门新品**（官网有公开邮箱——结构性稀缺——PH 新品官网普遍无邮箱——2026-09-01 实证 4/27）| 补充（双条件稀缺：邮箱 + 候选）| A1 选材 → A2 草稿 → B1 发送 → B3 跟进（objection_kb 客服）|
| **SEO 需求文博客**（每周 1-2）| **有流量/热话题产品**（蹭搜索流量——用户本就搜这些词）| 主力（对热话题）——**冷门产品不适用** | A3 选题 → B2 生成（审批闸）→ 内链/索引 |
| **竞品对比文**（统一横向页）| **有搜索量的竞品词**（用户搜"F5Bot alternatives"等）| 主力补充（抢竞品搜索流量）| A4 情报 → A3b 对比页 → competitor_pricing_check |
| **GEO（llms/schema——AI 爬虫获客）**| 不限（自家站点）| 持续 | llms.txt/schema（数据底座）+ B5 词表→建议 |
| **官网 SEO/GEO 优化**（词表→title/H1/FAQ）| 不限（自家站点）| 持续（半自动）| B5 site_kw_optimizer + 效果反馈环 |
| **社交平台分发**（Reddit/X/IH）| **冷门新品主力**（无邮箱无流量限制——社区直接触达——内容自动产出+手工发）| **主力（对冷门）** | A3/B2 产出待分发内容包 → 人工发 → D6 回填 |
| **案例复盘**（信任放大）| 有转化后（不限）| 低优先 | B6 |

### 1.3 目标分解（获客漏斗视角）

```
线索获取: Reddit 需求信号（vibe_leads）→ 敲门砖邮件（仅邮箱可得冷门品——
   4/27 结构性稀缺——精选补充非主力）
内容获客: SEO/GEO 内容（需求文/对比页/官网）——【蹭流量本质】——只对
   有流量/热话题产品（冷门产品不写需求文——无人搜零意义）
分发获客: 社交平台内容（Reddit/X/IH）——【冷门产品主力】——社区直接
   触达（无邮箱无流量限制）
跟进转化: 回复 → objection_kb 客服（针对性答复）→ 试用 → 付费
信任放大: 案例复盘（B6——低优先）
每条手段的"有没有效"可测: 邮件回复率 / 内容爬虫+收录（热话题）/ 分发互动
  （D6——冷门）/ sitekw 效果环（B5）——数据负责
```
```

### 1.4 机制（支撑手段运转——非目标）

```
自动化编排: C1 每日 06:00 全链（2b/3/4/5）+ launcher 自启动 + cron 全景
数据锚定:   A6（内容必须基于真实证据/词表/需求——非 LLM 编造——获客质量保障）
审批闸:     邮件/内容上公网前人工审（发布安全——首页事故防线）
订阅池管理: B4 轨道感知（cold 滚动/hot 保留/comp 永续——额度回收不死锁）
   轨道语义（2026-09-01 用户指正后固化——hot 与 cold 无关）:
     cold（mkt_01~08）: 敲门砖邮件——A1 判真→发邮件（A1 只处理 cold）
     hot（mkt_09~10）: 已发布文章的【主题订阅】——每篇一个（当前 9 个
       sub 321-329——发布管线自动登记 + 历史文章批量补）——持续收集该
       主题候选——A3b 更新证据——【不经 A1——不发邮件】
     comp（comp_01）: 竞品监控——永续
   创建: 发布管线 _register_hot_subscription（描述 ≥20 词——vibe_subscribe 要求）
反馈优化:   D 闭环 + objection_kb 采纳率 + B5 效果环——手段持续改进
巡检告警:   全链节点监控（断链 1 小时暴露）
```

### 1.5 系统定位（一句话）

**vibedollar 营销自动化 = 构建在【数据底座】之上的获客系统——通过【主程序】产品 API 操作为自己获客**（主程序与数据底座是两个东西：**数据底座**提供数据源——采集/词表/案例库/post_store；**主程序**提供产品能力——vibe_* 产品 API/订阅/线索/评分——营销系统是数据底座的消费者 + 主程序的 API 使用者 + 产品演进试点——见数据层 3.5/3.6）。

### 1.6 红线（不可违反——LLM 不碰）

```
① 公网 MCP: 订阅/退订/评分/候选——全部走公网接口（不直连主库写）
② 官网实证: 订阅前官网确认——无法确定 → 过滤（宁缺勿猜）
③ 失败即报错不降级: LLM/抓取失败 → 明确 sys.exit——不静默产出低质量
④ 不编造: A6 锚定（生成必须引用真实数据）+ 元认知（知识库无方案宁诚实——
   needs_human 人工）+ 竞品事实（官网核对——价格偏差率 43% 教训）
⑤ 人工审批闸: 邮件（draft→approved→sent）/ 内容（draft→publish）/
   知识库（verified）——关键动作人保留最终权
⑥ 合规: 退订链接（stop_contact）/ 语种英文 / 公开文案禁方法论
```

### 1.7 人工介入点（统一入口 Bd 控制台 + CLI 等价）

| 队列 | 动作 |
|---|---|
| 待审批邮件（draft/needs_human）| approve/reject（decisions 留痕）|
| 待审批内容（articles draft 有正文）| 预览正文 → content_approve（触发发布链）/ content_reject |
| 知识库待验证（verified=0）| kb_verify / kb_reject |
| 未处理 inbound（PG）| inbound_process |
| 订阅目录（轨道分组）/ 知识库全览 / 发送历史 | 运营查询（只读）|

---

## 二、编排层（系统怎么转——时序 / 状态 / 监控 / 控制台）

### 2.1 运营节奏（生产 cron 全景——**与测试节奏分离**，见 2.2）

> ⏱ **频率原则（2026-09-01 用户指正）**：稳定运行前**全部按每日**——问题
> 当天暴露（周节奏 = 问题一周才验证/发现一次——迭代太慢）。稳定后（端到端
> 通过 + 数据积累）再降频：builder/feedback 降周跑（低频数据足够）——
> pricing 保持每日（价格变动时效重要）。

| 频率 | 任务 | 说明 |
|---|---|---|
| 30min（底座）| v3-backend product_pipeline | 候选积累（**营销优先**——4210469）|
| 5min（底座）| fetch_inbound | 回复捕获 → PG inbound_mail（2026-09-02: +退信识别 is_bounce）|
| **每日 06:00** | **C1 marketing_flow** | 全链主调度（3 判真同步+决策 → 4 执行 → 5 反馈 → 6 补给——**stage_2b 已退役 2026-09-02**——判真同步 lead_judge_sync 在 stage_3 内置）|
| **每日 06:10** | casebase_launcher | 案例库 → 新订阅（管线自启动——鸡生蛋根因修复）|
| 每日 06:00 | B4 sub_operator | 轨道感知订阅/退订/补位 |
| **每日 08:00** | objection_kb_builder | 知识库 4 端入料（稳定前每日——稳定后降周跑）|
| **每日 09:00** | competitor_pricing_check | 竞品定价核对（每日——价格变动及时暴露——差异/失败 → decisions——mkt_check 15 号消费）|
| **每日 09:30** | A3 content_planner | 新文章选题（数据源 pipeline_leads——2026-09-02 切本地——证据门槛 --min-evidence 20）|
| **每日 07:00** | feedback_loop | D2/D4/D5 反馈（稳定前每日——稳定后降周跑——数据积累后低频）|
| **每小时** | ops_check + mkt_check（17 项）→ inspect → QQ 邮件 | 巡检告警（全链节点——15 pricing/16 judge_sync/17 退信）|
| **每日（触发阈值）** | B5 site_kw_optimizer | 官网优化（每日检查触发——hit_count≥10 词 ≥5 个才生成——稳定前每日可跑）|

### 2.2 最速测试节奏（验证链路——与运营节奏分离）

```
问题: 运营 cron 是生产频率——端到端验证要等 30min pipeline / 周一 builder
      / 周日 feedback——验证一个完整循环要几天——无法按运营节奏测试。

原则（测试与运营分离）:
  ① 逐环节手动/按需触发——各脚本 CLI 已支持（--run/--dry-run/--sub/--id
     /--limit）——有数据随时跑——分钟级验证
  ② 不改运营 cron——测试节奏不干扰生产频率（cron 原样——测试用手动入口）
  ③ 测试数据隔离——--dry-run 或指定 sub/id——不污染生产队列

环节 → 最速触发 → 验证点:
  候选积累: v3 pipeline 单订阅（run_product_pipeline(sid)——分钟级）
           或 launcher --run --n=1（建 1 新订阅 → 下一轮 pipeline 积累）
  选材:    A1 sub_selector --sub N（有候选即可——不等 06:00）
  草稿:    A2 email_drafter --id N（指定草稿生成）
  审批:    approve_drafts --list/--approve（CLI）或控制台
  发送:    B1 mail_sender --dry-run（验证不真发）→ --id N 真发
  回复:    followup_sender --list/--process（手动——不等 5min inbound）
  知识库:  objection_kb_builder（手动跑——不等周一）
          objection_kb_export --dashboard（看板即验证入料/采纳率）
  内容:    A3 content_planner --sub N → B2 content_publisher --id N
          （默认停 draft——控制台 content_approve 验证发布链）
  竞品:    competitor_pricing_check --limit 2（手动核对）
  反馈:    feedback_loop --dry-run（验证输出）
  巡检:    mkt_check / ops_check 手动跑（验证输出 + inspect 渲染）

端到端验收（#584 6 项）用测试节奏跑——全部通过后再回归运营 cron 观察
一次完整自动循环（明早 06:00-06:10）——两层验证分离:
  测试节奏（快——分钟级——验证链路正确性）→ 运营节奏（慢——生产频率
  ——验证 cron 编排正确性）
```

### 2.3 主调度 C1（marketing_flow——每日 06:00）

```
阶段1 数据 / 阶段2 素材: 底座承担（v3-backend + scheduler——已有 cron）
marketing_flow 只编排营销侧（2026-09-02 现况——默认 all 跑 3/4/5/6）:
  阶段3 决策: 判真同步 lead_judge_sync（前置——领取+服务端判真落库
    pipeline_leads）→ A1 选材（sub_selector——pipeline_leads 本地消费
    ——不再 MCP claim）→ A2 草稿（email_drafter）→ 内容链 A3 选题 +
    B2 生成正文（content_publisher——内容审批闸）
  阶段4 执行: B1 发送 approved（配额内）→ B3 跟进检测（objection 草稿化）
  阶段5 反馈: 指标聚合（C3 轻量 → decisions）
  阶段6 补给（2026-09-02 新增——audit 1.6）: post_store 90 天衰减防回归
    ——expand_post_store --register-only（L1 sub 注册守护）
  stage_2b mkt_scoring: 已退役（2026-09-02 用户定调——领→评→交还由
    lead_judge_sync 承担——判真单点化后其 LLM 判真废弃——手动 --stage 2b
    保留应急）
容错: 每阶段独立 try——失败记 run_log 不阻断后续
幂等: 各模块自身幂等（status 流转）——cron 重跑安全
人工介入点（不进 C1）: 审批（CLI/Bd——C1 只发 approved）
```

### 2.4 状态机（C2——全生命周期落库）

| 对象 | 状态流 |
|---|---|
| 订阅 | 采集中 → 候选足 → 已触达 → 有回复 → 跟进中 → 转化/关闭 |
| 邮件 | draft → approved → sent → replied → followed → closed（分支: 元认知兜底 → needs_human 人工回复 → 回 replied/closed）|
| 文章 | draft → published / rejected（内容审批闸——rejected 2026-08-31）|

### 2.5 指标与告警（C3 + 巡检）

```
预算两账分列:
  素材预算: 100/日/账号（底座——采集+评分）
  决策预算: 邮件草稿 ≤5/日（周配额对齐）/ 内容草稿 ≤2/日 / 官网建议 ≤1/日
           / 知识库 builder ≤1 次/周 + B3 客服 agent（按回复量）
邮件周配额: outreach ≤5/周（硬红线——养号 W1-W4 两账分开——B3 跟进不计）
巡检:
  ops_check（业务机每小时——主程序 + 7.6 文章爬虫 + **7.7 sitekw 效果回读**
    ——access.log 页面级——与基线对比）
  mkt_check（营销 10 项——全链节点: 案例库/轨道 cold·hot·comp/sent 未评/
    草稿-审批-发送/积压/配额/知识库增量）
  inspect（运维机——渲染 → QQ 邮件 690861018@qq.com——🔴 严重/🟡 注意）
```

### 2.6 人工工作台（Bd 控制台——/ops/）

- 仪表盘（订阅/邮件/待审批/人工回复/知识库/内容/flow_daily——只读）
- 工作台（待审批邮件+内容 / 知识库待验证 / 未处理 inbound——审批动作 + decisions 留痕）
- 订阅目录（轨道分组——cold/hot/comp）/ 知识库全览（全量+采纳率）/ 发送历史
- 部署：ops_server（标准库 http.server——零依赖）+ systemd + nginx /ops/ 代理
  + **OPS_KEY 鉴权**（空 key 拒绝启动——2026-08-31 review）

### 2.7 部署架构（Bc）

```
同业务 VPS（/opt/vibedollar/marketing/——独立目录 + systemd 进程隔离）
site 部署一律走 deploy_site.sh（逐文件目标 + tar 备份 + md5 校验 + 公网冒烟
  ——首页覆盖事故防线——禁止手写 scp 多文件同目录）

营销脚本部署纪律（2026-09-03 补——VPS 非 git repo——scp/CI 同步后无自动生效）:
  ⚠️ VPS /opt/vibedollar 非 git repo——代码靠 CI/手动 scp——同步后
     【每日 cron (06:00) 前的改动要等次日 cron 才生效】——阶段/任务
     若需立即验证/生效 → 部署后【手动补跑】:
     python scripts/marketing_flow.py --stage 6     # 补给守护 (注册/复活)
     python scripts/marketing_flow.py --stage 3     # 判真同步+A1 链 (可 dry)
     python scripts/sub_operator.py --dry-run       # B4 订阅链
     python scripts/ops/mkt_check.py                # 巡检 15-18 号
     （部署清单每批含"补跑关键 stage"步骤——09-02 教训: stage_6 注册
      从未真实跑——L1 14 sub 未注册/retired——因新版代码等 06:00 cron）
```

---

## 三、数据层（数据从哪来到哪去——A0 契约 + 数据流）

### 3.1 数据契约（marketing.db——SQLite WAL 并发）

| 表 | 用途 |
|---|---|
| emails | 待发邮件队列（status 全生命周期 + decision_log + resend_id/message_id 幂等键）|
| articles | 待发文章队列（status draft/published/rejected + evidence/kw）|
| subscriptions | 待订阅清单（轨道登记——采集中→…→关闭——email 落库 2026-09-02）|
| materials | 素材库（posts.json 迁移——方案 B——**2026-09-02 已迁移 pipeline_leads——留作迁移源/存档**）|
| **pipeline_leads** | **营销管线正式表（2026-09-02 新增）——领取→判真→选材中间产物——全帖 + verdict/reason/intent/kw/judge_source + 状态机 new/claimed/drafted/sent/closed + 轨道 cold/hot/comp——(sub_id,post_id) unique 幂等——lead_judge_sync 写入 status=new——A1/A3 消费** |
| social_accounts | 官网社媒账号（X/IH/LinkedIn 等——社交触达数据底座——launcher/email_screen 落库——2026-09-02）|
| decisions | 决策记录（证据来源/判定理由/拦截原因——可追溯——含退信/判真复核）|
| metrics | 每日指标聚合（C3/D0 + flow_daily + sitekw_applied 基线 + judge_sync_daily + pool_replenish——2026-09-02）|
| stop_contact | 退订列表（合规——B1）|
| creation_params | 创作参数（版本化——D5/B4 阈值）|
| distributions | 分发监控（D6——API/人工回填）|
| objection_kb | 客服知识库（objection_hash 去重 + source 高置信 + 采纳率）|

状态流转：发送链 draft→approved→sent（审批 CLI/控制台）——回复/跟进/关闭见 C2——WAL 并发（cron 写 + 控制台审批安全）。
管线候选状态机：pipeline_leads new（judge_sync 落库）→ claimed（A1 领）→ drafted（证据已用）/ closed（审视过/死帖/无邮箱）——防重消费——lead_judge_sync 每日供新帖。

### 3.2 数据源（输入——只读沿用）

```
案例库 knowledge/cases/*.yaml（本地）│ 订阅池 vibe_list_subs（公网 MCP）
候选 vibe_leads（公网 MCP）│ 词表 sub278/product_keywords（hit_count + 评分相关率净化）
inbound（fetch_inbound 捕获回复——PG）│ comp_01（竞品讨论）
post_store + Arctic Shift（社区方案/帖存活）
```

### 3.3 主数据流（案例库 → 转化）

```
案例库 → launcher 订阅（06:10——官网探测 email/social 落库）→ 订阅池
  → pipeline 候选积累（30min——服务端判真）→ 【判真同步 lead_judge_sync
    （C1 stage_3 前置——唯一 MCP 领取/回传入口——vibe_leads 领 → 落库
    pipeline_leads status=new → submit_score 闭合 → 复核采样 audits/）】
  → A1 选材（sub_selector——**pipeline_leads 本地消费**——词效过滤 + 存活
    抽验 + 选 2 证据 → 邮箱（subscriptions.email → 官网兜底）→ emails
    draft——审视过帖标 drafted/closed 防重消费）
  → A2 草稿（v4.4 + humanizer + 语种 + A6 锚定）→ 人工审批 → B1 发送（双写
    marketing.db + PG outreach_log——幂等/去重/退订）
  → 回复（inbound——fetch_inbound 退信识别 is_bounce 2026-09-02）→ B3 跟进
    （objection_kb 匹配 → 方案起草 / 诚实兜底 + needs_human + 补料——采纳率循环）
  → A3 选题（content_planner——pipeline_leads relevant 帖——A3b 治理——
    一产品一篇）→ B2 生成（六-f + A6 + humanizer + 抽验）→ 审批闸 → 发布
  → 反馈（D——表现 → 词表/选题/创作参数/订阅调整）
数据锚定（A6）: 证据帖锚定（真实候选链）/ 词表锚定（标题 ≥1 词表词 + 正文 ≥2）
  / 需求锚定（痛点来自候选帖）——校验失败重写或拦截（不降级）
领取架构（2026-09-02）: 单同步方（lead_judge_sync）+ 多本地消费方（A1/A3）
  ——领取只在服务端定期发生一次——营销内部从 pipeline_leads 消费（幂等
  状态机）——消除多模块各自 MCP claim 的 sent 堆积/闸门竞争
```

### 3.4 反馈闭环（数据回流）

| 环 | 内容 |
|---|---|
| D1 | 评分反馈 → 词表优化（vibe_submit_score）|
| D2 | 邮件回复 → 选材优化（回复率 > 阈值 → 优先同类；无回复 N 周 → 退订释放——B4 cold 联动）|
| D3 | 内容表现 → 选题优化（被爬/收录话题优先——零表现降权）|
| D4 | 转化 → 订阅调整（转化产品 → 扩大；无回复 → 释放）|
| D5 | 创作优化 loop（表现 → creation_params——样本门槛 ≥5 + 人工审批）|
| D6 | 分发监控（Reddit/IH/X 互动——API/人工回填）|
| **objection_kb** | 3+1 入料（comp/sub278/post_store+评论/inbound 高置信）→ 4 消费层（B3 回复/内部看板/内容供给 B5·A3·A4·A2/v2.3 试点）→ **采纳率自身循环**（usage/effective ≥5 门槛——加权/淘汰）→ 供给 D2/D3/D5 素材层（同源不同用/素材层/参数输入）|
| **B5 效果环** | 应用基线（sitekw_applied）→ 7 天回读（巡检）→ 归因（引用词）→ 词表反馈（评分统计净化——非 LLM 判词）|

数据流向边界：**营销内部资产（marketing.db）≠ 产品交付数据**（v2.3 improvement 分型——经产品 API 导出——不直连）。

### 3.5 与主程序/数据底座的关系（复用分两块 + 边界）

```
复用【数据底座】（数据源——不重造）:
  信息源插件 5 / 官网 URL 提取 / quality_gate / tagline_check / 素材采集
  / post_store / signal_lexicon 词表 / 案例库 / Arctic Shift 存活通道
复用【主程序】（产品能力——同一 API）:
  公网 MCP 工具（vibe_*——订阅/线索/评分）/ 邮件发送 / 回复监控 /
  同名校验 / 竞品标记 / 一致性校验 / 内容索引
新增（本系统）: 决策引擎（A1-A6）+ 执行器（B1-B6）+ 编排（C1-C3）+
  反馈（D0-D6）+ objection_kb + 词表净化 + 竞品核对 + 内容审批闸
边界: 营销操作走公网 MCP——不直连主库写——只读判定例外（B4）——
  词表应用层共享（评分统计净化——不动服务端词表机制）
```

### 3.6 系统边界（营销自动化 vs 主程序 + 数据底座——两层关系）

```
营销自动化与【主程序】（产品本体——vibe_* API/订阅/线索/评分）:
  = 【API 使用者】+【产品能力试点（dogfooding）】——不是产品开发者:
  - API 使用者: 走公网 MCP 操作（与普通用户同一 API——红线不变——
    营销系统不是 vibedollar 要获的客户——它是用产品 API 为自己获客）
  - 试点: 内部先跑出质量（objection_kb/词表净化/内容审批闸）→ 验证后
    产品化（v2.3 由主程序主导——营销侧采纳率 = 分型质量验证源）
  - 边界: 产品机制改动由主程序主导——营销只消费结果——不直连主程序内部
  - 只读判定例外: B4 退订判定只读 PG（product_subs/delivered_log/lead_pool
    ——公网 MCP 无此接口——判定必需）——只读不改写——写操作仍走 MCP
  - 数据边界: 营销内部资产（marketing.db objection_kb）≠ 产品交付数据
    （v2.3 improvement 分型——经产品 API 导出）——两条数据流

营销自动化与【数据底座】（数据基础设施——采集/词表/案例库/post_store）:
  = 【数据消费者】——在其上建系统，不重造:
  - 消费: 案例库（订阅源）/ post_store + Arctic Shift（证据/存活）/
    signal_lexicon 词表（需求语言——应用层共享净化——不动服务端词表机制）
  - 数据进营销 db（marketing.db——内部资产）——回传评分（vibe_submit_score
    ——经主程序 API——底座侧数据由主程序维护）
```

---

## 四、实施状态（阶段进度——2026-09-01 / 2026-09-02 更新）

> **2026-09-02**：系统审查 16 项处置（`system-audit-20260902.md`——1.1-1.6/
> 2.2/2.3/2.5-2.9/3.1-3.3 已修 + 2.1 误报澄清）+ 判真独立服务 + pipeline_leads
> + A1/A3 切本地 + stage_2b 退役 + stage_6 补给 + 退信闭环——VPS 部署 9 步 +
> 运行态自查 8 项全过——端到端真实草稿 #17/#18。

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 合规 | ✅ | 官网确认强制闸（merge_case_to_sub）|
| P0b 抽验 | ✅ PoC 完成 | Arctic Shift 通道（一验两用）|
| P1 邮件链 | ✅ | A1/A2/B1/审批 CLI/db（A6 + needs_human 7 态——2026-09-02: A1 切 pipeline_leads 本地消费——真实草稿产出）|
| P1b 营销评分 | 🔄 退役 | mkt_scoring（stage_2b——2026-09-02 用户定调退役——lead_judge_sync 承担领→评→交还——手动保留）|
| P2 内容链 | ✅ | A3/B2/竞品页迁移/定价核对（2026-09-02: A3 切 pipeline_leads——pricing 决策消费 mkt_check 15）|
| P3 官网优化 | 📋 | B5（词表净化 + 效果环文档就位——#591 待实施）|
| P4 跟进+知识库 | ✅ | B3 + objection_kb 全链（#586-590）|
| P4b 双维打分 | 📋 | 主程序 v2.3（#592——原子变更）|
| P5 编排 | ✅（B6 除外）| C1/Bd/C2/C3（2026-09-02: stage_3 前置判真同步 + stage_6 补给 + stage_2b 退役——B6 悬空低优先——#596）|
| P6 反馈 | ✅ | feedback_loop（D2/D4/D5 v1——2026-09-02: decide_* 每日接线主程序 run_daily）|
| 判真独立服务 | ✅ | 2026-09-02 全落地（judge-sync-service-design——见 3.3 数据流）|
| 巡检体系 | ✅ | mkt_check 11 项 + inspect + mkt_daily |
| 管线自启动 | ✅ | launcher（案例库→订阅——0→8 首跑）|

**待办**：#584 端到端验证（候选积累中）/ #585 Andrei 发送（待审）/ #591 P3 B5 / #592 v2.3 / #596 B6 / #595 收尾——详见 `todo-master-20260831.md`。

## 五、验收（系统级）

```
全链自动: 每日 06:00 一键跑——采→选→写→发→跟进（无人工逐条介入）
邮件闭环: 候选→草稿→同名校验→发送→日志→回复跟进——全自动
内容闭环: 候选→六-f 文章→humanizer→审批→发布→IndexNow——全自动
六-b 抽验: 发布前证据帖抽验——失败拦截
合规保持: 官网确认/竞品拦截/描述达标/邮箱域/周配额——全拦截有效
成本可控: 素材/决策预算分账 + 邮件周配额
反馈闭环: D2-D4 + objection_kb 采纳率 + B5 效果环——指标驱动优化
端到端 6 项: ①A1 产草稿(证据≥2+邮箱) ②A2 v4.4(校验0问题) ③用户审批 ④B1 发送
  成功(sent+resend_id) ⑤双写 PG outreach_log ⑥同域名去重拦截
  ——用【最速测试节奏】（2.2 手动逐环节——分钟级）跑——通过后回归运营
  cron 观察一次完整自动循环（06:00-06:10——验证编排正确性）
```

---

## 六、管线审查（渠道视角——每环节代码定位 + 目的 + 断点）

> 按 1.2 渠道矩阵组织——每渠道五环节：**数据 → 筛选 → 创作 → 反馈 → 优化**。
> 每环节给出**代码定位**（脚本::函数——审查可直接打开验证）与**目的**（该环节要达成的判定标准）。
> **断点** = 链路缺口（🔴 未实现 / 🟡 量瓶颈或依赖外部）。

### 6.1 Outreach 邮件（敲门砖——冷门轨）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | `merge_case_to_sub.py::_load_case`（案例库 yaml）+ **`lead_judge_sync.py`（判真同步——唯一 MCP 领取——pipeline_leads 落库）** + `sub_selector.py::find_email`（官网邮箱探测——subscriptions.email 优先）+ `site_kw_optimizer.py::_purify`（词表净化）| 敲门砖前提：官网确认案例 + 存活候选（pipeline_leads 本地） + 有效词表 + 邮箱可得 |
| **筛选** | `sub_selector.py::main`（**pipeline_leads status=new track=cold 本地消费**——词效过滤 → `check_alive` 存活抽验 → 证据/邮箱/草稿——判真复用服务端（lead_judge_sync 落库即服务端已判——2026-09-01 单点化）——审视过帖标 drafted/closed 防重消费——2026-09-02 切本地）| 只留「服务端真需求 + 存活」候选（证据 ≥2 可核验帖——A6 锚定前置）——不再直接 MCP claim（领取收敛 lead_judge_sync）|
| **创作** | `email_drafter.py::_llm_draft`（v4.4 模板）+ `_validate`（语种/词数/A6/humanizer）→ `approve_drafts.py` / Bd 审批 → `outreach_mail.py::send`（双写 marketing.db + PG outreach_log——幂等/去重/退订）| v4.4 合规正文（英文 50-125 词 + em dash 0 + 无 AI 味 + 证据锚定）+ 人工审批 + 配额 ≤5/周内发送 |
| **反馈** | `followup_sender.py::main`（inbound 回复处理）+ `objection_kb_builder.py::_fetch_inbound`（回复障碍入料 source=inbound）| 回复捕获 → 障碍入料 → 跟进草稿（B3）——回复数据回流 |
| **优化** | `feedback_loop.py`（D2 回复率→选材优先/退订）+ `objection_kb_export.py::dashboard`（采纳率 usage/effective）| 回复率驱动选材调整 + 障碍驱动客服针对性——手段持续改进 |

断点：🟡 邮箱探测率仍低（冷门轨官网公开邮箱结构性稀缺——4/27——launcher/A1 探测落库 subscriptions.email 免重扫——2026-09-02 audit 3.2 已修探测结果即弃）；🟡 冷门候选积累依赖服务端判真节奏（lead_judge_sync 每日同步——首日空候选正常等积累）。

### 6.2 SEO 需求文博客（每周 1-2）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | `content_planner.py::main`（**pipeline_leads relevant 帖**——判真同步落库——2026-09-02 切本地 + 词表 + 样板文格式锚定）| 需求信号 + 需求语言 + 格式标准（seo-sample 已发布实例）|
| **筛选** | `content_planner.py::main`（--min-evidence 20 证据门槛——cold 候选 ≥20 才选题——不足跳过 + 词效过滤 + `_blog_exists` A3b slug 查重——新建 vs 更新）| 一产品一篇（A3b 治理）——只选未覆盖主题/需更新主题——素材不足不硬凑 |
| **更新证据** | hot 轨订阅（mkt_09~10——已发布文章主题——每篇一个——sub 321-329）→ 候选 → A3b 滚动更新（新证据 ≥5 条）| 已发布需求文持续供证据——退订断更新源（hot 默认保留）|
| **创作** | `content_publisher.py::_gen_article`（六-f 长文 + A6 锚定重试/保底）→ `_humanizer_check` + `_kw_anchor_check` + `_verify_alive` 抽验 → 审批闸 `_publish_article`（停 draft → content_approve 发布 + 内链注册 + 索引管线）| 六-f 需求文（em dash 0 + 真实证据锚定 + 词表命中）——审批后才上线 |
| **反馈** | `ops_check.py` 7.6 blog_perf（access.log 文章级爬虫——7 天窗口）+ SEO 体检（A6 校验）| 每篇文章被 Googlebot/GPTBot/Claude 抓取次数——SEO/GEO 代理信号 |
| **优化** | `feedback_loop.py`（D3 表现→选题 + D5 表现→creation_params）+ `content_planner.py`（A3b 滚动更新——新证据 ≥5 条）| 高表现话题权重 + / 低表现降权 + 文章数据滚动更新 |

断点：✅ 排名跟踪已解决（ops_check 7.6 blog_perf——nginx 日志文章级——2026-09-01）；🟡 效果归因多建议同时应用混淆。

### 6.3 竞品对比文（统一横向页）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | `fetch_competitor_leads.py`（comp_01 竞品讨论）+ `competitor_pricing_check.py::_fetch`（竞品官网 pricing）| 竞品被讨论/对比/抱怨 + 官方定价事实 |
| **筛选** | `competitor_pricing_check.py::_compare`（基线 vs 官网——起始价/免费档/closed 状态差异）| 事实核对——差异写 decisions（价格偏差率 43% 教训——不编造）|
| **创作** | `gen_competitor_page.py::gen`（competitor-tools.json → 模板 `TOOLS_TABLE` 渲染——新竞品=JSON 加行）| 统一横向对比页（9 工具——数据源化——HTML 不硬编码事实）|
| **反馈** | `ops_check.py` 7.7 sitekw_effect（对比页爬虫 vs 基线）| 页面爬虫/收录变化 |
| **优化** | `competitor_pricing_check.py`（差异 → 人工确认 → 更新 JSON → gen 重生成）| 价格变动/工具关闭自动发现——页面保持事实准确 |

断点：🔴 comp 订阅余量 2（额度——新竞品需滚动/扩 key）；🟡 竞品事实人工核实兜底。

### 6.4 GEO（llms/schema——AI 爬虫获客）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | 数据底座（site/llms.txt + schema——`gen_blog_index.py`/`gen_sitemap.py`/`push_indexnow.py` 索引管线）| 站点结构化信息（AI 爬虫可读）|
| **筛选** | —（收录管线自动——发布链触发）| 无独立筛选——内容审批闸已拦 |
| **创作** | 数据底座自动（内容发布 → 索引管线更新）| llms.txt/schema 随内容自动更新 |
| **反馈** | `ops_check.py` 爬虫统计（GPTBot/Claude/Perplexity 抓取——access.log）| AI 爬虫抓取量——GEO 效果代理指标 |
| **优化** | `site_kw_optimizer.py`（B5 词表→llms 建议——人工应用）| llms.txt 措辞优化（AI 爬虫敏感）|

断点：✅ llms.txt 联动已解决（`_apply` 支持——2026-09-01 应用过）；🟡 AI 爬虫计数为代理指标（非直接转化）。

### 6.5 官网 SEO/GEO 优化（B5——半自动）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | `site_kw_optimizer.py::_kws`（sub278 词表 hit_count）+ `objection_kb_export.py::faq`（objection/solution → FAQ 素材）| 需求词（命中数）+ 真实障碍-方案对（知识库消费 4）|
| **筛选** | `site_kw_optimizer.py::_purify`（scoring_feedback 相关率 <30% 剔除——非 LLM 判词）| 词表净化（评分统计驱动——有效词才参与生成）|
| **创作** | `site_kw_optimizer.py::_gen_suggestions`（词表→title/H1/FAQ/llms 建议——理由+引用词）→ 控制台审批 → `_apply`（备份 site-kw-bak/ + `_record_baseline` 基线）| 数据驱动建议 + 人工审批 + 应用留痕（生产资产不自动改）|
| **反馈** | `ops_check.py` 7.7 sitekw_effect（基线 sitekw_applied → 7 天回读——AI 爬虫 vs 基线）| 应用是否有效（页面级爬虫变化）|
| **优化** | `site_kw_optimizer.py::_purify`（相关率统计——词表反馈）+ 效果环③④（归因/词表反馈——待实施）| 有效词保留加权 / 无效降权——下次生成参考 |

断点：🟡→✅ 效果环大部分完成（归因报告已落——词表自动加权按设计人工确认——D5 参数审批——2026-09-01）；🟡 归因多建议同时应用混淆。

### 6.6 社交平台分发（Reddit/X/IH——冷门产品主力渠道）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | `content_publisher.py` 产出（文章/数据卡素材）+ `content_pack.json`（待分发内容包）+ **目标用户社媒账号**（2026-09-01 用户指正——社区直接触达需抓取社媒账号）| 可分发内容 + **触达对象账号**（Reddit 作者 → X/IH 等关联账号）|
| **触达账号抓取** | ① **帖内自曝**（候选 body/评论含 "follow me on X @xxx" / "my site" / 邮箱——LLM 提取——零额外抓取——vibe_leads 候选已有）② **Reddit 作者页**（reddit.com/user/{name}——about 简介社交链接——UA 伪装抓取——**反爬待验证**——Arctic Shift 无 users 接口——2026-09-01 探查 4 端点全 404）→ 存 `social_accounts` 表（author/reddit/平台/handle/url/来源帖/时间）| 社区直接触达的对象清单（发帖/私信/提及目标用户）|
| **筛选** | —（Bb 定调：内容自动产出——分发手工——不自动发帖）| 无筛选——分发由人执行 |
| **创作** | `content_publisher.py`（内容自动产出）→ 人工复制去社区 | 系统产内容——人发帖（避免自推被封——红线）|
| **反馈** | `distributions` 表（D6——Bd 控制台人工回填/API——互动 URL/浏览/评论）| 发帖互动数据（最即时内容反馈）|
| **优化** | `feedback_loop.py`（D3 高互动话题→权重+ + D5 高互动内容→措辞参数）+ 分发侧重 | 社区验证驱动选题/措辞优化 |

断点：🔴 分发手工（定调如此——非缺口）；✅ D6 互动回填**定调暂缓**（无分发源——2026-09-01 用户指正）；🟡 **社媒账号抓取待实施**（帖内自曝零成本可先做——作者页反爬待验证）。

### 6.7 案例复盘（B6——信任放大）

| 环节 | 代码定位 | 目的 |
|---|---|---|
| **数据** | 转化事件（付费/试用用户——vibe 数据——巡检已有）| 首批转化用户 |
| **筛选** | 匿名化（脱敏——产品/痛点/结果）| 可发布案例素材 |
| **创作** | case_study 草稿 → 人工确认发布 | case study（官网/内容佐证）|
| **反馈** | 转化佐证（官网引用）| 案例 → 转化更多 |
| **优化** | —（低优先）| — |

断点：🔴 **B6 未实现**（悬空——#596——转化数据少 33 用户——低优先排期）。

### 6.8 跨渠道基础设施（2026-09-02 审查盲区补——订阅前置等不在渠道五环节内）

> **教训（2026-09-02 用户指正）**：管线审查按渠道 × 五环节——但**订阅前置
> （launcher 触达闸）等跨渠道基础设施不在任何渠道的五环节里**——审查矩阵
> 无它的格子 → launcher 无触达闸（14 个不可触达 cold 订阅）漏掉——**目标
> 视角审查了但没起作用**。补：跨渠道基础设施独立审查（所有渠道的上游质量闸）。

| 基础设施 | 代码定位 | 质量闸（审查项）| 状态 |
|---|---|---|---|
| **订阅前置（launcher）** | `casebase_launcher.py::_contact_ok` | ①url 缺失→跳过 ②多路径探测邮箱/社媒——任一可得才订阅——探测失败保守跳过（不可触达不订——14 个教训）| ✅ 已修（#600——2026-09-02）|
| **数据供给链（候选）** | post_store 扩池（#597）+ vibe_leads 领取 | 池规模（66k→174k——2.5 倍）+ 判真单点化（服务端）+ claim pending 处理 | ✅ 扩池完成 / 🟡 claim pending 处理待查 |
| **巡检全链** | mkt_check + ops_check → inspect | 全链节点（案例库/轨道/sent 堆积/草稿-审批-发送/容量）| ✅ |
| **抓取-消费打通** | email_screen 结果 → launcher/A1 消费 | 抓取结果（邮箱/社媒）必须进订阅决策（实时探测——非独立名单）| ✅ 已修（_contact_ok 实时探测）|

**审查方法补充**：渠道审查之外，**每个跨渠道基础设施（数据供给动作/质量闸）独立审查**——凡"所有渠道的上游"必查——不等渠道五环节覆盖。

### 断点汇总（审查结论——2026-09-01 复核）

| 级别 | 断点 | 代码定位 | 处置 | 状态 |
|---|---|---|---|---|
| 🔴 未实现 | B6 案例复盘 | `case_study_gen.py`（不存在）| #596 低优先排期 | 排期 |
| 🔴 依赖外部 | 社交分发手工 / comp 订阅余量 2（8/10）| 定调（Bb）/ 订阅池额度 | 定调保持 / 滚动或扩 key | 定调/排期 |
| 🟡 部分完成 | B5 效果环③④ | sitekw_effect（基线+回读+归因报告已落——**词表自动加权按设计人工确认**——D5 参数审批）| 归因报告 ✅ / 词表反馈人工化 | 🟡→✅ 大部分 |
| 🟡 量瓶颈 | 邮箱探测 1/27 | `sub_selector.find_email` | A1 邮箱探测前置（已设计——扩展面/LLM 补全/过滤）| 维持 |
| 🟡 改善中 | 候选积累 | v3 pipeline | 今日 3696 + hot 407——仍受词表匹配限制 | 改善 |
| ✅ 已解决 | GSC 排名跟踪 | ops_check 7.6 blog_perf（nginx 日志文章级——回退组合）| 自动替代已实施 | 解决 |
| ✅ 已解决 | hot 轨 0 | 发布管线 _register_hot_subscription + 历史补 9 个（sub 321-329）| 全量补齐 | 解决 |
| ✅ 已解决 | llms.txt 联动 | `_apply` 支持 llms.txt（今日应用过）| 随 B5 应用 | 解决 |
| ✅ 定调 | D6 互动回填 | distributions | **暂缓**（无分发源——2026-09-01 用户指正——回填无源）| 定调 |

**审查方法**：按渠道横读（五环节每环有代码定位 + 目的——链路完整性）→ 断点分两类：**未实现**（代码不存在——排期）vs **量/外部依赖**（代码在但受限于阈值/外部 API——兜底）。当前**无链路断裂**（各渠道五环节均有代码落点）——剩余：B6（#596 排期）+ comp 余量 2（额度）+ 邮箱探测（#前置设计）+ 候选积累（量瓶颈改善中）——B5 效果环大部分完成（2026-09-01 复核）。

---

*本总览与详细设计文档互链：模块机制见 `marketing-automation-system-design-20260830.md`；知识库见 `objection-kb-design-20260831.md`；产品能力见 `improvement-signals-v2.3-design-20260831.md`；任务状态见 `todo-master-20260831.md`。*
