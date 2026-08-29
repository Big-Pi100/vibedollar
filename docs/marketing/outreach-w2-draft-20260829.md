# W2 敲门砖邮件模板（v3 草案——2026-08-29 研究驱动重构）

> 状态: v3 草案（基于: 已发 SchedPilot 验证版 + 公开研究——待子代理细节补充 + 用户确认）
> 核心转变: v2"需求报告" → v3"价值载体版"——give-first（完整报告）+ 痛点连接
> 收件人: Truebase (inquire@truebase.com) / Netcore Cloud (delight@netcorecloud.com)
> 发件/署名: hello@vibedollar.net（Resend）
> 红线: 全个性化 + 真实需求证据 + 非推销 + ≤5/周 + 披露句

---

## 核心洞察（为什么 v3 这样设计）

```
✅ 已发 SchedPilot 邮件 = 我们唯一验证过的模板（Andrei 真实回复 08-27）
   - Subject 数字钩子: "22 people on Reddit are asking for exactly what X does"
   - 开头: "I'm not selling anything"（pattern interrupt）
   - 证据: 3 条带 URL + 分数（具体可信）
   - 价值载体: 完整报告链接（公开页）——最强 give-first
   - CTA: "No pressure... the report is yours"（零压力出口）
✅ 研究确认（52M 邮件数据 + hunter + cognlay）:
   - give-first 回复率 3-5x; SPEAR/REPLY 框架 11% 最高
   - pattern interrupt 开头（"Hope this finds you well" = 死）
   - cognlay 边界: 用市场模式, 不暗示"跟踪某个人"——多帖+报告 = 模式
     （SchedPilot 已验证: 3 帖+报告 OK——不是"我盯上你了"而是"市场在发生"）
❌ v2 问题: 只有证据无价值载体（"想看更多？"= 空头支票）——报告才是给的价值
```

## 模板骨架 v3（W3/W4 可复用）

```
Subject: {N} people on Reddit are asking for exactly what {Company} does

Hi {First name or team},

I'm not selling anything — I run a Reddit demand-monitoring service
(vibedollar), and your product keeps showing up in what we monitor.
Over the past {period}, we surfaced **{N} posts** from {buyer profile}
describing problems {Company} solves directly. A few examples:

1. {score}/100 — "{post quote}" (r/{sub})
   → https://www.reddit.com/r/{sub}/comments/{id}/
2. {score}/100 — "{post quote}" (r/{sub})
   → https://www.reddit.com/r/{sub}/comments/{id}/
3. {score}/100 — "{post quote}" (r/{sub})
   → https://www.reddit.com/r/{sub}/comments/{id}/

{One-line insight: the pattern connects to Company's specific angle
   (e.g., "The {topic} one maps exactly to your {feature/positioning}")}

Full report with all {N} signals (score distribution + topic clusters):
{public report link}

Quick transparency note: we only use publicly visible post records,
and we got your contact from your official site's public channels.
(We use this system on ourselves too — it's how we found our own
early customers.)

I thought you'd want to see it. If you'd like ongoing monitoring like
this for {Company} — a stream of the people asking for what you build —
happy to set that up.

No pressure, no obligation. Either way, the report is yours.

Best,
hello@vibedollar.net
vibedollar — find the customers who are already looking for you
```

## Email 1: Truebase（169 candidates — sales intelligence）

**Subject**: 169 people on Reddit are asking for what Truebase does

```
Hi Truebase team,

I'm not selling anything — I run a Reddit demand-monitoring service
(vibedollar), and sales-intelligence needs keep showing up in what we
monitor. Over the past weeks, we surfaced **169 posts** from small B2B
operators describing the contact-data problem Truebase solves. A few
examples:

1. 95/100 — "What's the cheapest way to scrape leads (emails/contacts)
   for B2B outreach?" (r/GrowthHacking)
   → https://www.reddit.com/r/GrowthHacking/comments/1ns65fr/
2. 93/100 — "small business zoominfo alternatives? need contact data
   minus the enterprise pricing" (r/digital_marketing)
   → https://www.reddit.com/r/digital_marketing/comments/1vpollz/
3. 90/100 — "What's the best way to build an accurate B2B mailing list"
   (r/AskMarketing)
   → https://www.reddit.com/r/AskMarketing/comments/1vyw3pt/

The Zoominfo-alternative thread maps exactly to Truebase's positioning —
small teams wanting the data without the enterprise price.

Full report with all 169 signals (score distribution + topic clusters):
https://vibedollar.net/blog/{truebase-report}/

Quick transparency note: we only use publicly visible post records,
and we got your contact from your official site's public channels.
(We use this system on ourselves too — it's how we found our own
early customers.)

I thought you'd want to see it. If you'd like ongoing monitoring like
this for Truebase — a stream of the people asking for what you build —
happy to set that up.

No pressure, no obligation. Either way, the report is yours.

Best,
hello@vibedollar.net
vibedollar — find the customers who are already looking for you
```

## Email 2: Netcore Cloud（79 candidates — email infra/marketing）

**Subject**: 79 people on Reddit are asking for what Netcore works on

```
Hi Netcore team,

I'm not selling anything — I run a Reddit demand-monitoring service
(vibedollar), and email-marketing pain keeps showing up in what we
monitor. Over the past weeks, we surfaced **79 posts** from ecommerce
teams describing the problems Netcore's email stack solves. A few
examples:

1. 94/100 — "What's actually working for automated email flows right
   now" (r/Emailmarketing)
   → https://www.reddit.com/r/Emailmarketing/comments/1w04hkm/
2. 91/100 — "How long after add-to-cart should an abandonment pop-up
   fire?" (r/ecommercemarketing)
   → https://www.reddit.com/r/ecommercemarketing/comments/1vnc0ce/
3. 88/100 — "I've tried email sequences and SMS discounts. Still
   losing sales" (r/ecommerce)
   → https://www.reddit.com/r/ecommerce/comments/1vt29z8/

The abandonment-timing thread maps directly to Netcore's email-flow
capabilities.

Full report with all 79 signals (score distribution + topic clusters):
https://vibedollar.net/blog/{netcore-report}/

Quick transparency note: we only use publicly visible post records,
and we got your contact from your official site's public channels.
(We use this system on ourselves too — it's how we found our own
early customers.)

I thought you'd want to see it. If you'd like ongoing monitoring like
this for Netcore — a stream of the people asking for what you build —
happy to set that up.

No pressure, no obligation. Either way, the report is yours.

Best,
hello@vibedollar.net
vibedollar — find the customers who are already looking for you
```

---

## v3 与 v2 的差异（为什么更强）

| 维度 | v2 | v3 |
|---|---|---|
| 开头 | 自我介绍（"We run...") | Pattern interrupt（"I'm not selling anything"——验证过）|
| 证据 | 1 帖 + 泛化模式 | 3 帖带分数（可信具体）+ 报告全量 |
| 价值 | "想看更多？"（空头）| 完整报告链接（已交付——give-first）|
| CTA | 软（一行回复）| "No pressure... report is yours"（零压力+已给价值）|
| 署名 | hello@ | hello@ + "find the customers who are already looking for you"（slogan）|
| 痛点连接 | 一句泛化 | 每帖分数 + "maps exactly to your positioning" 专属连接 |
| 能力介绍 | 第一段冗长 | 一句带过（"I run..."）+ 报告自证 |

## 待确认/待办

```
⚠️ 报告页: Truebase/Netcore 的公开报告链接尚未生成——
   SchedPilot 模式 = 邮件 + blog 报告页（需求文 169/79 信号）
   → 需 gen_blog 生成 2 个报告页（Truebase/Netcore）——先于发送
⚠️ 死链帖 (#1/#2/#4/#5 已删): v3 引用仍含已删帖 URL —— 与六-b 冲突
   → 选项 A: 只引存活帖 #3/#6 + 其余写"多帖"不写 URL（cognlay 模式化）
   → 选项 B: 引用已删帖 + Wayback 存档 URL（VPS 补查）
   → 选项 C: 只引存活帖 + 报告内不引死链（报告用"分数+话题"非 URL）
   ⚠️ 推荐 C（报告模式化——cognlay + 六-b 双满足）
⚠️ 署名: hello@vibedollar.net 定稿？是否加人名（SchedPilot 用了 [Name]）
⚠️ "169/79 候选"口径: 与 lead_pool 实际数核对（Truebase 169/Netcore 79 是候选数）
```

*修订: v1 需求报告 → v2 补能力/痛点/dogfooding → v3 研究驱动（SchedPilot 验证版 +
give-first 报告载体 + cognlay 模式化边界）。*
