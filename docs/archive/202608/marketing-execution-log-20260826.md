> **相关文档**（相互引用）:
> 📎 [marketing-plan-20260823](marketing-plan-20260823.md)
> 📎 [outreach-email-sample-20260826](outreach-email-sample-20260826.md)
> 📎 [email-warmup-plan-20260823](email-warmup-plan-20260823.md)

---

# vibedollar 推广执行日志（2026-08-26 起——持续追加）
> **状态**: 当前（持续追加）

> 用途: 推广动作执行记录（区别于计划文档——计划=要做什么，日志=做了什么）
> 规则: 每次推广动作完成 → 追加一行（日期/动作/结果/产出）——不复盘不写
> 来源回溯: 本日志首版从 git log + 记忆回溯 08-22 → 08-26 执行史

---

## 一、执行时间线（回溯 08-22 → 08-26）

### 08-22（SEO 计划 + B 线奠基）
```
✅ SEO 计划 v2 定稿（数据线驱动——docs/marketing/seo-plan-20260822.md）
✅ B 线双轨同步（vibe_b_line 独立账号 + schema track_type——42b9757）
✅ B 线产品化方案（独立账号 vibe_b_line@test.com + 完整管线——c6ff6c5）
```

### 08-23（Outreach 首发 + 内容上线 + 邮件通道）
```
✅ 营销邮件通道就绪（1b19b94——Resend + Cloudflare 转发——M1 解决）
✅ SEO 轨首炮——需求文《Social Media Scheduling Tools on Reddit》
  （5bf5170——blog 第一篇——post_store 素材）
✅ 全站导航栏统一（afe0374——Home/Pricing/About/Blog/Account）
✅ SchedPilot 敲门砖邮件草稿（a883db8——用户确认）
✅ SchedPilot 敲门砖已发（4a74c8b——Outreach 首发！36 候选）
✅ Hookle 敲门砖已发（e0fbd70——第二封）
✅ TryPost(155)+Posthive(156) 订阅（f67493d——冷门轨扩充）
✅ SocialCal 订阅（3193d8e——清单 7/订阅 7——MCP 公网路径）
✅ Posthive 敲门砖已发（08d1065——本周 4/5 封）+ 需求文上线
✅ SocialCal 敲门砖已发（0449bd8——本周 5/5 满）+ 需求文上线
✅ 邮件量加至 15/周（8544ff7——用户定调"个位数触达撞大运"）+ TryPost 已发
✅ 发送日志 + 巡检邮件健康（a23b2bd——退信+回复间接监控）
✅ SEO/GEO 指标验证入计划+巡检（f69e079）
✅ 营销计划 v1 定稿（docs/marketing/marketing-plan-20260823.md——双轨整合）
✅ 邮箱养号计划（494ea1c——用户定调"邮箱也要养号"）+ 并入六-e（02dd872）
```

### 08-24（营销管线自动化 + 冷门清单大批量）
```
✅ 清单扩充: PH 追加 8（8d94adc）+ indie SaaS 20（24103f5）——≈85/100
✅ 管线 v3 实施（364b603——is_marketing + 北极星隔离 + 营销账号池）
✅ P2 订阅器跑通（81aef69——采集→邮箱→订阅 全自动闭环）
✅ P2 批量订阅 7 新（6fc7e60——营销账号池满 10/10）
✅ P2 全量订阅完成 75 个（b4c5fbc——sub160-234 冷门清单大批量）
```

### 08-25（生产稳定期——推广侧暂停蓄力）
```
✅ Review 3 三项（4b2d870——O1 营销管线 db_conn/O3 巡检归属）
（生产 29 轮 Review 集中修复——推广执行暂停，候选池持续积累 6.2 万）
```

### 08-26（内容素材定调 + 范文产出）
```
✅ 素材定调: 内容 = 真实需求信号（用户拍板——狗粮订阅候选帖 + 专属词库）
✅ SEO 范文《Reddit 上的 5 个真实获客痛点》（seo-sample-post-...-20260826.md）
✅ 敲门砖邮件范文 2 模板（outreach-email-sample-20260826.md）
✅ 推广计划更新（marketing-plan 六-f 素材库 + 执行状态）
✅ seo-plan 误删事故修复（08-22 版恢复——权威版）
✅ 邮箱调研结论: Reddit 帖主邮箱不可得（正文仅 60 条自推广邮箱）→
  收件人策略 = 产品官网邮箱 + Reddit DM 为辅
✅ SEO/GEO 指标调查: 站点健康（vibedollar.net 200）但真实访问 ≈0
  （blog 访问 = 扫描器 34.96.36.178 恶意探测）+ AI 爬虫 0 抓取
  （GPTBot 1）——新域名冷启动基线确立
✅ 冷启动加速计划（seo-cold-start-plan-20260826.md——四维行动 +
  W1-W4 日历 + KPI）
✅ sitemap 核实: Bing 已验证（BingSiteAuth）+ 9 篇 blog 已上线——
  但 sitemap 缺 hookle（手动维护漏）——待自动化
✅ R30 W1 实施 ①②: 巡检扫描器过滤（blog 访问 231→205 排除恶意
  探测——34.96/.env/.git/wp-）+ sitemap 生成器（scripts/gen_sitemap.py
  ——扫描固定页+blog 目录自动生成——16 urls 含 hookle——发布流程调用）
✅ R30 W1 ③: IndexNow 已配（key site 根 + 推送脚本 202 实测）
❌ R30 W1 ④: GSC 阻塞——用户无 Google 账号（谷歌注册需手机扫码——
   记忆固化）——Google 被动等爬替代（巡检观测）
⏳ R30 W1 ⑤: SEO 范文发布
```

---

## 二、当前推广状态（08-26 17:40）

| 轨 | 状态 | 数据 |
|---|---|---|
| **Outreach 邮件** | ✅ 首发 5 封（SchedPilot/Hookle/Posthive/SocialCal/TryPost——W1 5/5 满）| 待回复跟进 |
| **冷门清单** | ✅ 75 订阅（营销池 10/10——08-24 全量）| 候选池 6.2 万 |
| **需求文博客** | ✅ 范文就绪（真实信号）——待发布 | 6-b 抽验待执行 |
| **B 线监控** | ⚠️ 账号建（vibe_b_line）但订阅 0——未激活 | 待补订阅 |
| **SEO 指标** | ✅ 巡检已监控（访问/爬虫/收录） | ops_check SEO 节 |
| **邮箱养号** | ✅ W1 15/周（08-23 定调） | 5 封已用 |
| **GEO** | ✅ 自动运行 | llms/schema |

---

## 三、待办队列（按序, 2026-08-27 15:00 核查更新）

```
① 敲门砖回复跟进: Andrei 回复已回（00:24 Resend cc67fa58）——待 SchedPilot 跟进入库
② B 线监控激活（vibe_b_line 补订阅——Starter Story/PH 热点）——未做
③ SEO 范文发布 site/blog（六-b 抽验 + 红线扫描）——范文已产, 未发布
④ W2 邮件批次（养号 25-30/周——新收件人: 产品官网邮箱）——W1 5/15 已用
⑤ 客户线索库并入（新线, 实施中）:
   - ✅ 双轨账号池 10 账号（冷门 8 + 热门 2）+ 滚动替换模型定稿
   - ✅ 首批 24 订阅已建（热门 20 sub241-260 + 冷门 4 sub237-240）
   - ⏳ 首批候选积累 → 处理（敲门砖/blog）→ 退订换新（热门剩 302/冷门剩 156）
   - ⏳ 冷门 156 案例邮件筛选（每批 20-30, 分批建）
⑥ 营销领用必评（dogfood 评分）——规范已写（第六节）, 待执行
```

---

## 四、红线段（每次动作前检查）

```
- 邮件 ≤5/周（W1 满——W2 25-30 渐进）+ 全个性化 + 退订
- 内容素材 = 真实需求信号（六-f 铁律）——引用公开可查
- 无方法论泄露 / 无真实用户数据
- 发布前六-b 抽验（URL/库记录/人工 3-5 条）
- 营销候选领用必评（dogfood 评分——2026-08-27 规范, 见第六节）
```

*执行人: 主 agent（用户审核文案/发送）| 本日志每次动作后追加 | 计划文档: marketing-plan-20260823.md*

---

## 五、Plan 逐条核实表（2026-08-26 17:47）

### 营销计划渠道矩阵（08-23）
| 渠道 | 计划 | 核实 | 状态 |
|---|---|---|---|
| Outreach 邮件 | ≤5/周 | 首发 5 封（SchedPilot/Hookle/Posthive/SocialCal/TryPost——W1 5/5 满）| ✅ 发完——⏳ 回复跟进 |
| 需求文博客 | 1-2/周 | 9 篇上线（08-23——social-media 首炮 + 8 需求/竞品文）| ✅ 已产——⏳ 新范文待发布 |
| 竞品对比文 | 1/周 | 3 篇（gummysearch/f5bot alternatives + syften-vs）| ✅ |
| Reddit 分享 | 2-3/周 | 未做 | ❌ 待第 2 周 |
| IH build-in-public | 1/周 | 未做 | ❌ 待启动 |
| X/Twitter | 1-2/日 | 未做 | ❌ 待启动 |
| GEO | 自动 | llms/schema 运行中（爬虫 0——待带动）| ✅ 运行 |
| 案例复盘 | 转化后 | 无转化用户 | ⏳ |

### 冷启动计划四维（08-26）
| 维度 | 动作 | 核实 | 状态 |
|---|---|---|---|
| A 收录 | sitemap 自动化/IndexNow/GSC | 未实施（sitemap 缺 hookle——手动维护）| ❌ W1 待做 |
| B 内容 | 素材→文章→发布流程 | 9 篇 + 范文就绪——发布流程（sitemap 自动更新）未建 | 🟡 半程 |
| C 分发 | PH/IH/r-SaaS | 未做 | ❌ W2-W3 待做 |
| D GEO | llms 更新/爬虫带动 | llms 就绪——被动等 | 🟡 依赖内容/分发 |

### 遗漏动作（已补入本日志）
```
✅ 08-23 13:20 邮件通道（M1）| 13:26 SEO 首炮文章 | 13:28 导航栏
✅ 08-23 21:26 养号计划 + 六-e 并入
✅ 08-24 01:09 清单 PH 8 + indie 20（≈85/100）
✅ 08-26 SEO/GEO 调查 + 冷启动计划 + sitemap 核实
```
### 08-27（首个真实回复——SchedPilot 创始人 Andrei）
```
✅ 收到敲门砖回复（第一封——outreach 链路验证成功!）:
  Andrei Saioc（SchedPilot 创始人——redacted@gmail.com）
  回复内容: "they have banned the name, whenever i write about it,
  they delete the post"——账号被 Reddit 检测为营销 → 禁言+删帖
  → 无法自己发声推广
  附: WhatsApp +40786944658（高意向信号——主动留联系方式）
✅ 回复方案（用户确认文案——docs 本段留档）:
  Subject: Re: 22 people on Reddit are asking for what SchedPilot does
  Body:
    Hi Andrei,
    Got it — that's rough. Getting flagged for marketing and having
    your posts removed makes it hard to get the word out, and that's
    not something we can fix.
    What we can do is narrower: our monitoring picks up posts from
    other people — founders and freelancers describing the problems
    SchedPilot solves, not anything about SchedPilot itself. If
    reaching those people directly (DM or email) is useful to you,
    the list is yours. If it's not the fit you need, no worries at all.
    The 22-post report is yours either way.
    Best, vibedollar
✅ 已发送（2026-08-27 00:24——Resend id cc67fa58——回复跟进不计入
  5/周 outreach 限额——同线索 Re: 主题）
📌 教训（营销铁律补充）: 不把客户痛点扭曲成卖点——"被 ban 证明
  需求真实"式反转不真诚——诚实承认能力边界（"that's not something
  we can fix"）+ 提供真实替代路径（信号来自他人——非自我推广）——
  尊重困境优先于销售话术
```

### 08-27（收件自动化——R35 人工转发终结）
```
✅ 背景: hello@vibedollar.net 转发 redacted@qq.com — 回复靠
  人工转发给 agent（瓶颈）
✅ 实施: scripts/ops/fetch_inbound.py — QQ IMAP 每 5min 轮询 →
  inbound_mail 入库（uid 增量去重 + 业务过滤 to 含 vibedollar.net
  — 隐私保护 — 凭据 .env 不落仓库）— cron 已配
✅ 首次验证: 23 封入库 + Andrei 回复自动捕获（uid=23——就是那封
  "被 ban"回复——现已入库存档）
✅ 效果: 回复监控自动化——新回复 5 分钟内入库——agent 主动告知
  用户无需再转发邮件
📌 附带: PostMaster 退信 x9（QQ 退信通知——outreach 退信检测素材
  ——W2 邮件前可解析）| Creem 通知 x2 等业务邮件同步入库
```

---

## 六、营销候选领用必评（dogfood 评分规范——2026-08-27 用户定稿）

### 背景（生产实锤 2026-08-27）
- 营销订阅 = **正式账号**（Plan C 全量打分 + 评分，质量优先）——此前
  "营销订阅 _pool_raw 跳过 LLM"建议已撤回；
- 营销 8 账号 / 75 active 订阅（占 80%）/ 候选 62,383（占 88%）/
  **评分历史 = 0**——营销订阅从未评分 → 永不交还 → 永远系统全量 LLM
  打分（LLM key 恢复后成本大头）——**成本收敛前提不成立**；
- 机制链路在（vibe_submit_score → scoring_feedback → 评分 ≥3 →
  交还 _pool_raw 不打分），断在**动作层**。

### 规范（营销执行动作必须遵守）
```
1. 营销执行领用候选（vibe_leads → sent）后 → 必须评分
   （vibe_submit_score: verdict=relevant|irrelevant + score + reason）
2. 评分依据 = 该候选是否真需求信号/可用素材（与正式用户同标准——
   质量优先, 不因"自己用"放水）
3. 每订阅评分 ≥3 后系统自动交还（_pool_raw——不再系统打分）→
   成本自然收敛（冷启动期高是设计, 评分后降是目标）
4. 巡检 ops_check cost 节盯 mkt_sent_24h / mkt_scored_24h:
   领取>0 评分=0 → ⚠️ 收敛前提缺失（立即补评分）
```
### 执行记录
```
⏳ 待首批评分（营销订阅评分历史 0——自本规范起, 每次领用候选后补评分）
```

---

## 七、SEO 范文发布（08-27——六-f 单产品垂直文首篇）

```
✅ 范文 v1 复查: 中文/跨产品泛盘点/无 SEO 定向 → 弃用（六-f 驳回原因实锤）
✅ 重做: 单产品垂直文《Small B2B Operators Are Asking for ZoomInfo
  Alternatives on Reddit (12 Signals)》——LeadSleuth 垂直领域
  （B2B 线索获取）: 12 条 95 分真实帖 → 4 类求助聚类 + 失败模式
✅ 流程: 英文（对齐 blog 体系）+ humanizer 去 AI 味 + 红线扫描通过
  + 六-b URL 抽验（来自监控库, 公开可查）
✅ 发布: site/blog/b2b-leadgen-reddit-demand/（生产 HTTP 200）
  + sitemap 17 urls + IndexNow 推送 200
📌 发现: deploy.yml paths 不含 site/** → site 变更不触发 Actions
  （blog 部署靠 knowledge 变更捎带, 不可靠）——本次手动 scp 部署;
  修复待请示
```

## 八、冷门筛选第二批 + Andrei 跟进（08-27 18:30）

```
✅ 敲门砖跟进: Andrei 无新回复 (00:24 回信后) — 等待回应/试用引导
✅ 冷门筛选第二批 (批量工具 scripts/email_screen_cases.py):
   20 案例 → 8 个有效邮箱 (进订阅队列, 池满待替换位):
   Gymdesk(support@) / Jennifer Maker(hello@) / Live Tourney(hello@)
   Parseur(support@) / Puff Count(hello@) / Truebase(inquire@)
   Kommodo(support@komododecks.com) / Marketing Max(redacted@martycapital.com 创始人直邮)
   ⚠️ 甄别无效: Ben's Bites(Substack 平台邮箱) / Vivor(abuse@) /
      Mostly Metrics+Strategy Breakdowns(Sentry DSN) / OutboundSync(错域)
   ❌ 未找到 6: Superpath Job Board / Notion Forms / viral.app /
      StandOut CV / Typeshare / ProsperStack
📌 订阅池 99/100 满 — 8 个待位: 现有产品处理完 (敲门砖/blog) 退订后补
```

## 九、释放替换位（08-27 18:50 滚动模型首轮运转）

```
✅ LeadSleuth(sub202, mkt_04) 退订 — blog 已产 (垂直文 b2b-leadgen
   reddit-demand) = 完整管线完成 → vibe_unsubscribe (候选保留)
✅ Marketing Max 补位 (sub261, mkt_04) — 冷门筛选第二批 8 候选中
   价值最高 (redacted@martycapital.com 创始人直邮)
📌 池 99/100 — 剩 7 候选取待位
📌 替换位机制: 处理动作 (写 blog/敲门砖) → 退订 → 补位
📌 候选最充足待处理 (垂直文素材): Crisp 2450 / Nektr 2097 /
   Refine 1988 / PlainToolbox 1937 / Wisegrid 1882 / Flower Wand 1853 /
   RankedByAI 1712 / Plausible 1675 / Zyncli 1629 / Voris 1578
⚠️ 教训: vibe_unsubscribe 需 VIBEDOLLAR_DB_MODE=postgres (否则写 SQLite 错库)
```

## 十、竞品监控体系建立（08-27 19:35 用户定稿）

```
✅ 竞品判定: RankedByAI + Scalestack 均确认为直接竞品
✅ 竞品账号: vibedollar_comp_01 (pro, 独立于营销账号池)
✅ 竞品订阅 7 个 (sub262-268): Zyncli/LeadSleuth/F5Bot/Syften/
   GummySearch/RankedByAI/Scalestack — 匹配竞品帖子 = 竞争情报
✅ 营销池竞品清理 (退订 3): Zyncli(sub173)/RankedByAI(sub177)/
   Scalestack(sub239) — 竞品由 comp 账号统一监控, 不进目标客户池
✅ 腾位补入 4 个新筛选: Kommodo(269)/Gymdesk(270)/Jennifer Maker(271)/
   Live Tourney(272) — 池 100/100
📌 竞品候选积累: 下轮 pipeline 起匹配竞品相关帖 (口碑/动向/用户痛点)
📌 剩 3 新候选取待位: Parseur/Puff Count/Truebase
```

## 十一、产品描述机制闭环（21:44 全链路达成）

```
✅ 订阅抓取(B1) → 回填(C) → 扩词(B2) → 打分(名称+描述+供需) → 候选 → 邮件
✅ 打分接描述 (421fe63) + sd_json 供需 (d79bfca) + 引号污染防复发
📌 待办: 19 失败域名人工补 (域名探测未命中 — 下批入清单时优先)
```

## 待办队列（追加）
```
⑦ 19 失败域名人工补 (描述回填: 域名探测未命中的订阅 — 人工搜官网/tagline)
```

## 十二、候选池清空重跑（21:55 用户定稿——帖子质量差全废）

```
❌ 现状实锤: 营销 tail 候选 62,463 条 — intent 空 90.9% / strong 仅 7.2%
   (旧词表硬猜 + 旧打分无定位的产物) — 邮件发了就是垃圾
✅ 重跑:
   - 备份: lead_pool_bak_20260827 (70,205 行 营销+竞品)
   - 清空: DELETE 70,205 (营销/竞品候选 → 0; 正式用户 9,544 保留)
   - 词表: 保留 (optimize_daily 描述上下文迭代变准)
   - 打分: 新上下文验证生效 (Crisp → "Crisp: With $450M in new revenue...")
   - 下轮 v3-backend 调度 (30min) 自动重跑: 词驱动匹配 + 新打分
📌 邮件暂缓 (候选重积累后再发)
```

## 待办队列（追加）
```
⑧ 邮件发送暂缓 — 候选重跑积累后 (新打分上下文产物) 再评估
   ✅ 解除条件已满足 (2026-08-29 email-sub-linkage-fix):
      - 候选重积累: sub278 new 116 + 营销订阅队列 97 已接入 cron
      - 邮箱可得性: domain 列 + backfill (6 可靠) + emails_by_sub JOIN 机制
      → 待 W2 软文素材 (Truebase/Netcore — 邮箱人工确认) 恢复发送
   ✅ W2 素材已备 (outreach-w2-draft——存活帖引用 #3/#6)
   ✅ 人工抽验发现: 采集帖存活率 2/6——版块删帖率差异 (见六-b 教训)
   ✅ 合规定调 (2026-08-29): 被删帖 ≠ 无效——历史采集记录有效, 帖主可私信/
      邮件联系 (删除的是帖不是作者) → 公开文档披露: terms.html §5 +
      privacy.html §3 + mcp-service-guide FAQ + 邮件正文 (数据来源/联系方式)
```

## 十三、guard 修复 + 成本收敛路径（08-28 00:30 review 确认）

```
✅ A guard 全循环隔离 (review 确认正确完整)
✅ C call_llm HTTP 错误识别 (review 确认)
✅ B 无需新增预算 (SCORE_BUDGET=40 已存在 — 次数受控)
📌 成本收敛关键路径: 营销订阅评分落地 (③ 结论) —
   _has_user_scoring≥3 → _pool_raw (不再系统打分) → 次数+tokens 双降
   (当前营销订阅 0 评分 → 系统永续打分 → 成本高位)
```

## 待办队列（追加）
```
⑨ 营销订阅评分落地 (成本收敛关键路径): 营销候选评分机制 —
   评分≥3 走 _pool_raw 免系统打分 → LLM 成本回落
   (当前 0 评分 → 永续全量打分 → ¥85.98/日高位)
```

## 十四、SEO/GEO P0 内容层硬伤修复（08-28 02:53 完成）

```
✅ P0-1 案例错位 14 个修复 (官网查证):
   知名品牌 6: tegus/nylas/jotform/linear/happyfox/cloudforecast
   重复组 8: beefree/beel/LACRM/rails_autoscale/pluma/seotesting/convertcom/sniply
   → 页面 + llms.txt 验证生效 (Tegus dating 3→0 次)
✅ P0-2 llms.txt 双定位 (产品 intro/Product/How it works + Cases + MCP)
✅ P0-3 robots 澄清: 双段=Cloudflare Content-Signal 注入 (search=yes/
   ai-train=no) — 与 GEO 意图一致, 无需改
✅ P0-4 IndexNow 验证: key URL 200 + 推送 202 接收; GSC 受无 Google
   账号约束 (被动等爬)
✅ enrich ALL_FIELDS 加 tagline grounding (防复发)
📌 待办: founder 字段查证 (tegus Markus Frind 等 — 页面显示错位 founder)
```

## 十五、W2 首封: Netcore 敲门砖已发（08-29 21:37）

```
✅ W2 Email 2: Netcore Cloud 敲门砖已发 (delight@netcorecloud.com)
   Subject: Ecommerce teams ask about email marketing (v4 模板, 2 条可核验 Reddit 证据)
   product="Netcore" 触发发前同名校验 ④ → 域名一致放行 (netcorecloud.com ⊆ netcorecloud.com)
   Resend id: 3cb47c7f-7814-438e-87bb-87dc530a60a0 (ok=True)
   outreach_log 落库确认 (PG — ok=1, resend_id 匹配)
   同轮验证 ④ 真实生效: x@netcore.io → domain mismatch 拦截 (不发) — 日志 ok=0 在案
✅ 前置: 最新 outreach_mail.py (④ 含 index.yaml 前缀匹配) 已部署 VPS
   + VPS --self-test 7/7 通过 + netcore_cloud.yaml url 同步 (VPS 知识库此前落后)
❌ Truebase 未发 (2026-08-29 用户定调移除 — 官网无邮箱直接过滤, 不弥补)
```

## 待办队列（追加）
```
⑩ founder 字段查证 (案例页错误 founder — tegus=Markus Frind(PoF) 等)
```

## 08-30 订阅描述重建（10:00——素材卡点根因修复）

```
🔴 根因: 6/11 订阅 desc 超短（5-11 字符——只有产品名——词表无法
   聚焦——泛 SaaS 帖——scheduler LLM 判 relevant 全 0——素材不积累）
   ——代码实证 word_initializer L49 context=f"产品: {product}"
✅ 重建 6 个（退订保留素材——完整描述——同账号同轨）:
   263→286 LeadSleuth  264→287 F5Bot  265→288 Syften
   266→289 GummySearch（comp_01——hot_content——监控情报聚焦）
   269→290 Kommodo  270→291 Gymdesk（mkt——outreach——敲门砖素材）
✅ 队列 11 条全完整 desc（180-295 字符）——部署 VPS
⏳ 验证指标（2-3 天观察）: 新候选 relevant 率 > 0 / Kommodo 候选帖主题
   = AI 演示文稿 / Gymdesk = 健身房管理 / 监控 4 = 讨论竞品
   ——若仍 0 → 词表/阈值再调（非描述问题）
📌 教训: 订阅必须带完整产品描述（名称+定位+目标用户+官网）——
   只有产品名 = 词表泛化 = 素材质量崩（生成器/merge 建订阅时强制）

## 08-30 冷门清单批量订阅（10:30——review 行动①执行）

```
✅ 探测: emails.json 27 有邮箱站 → fetch_product_desc 完整描述
✅ 订阅 1 个: spendlensai.dev → sub 292（20 词达标——outreach——mkt_08）
⏭️ 26 个跳过: desc <20 词（13/15/12/11/18...官网短描述——定位弱）
   或抓取失败 —— 20 词标准合理过滤（宁缺毋错——避免短描述事故复发）
📌 洞察: 冷门新品官网描述短是常态 —— 达标率 1/27 —— 这批邮箱数据
   敲门砖价值中等（长尾小站）—— 后续: email_screen 探测扩展 / LLM
   补全短描述（模板: 定位+目标用户推断——质量风险——宁缺毋错）
📌 标准验证: 服务端 20 词拦截生效（短 desc 建不了订阅——防护作用实证）
```
