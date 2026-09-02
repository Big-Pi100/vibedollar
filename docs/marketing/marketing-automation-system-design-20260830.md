# vibedollar 市场营销自动化系统设计（2026-08-30）

> 目标: 在营销数据底座基础上，构建**完整自动化营销系统**——从信息源采集
> 到客户转化全链路自动运转（数据→素材→内容→触达→跟进→转化→反馈闭环）
> 原则: 底座已自动化 90%——本设计补"数据→动作"的决策层 + 编排层——
> 不重造底座，在其上建系统
> 架构: 数据底座（已有）→ 决策引擎（新增）→ 执行器（已有+新增）→
> 反馈闭环（已有+新增）
> **2026-09-02 架构更新**：判真独立服务 + 营销管线正式表 pipeline_leads
> （领取→判真→选材中间产物正式建表——lead_judge_sync 单同步方 + A1/A3
> 本地消费——不再直接 MCP claim）+ stage_2b mkt_scoring 退役 + 退信闭环 +
> 扩池补给——详见 `judge-sync-service-design-20260902.md`、
> `bounce-closure-design-20260902.md`、`system-audit-20260902.md`——正文
> 为设计基准，C1 编排现况见下 C1 段 2026-09-02 批注。

---

## 一、系统全景（目标架构）

```
┌─────────────────────────────────────────────────────────────┐
│                    编排层 Orchestrator                       │
│         cron 调度 + 状态机 + 日志 + 告警（每日 06:00 全链跑）    │
└──────┬───────────────┬───────────────┬──────────────────────┘
       │               │               │
┌──────▼───┐   ┌───────▼────┐   ┌──────▼──────┐
│ 数据底座   │   │ 决策引擎    │   │ 执行器       │
│ (已有)    │   │ (新增)     │   │ (已有+新增)   │
│          │   │            │   │             │
│ 信息源 5 │   │ 订阅选材    │   │ 邮件发送      │
│ 案例库  │◄──┤ 邮件草稿    │──►│ 内容发布      │
│ 官网确认 │   │ 内容选题    │   │ 跟进回复      │
│ 订阅管理 │   │ 竞争情报    │   │ 数据回写      │
│ 素材采集 │   │ 评分判定    │   │ 预算控制      │
│ 候选评分 │   │ 风险拦截    │   │ 指标上报      │
└──────────┘   └────────────┘   └──────────────┘
       ▲                                    │
       └──────── 反馈闭环（回复/点击/转化 → 优化底座）────┘
```

## 二、四大子系统设计

### A. 决策引擎（新增——核心——"数据→动作"）

```
A0 数据契约（模块间传什么——2026-08-30 review 补全 + SQLite 定调）

   存储: data/marketing/marketing.db（SQLite——本地开发路径——VPS 部署为
     /opt/vibedollar/marketing/marketing.db（Bc）——2026-08-30 用户定调——
     队列/素材/决策/指标统一入库——替代 queue/*.json 双轨）
     表:
       **有效词表 = product_keywords active + 评分相关率过滤**
         （scoring_feedback 评过 ≥3 次相关率 <30% 剔除——B5/A3/A1/
         主管线共用——2026-09-01 全链共享——见 B5 段 ⓪）
       emails      待发邮件队列（subject/body/to/product/evidence/
                    status draft|approved|sent|replied|followed|closed|needs_human（C2 全生命周期——needs_human = 元认知兜底 b 人工回复队列——2026-08-31）/decision_log/
                     resend_id+message_id 发送记录——幂等键）
       articles    待发文章队列（title/evidence/keywords/status draft|approved|published|rejected——内容审批闸 2026-08-31：B2 产出停 draft → 控制台 content_approve 发布 / content_reject 拒绝/决策）
       subscriptions 待订阅清单（case/sub/email/官网确认状态/status
                     采集中|候选足|已触达|有回复|跟进中|转化|关闭——C2）
       materials   素材库（posts——从 posts.json 迁移——2026-08-30）
       decisions   决策记录（证据来源/判定理由/拦截原因——可追溯）
       metrics     每日指标聚合（C3/D0）
       stop_contact 退订列表（合规——B1）
       creation_params 创作参数（词表权重/选题阈值/模板变量——
                       版本化——D5 loop 更新）
       distributions 分发监控（Reddit/IH/X 发帖互动——API/人工
                       回填——D6）
       objection_kb 销售障碍客服知识库（category/objection/objection_hash
                     UNIQUE——去重键仅 objection 规范化（2026-08-31 第三轮
                     review——含 category 会因 LLM 分类漂移失效）/solution/
                     evidence_urls/source_sub/source（community|inbound——
                     缺口 A 高置信）/usage_count/effective_count（缺口 C——
                     采纳率 = effective/usage——≥5 样本门槛）/verified——
                     入料 4 端（comp_01/sub278/post_store+评论/inbound 筛选）
                     消费 4 层（B3 回复/内部看板/内容供给 B5·A3·A4·A2/
                     v2.3 试点）——P4 objection_kb_builder + B3 客服 agent——
                     见 objection-kb-design-20260831.md 与
                     improvement-signals-v2.3-design-20260831.md）
     状态流转: 发送链 draft → approved → sent（UPDATE——审批 CLI/控制台）
     ——回复/跟进/关闭链与订阅生命周期见 C2 状态机（全生命周期落库）
     并发: SQLite WAL（cron 写 + 控制台审批同时安全）
   保留文件（少量——符合直觉）:
       content_pack.json  待分发内容包（人复制去社区——文件直觉）
       materials/ 素材（2026-08-30 定调——方案 B——**不用 posts.json**）:
         run.py 落盘 claimed_{ts}.json → **改写入 marketing.db.materials**
         （素材直接进库——scheduler/run.py 是营销系统组件——改造写入
         目标——真统一——不再 JSON 双轨——2026-08-30 用户定调）
         scheduler 的 .queue/products.json（采集队列——底座已有——
         保留——它是调度输入非素材存储）
         📌 消费方同步（2026-08-30 review 补——方案 B 完整改造批次）:
           posts.json 消费者 = run.py（写）+ **scheduler._count_material
           （读——统计素材量 relevant/score≥90——退订判定依据）**——
           run.py 改写 db 后 posts.json 不再更新 → _count_material 统计
           归零 → 退订滚动机制失效——**scheduler._count_material 必须
           同批次改读 marketing.db.materials**
         部署顺序: ① 建 marketing.db 表 → ② run.py + scheduler.
           _count_material 同步改造 → ③ 存量 posts.json 一次性导入 db
           → ④ 验证（同订阅新旧统计一致）
   输入源（只读——沿用）:
       - 案例库: knowledge/cases/*.yaml（本地）
       - 订阅池: vibe_list_subs（公网 MCP——active）
       - 候选:   vibe_leads（公网 MCP——证据帖）
       - 词表:   sub278 词表 / product_keywords（hit_count 排序——2026-09-01
                 **评分相关率过滤**（scoring_feedback 相关率 <30% 剔除——
                 非 LLM 判词——B5/A3/A1 应用层共用——见 B5 段 ⓪））
   接口契约:
       决策引擎读输入 → 写 marketing.db（决策记录 decisions 表）
       → 执行器消费（emails/articles 表——status 流转）
       → 动作后回写 status（发送/发布/拦截）
       → 控制台（Bd）读 marketing.db（仪表盘/审批——API 桥）

A1 订阅选材器 sub_selector.py
   输入: 案例库（官网确认）+ 订阅池（active——posts = 服务端已评真需求相关）
         + 邮箱可得性
   判真: **复用服务端 vibe_submit_score**（2026-09-01 用户定调——posts 池
         语义 = 服务端判'真需求信号'（帖主在寻找/抱怨/询问与产品直接相关）
         ——A1 不再应用侧 LLM 判真（删 _llm_judge_real_demand——两套 LLM
         不一致 + call_llm 数组坑 100% 全拒——audit_321 实证 5/5 误杀含
         预算已批采购信号）——判真单点化（服务端——客户与营销同一机制））
   规则（官网确认规则）:
     官网确认 → 进候选；无法确定 → 过滤
     描述达标（≥20词）→ 订阅；邮箱可得（冷门轨）→ 敲门砖
   输出: 待订阅清单（marketing.db.subscriptions）/ 待发邮件清单
         （marketing.db.emails）/ 待写内容清单（marketing.db.articles）
   📌 词效过滤（2026-09-01 用户定调——应用侧数据驱动）:
     营销自动化 = 基于 vibedollar 领取数据（vibe_leads 候选 +
     submit_score 回传）驱动的应用层——A1 领候选后、喂 LLM 判真前，
     按【评分相关率】过滤候选（scoring_feedback——评过 ≥3 次相关率
     <30% 的词产生的候选剔除/降序——与 B5 同源——应用侧——不动
     服务端词表机制）——LLM 判真/生产基于历史有效的领取数据
   📌 邮箱探测前置（2026-08-30 review 补全——A1 输入前提）:
     冷门轨邮箱可得性 = email_screen_cases 探测（基于 case.url——
     已有）——但**冷门清单 1/27 达标率**（执行日志 L416——官网描述
     短是常态）——选材器输入需邮箱探测扩展:
       ① email_screen 探测面扩展（contact/terms/GitHub 多路径）
       ② LLM 从官网描述补全邮箱线索（描述短→辅助定位）
       ③ 仍无邮箱 → 冷门轨过滤（官网确认规则——宁缺勿猜）
     → 邮箱探测能力是 A1 选材的输入前提——并入 P0/P1 前置

A2 邮件草稿生成器 email_drafter.py
   输入: 订阅 + 候选证据（vibe_leads——2条可核验帖）+ 模板（v4.4）
   流程: 证据选材（作者+标题+版块）→ 价值句填充（句2三用法）→
         相关性句（句3——产品定位）→ 软CTA（句4）→ 组装
   LLM: 按模板生成正文（不降级——失败报错）
   质量闸（2026-08-30 review 补全——邮件是敏感触达——必须）:
     ① humanizer 双审查（与 B2 同标准——em dash 清零/AI tell 清理）
     ② 语种约束: LLM prompt 强制英文（收件人海外团队——与已发 4 封
        一致——生成即校验 lang=en）
     ③ 个性化保证（2026-08-30 定调——多样性校验不必要——已删 A2b）:
        真实证据帖（2 条可核验——作者+标题+版块）已天然保证每封
        差异——humanizer 审查 + 人工审批已兜底——无需机器指纹校验
        （周配额 ≤5——量小无趋同风险）
   输出: marketing.db.emails（subject+body+收件人——过同名校验）
   📌 证据存活抽验（2026-08-30 缺口 D1 补全——选材时即剔除死链）:
     证据选材时自动过抽验（不是发布前才发现）:
       ① post_store 采集记录存在（采集时真实——自动化 ✅）
       ② 存活探测（探测通道——见 B2 抽验设计——快照化/通道验证）
       ③ 死链自动剔除——只留存活候选进邮件（发布前不再人工开浏览器）
     ⚠️ 通道前提（先验证）: Arctic Shift 不能判存活（历史镜像——
        被删帖仍返回）——存活探测通道需先验证（Reddit API/代理/
        Jina/快照化）——验证后接入 A2

A3 内容选题器 content_planner.py
   输入: 订阅候选（需求信号）+ 词表（sub278/订阅词表）+ 热度基因
        + 样板文格式锚定（seo-sample-article-how-to-find-first-customers——已发布实例——P2）
   规则: 六-f 二次创作（痛点共鸣→误区→共识→验证→CTA）
   输出: marketing.db.articles（选题+证据帖+词表——SEO/GEO）
   📌 词效过滤（2026-09-01 用户定调——应用侧数据驱动）: A3 取证据/
     词表前，按评分相关率过滤（scoring_feedback——同 A1/B5 同源——
     有效词表才参与选题——LLM 生产内容基于历史有效领取数据）
   📌 文章生命周期自动化（2026-09-01 用户定调——以后 SEO 维护全自动）:
     文章发布后不再手动维护——系统自动:
       ① 内链自动注册（新文章发布 → 自动加首页 footer/blog index/
          llms.txt 条目——权重传递——2026-09-01 手动补内链教训）
       ①b hot 轨道登记（2026-09-01 补——发布后产品登记 hot 订阅——
          mkt_09~10——持续供证据给 A3b 滚动更新——不发邮件——
          hot 轨道 0 缺口补齐——content_publisher _register_hot_subscription）
       ② SEO 体检（title/H1/内链/关键词覆盖——发布时自动校验——A6）
       ③ 排名跟踪（2026-09-01 方案定稿——GSC API 凭证受阻——回退组合）:
          GSC API（service account）需要 Google Cloud 税务验证——无新加坡
          税务身份——不可行（暂缓——后续如有身份再启用）。
          替代组合:
           a) nginx 日志文章级爬虫统计（全自动——巡检每日——
              access.log 解析——每文章 Googlebot/GPTBot/Claude 抓取
              次数 7 天窗口——SEO/GEO 代理信号——数据源已确认可用）
           b) GSC 界面导出 CSV/贴查询（半自动——每周——展示/点击/
              排名最全——用户手动）
          （GSC 无原生性能邮件报告——纠正——只有问题通知）
       ④ 更新触发（A3b 已有: 同一主题新证据帖 ≥5 条 → 数据滚动更新——
          更新后同样自动走内链/体检）
     示例: reddit-customer-discovery-tools(2026)——手动补内链是最后
     一次——下次由系统自动（发布管线 → 内链注册）
   📌 内容治理（2026-08-30 用户定调——新建 vs 更新判断——见 A3b）:
     选材先查现有内容（slug 匹配）——已存在 → 更新；不存在 → 新建
     ——固定页/对比页只更新不新建；常青指南数据滚动更新；
       需求文一产品一篇
```

### A3b 内容治理规则（新建 vs 更新——2026-08-30 用户定调）

```
内容分类（决定生命周期）:
  A. 固定页面（只更新——永不新建）: index/about/pricing/llms/FAQ/
     竞品对比页——数据驱动更新（词表/需求语言/新证据）
  B. 常青指南（更新为主——数据驱动加条目）: "如何找前 100 顾客"/
     "如何做用户访谈"/"how to find first customers"——新候选帖/新
     需求词 → 更新措辞/新增条目/优化关键词（SEO/GEO）
  C. 时效需求文（新建为主——每次新产品）: 《X 在 Reddit 上被需要》——
     新订阅产品 → 新需求文——但同产品只写一次（不重复）
  D. 竞品对比（统一横向页——新竞品=加行——2026-08-30 用户定调）:
     所有竞品做【统一横向对比页】（一张表: 竞品×能力/定价/定位——
     如 vibedollar vs F5Bot/Syften/GummySearch/RedLeads/reddapi...）
     → 新竞品出现（comp_01 情报）→ **更新统一页（加一行）**——
       非新建单独对比文
     → 现有分散对比页（f5bot-alternatives/gummysearch-alternatives/
       syften-vs——3 个独立页）→ 收敛为统一页（迁移合并——
       旧页 301 重定向到统一页）

判断规则（A3 选材先执行）:
  ① 标题/主题 slug 是否已存在（site/blog/ + 固定页）?
     → 存在 → 更新（查 slug 匹配）
     → 不存在 → 新建
  ② 更新触发条件（2026-08-30 review 补阈值——防天天触发）:
     - 固定页/对比页: 词表新词（hit_count 变化）→ 更新——
       阈值: hit_count≥10 的新词 ≥5 个才触发（复用 B5 官网优化标准）
     - 竞品动态变化（comp_01 情报——新竞品/口碑变化）→ 更新
     - 竞品对比: 新竞品出现 → 统一对比页加一行（非新建）
     - 常青指南: 同一主题新证据帖 ≥5 条 → 更新
       （内容越积越深——比新写一篇更值）
     - 需求文: 同产品已写过 → **不新建第二篇——但数据滚动更新**
       （新证据帖 ≥5 条/新高分帖 → 更新需求文——SEO 新鲜度 + 内容
       深化——与常青指南同逻辑——2026-08-30 review 补全）
  ③ 新建触发条件:
     - 新订阅产品（无对应需求文）→ 新建
     - 新主题（无对应内容）→ 新建指南/洞察
     - 竞品对比 → **不新建单独页**（统一页加行——除非竞品品类差异
       大需独立专题——人工判断）

关键原则:
  ✅ 固定页/对比页 = 唯一权威（更新不新建——防内容重复/SEO 稀释）
  ✅ 竞品对比 = 统一横向页（新竞品=加行——用户定调）
  ✅ 常青指南 = 数据滚动更新（新候选帖→新条目）
  ✅ 需求文 = 一产品一篇（不重复——新订阅才新建）
  ✅ 判断依据 = slug 匹配（A3 选材先查 site/blog/ + 固定页）
```

### A6 数据锚定校验器（2026-08-30 用户定调——创作质量保障——贯穿模块: 随 A2/A3/B5 生成即校验——非独立阶段）

```
目的: 生成内容必须基于真实数据——防 LLM 泛化/幻觉——
  数据底座/订阅的价值 = 创作素材真实进入（机制保障——非承诺）

校验（A2 邮件 / A3 文章 / B5 官网建议生成后强制）:
  ① 证据帖锚定: 内容必须引用真实候选帖（作者/标题/版块）——
     校验数据源 = **候选链（vibe_leads 返回记录 / post_store——非
     LLM 编造）**——不限定素材库（2026-08-30 review 修正:
     A2 证据来自 vibe_leads 订阅候选链——与 scheduler 素材采集链
     不同源——查素材库会误拦截真实证据帖）
  ② 词表锚定: 文章标题/H1/FAQ 用词表词（hit_count 排序——需求
     语言）——LLM 措辞围绕词表（防凭空造词）
     量化规则（2026-08-30 review 补——可机器校验）:
       标题含 ≥1 个 hit_count≥10 词表词 + 正文词表词命中 ≥2
     （不足 → 重写）
  ③ 需求锚定: 痛点/场景描述来自候选帖（真实需求信号——非泛化
     套话）——生成内容可回溯到具体帖
  校验失败 → 重写或拦截（不降级——对齐定调——LLM 不碰红线）

效果: 每篇邮件/文章 = 真实需求证据 + 需求语言（数据底座价值
  真正进入创作——不是"LLM 看着产品名编内容"）
```

A4 竞争情报器 competitor_intel.py
   输入: comp_01 订阅候选（fetch_competitor_leads 已有）
   输出: 竞品动态报告（周报——被讨论/对比/抱怨）
   扩展 (2026-08-31 用户定调——竞品事实双通道):
     通道① Reddit 动态（comp_01——原能力）
     通道② 官网定价核对（competitor_pricing_check.py——抓竞品 pricing 页 →
        LLM 提取 → 比对 data/competitor-tools.json → 差异写 decisions 表 →
        确认后 gen_competitor_page.py 重生成对比页——价格变动/工具关闭
        自动发现——周跑 cron）

A5 风险拦截器 risk_gate.py（贯穿——决策引擎每步产出过闸）
   官网未确认 → 过滤（不订阅）
   竞品 → 拦截（不敲门砖/不垂直文——is_competitor）
   描述冲突 → 拦截（check_sub_desc_alignment）
   邮箱域不符 → 拦截（同名校验）
   周配额超限 → 拦截（≤5/周）
   六-b 抽验失败 → 拦截（证据帖存活——见 B2）

### B. 执行器（编排决策输出）

```
B1 邮件执行器 mail_sender.py（outreach_mail.py 升级）
   队列: 待发邮件（A2 产出）→ 排程（周配额 ≤5 → 自动发）
   链路: 同名校验 → Resend 发送 → 双写落库 → 标记已发
   📌 双写（2026-08-30 review 补——巡检兼容）: 发送记录写 marketing.db.emails
     （主——状态机/审批/幂等）+ 底座 PG outreach_log（outreach_mail._log_send
     保留——ops_check 邮件健康 sent_today/sent_week/fail_total 依赖——
     只写 marketing.db 会断养号/退信监控）
   ✅ 已有: 发送/校验/日志——补: 队列排程 + 自动触发
   📌 养号节奏与红线口径（2026-08-30 review 澄清）: 两个数字不同口径——
     敲门砖（outreach）≤5/周 = 硬红线（仅 outreach 邮件——B1 排程只放行
     此部分）;
     email-warmup-plan 的 W1-W4 15→40 渐进 = **含 warmup 种子/测试邮件的
     总发件量**（非 outreach 部分）——两账分开——B1 排程始终 ≤5/周
     outreach——warmup 量不占用敲门砖配额
   📌 退订处理（2026-08-30 缺口 D3 补全——合规必要）:
     邮件含退订链接（footer）→ 收件人退订 → 退订检测（review 细化）:
       ① Resend webhook（若支持退订事件——首选——可靠）
       ② inbound 关键词检测（"unsubscribe"/"退订" 邮件主题/正文——
          兜底——fetch_inbound 已有）
     → 标记 stop_contact（退订列表）→ 后续选材/发送自动排除
     ⚠️ 营销红线: 计划 §六"退订处理（后续补）"——合规必要项——
       不做会被标记垃圾邮件（邮件服务商红线）
   📌 发送幂等（2026-08-30 review 补全——cron 重跑防重复）:
     发送前查发送记录（marketing.db.emails——resend_id/message_id 幂等键——
     已发不重复发——cron 中断重跑安全）
   📌 同域名去重（review 补全）: 排程时每域名 ≤1 封/周——
     同一收件人/域名多个产品订阅不重复触达

B2 内容发布器 content_publisher.py
   队列: 待发文章（A3 产出）→ humanizer 双审查 → **人工审批闸（draft
         停——控制台 content_approve）** → 审批后触发部署链
         （gen_blog_index → gen_sitemap → IndexNow → deploy_site.sh）→
         status=published
   ✅ 已有: 索引/站点/推送/部署——补: 文章生成 + 审查自动接入
   📌 内容审批闸（2026-08-31 用户指正——B2 原直发公网无审批）:
     原设计生成全文 → 校验 → 直接部署 site/blog + published（无人工
     审批——对比邮件链 draft→approved→sent 有闸——内容上公网反而
     无闸——首页事故教训的反面）。改: 生成全文后 status=draft 停
     （校验照跑——六-f/humanizer/抽验——不发布）→ 控制台工作台
     「内容待审批」队列（正文预览/决策记录/证据可见）→
     content_approve 触发部署链（deploy_site.sh——tar 备份 + md5 +
     冒烟——防重蹈首页事故）→ published；content_reject → rejected
     （decisions 留痕）。C1 阶段 3 内容产出后停 draft——审批只走
     控制台（与邮件同——人工介入统一入口）
   📌 六-b 抽验接入（2026-08-30 review 补全——发布前证据闸）:
     发布前每篇证据帖过抽验:
       ① URL 结构合法（/comments/{id}/{slug}/——自动化 ✅）
       ② post_store 采集记录存在（采集时真实——自动化 ✅）
       ③ 证据存活验证（快照化方案——web.archive.org——待实施——
          实施前: 人工抽验 3-5 条/篇——六-b ⑤）
       ④ 抽验失败 → 拦截发布（不降级——A5 风险拦截）
   📌 分发边界（用户定调 08-30）: Reddit 分享 / X / Indie Hackers
      = 手工发布（价值数据卡/需求洞察——非自推）——但**内容自动产出**
      （A3 选题器 + B2 产出 → 人工复制去社区分发——工具不自动发帖）

B3 跟进执行器 followup_sender.py
   输入: fetch_inbound 捕获的回复（已有自动）
   流程: 回复 → 匹配原邮件 → 按回复类型选模板（感谢/试用引导/
         不相关）→ 起草 → 发送（不计入 5/周 限额——Re: 跟进）
   ✅ 已有: 回复捕获——补: 回复分类 + 草稿生成
   📌 回复起草边界（2026-08-30 review 补全）: 回复 = 与真实用户的
     对话——**首次回复人工确认**（自动起草——人工发送——尊重真实
     用户）——后续对话可放宽（已建立语境）
   📌 客服 agent 增强（2026-08-31 用户定调——objection_kb 驱动）:
     分类 objection 后 → 匹配 objection_kb（障碍关键词初筛 + LLM 近义
     判定）→ 用社区真实方案起草（针对性——非泛泛价值递送——Andrei
     案例: banned 封名 → 联系障碍 → 私信方案）——新回复障碍自动入库
     （待 verified——闭环优化）——**入料端**（缺口 A）: fetch_inbound
     回复 → LLM 判障碍 → 入库 source=inbound（高置信——与 D2 同源
     不同用）——**自身循环**（缺口 C）: 采纳率 effective/usage（≥5 样本
     门槛——对齐 D5）——高采纳加权 + verified 升级 / 低采纳降权——
     见 objection-kb-design-20260831.md（内部话术库——消费层 1+2）

B4 订阅执行器 sub_operator.py（merge_case_to_sub 升级）
   自动订阅链: A1 选材（官网确认 ✓ + 描述达标 + 邮箱可得——冷门轨敲门砖）
     → 写 marketing_db.subscriptions（status=待订阅——2026-08-31 review:
       当前 schema 有表无写入者——A1 需改造）
     → sub_operator（cron 每日 06:00——与 C1 同频）: 取待订阅清单 →
       竞品检查（复用 merge_case_to_sub._competitor_check）→ 轨道内平均
       负载分配（订阅数最少 key——复用现有逻辑）→ vibe_subscribe（公网
       MCP——红线）→ 回写 status=已订阅 + sub_id
   自动退订链（2026-08-31 review——**轨道感知判定器**——不能一刀切
     emails 表——三轨目的不同）:
     cold（mkt_01~08——敲门砖邮件）: emails 表驱动——
       转化（replied 正面）→ 数据充分退订；sent 后无 replied N 周 → 释放
       ——滚动替换适用（腾位补新案例）
     hot（mkt_09~10——SEO blog 素材——不发邮件——emails 表无记录）:
       判定 = articles 已 published + product_keywords hit_count 归零 N 周
       + lead_pool 无 new N 周——**默认保留**（需求文产出后仍需滚动更新
       新证据——A3b——退订断更新源）——仅词表归零 N 周才退（轨道内滚动）
     comp（comp_01——竞品监控——永续跟踪）: **永不自动退**——竞品随时
       出新动态（对比页/周报/objection 数据源）——仅竞品关停/业务转向
       人工退——不纳入滚动替换（余量 2 紧——2026-08-31 查证）
   阈值（N 周/拒绝次数）: 存 creation_params（版本化——D5 同表——可回滚）
   防误退: 候选已消费（delivered_log 有记录）或 vibe_unsubscribe 数据保留
     语义——不误退有数据的产品
   额度保护: vibe_subscribe 返回上限错误 → 跳过 + 告警（死锁防线——不静默）
   幂等: subscriptions.status 流转（待订阅→已订阅→已退订）——cron 重跑安全
   现状差距（2026-08-31 实证）: 订阅手动（merge_case_to_sub stdin）、退订
     手动（batch_unsub_invalid 淘汰清单）、滚动替换零——B4 全链路待实现
   ✅ 已有: 订阅/退订（公网 MCP）——补: 选材自动接入 + 轨道感知退订 +
     滚动替换自动触发

B5 官网优化执行器 site_kw_optimizer.py（§五 半自动——重要）
   输入: 自订阅 sub278 词表（hit_count 排序——需求词）
   ⓪ 词表净化（2026-09-01 用户定调——入口层）: hit_count 是客观频次
      **含噪音**（无关语境命中/泛词）——词表进 B5/A3/A1 前先过
      **评分相关率过滤**（2026-09-01 修正——用户指正: 不调 LLM 判词——
      复用评分回传统计 scoring_feedback——评过 ≥3 次且相关率 <30% 的
      词剔除——数据驱动——与 daily 回灌降权同源——两维度:
      ⓪ 相关性 = 评分统计判（入口防噪音）、④ 有效性 = 指标归因判
      （出口防 LLM 猜效果——对齐 D5 五层保障②））
   📌 词效过滤全链共享（2026-09-01 修正——应用侧——不动服务端）:
     相关率过滤应用于【营销应用层】全部用词点: B5（--purify/_gen
     已接）+ A1 选材（领候选后过滤）+ A3 选题（证据/词表前过滤）——
     同一 scoring_feedback 统计——应用层消费端共享。⚠️ 边界:
     vibedollar 服务端词表机制（get_product_kws/avg_score/入池）是
     产品核心——营销应用不碰（客户数据/产品设计）——营销只在自己
     的领取数据上过滤（MCP 消费侧）
   流程: 词表（带命中数——LLM 数据驱动优先高命中词——2026-09-01）→
         LLM 生成官网优化建议（title/H1/FAQ/llms/段落——需求语言）→
         humanizer 标记 → 输出建议文件（含理由+引用词命中——待审）
   人工: 控制台审阅建议（理由/引用词可见）→ 批准/拒绝 → 应用
         （--apply 仅已批准 + 备份 site-kw-bak/——生产资产不自动改）
   节奏: 每周 1 次（词表稳定后月度）——触发: hit_count≥10 词 ≥5 个
   ✅ 已有: 手动一轮已做（5.2 表——index/llms 5 处）+ site_kw_optimizer
     工具（2026-09-01 实施——9fd61b9）+ 控制台审批区（8af5b9d）
   📌 效果反馈环（2026-09-01 用户定调——面向 SEO/GEO 数据负责——待实施）:
     应用建议必须能回答"有没有效"——四步闭环:
       ① 应用时存基线（--apply 写 metrics sitekw_applied——应用前文案
          快照 + SEO/GEO 基线 + 引用词 + applied_at）
       ② 应用后 7 天回读（mkt_check 巡检加 sitekw 效果项——爬虫抓取
          量 GPTBot/Claude/Perplexity + sitemap/llms 抓取 vs 基线）
         ——与 A3 ③a（文章爬虫表现）同源但不同粒度（2026-09-01 定稿）:
           A3 ③a = 文章级（/blog/{slug}/ 持续趋势——已实施 ops_check 7.6）
           B5 #28 = 页面级（index/llms.txt/pricing/about——B5 应用页面——
           应用前后基线对比——实验评估）
           复用: #28 扩展 ③a 的 nginx 日志解析到页面粒度 + sitekw_applied
           基线存储（不重复造轮子——同源 access.log）
       ③ 归因（按引用词: 高命中词建议 vs 抓取增长——词有效性评分）
       ④ 反馈词表（有效词保留加权 / 无效词降权——下次生成参考）
      ⚠️ 影响面（2026-09-01 review 注）: sitekw 反馈加权的是 sub278
         全局词表（A1 选材/A3 选题共享同一词表）——加权会波及候选/选题
         语义——需谨慎: 默认 sitekw 用词表子集（官网场景词——如 H1/FAQ
         命中词）加权——全表加权需人工确认后生效（对齐 D5 参数审批）
     SEO/GEO 代理指标: AI 爬虫计数（Claude/GPTBot/Perplexity）比
     Google 排名反馈快——llms.txt/H1 文案对 AI 爬虫敏感——效果可测
   兜底降级 (2026-08-31 用户定调): 竞品事实人工核实清单 → 降级为兜底
     （competitor_pricing_check.py 自动核对失败/存疑时才人工——
     ——正常由 A4 通道②自动发现价格变动）

B6 案例复盘器 case_study_gen.py（低优先级——信任放大）
   输入: 转化事件（付费/试用用户——vibe 数据）
   流程: 转化用户 → 匿名案例素材（产品/痛点/结果——脱敏）→
         case study 草稿 → 人工确认发布
   目的: 首批转化 → case study → 官网/内容佐证 → 转化更多
   📌 当前转化数据少（33 用户）——自动化价值低——P5 阶段做（低优先）
```

### Bd. 市场运营控制台（前端——2026-08-30 用户定调）

```
目的: 市场人员掌控全局 + 承载所有人工介入——一个工作台完成
      "批量审批/一键分发/异常处理/全局监控"——不用碰脚本/DB

页面: /ops.html（内部运营页——与公开 account.html 分离——鉴权）
   鉴权: API key（操作员 key——非公开注册——独立于用户账号）

一、仪表盘（全局掌控——C3 指标实时——只读）:
   - 数据底座: 订阅数/候选数/相关率/预算消耗（素材+决策两账）
   - 邮件: 本周已发/配额余量/回复率/待审批数
   - 内容: 已发布/待审批/SEO 抓取/待分发数
   - 告警: 冲突/失败/超限/评分缺失（红点——mkt_scored_24h 等）

二、工作台（人工介入——队列驱动）:
   - 待审批邮件: 列表 → 打开（evidence/理由——决策记录）→
     批准/拒绝/编辑（= approve_drafts CLI 等价 API——marketing.db status
     流转 draft→approved→sent）
   - 待人工回复（needs_human——2026-08-31 元认知兜底 b）: B3 无法解决的
     回复队列 → 人工起草/回复（处理后回 replied/closed）
   - 待审批内容（2026-08-31 内容审批闸——B2 产出停 draft）: 列表 →
     打开（正文预览——决策记录/证据/关键词）→ content_approve 触发
     部署链（gen_blog_index + gen_sitemap + IndexNow + deploy_site.sh）
     → published / content_reject → rejected（decisions 留痕——含
     humanizer 标记——语种/em dash 检查显示）
   - 待分发内容包: 一键复制（数据卡/故事/洞察文本——人复制去社区）
   - 分发回填（D6——2026-08-30 用户定调）: 发帖后填互动数据
     （URL/浏览/评论/互动——表单或批量导入——API 不可用时
     人工回填——存 distributions——控制台入口）
   - 待确认: 官网未确认产品（补确认）/ 内容新建vs更新边界
     （品类差异大需人工判断——A3b）
   - 异常处理: 冲突告警/抽验失败/预算超限——列表 → 处理

三、执行日志（可追溯——decisions 表可视化）:
   - 每动作: 证据来源/判定理由/拦截原因/审批人/时间

关键设计:
   ✅ 前端只读写 marketing.db（emails/articles/decisions/metrics）——
      不碰数据底座/DB（架构红线保持——走公网 MCP 的操作仍由
      执行器做——前端只触发/审批）
   ✅ 市场人员 = 唯一人工介入者——前端是其工作台
   ✅ 与 CLI 等价（approve_drafts.py——前端是它的 GUI——
      底层同一套 marketing.db 操作）
   ✅ 部署: site/ 静态页 + 读本地 marketing.db（经 API 桥——同 VPS——Bc 架构）
   📌 API 桥（2026-08-30 review 补全——Bd 实现关键）:
     marketing.db 在 /opt/vibedollar/marketing/（nginx root 外——
     root=site/）——静态页无法直接读 → 需 API 桥:
       nginx location /ops-api/ → 内部端点（FastAPI/小服务）——
       操作员 key 鉴权 → 读写 marketing.db（emails/articles/decisions/metrics）
     （P5 实施时落地——设计明确桥的存在）
   📌 安全暴露面（review 补全——合规）:
     decisions 表（marketing.db）含收件人邮箱/正文/证据帖——必须确认 nginx
     不暴露 /opt/vibedollar/marketing/（root=site/ 目前不暴露 ✓）
     → 补: nginx 屏蔽 marketing/ 目录（仅内部 API 可达——
        /ops-api/ 鉴权端点——不列目录）
```

### Bb. 内容自动产出 + 分发边界（用户定调 08-30 明确）

```
✅ 内容自动产出（系统做）:
   - 敲门砖邮件（A2）✓ 自动
   - 需求文/竞品文（A3）✓ 自动
   - 官网 SEO/GEO 建议（B5）✓ 半自动
   - 案例复盘（B6）✓ 草稿自动
❌ 分发手工（人做——但内容系统产出）:
   - Reddit 分享（r/SideProject 等——价值数据卡）——手工发
   - X/Twitter（需求数据卡）——手工发
   - Indie Hackers（build-in-public 数据故事）——手工发
   - PH 上线——手工
   → 系统产出"待分发内容包"（数据卡/故事/洞察）——人复制去社区
   → 不自动发帖（避免自推被封 + 社区规则——红线保持）
```

### Bc. 部署架构（2026-08-30 定调——同业务 VPS）

```
决策: 营销系统与 vibedollar 主服务【同业务 VPS 部署】——
      独立目录 + 独立 systemd unit（进程级隔离——非机器级）

理由（数据面决定——已核实）:
  ① 数据面已聚: 案例库（knowledge/cases——CI 部署）+ 素材库
     （data/materials——scheduler 同机生成）+ scripts（CI 部署链）
     都在业务 VPS——同机零同步（独立 VPS 要解决跨机同步）
  ② 先例: material scheduler cron 已是同机（每日 06:00 正常）
  ③ 架构红线已隔离: 营销操作走公网 MCP——不直连 DB——同机无
     数据风险（营销脚本碰不到主服务内部）
  ④ 进程级隔离够用: systemd 独立 unit + 独立日志——故障隔离
     通过进程（非机器）——当前量级（周 5 封/周 1-2 篇）同机无压力
  ⑤ 成本: 不加机器

📌 系统角色声明（2026-08-31 整体审视定调——防角色漂移）:
  营销自动化 = 主程序的【客户】+【产品能力试点（dogfooding）】——
  不是产品开发者:
  - 客户: 走公网 MCP 操作（与普通客户同一 API——③ 红线不变）
  - 试点: 内部话术库（objection_kb——消费层 1+2）先跑出方案词/分类
    质量 → 验证后产品化（v2.3 由主程序主导——docs/improvement-
    signals-v2.3-design-20260831.md）
  - 边界: 产品机制改动（双维打分/signal_lexicon 扩展/vibe_leads 分型）
    由主程序主导——营销侧只消费结果——不直连主程序内部
  - 只读判定例外（2026-08-31 B4 review 补）: B4 退订判定**只读** PG
    product_subs/delivered_log/lead_pool（公网 MCP 无订阅状态/交付记录
    接口——判定必需）——只读不改写——写操作（退订/订阅）仍走公网 MCP
    ——红线保持（营销不写主库）
  - 知识库内部资产（marketing.db objection_kb）≠ 产品交付数据
    （经产品 API 导出的分型候选）——两条数据流边界清晰

落地结构:
  /opt/vibedollar/
    marketing/                 # 营销系统独立目录
      marketing.db             # SQLite 统一存储（emails/articles/
                               # subscriptions/materials/decisions/
                               # metrics/stop_contact/creation_params/
                               # distributions——A0）
      content_pack.json        # 待分发内容包（人复制去社区——文件直觉）
      marketing_flow.service   # 独立 systemd unit（每日 06:00）
      marketing_flow.log       # 独立日志
    scripts/                   # 执行器（outreach_mail 等——已有）
    data/materials/            # 素材库（scheduler 采集——run.py 落盘
                               # claimed_*.json → **改写入
                               # marketing.db.materials**——方案 B——
                               # 2026-08-30 定调——不用 posts.json）
    knowledge/cases/           # 案例库（CI 同步——同机读）

何时才拆独立 VPS（演进条件——当前不满足）:
  ⚠️ 营销系统量大到影响主服务资源（海量邮件/内容吃 CPU/内存）
  ⚠️ 需要独立安全边界（但走公网 MCP 已隔离——不构成理由）
  → 当前不拆——同机部署为基线
```

### C. 编排层（全链自动运转）

```
C1 主调度 marketing_flow.py（cron 每日 06:00）
   （2026-08-31 盘点标注: 阶段1 数据/阶段2 素材由**底座承担**（v3-backend
     product_pipeline + scheduler——已有 cron）——marketing_flow 只编排
     营销侧 2b/3/4/5——阶段1/2 的营销侧消费（materials 落库改造）随素材链实施）
   （2026-09-02 架构更新——编排现况: 默认 all 跑 阶段 3/4/5/6——
     stage_2b mkt_scoring 已退役（用户定调——判真独立服务 lead_judge_sync
     承担领→评→交还——手动 --stage 2b 保留应急）——stage_3 前置判真同步
     ——A1/A3 数据源 = 本地 pipeline_leads（不再直接 MCP claim）——
     详见 judge-sync-service-design-20260902.md）
   阶段1 数据: 信息源采集 → 清洗 → 官网确认 → 订阅更新
   阶段2 素材: scheduler 采集 → 评分（已有——VPS）
     📌 素材落库（方案 B——2026-08-30 定调）: run.py 落盘
       claimed_*.json → 改写入 marketing.db.materials（素材直接进库
       ——不用 posts.json——统一存储——随素材链实施改造）
       **scheduler._count_material 同批次改读 marketing.db.materials**
       （退订判定依据——防 posts.json 停更后统计归零——见 A0）
       （2026-09-02: materials 已迁移至 pipeline_leads 正式管线表——
        见 judge-sync-service-design——materials 留作迁移源/存档）
   阶段2b 素材评分（2026-08-30 缺口 D2 补全——素材成本收敛机制——
     命名: **素材评分** = 候选帖相关度判断（LLM 语义——vibedollar 式——
     与 D5 的【内容效果评分】区分——见 D5 评分质量保障——两个
     "营销评分"已命名区分防混淆）:
     营销订阅领候选（vibe_leads）→ 评分（vibe_submit_score——
     verdict=relevant|irrelevant + score + reason）→ 每订阅评分 ≥3
     自动交还（_pool_raw——不再系统打分——成本自然收敛）
     📌 这是【动作机制】非开发项: 机制已在底座（评分→交还）——
       断在"营销订阅从不评分"（评分历史 0）——调度阶段 2b 强制执行
       评分动作 + 巡检盯 mkt_scored_24h（领取>0 评分=0 → 告警）
     🔄 **2026-09-02 已退役**: 判真单点化后 LLM 判真废弃——领/评/交还
       由 lead_judge_sync（判真独立服务）统一承担——mkt_scored_24h 为
       主程序 scoring_feedback 服务端指标（由 lead_judge_sync 回传驱动
       ——不受退役影响）——C1 默认 all 不含 2b
   阶段3 决策（2026-09-02 编排: 判真同步 lead_judge_sync → A1 选材
     （sub_selector——pipeline_leads 本地消费）→ A2 草稿（email_drafter）
     → 内容链 A3 选题（content_planner——pipeline_leads）→ B2 生成正文
     （content_publisher——**内容停 draft 待审批——内容审批闸 2026-08-31**））
   阶段4 执行: B1 邮件发送（配额内——mail_sender）→ B3 跟进检测
     （followup_sender——objection 草稿化）→ 内容发布
   阶段5 反馈: 回复/点击/转化 → 指标 → 底座优化
   阶段6 补给（2026-09-02 新增——audit 1.6）: post_store 90 天衰减防
     回归——expand_post_store --register-only（L1 sub 注册守护——
     metrics pool_replenish）

C2 状态机
   每个订阅: 采集中 → 候选足 → 已触达 → 有回复 → 跟进中 → 转化/关闭
   每条邮件: 草稿 → 待发 → 已发 → 有回复 → 跟进 → 关闭
   （分支——元认知兜底 b: B3 无法解决 → needs_human 人工回复队列
     → 人工处理后回 replied/closed——2026-08-31）

C3 指标与告警
   邮件: 发送数/回复率/转化（marketing.db.emails + inbound）
   内容: 发布数/SEO 抓取（site 指标）
   素材: 候选/相关率/成本（巡检已有）
   决策 LLM 预算（2026-08-30 review 补全——防成本失控）:
     决策引擎 LLM 调用独立预算——覆盖 A1 邮箱线索补全（低频）/
     A2/A3/A4/B5——A6 锚定失败重写计入对应生成模块（A5 纯规则无 LLM）——
     与素材采集预算（100/日/账号——底座已有）分开——两账分列:
       素材预算: 100/日/账号（底座——采集+评分——已有）
       决策预算: 邮件草稿 ≤5 次/日（周配额对齐）
                内容草稿 ≤2 次/日（每周 1-2 篇）
                官网建议 ≤1 次/日（每周/月度节奏）
                知识库 builder ≤1 次/周（低频——objection 提取/分类/提炼
                  ——P4）+ B3 客服 agent（回复判定/起草——按回复量计）
       超限 → 排队等次日（不堆单日成本）
     素材成本收敛（D2 联动）: 营销评分交还 _pool_raw 后——
       素材评分成本自然降（从 ¥85.98/日 收敛）——巡检盯
       mkt_scored_24h（领取>0 评分=0 → 告警——收敛前提缺失）
   告警: 冲突/失败/超限/预算超/评分缺失（对齐"拒绝自带方案"）
```

### D. 反馈闭环（系统自优化）

```
D0 反馈数据源（2026-08-30 review 补全——D2/D3/D4 依赖）:
   回复率: marketing.db.emails（已发）↔ inbound_mail（回复）——
     按 product 聚合 → 回复率
   内容表现: site 访问（巡检——排除扫描器口径）+ 爬虫统计
     （GPTBot/Googlebot 24h——巡检已有）
   转化: vibe_balance/付费事件（用户状态——巡检已有）
   存储: marketing.db.metrics 表（每日聚合——巡检/调度写入——A0 统一入库）

D1 评分反馈 → 词表优化（已有——vibe_submit_score → 词表迭代）
D2 邮件回复 → 选材优化（回复率 > 阈值的产品 → 优先同类订阅——
     无回复 N 周 → 退订释放——D4 联动）
D3 内容表现 → 选题优化（被爬/收录的文章话题 → 优先同类——
     零表现话题 → 降权）
D4 转化 → 订阅调整（转化产品 → 扩大订阅；无回复 → 退订释放）
D5 创作优化 loop（2026-08-30 用户定调——类比 vibedollar 评分→词表
   迭代——内容质量随表现迭代提升——非每次从零 LLM 生成）:
   类比 vibedollar: subscribe→leads→submit_score→词表优化→推送更准
   内容 loop: 发布→表现追踪→优化创作参数→下篇更准
   ① 发布后追踪（metrics——C3/D0 已有）:
      - SEO: 收录/爬取/访问（site 指标——D3 同源）
      - 邮件: 回复率（marketing.db.emails↔inbound——D2 同源）
   ② 表现 → 创作参数优化（类比词表迭代——存 marketing.db）:
      - 高表现文章话题 → 同类选题权重 +（热度基因/词表调整）
      - 低表现文章 → 分析（证据质量？词表偏差？措辞？）→ 调整
      - 邮件回复率低 → 调模板措辞/证据选材标准
      - 创作参数表（词表权重/选题阈值/模板变量）——loop 迭代更新
   ③ 与 A6 联动: 创作参数影响 A2/A3 生成——loop 闭环
     （数据底座 → 创作 → 表现 → 优化参数 → 更好创作）
   创作参数表（2026-08-30 review 补——marketing.db）:
     marketing.db 加 creation_params 表:
       词表权重 / 选题阈值 / 模板变量——每项版本化
       （version/updated_at/生效区间——loop 更新留痕——可回滚）
   与 D3 边界（review 补——防实施重复）:
     D3 聚焦【选题级】: 话题升降权（哪些话题优先写）
     D5 聚焦【创作参数级】: 措辞/模板/词表权重（怎么写得更好）
     → D5 是 D3 的下钻（选题定了 → 参数优化写法）——不重叠

   评分质量保障（2026-08-30 用户定调——【内容效果评分】（D5）如何
     保证高质量——命名区分: 素材评分（P1b 阶段2b）= LLM 判候选帖
     相关；内容效果评分（D5）= 指标驱动判内容效果——LLM 不判
     "好不好"——两个评分不混）:
   核心区别（vs 素材评分——vibedollar 式）:
     vibedollar 素材评分 = 语义判断（候选帖是否相关——LLM 高度擅长——
       用户裁判——即时低噪声）
     内容效果评分 = 效果判断（内容是否有效——LLM 不擅长——主观+
       多因素+延迟+噪声）——不能照搬"LLM 判相关"

   五层保障:
   ① 分层评分（不混）:
      - 内容质量分（即时——A6 锚定: 证据帖存在/词表命中/需求锚定
        ——规则化——LLM 不评"好不好"只验"符不符锚定"）
      - 内容效果分（延迟——真实指标: SEO 收录/爬取/访问 + 邮件
        回复率——不是 LLM 猜——是数据）
   ② 效果分 = 指标驱动（LLM 不参与"这篇好不好"的判断——数据说话）
   ③ 样本门槛（防噪声——类比 vibedollar"评分≥3 才交还"）:
      - 新站 33 用户/零流量——单篇效果噪声极大
      - 同参数组 ≥5 篇才更新创作参数（低流量指标无统计意义——
        观察门槛）
   ④ 参数调整 = 人工审批（人定裁判——LLM 只给建议）:
      - D5 产出"参数调整建议"（LLM 分析指标→建议）→ 控制台审批
        （像邮件审批）→ 确认生效——人 = 最终裁判
        （vibedollar 用户裁判 → 营销市场人员裁判）
      - 版本化（creation_params——可回滚）
   ⑤ 质量分独立于效果分:
      - 质量分低（锚定失败）→ 立即拦截（不发布——A6）
      - 效果分低（发布后表现差）→ 延迟迭代（D5——样本门槛后）
      → 不混——差质量不发布（即时），差效果才迭代（延迟）

D6 分发监控（2026-08-30 用户定调——最重要——Reddit 等平台发帖数据）
   📌 暂缓（2026-09-01 用户指正——当前无分发源）: 营销内容 = 敲门砖
     邮件 + 官网博客——❌ 无 Reddit/IH/X 发帖流程——回填无源——建了是
     空表单。降级: 等未来做第三方内容分发时随分发流程一起建（API 监控
     + 回填表单）——不为不存在的流程建系统

   目的: Reddit/IH/X 发帖后的互动数据（浏览/评论/点赞/收藏）——
     最直接的社区反馈——内容质量/话题火热的即时信号——
     比 SEO 收录/邮件回复更即时反映内容价值

   监控方式（用户定调——API 优先 + 人工回填兜底）:
     ① API 监控（平台支持时——巡检 cron 定期拉——每日/每帖）:
        - Reddit: OAuth API（帖 score/comments——需注册 app——
          反爬是网页层——API 是豁免区——可试）
          📌 **一验两用（2026-08-30 review 补）: Reddit OAuth 通道
          与 P0b 抽验（帖存活探测）同源——P0b PoC 时一并验证互动
          抓取（score/comments）——一次验证两用——API 不可行则
          抽验走替代通道（Jina/快照）+ 互动降级人工回填**
        - IH/X: 各自 API（X 付费——可能不可行——降级人工）
     ② 人工回填（API 不可行时——你的定调）:
        - 发帖后市场人员在控制台填数据（URL/浏览/评论/互动——
          简单表单或批量导入）
        - 存 marketing.db.distributions——统一入库——不依赖 API

   数据表: distributions（marketing.db）
     {platform, post_url, posted_at, views, comments, upvotes,
      likes, collected_at, source: api|manual}

   数据流向:
     发帖（Bb 手工——内容自动产出）→ 记录 distributions
     （API 自动/人工回填）→ 反馈:
       D3 选题优化（高互动话题 → 权重+——社区验证比 SEO 快）
       D5 创作参数（高互动内容 → 措辞/形式参数+）
       分发侧重（哪些平台/内容类型互动高 → 人工分发优先）

   与 D0 关系:
     D0 = 自有渠道指标（SEO 收录/邮件回复/转化——metrics）
     D6 = 外部平台发帖指标（Reddit/IH/X 互动——distributions）
     → 两者合流（metrics 完整反馈——内容质量从自有+外部双向验证）

📌 知识库供给关系（2026-08-31 审视补——objection_kb 在反馈闭环的位置——
   D 章节末尾总览——不打断 D5）:
   objection_kb = D2/D3/D5 的【输入素材层】——不重叠:
   - D2（回复率聚合——"哪个产品回复多"）↔ 知识库 inbound 筛选
     （"回复里有什么障碍"）——同一 inbound 流两个视角（同源不同用）
   - D3（表现驱动——"写什么话题"）← 知识库供"话题里有什么真痛点"
   - D5（参数驱动——"怎么写"）← 知识库供"该写什么语言"（障碍措辞——
     A2 模板价值句/相关性句）
   - 消费方: B5 FAQ / A3 选题 / A4 竞品弱点 / A2 措辞（各并入自身预算
     ——C3 已含 builder/B3）
   - 见 docs/marketing/objection-kb-design-20260831.md（内容供给出口节）
```

## 三、与底座的关系（不重造——复用清单）

```
✅ 复用（底座已有）:
   信息源插件 5 / 官网 URL 提取 / quality_gate / tagline_check
   公网 MCP 15 工具 / 素材采集（collector/scheduler/ranking/budget）
   邮件发送（outreach_mail）/ 回复监控（fetch_inbound）
   同名校验 / 竞品标记 / 一致性校验（check_sub_desc_alignment）
   内容索引（gen_blog_index/sitemap/IndexNow）
✅ 新增（本设计）:
   决策引擎 5 模块（A1-A5）+ 数据契约（A0——marketing.db）
   执行器升级 6 模块（B1-B6——基于已有升级）
   编排层（C1-C3）
   反馈闭环（D0 数据源 + D1-D6——D1 已有复用）
   创作优化 loop（D5——表现→参数迭代）+ 数据锚定校验（A6）
   分发监控（D6——Reddit/IH/X 发帖互动——API/人工回填）
   六-b 抽验接入（B2 发布闸）+ 证据存活抽验（A2 选材剔除死链）
   决策 LLM 预算（C3——素材/决策两账分列）
   营销评分机制（C1 阶段2b——素材成本收敛）
   退订处理（B1——合规——webhook/inbound 双检测）
   发送幂等 + 同域名去重（B1）
   回复首次人工确认（B3）
   邮箱探测前置（A1——冷门轨 1/27 改善）
   审批 CLI（approve_drafts.py——§五⑤）
   语种约束 + humanizer 闸（A2）
   部署架构（Bc——同业务 VPS——独立目录 + systemd unit）
   内容治理（A3b——新建 vs 更新判断——slug 匹配）
   市场运营控制台（Bd——/ops.html——仪表盘+工作台+执行日志）
   客服知识库（objection_kb——builder 采集/提炼 + B3 客服 agent 引用——
     消费层 1+2——见 objection-kb-design-20260831.md）
   双维打分（P4b——主程序 v2.3 配合项——营销侧 mkt_scoring 提交结构同步
     迁移——原子变更——见 improvement-signals-v2.3-design-20260831.md）
```

## 四、实施阶段（依赖排序）

> **2026-09-02 状态更新**：P1 邮件链核心闭环完成（A1 切 pipeline_leads 本地消费——
> 真实草稿 #17/#18 产出）；P1b 营销评分退役（mkt_scoring stage_2b——lead_judge_sync 承担）；
> P2 内容链完成（A3 切 pipeline_leads——content_publisher 内容审批闸）；
> P5 编排完成（C1 阶段 3/4/5/6——stage_2b 退役 + stage_6 补给）；系统审查 16 项处置
> （`system-audit-20260902.md`）。判真独立服务 + pipeline_leads 详见
> `judge-sync-service-design-20260902.md`。

| 阶段 | 内容 | 依赖 | 产出 |
|---|---|---|---|
| **P0 合规** | 官网确认规则实施（G3）——订阅描述强制实证 + 无法确定过滤 | 已有规则文档 | 底座质量前提 |
| **P0b 抽验通道** | ✅ **PoC 完成（2026-08-30——通道选定）**: Arctic Shift `posts/ids?ids=t3_x` → `removed_by_category` 字段判存活（None=存活/有值=被删 reddit/moderator/automod/deleted——区分度实证 46%）——**一验两用确认**（score/num_comments 同字段——D6 互动同通道）——实现: 抽验函数封装（复用 arctic_shift_provider 的 _get/UA 伪装/全局信号量）→ 接入 A2 选材剔除死链 + B2 发布闸 + D6 互动——⚠️ 镜像删除标记更新有延迟——选材期判定够用——发送前关键证据可复查 + 人工抽验兜底（六-b⑤）\| 通道已验证（VPS 跑）| 证据自动存活校验 + D6 互动通道 |
| **P1 邮件链** | A1 选材器（含邮箱探测前置）+ **B4 订阅执行器**（订阅/退订/滚动补位——选材→订阅前置）+ A2 草稿器（humanizer/语种/A6 锚定校验）+ B1 执行器（幂等/去重/退订/养号）+ 审批 CLI + C1 阶段3-4 | v4.4 模板/outreach_mail/merge_case_to_sub | **敲门砖自动化闭环（质量+合规完整）** |
| **P1b 营销评分** | C1 阶段2b——营销订阅评分动作（领→评→交还）+ 巡检 mkt_scored_24h | 评分规范（已有）| 素材成本收敛（动作执行——非开发）|
| **P2 内容链** | A3 选题器（A6 锚定校验）+ **A4 竞争情报器**（竞品动态→对比页数据——comp_01）+ B2 发布器（humanizer + 六-b 抽验）+ 待分发内容包——格式锚定 = 已有样板文（seo-sample-article-how-to-find-first-customers——已发布实例——A3 学其格式）\| **竞品页收敛迁移**（2026-08-30 review 补——A3b 统一横向页落地）: f5bot-alternatives / gummysearch-alternatives / syften-vs 3 分散页 → 统一横向对比页（新竞品=加行）——旧 URL 301 重定向 | 六-f 方法/SEO 管线 | 内容自动生成+发布（分发手工）+ 竞品对比统一页 |
| **P3 官网优化** | B5 site_kw_optimizer（§五——词表→建议→人工应用 + A6 锚定校验）| sub278 词表 | 官网 SEO/GEO 半自动 |
| **P4 跟进** | B3 跟进器 + 回复分类 + **objection_kb 客服知识库**（入料 4 端: comp_01/sub278/post_store+评论/inbound 筛选 source=inbound——builder 采集→评论→提炼→落表 + B3 客服 agent 增强（obstacle 匹配 → 社区真实方案起草）+ 自身循环（采纳率——缺口 C）+ **内容供给消费 4**（B5 FAQ / A3 选题 / A4 竞品弱点 / A2 措辞——知识库 = D3/D5 输入素材层——2026-08-31 审视补）| fetch_inbound + comp_01/sub278/post_store | 回复自动处理 + 针对性答复 + 内容素材供给 |
| **P4b 双维打分** | 词表方案词扩展（signal_lexicon——解决/对比/经验类）+ 打分双维化（score_lead + score_improve——verdict {lead/improvement/both/none}——**relevant→lead / irrelevant→none 迁移映射**——兼容期 ≥1 发布周期）+ 客户消费层（vibe_leads 分型 + 订阅看板含 improvement）——**原子变更 + 服务端配合**（2026-08-31 用户定调——'What you can do with the data' 第四用途 Product optimization 的机制底座——营销侧采纳率 = 分型质量验证源）——**由主程序主导**（见 improvement-signals-v2.3-design-20260831.md）| signal_lexicon + 评分核心 | 优化线索 = 客户可见价值（公开只见结果——机制保密）|
| **P5 编排** | C1 主调度全链 + C2 状态机 + C3 指标 + B6 案例复盘 + **Bd 控制台**（仪表盘/工作台/日志——人工介入统一入口）| P1-P4 | **系统全自动运转 + 人工工作台** |
| **P6 反馈** | D2-D5 优化闭环（含 D5 创作 loop——表现→参数迭代）| 邮件/内容数据积累 | 系统自优化 |

## 五、关键设计决策

```
① 决策引擎 = LLM + 规则混合（LLM 生成草稿/判断——规则保证红线:
   官网确认/竞品拦截/配额/描述达标——LLM 不碰红线）
② 失败即报错不降级（对齐定调——决策引擎任何一步失败 → 告警停跑,
   不静默产出低质量内容）
③ 所有动作走公网 MCP（订阅/退订/评分——架构红线保持）
④ 每封邮件/文章可追溯（决策引擎记录: 证据来源/判定理由/拦截原因）
⑤ 人保留最终审批权——审批 CLI（2026-08-30 review 补全——具体交互）:
   scripts/approve_drafts.py
     --list                    # 列待审（marketing.db.emails status=draft）
     --show <id>               # 看单封（含 evidence/理由——决策记录）
     --approve <id1,id2,...>   # 批量批准（status=draft→approved）
     --reject <id> --reason    # 拒绝（写 decisions 表——含理由）
     --similarity-top3         # 批内抽样比对 Top3（人工终审——防批量雷同）
   status 流转: draft → approved → sent（B1 发送后回写）
   → 发送/发布 = approved 才执行（审批闸具体化）

⑥ 语种约束（2026-08-30 必须）: LLM 生成一律英文（收件人海外——
   与已发 4 封一致）——A2/A3/B5 prompt 强制 + 生成后校验 lang=en
```

## 六、验收（系统级）

| 项 | 标准 |
|---|---|
| 全链自动 | 每日 06:00 一键跑——采→选→写→发/发→跟进（无人工逐条介入）|
| 邮件闭环 | 候选→v4.4 草稿→同名校验→发送→日志→回复跟进——全自动 |
| 内容闭环 | 候选→六-f 文章→humanizer→发布→IndexNow——全自动 |
| 六-b 抽验 | 发布前证据帖抽验（URL/采集/存活）——失败拦截 |
| 合规保持 | 官网确认/竞品拦截/描述达标/邮箱域/周配额——全拦截有效 |
| 数据契约 | 决策引擎产出 marketing.db（emails/articles/decisions）——执行器消费——可追溯 |
| 成本可控 | 素材评分预算 + 决策 LLM 预算（分账）+ 邮件周配额 |
| 客服闭环 | B3 匹配 objection_kb（障碍→社区真实方案起草）——针对性答复非泛泛——新障碍自动入库（待 verified）|
| 反馈闭环 | D2-D4 基于 metrics 聚合——回复率/表现/转化驱动优化 |

## 七、风险与边界

```
✅ 红线保持: 公网 MCP / 官网实证 / 宁缺勿错 / 失败即报错
⚠️ 自动化≠无人: 决策引擎产出草稿队列——人工批量审批（非逐条）——
   关键决策（发送/发布）留审批闸
⚠️ 邮件质量: 自动草稿需 humanizer 双审查（避免 AI 味——质量闸门）
⚠️ 内容风险: 自动生成文章需证据真实（候选帖）+ 披露句（合规）
📌 渐进: P0-P6 逐阶段——每阶段独立可验收——不全量推翻
```

## 八、覆盖核对（对照 docs/marketing 全部推广动作）

| 计划文档 | 推广动作 | 系统覆盖 |
|---|---|---|
| marketing-plan §二 渠道矩阵 | Outreach 邮件 | ✅ A1/B4/A2/B1 |
| | 需求文博客（每周1-2）| ✅ A3/B2 |
| | 竞品对比文 | ✅ A4 情报 → A3b 更新 → B2 发布（统一横向对比页——新竞品加行——非新建单独页）|
| | Reddit 分享（每周2-3）| ✅ 内容自动产出——**分发手工**（Bb 定调）|
| | Indie Hackers | ✅ 内容自动产出——分发手工 |
| | X/Twitter（每日1-2）| ✅ 内容自动产出——分发手工 |
| | GEO（llms/schema）| ✅ 数据底座已有 |
| | 案例复盘（每月）| ✅ B6（低优先）|
| marketing-plan-review §五 官网 SEO/GEO | 词表→官网优化（半自动）| ✅ **B5 site_kw_optimizer** |
| seo-cold-start 四维 | 收录/IndexNow/爬虫 | ✅ 数据底座已有 |
| | 内容节奏（每周1-2）| ✅ A3/B2 |
| | 分发（IH/PH/r-SaaS）| ✅ 内容自动产出——分发手工 |
| email-warmup | 养号渐进放量 | ✅ B1 发件节奏编排 |
| 六-b 抽验 | 发布前证据存活验证 | ✅ A2 选材剔除死链 + B2 发布闸（P0b 通道验证后）|
| outreach-w2/w3 草稿 | 敲门砖模板 + 实例 | ✅ v4.4 模板（A2 用）|
| 竞品相关（黑名单/识别/一致性）| 竞品拦截/校验 | ✅ A5 风险拦截 + 底座已有 |
| 官网确认规则 | 订阅定位权威 | ✅ P0（A1/A5 用）|
| 营销成本收敛 | 营销评分交还 _pool_raw | ✅ C1 阶段2b（P1b——动作机制）|
| 退订合规 | 邮件退订链接/处理 | ✅ B1（退订列表 stop_contact）|
| 预算 | 素材/决策 LLM 成本 | ✅ C3（两账分列）|

**结论**: 系统设计覆盖 docs/marketing 全部推广动作 + 12 项缺口清单全部
纳入（抽验通道/营销评分/退订/预算——P0b/P1b 阶段新增）。分发渠道
（Reddit/X/IH）按定调 = 内容自动产出 + 手工发布。
