# 行业映射错配审计报告（2026-08-27）——候选帖与产品不匹配根因

> **状态**: 当前（调查结论——待审批修复）
> **更新 2**: 2026-08-27 02:00——全量审计（20% 严重错配实证）+ 反馈闭环缺口调查（评分三路径/4 断点/优化对象缺口——见文末附录）
> **触发**: PlayHub 样板文素材拉取时发现候选帖（获客/社媒主题）与产品（多人游戏平台）完全无关——用户质疑"这种帖子用户要来干什么"

---

## 一、问题定性：候选质量是产品价值核心——错配 = 价值崩坏

```
vibedollar 卖点: "帮你找到正在等你的客户"
候选帖 = 产品交付的核心资产（用户付费买的就是这些信号）
→ 候选帖与订阅产品不匹配 = 用户收到噪音 = 不是客户信号
→ 用户要这些帖子毫无用处（浪费时间筛选 + 误以为产品无效）
→ 这是价值核心问题（不是边缘 bug）——直接影响付费留存
```

## 二、PlayHub 案例实证（完整证据链）

| 项 | 证据 |
|---|---|
| 产品定位 | PlayHub = 多人游戏平台（product-list: multiplayerhub.online——"多人游戏"类） |
| 行业映射 | `product_industries(41)` = **[industry 1 + industry 34]** |
| industry 1 定义 | 社媒发布（auto post facebook/instagram/linkedin...） |
| industry 34 定义 | 链接页（all social links one place / tiktok link in bio...） |
| 候选帖主题 | 品牌监控 / Reddit 获客 / first 100 users / 推广项目——全获客·社媒 |
| 候选规模 | sub179 共 1456 条（多为获客/社媒帖——对多人游戏全是噪音） |
| 匹配依据 | lead_pool.kw/reason 显示词是行业词（如 "best way to discover indie games" 也混入）——reason 为 LLM 硬凑 |

**结论**: PlayHub 候选帖确属 sub179——但行业映射把"社媒/链接页"行业塞给了"多人游戏"产品——候选被行业词命中污染。

## 三、根因链（5 层——逐层实锤）

```
① 行业清单覆盖缺陷（最深层）
   seed_words.INDUSTRIES 仅 50 个行业（2687 词）——全部是 SaaS 工具向
   （social-media-scheduling / ai-writing / crm / 分析 / 托管...）
   ——【无游戏/娱乐/媒体向行业】→ 游戏类产品根本没有可映射的行业

② map_products LLM 硬选（错配来源）
   map_products.py: DeepSeek 从 50 个行业里给产品选 1-4 个
   ——PlayHub（多人游戏）在 50 个里无匹配 → LLM 只能硬选"最接近"
   → 选了 industry 1（社媒发布）+ 34（链接页）——"游戏平台要分享/社交"

③ verify_mapping 从未运行（验证缺失）
   verify_mapping.py 存在（LLM 复核映射）——但 run_log 查证
   map_products/verify_mapping 均为 0 次记录——一次性手动跑过
   → 映射结果无复核 → 错配未被拦截

④ R16 兜底只处理"未映射"（wrong-mapped 盲区）
   R16 每日兜底: 处理 unmapped（11 个无映射订阅）→ 自动分类
   ——但"已映射到错误行业"（mapped wrong）无任何检测/纠正机制
   → PlayHub 这类错配永久存在（除非手动发现）

⑤ 帖驱动匹配放大（错配 → 候选污染）
   post_driven_match: 帖 tsv @@ 行业词 → 命中行业 → product_industries
   → 产品候选——PlayHub 映射的行业 1/34 词命中获客/社媒帖
   → 1456 条候选全污染（产品=多人游戏——候选=获客/社媒）
```

## 四、影响面评估（全量 75 营销订阅）

```
✅ 有映射 64 | 无映射 11（R16 兜底处理中）

错配类型（从映射清单人工判断）:
  ① 核心行业缺失（严重——候选主题与产品无关）:
     PlayHub[1,34]（多人游戏→社媒）——典型
     UntilFire[1,41,47]（服务器告警→社媒×2——41 对 1/47 疑错）
     Geeke[4,29,44,45]（云服务器→4 项目管理 29 客户管理 疑多余）
  ② 通用行业附加（中等——部分噪音）:
     industry 1（社媒发布）+ industry 2（AI 文章）+ industry 57
     （SaaS boilerplate）被 30+ 订阅广泛附加——多数产品只沾一点边
     → 带进部分无关候选（核心候选仍对——噪音占比需评估）
  ③ 映射合理（多数——抽查 Sprout/Plausible/Fathom 等均对应）

结论: 严重错配（核心行业缺失）至少 3-5 个（PlayHub 实证）；通用
  行业附加导致的"部分噪音"较普遍——候选质量整体被稀释。
```

## 五、对用户价值的影响（回答"用户要来干什么"）

```
① 订阅 PlayHub 的用户 → 收到 1456 条"获客/社媒"帖 → 与产品无关
   → 用户筛选浪费时间 → 认为 vibedollar 无效 → 流失/退款
② 真实需求信号被噪音淹没 → 即使有少数相关帖（Bingo game tuning）
   也被海量无关帖稀释 → 用户错过真正的客户
③ 免费层用户（试用）体验同样受损 → 转化率受影响
④ 敲门砖邮件（用候选做素材）→ 发给产品团队的错误信号
   （像给 SchedPilot 发社媒获客帖——对方莫名其妙）
→ 候选质量 = 产品生命线——错配直接威胁付费价值
```

## 五-b、全量相关性评估（2026-08-27 扩展调研——75 订阅）

```
方法: 每订阅抽高分候选帖 5 条 → DeepSeek 判断与产品相关性 (0-100)
结果: 平均 65 分
  ✅ 相关 (>=70): 46 个 (61%)
  🟡 部分相关 (40-69): 13 个 (17%)
  🔴 严重错配 (<40): 15 个 (20%)

严重错配 15 个: UntilFire/AdmissionsOS/Flower Wand/T-Shirt Design
  AI/Partykin/Pizzaboxbanksiagrove/Trademark Wing/DapDip/
  PlainToolbox/ScreenshotOne/LyricFast/Kinetic Pricing/Perimetery
  PRO/Voris/Wisegrid

错配模式: 行业词 1(社媒发布)/2(AI文章)/57(SaaS boilerplate) 被过度
  附加到 30+ 订阅 → 非营销类产品收到获客/营销帖 = 噪音
  （营销类产品 GrowWithReddit/LeadSleuth 相关 85+——判断有效——
  错配集中在非营销产品）
注意: LLM 判断为启发式 — 少数可能误判 (LyricFast 等) — 精确修复
  需逐个人工确认

→ 结论: 错配是普遍问题 (37% 订阅受影响: 20% 严重 + 17% 部分) —
  候选质量整体被稀释 — P0 修复范围从 PlayHub 扩到 15 个严重错配
```

## 五-c、行业 id 实证表（2026-08-27 核实——industries 表生产实证）

```
关键行业 id 定义（SELECT industry_id, name FROM industries 实证）:
  id=1  social-media-scheduling | id=2  ai-writing-assistant
  id=24 hr-management            | id=34 link-in-bio
  id=41 monitoring               | id=43 database-service
  id=47 social-analytics         | id=57 automation
行业总数: 50（非 60——distinct industry_id 实测）
过度附加行业实证: 1（社媒）/2（AI 文章）/57（automation）——
  被 30+ 订阅广泛附加——非营销产品收获客帖噪音
（注: 有审查意见称 34=hosting/57=stock-photo/43=saas-boilerplate
  ——生产实证不符——以本表为准）
```

## 六、修复建议（分层）

```
P0（立即——止损）: 修正 PlayHub 等严重错配映射
   - 删除 PlayHub 的 industry 1/34（错配）→ 走 R16 兜底重新分类
   - 或补"游戏/娱乐"行业（seed_words 扩充）+ 重映射游戏类产品
   - 清理已污染的候选（sub179 的获客/社媒帖——标记或删除）
   - 范围扩展（2026-08-27 全量审计）: 15 个严重错配订阅（见五-b）
   - 根治偏置（2026-08-27 补充）: map_products 分类 prompt 加
     "无匹配 → 输出 null 待补行业"约束（行业词 1/2/57 过度附加根因
     = LLM 无匹配时硬选通用行业——比逐个删映射治本）

P1（机制——防复发）:
   - seed_words.INDUSTRIES 扩充（游戏/娱乐/教育/健康等非 SaaS 向）
   - map_products 接调度 + verify_mapping 定期复核（LLM 双检）
   - R16 兜底扩展: 检测"映射后候选与产品相关性"（相关性审计——
     用候选帖主题 vs 产品描述——低相关触发重新映射）

P2（观测——长期）:
   - 候选质量指标（每订阅候选帖与产品的相关性评分——巡检监控）
   - ✅ 审计工具已建（2026-08-27）: scripts/industry/candidate_relevance
     _audit.py（75 订阅已跑——可复用）——待接定期调度防复发
   - 映射变更历史记录（product_industries 加 audit 列）
   - 营销素材生产前置校验（样板文/敲门砖用候选前先验证相关性）
```

## 七、结论

```
PlayHub 案例不是孤立事件——是行业清单覆盖缺陷 + 映射无验证 +
wrong-mapped 无纠正 三层机制缺失的共同结果。
候选帖与产品不匹配对用户毫无价值（不是客户信号——是噪音）——
威胁 vibedollar 核心价值（找客户的准确性）。
建议: P0 立即修 PlayHub（止损）+ P1 机制化（扩充行业/接验证/
相关性审计）——防止同类错配继续污染候选池。
```

## 八、存量错配处理执行记录（2026-08-27 13:00，用户确认温和方案）

```
✅ 标记存量: 14 个错配订阅的 industry 候选 784 条 → reason 前缀
  [mapping-fixed]（幂等, 0 误标——全 kw_type=industry）——用户评分
  reject → consume_feedback 30 天自动清理（审计可追溯）
✅ 删除错配映射: 5 订阅 × 营销类行业 10 条 product_industries 记录
  （ai-writing-assistant/automation/social-media-scheduling 过度附加）
  - PlainToolbox: -ai-writing-assistant, -automation（剩 consulting/project-mgmt）
  - Wisegrid: -automation（剩 consulting/customer-feedback/project-mgmt）
  - Voris AI tool: -ai-writing-assistant, -automation（剩 chatbot）
  - DapDip: -3 全删（剩 0——R16 兜底重新分类; 用户实测其获客候选
    来自词驱动 tail, industry 补漏为噪音——删映射不伤 tail 高分候选）
  - LyricFast: -2 全删（剩 0——R16 兜底重新分类）
📌 防复发: R35 已修 map_products null 约束（无匹配→null 待补行业——
  不再硬选通用行业）+ 周审计 candidate_relevance_audit
📌 剩余: 词驱动 tail 候选不受影响（高分相关候选保留——DapDip
  LinkedIn cold outbound 等 72-85 分候选仍在）
```

*报告: 2026-08-27 01:30 | 数据源: 生产 PG（product_industries/industry_keywords/lead_pool）| 待审批*
*更新 3（2026-08-27 02:30）: 阶段 2 已执行——15 个"错配"复核后仅 3 个真错配
  ——修正完成: Trademark Wing 删 social-media（保留 legal-docs/consulting）/
  Flower Wand 删全映射走 R16 兜底 / UntilFire 删社媒×2（保留 monitoring）——
  其余 12 个为 LLM 审计误判或部分相关（保留观察——P0-① 带 kw 后重审）*
*教训: LLM 0-100 相关性审计偏严（高分候选按匹配分排序——营销帖占比高
  → 误判"相关但主题偏营销"）——审计结果必须人工复核再执行*
