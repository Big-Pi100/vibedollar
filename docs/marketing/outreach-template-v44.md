# 敲门砖邮件模板 v4.4（唯一权威——2026-08-30 固化）

> **状态**: 唯一模板（2026-08-30 用户定调"确保以后不会搞错"）
> 适用范围: 所有敲门砖邮件（W3/W4 及以后）——**禁止使用任何旧结构**
> 来源: W2 定稿（2026-08-29 研究驱动——2 子代理 + cognlay/hunter/saleshandy 研究 + SchedPilot 复盘）
> 已用实例: W2 Netcore（2026-08-29 已发——delight@netcorecloud.com）
> 收件/署名: hello@vibedollar.net（Resend）
> 红线: 全个性化 + 真实需求证据 + 非推销 + ≤5/周 + 披露（归句1 "public Reddit threads"）

---

## 模板骨架 v4.4（4T 四句结构 + 可核验证据 + 身份交代）

```
Subject: {≤6 词——买家公开需求钩子}

Hi {Company} team,

{句1 = Reddit 证据开场（不提"我"）+ 披露（4T）:
   "{买家群体} are openly asking about {需求} on public Reddit
    threads — {痛点/信号}"——"public Reddit threads" 承担披露}

{具体证据 2 条（可核验——无 URL——1-3 条为宜, 不超 3）:
   - u/{author}, r/{subreddit} — "{post title}"
   - u/{author}, r/{subreddit} — "{post title}"  (第二条取直接求购信号)}

{句2 = 身份交代 + 价值（证据之后, 非开头——4T）:
   "We run vibedollar, a Reddit demand-discovery service. The leads
    it surfaces are real people describing the problem you solve —
    usable for customer interviews, finding first customers, and
    content."
   （价值型——三用法——不再讲"怎么找"原理——用户定调:
    "介绍我们的价值而非原理"; 披露由句1 承担）}

{句3 = 相关性 1 句: 这正是你们产品做的事}

{句4 = 软 CTA + 低压力出口:
   "Want the recent threads from the last 30 days? Happy to send them
    over, no cost. Not relevant, just say so, no need to reply."}

Best,
hello@vibedollar.net
vibedollar | find the customers who are already looking for you
```

---

## 模板规则（研究验证 + 用户定调——全部强制）

| # | 规则 | 说明 |
|---|---|---|
| 1 | **≤100 词**（50-125 甜点；90-95 词实例） | 短——回复率 |
| 2 | **句1 证据开场不提"我"** | 回复率第一预测变量（"We monitor..." 开头 = 违规） |
| 3 | **句2 身份交代 + 价值** | "We run vibedollar..." + **三用法（customer interviews / finding first customers / content）**——"介绍我们的价值而非原理"（用户定调 08-30——不再讲"怎么找"原理） |
| 4 | **证据 = 作者+标题+版块**（可核验） | **无 URL**（避投递风险+死链）——u/{author}, r/{subreddit} — "{title}" |
| 5 | **披露归句1 承担** | 句1 的 "public Reddit threads" 承担披露（合规+可信）——句2 专注价值不背披露 |
| 6 | Subject ≤6 词 + 帖内容钩子 | 买家公开需求钩子 |
| 7 | 软 CTA + 低压力出口 | "no cost / no need to reply" |
| 8 | 署名 + 品牌行 | hello@vibedollar.net + "vibedollar \| find the customers..." |
| 9 | 英文 | 收件人海外团队（W2 教训: 中文草稿是错的） |

---

## ❌ 废弃结构清单（禁止——旧模板残留）

```
① 句1 提"我"（"We passively monitor..." / "我们在持续监控..."）
② 证据带 URL（https://www.reddit.com/...——投递风险 + 死链）
③ 无身份交代句（不介绍 vibedollar = 违规——用户定调）
④ 无品牌行签名
⑤ 披露独立成段（"public-post records only; contact via..."——主语
   不清 + 应融入句1）
⑥ 中文草稿（收件人海外——必须英文）
⑦ 句2 讲"怎么找"原理（"We track public discussions to find people
   actively looking for products like yours"——用户定调 08-30:
   "介绍价值而非原理"——句2 必须价值型三用法）
```

---

## 写作流程（W3/W4 及以后——每封必经）

```
1. 选材: 订阅候选（词表聚焦后）→ 领候选 → agent 判真需求（是否该
   产品潜在客户——非 vibe_leads score——交还=赞数）
2. 抽验（写作前——2026-08-30 用户定调"先抽验再写——死链白写"）:
   候选帖 → post_store 采集记录确认（作者/版块/标题）+ 当前存活
   确认（浏览器/可用通道——被删的换下一条候选）→ 只留存活的
3. 取证: 存活帖的作者+标题+版块（post_store——无 URL）
4. 套 v4.4 骨架（4T——句1 不提我+披露 + 句2 身份+价值 + 相关 + 软 CTA + 品牌行）
5. 检查: 对照规则表 9 项 + 废弃结构清单（逐条过）
6. 用户审文案 → outreach_mail.py 发送
   （发送前无需再抽验——刚取证确认过——除非隔天发送再复核）
```

---

*2026-08-30 固化背景: W3 Kommodo 草稿初版误用旧结构（提我/带 URL/无
身份句）——用户指出"模板不是旧的吗"——确立 v4.4 为唯一模板——独立
文档 + 引用 + 废弃清单三重固化。
2026-08-30 规则更新（d8387be/1d54282 同步）: 句2 改为**价值型三用法**
（customer interviews / finding first customers / content——SKILL 口径
一致——"介绍价值而非原理"）——披露由句1 "public Reddit threads" 承担。
W2 实例: docs/marketing/outreach-w2-draft-20260829.md（已按新规则定稿）。*
