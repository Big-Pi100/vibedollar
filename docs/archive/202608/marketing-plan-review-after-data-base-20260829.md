> **相关文档**（相互引用）:
> 📎 [marketing-plan-20260823](marketing-plan-20260823.md)
> 📎 [seo-plan-20260822](seo-plan-20260822.md)
> 📎 [content-system-investigation-20260828](content-system-investigation-20260828.md)

---

# 推广计划 Review（数据底座完成后）——2026-08-29

> 前置: 素材底座架构 16 项 + cron 调度全部完成（采集器/素材库/预算/轨道/
> 数据源 6 个/知识库 486 案例）
> 本文: 对照 marketing-plan-20260823 逐项核实"数据底座改变了什么假设"——
> 需调整项 6 + 状态更新 + 行动建议

---

## 一、数据底座交付（Review 基线）

| 能力 | 交付 | 计划对应依赖 |
|---|---|---|
| 素材管线 | cron 每日自动采集（队列驱动/评分/落盘/退订滚动） | §六-f 素材源"自动积累" |
| 素材库 | data/materials/{sub}/posts.json + 预算 100/日 | §六-f ①候选帖 |
| 自订阅 | sub 278（vibedollar 热度内容源——词表 40） | §六-f ③热度内容 |
| 邮箱探测 | EmailEnrich 45 站 30 命中（67%） | §七 ②冷门清单"找邮箱" |
| 案例库扩充 | StarterStory 202 案例（desc/revenue/增长渠道） | 需求文/对比文数据 |
| 数据清洗 | meerkats 错位 + tagline 39 + tech_stack 39 | 发布前真实性（六-b） |
| 轨道绑定 | track_type（outreach/seo/hot_content） | §二 双轨渠道分配 |
| 冷门数据源 | whatlaunched 45 + sidehunt 12 + failory 3（25 目标——--limit 扩充） | 清单扩充 |

---

## 二、需调整项（数据底座改变了假设）

### 🔴 A. 冷门清单扩充——从手动找邮箱 → 工具批量（立即可行）
```
计划 §七②: "TryPost/Posthive/SocialCal 邮箱——继续找"（手动逐站找邮箱）
数据底座后: EmailEnrich 已批量探测 whatlaunched 45 站——30 命中
  （67%）——34 个邮箱在手（data/source_lists/emails.json——已防泄露）
调整: 冷门清单扩充流程 = 数据源探测（whatlaunched/sidehunt）→
  EmailEnrich 过滤（有邮箱才进冷门轨）→ merge_case_to_sub 订阅
  （track=outreach）→ 入 cron 队列
行动: 30 个有邮箱新品 → 订阅（冷门轨——敲门砖）→ 素材管线接管
影响: 冷门轨从"每周 3-5 个手动"→"批量 30 起步"
```

### 🟡 B. 样板文选材——营销订阅候选需 agent LLM 评分（关键修正）
```
计划 §七①: 样板文"确认线索充足后创作"——六-f 热度二次创作
⚠️ 关键修正 (2026-08-29 review): 营销订阅大量交还模式（178/180/182/183
  ——138 同款——sub138-score-investigation 确认）——交还下 vibe_leads
  返回的 score = 赞数（heat——非相关度）——"score≥90"是赞数语义 ≠
  六-f 定义的"score≥90 痛点证据"（相关度）
  → 直接按 vibe_leads score 选材 = 高赞泛帖（可能 irrelevant——sub278
    首轮 20 全 rejected 正是此现象）
调整: 样板文选材 = 营销订阅领候选（免费）→ agent LLM 评分（title+body
  判真需求——与自订阅同法）→ 按 agent 相关度分 ≥90 选材
  （非 vibe_leads 返回 score）
行动: 选材流程 = run.py 评分链路（领→评分→按 agent 分选）——与
  sub278 流程一致（只是产品不同）
```

### 🟡 C. 需求文模板——加"基本面数据段"（StarterStory 解锁）
```
计划需求文《[产品] 在 Reddit 上被需要》——素材=候选帖（需求证据）
数据底座后: StarterStory 202 案例补全（revenue_mrr/增长渠道/创始人
  背景/description——ai_compiled 标记）——案例库 68% 合格
调整: 需求文模板加基本面段（产品定位/收入估算/增长渠道——引用案例库）
  ——增强可信度 + SEO 长尾（"X 收入"类词）+ GEO AI 引用
行动: 样板文创作时引用案例库基本面（如 activecampaign 等已补全案例）
```

### 🟡 D. 轨道绑定——渠道分配自动化（状态更新）
```
计划 §二 双轨（Outreach/SEO）——人工分配
数据底座后: track_type 落地（订阅即定轨——outreach/seo/hot_content）
调整: 推广执行按 track_type 分流——
  outreach 轨订阅 → 敲门砖邮件（≤5/周红线不变）
  seo 轨订阅 → 需求文（每周 1-2）
  hot_content（sub 278）→ 热度二次创作素材
状态: 双轨整合已由数据层固化——渠道矩阵执行直接读 track_type
```

### 🟢 E. 首轮 relevant 0——观察项（3 天）
```
sub 278 首轮 20 条全 rejected（词表泛词搜出的泛帖——严格评分判无关）
风险: 若持续 0——热度内容素材源（③）断供——但主素材源（①营销订阅）
  不受影响
观察: cron 每日 06:00 积累——3 天后看 relevant
若持续 0: 调 comp_01 词表（聚焦 reddit lead gen 长尾）或评分阈值
```

### 🟢 F. KPI 补充——素材管线指标（新维度）
```
计划 §四 KPI（清单/订阅/邮件/文章）——无素材管线指标
调整: 加素材管线 KPI——
  每日采集订阅数 / 评分 passed-rejected 分布 / 预算消耗（≤100/日/账号）
  / 滚动退订数（素材足够自动换产品）/ 素材库 relevant 总量
巡检: §7.4 巡检加素材节（采集日志 .schedule.log 检查——非空/无连续失败）
```

---

## 三、状态更新（计划内项——数据底座已解锁）

| 计划项 | 原状态 | 数据底座后 |
|---|---|---|
| 六-f 素材源"自动积累" | 设计/手动 | ✅ cron 运行中（每日 06:00） |
| 七② 冷门清单找邮箱 | 手动逐站 | ✅ EmailEnrich 工具化（30 命中） |
| 需求文素材 | 候选帖 | ✅ + 案例库基本面（202 补全） |
| 发布前抽验（六-b ②③） | 自动化 | ✅ 知识库质量提升（清洗后无污染） |
| 竞品对比文数据线 A | 待启动 | ✅ StarterStory acquisition 数据可用 |

---

## 四、行动清单（数据底座后第一周）

| # | 行动 | 依赖 | 建议顺序 |
|---|---|---|---|
| 1 | 冷门清单批量订阅（30 有邮箱新品——outreach 轨） | EmailEnrich 结果 | 本周 |
| 2 | 样板文产出——选材营销订阅**领候选→agent LLM 评分（title+body）≥90**（277 等——非 vibe_leads score——交还=赞数——B 段修正） | 候选（已有） | 本周 |
| 3 | 需求文模板加基本面段（案例库引用） | StarterStory 数据 | 与 2 同步 |
| 4 | 观察 sub 278 素材积累（3 天） | cron 每日 | 观察中 |
| 5 | 若 278 持续 0——调词表/阈值 | 观察结果 | 3 天后 |
| 6 | 巡检加素材节（.schedule.log 检查） | 巡检脚本 | 本周 |

---

*结论: 数据底座未推翻推广计划框架（战略/渠道/红线不变）——主要改变
执行效率（清单扩充自动化 + 素材自动积累）与素材维度（案例库基本面）。
最大风险 = 自订阅热度素材首轮 0——但主素材源（营销订阅）不受影响，
样板文可从营销订阅先行。*

---

## 五、官网 SEO/GEO 优化（2026-08-29 补——自订阅词表驱动）

### 5.1 核心逻辑
```
sub 278 词表 = Reddit 用户真实表达的需求词（六-f ②专属词库——命中排序:
  how to find customers on reddit 20 / reddit demand signals for saas 19 /
  reddit prospecting for saas 18 / find b2b leads on reddit 16 ...）
官网 = 转化最终落点——用需求语言优化官网 = 用户搜什么、官网说什么
```

### 5.2 优化点（词表 → 官网映射）
| # | 页面 | 现 | 改（融入命中词） |
|---|---|---|---|
| ① | index title/H1 | "Find customers looking for you" | + "on Reddit — how to find customers looking for you"（20 命中词） |
| ② | index How it works（产品介绍） | 功能描述 | 需求语言（"people asking for tool recommendations / buyers complaining"） |
| ③ | index FAQ | 通用问题 | + 需求词问题（"How do I find B2B leads on Reddit?" 等长尾） |
| ④ | 使用引导步骤 | 描述式 | 需求语言（"tell us who's looking for you"） |
| ⑤ | llms.txt / about / pricing | 基础描述 | + 需求词（reddit lead generation / prospecting / demand signals） |

### 5.3 自动优化流程评估（2026-08-29 用户问——结论: 半自动）
```
全自动（词表→自动改官网）: ❌ 不推荐
  ① 官网是生产资产——自动改 HTML 破坏风险（排版/文案质量）
  ② 机器生成文案生硬（AI 味——违反 humanizer 双审查红线）
  ③ 词表每日变——全自动改造成网站内容抖动（SEO 反效果）

半自动（推荐）: 词表 → LLM 生成优化建议 → 人工确认 → 应用
  ① 工具: 读 sub278 词表（hit_count 排序）→ LLM 生成"页面/段落/
     FAQ 建议文案"（需求语言）→ 输出建议文件
  ② 人工: 审阅建议（humanizer 双审查——已红线）→ 确认 → 应用到 site/
  ③ 节奏: 每周 1 次（词表稳定后月度）——非每日
  ④ 巡检: 巡检加"官网关键词对齐"节（词表 top10 vs 官网文本命中率）

触发条件（何时值得做）:
  词表 hit_count≥10 的词 ≥5 个（需求词稳定浮现）——当前 16 个达标
  → 半自动工具价值成立（建议生成省人工分析——但应用仍人工）
```

### 5.4 行动（本周）
```
① 手动一轮: 按 5.2 表改 site/index.html + llms.txt（5 处——已确认方向）
② 半自动工具: case_sources/site_kw_optimizer.py（词表→建议文案生成）
   ——LLM 生成 + humanizer 审查标记（人工确认后应用）
③ 巡检加官网关键词节（词表 top10 vs 官网命中）
```

