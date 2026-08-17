# vibedollar 自测完整报告 — 供需分析版（2026-08-17 22:30 重跑）

**目的**: 用户要求重跑 vibedollar 作为 product，**全量保留所有返回结果**（上次教训：146 候选只蒸馏 30 条、打分失败 reason 全空）。
**对比基准**: 与 13:00 自测相同的 product 描述（v2），验证供需分析+新打分是否修正双向误判。
**全量数据**: `reports/vd_self_full_20260817.json`（含每条的 body/comments/url/score/reason，无丢弃）

---

## 1. 输入

### 1.1 Product 描述（与 13:00 自测 v2 相同，公平对比）
```
tool that monitors Reddit discussions and finds people asking about problems
that your SaaS product solves, for indie hackers doing customer research
```

### 1.2 供需分析（新增，product 模式最开头）
```
supply_side:  Reddit users provide organic discussions and problem posts that reveal real customer pain points.
demand_side:  Indie hackers and SaaS founders demand these discussions to validate ideas and do customer research.
core_friction: Relevant problem discussions are scattered across Reddit, making it hard to find them manually.
demand_pain:  I spend hours digging through Reddit and still can't tell if anyone actually needs my SaaS or what problem to solve.
```
> ✅ **供需分析把需求侧定义对了**——"Indie hackers and SaaS founders"（已有产品的人），不再是旧描述字面误导的"问问题的人"。

### 1.3 M3 扩词（英文版，v3.7 修复后）
```
how to validate my saas on reddit / reddit market research for indie hackers /
can't tell if my idea solves a real problem / reddit too much noise to find problems /
validate saas idea fast reddit / how to filter reddit for customer research /
how to find problems people mention on reddit / reddit monitoring for my niche /
track reddit discussions about my product / reddit search doesnt find complaints
```
> ⚠️ **第一轮运行发现中文词 bug**：M3 prompt 是中文写的（"你是客户调研分析师"），LLM 生成中文搜索词（"reddit 怎么找用户痛点"）→ 英文 Reddit 搜不到 → 候选仅 18 条。
> **修复（v3.7）**: prompt 全英文 + 示例英文 + "语言跟随产品描述"指令 → 第二轮候选 23 条全英文。

### 1.4 M-sub subs
```
indiehackers / saas / sideproject / growthhacking / microsaas / entrepreneurridealong
```

---

## 2. 完整结果（第二轮，23 候选全量）

### 2.1 交付线索（11 条，score ≥ 20）

| score | 帖子 | URL | 判定理由（关键点）|
|-------|------|-----|-----------------|
| **95** | How do you do problem discovery on Reddit? | /r/Entrepreneurship/comments/1o00efj/ | 明确想要 Reddit 问题发现，因版规受阻 — 正是目标客户 |
| **95** | How do you keep track of relevant Reddit discussions without... | /r/AffiliateMarket/comments/1q74byu/ | 明确需要监控 Reddit 讨论的痛点 |
| **75** | Launched my first SaaS yesterday. Before spending a single dollar... | /r/SaaS/comments/1v4vmki/ | 刚上线 MVP、正在客户验证和获客的创始人 |
| **75** | I'm Jacob, I made an AI Resume SaaS that bypasses ATS & lands... | /r/SaaS/comments/1ictasz/ | 已有产品、通过 AMA 获客的 SaaS 创始人 |
| **70** | Is anyone here actively monitoring Reddit as part of their... | /r/SocialMediaMarketing/comments/1r23b77/ | **评论区**出现 B2B SaaS 创始人明确表达监控需求 |
| **70** | Built a Reddit research + AI reply tool for founders/marketers | /r/SideProject/comments/1tn2rcu/ | 已有产品、正在 Reddit 获客/客户研究 |
| **60** | Be honest, did you validate your SaaS idea before building... | /r/Entrepreneurs/comments/1v5o9o9/ | **评论区**出现多个已有产品创始人在验证方向 |
| **55** | I looked at ~50 indie hackers around $10k MRR the pattern was... | /r/SaaS/comments/1s16wfw/ | indie hacker 研究客户/验证问题（边界）|
| **50** | Has promoting projects on Reddit, Product Hunt, Indie Hacker... | /r/buildinpublic/comments/1t2iahw/ | 有项目创业者研究渠道获客效果（弱）|
| **30** | Popular subreddits for indie hackers | /r/buildinpublic/comments/1tpvv80/ | 独立开发者问 sub 推荐（边界）|
| **20** | How do you validate your Saas? | /r/SaaS/comments/1nm0jwq/ | 验证想法阶段（边界，正确给低分）|

### 2.2 被筛掉的（12 条）

| score | 帖子 | 判定理由 |
|-------|------|---------|
| 15 | How did you Validate your Saas Idea? | 验证阶段、无产品 — **正确拒绝** |
| 15 | Customer Research on Reddit? | 仍在找创业想法、无产品 — **正确拒绝** |
| 10 | I want to solve a real problem instead of building another useless... | 无产品的学生/开发者找问题 — **正确拒绝** |
| 5 | Research shows that the entire website of Reddit has become... | 讨论 Reddit 负面化趋势 — 无关 |
| 0 | Need ideas for a major project that solves a real-world problem | 无产品学生找项目 — **正确拒绝** |
| 0 | What's a good example of a loud minority on Reddit... | 讨论用户群偏差 — 无关 |
| 0 | Are links to 3rd party websites that search for "Hidden" users... | Reddit 审核规则 — 无关 |
| 0 | i want to look at reddits of people who complain about genuine... | 无产品好奇找吐槽 — **正确拒绝** |
| **0*** | about to pull the trigger on a reddit monitoring setup this week... | **未打分（偶发失败）— 实为真客户** |
| **0*** | How do you currently track when someone mentions your product... | **未打分（偶发失败）— 重打 95 分，明确需求真客户** |
| 0 | I hate how reddit refuses to show the amount of downvotes... | Reddit 功能抱怨 — 无关 |
| 0 | Where can I go to complain about the new Reddit requirement... | Reddit 审核抱怨 — 无关 |

> *2 条未打分（打分偶发失败 ~10% 率），重试后均成功：`How do you currently track...` 重打 **95 分**（明确需求真客户）。
> 修正后完整交付应为 **12 条**（11 + 1 重打 95）。

---

## 3. 判定质量 vs 旧版（13:00 误判）对比

| 维度 | 旧版（13:00）| 新版（22:30）|
|------|-------------|-------------|
| 找问题/验证想法的人 | ❌ 90-95 误收 | ✅ 10-15 正确拒绝 |
| 正在获客的 SaaS 创始人 | ❌ 20 误拒 | ✅ 70-95 交付 |
| 方法论讨论 | ❌ 90 误收 | ✅ 50-60 边界低分 |
| 评论区联动 | 无 | ✅ 靠评论判相关（2 条）|
| 供需分析 | 无 | ✅ 需求侧定义正确 |
| 中文词 bug | 无（旧 prompt 英文）| ⚠️ 今天下午引入，**v3.7 已修复** |
| 打分失败 | 整批失败（reason 全空）| 偶发 ~10%，重试成功 |

**结论：双向误判已修正。** 目标人群（已有产品在获客的人）正确交付，非目标（无产品/方法论）正确拒绝。

---

## 4. 本轮发现的问题（需处理）

1. **打分偶发失败 ~10%**（2/23）——重试机制存在但首轮会丢 1-2 条真线索。建议：打分后对失败条自动重试 1 次（不只在单条内重试）。
2. **arctic_shift 连续超时**（两轮 30s timeout）——AnySearch 正常，arctic 需排查（可能是限流）。
3. **中文词 bug 已修复**（v3.7）——但需验证中文产品描述场景（语言跟随指令是否生效）。

---

*附：全量数据 `reports/vd_self_full_20260817.json`（23 候选 body/comments/url/score/reason 无丢弃）+ 脚本 `tools/vd_self_full.py`（可复跑）。*
