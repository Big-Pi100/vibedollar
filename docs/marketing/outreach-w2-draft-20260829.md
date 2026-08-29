# W2 敲门砖邮件草稿（2026-08-29——恢复邮件链路）

> 状态: 人工浏览器抽验完成——6 条仅 2 条存活（#3/#6），4 条被删
> 证据修正: 邮件仅引用存活帖 + 需求模式泛化（不引死链——404 损伤可信度）
> 红线: 全个性化 + 真实需求证据（存活帖）+ 非推销 + ≤5/周
> 收件人: Truebase (inquire@truebase.com) / Netcore Cloud (delight@netcorecloud.com)
> 发送前: 用户审文案 → outreach_mail.py（Resend）

---

## 邮件 1: Truebase（169 候选——sales intelligence / 销售线索）

**Subject**: 在 Reddit 上看到「找销售线索」的真实需求——也许对 Truebase 有用

```
Hi Truebase team,

我们在持续监控 Reddit 上的 B2B 销售话题（无打扰的公开数据观察——
仅使用公开可见的帖子记录，联系方式来自你们官网的公开渠道），
最近注意到一个反复出现的需求模式：

- 小公司想要 Zoominfo 的替代方案——只要联系数据，不要企业级定价
  （r/digital_marketing 等多版块多次出现）
- "What's the cheapest way to scrape leads (emails/contacts) for B2B outreach?"
  —— r/GrowthHacking，原文公开可查:
  https://www.reddit.com/r/GrowthHacking/comments/1ns65fr/

这类需求在多个帖子里重复出现（不同表述、同一痛点）——
"怎么找到正在找我们的人"是销售团队的普遍问题。

也许 Truebase 已经覆盖了这个场景——如果你们在做（或者不做）
这块，都欢迎简单回一句。如果这个观察对你们有价值，
我们可以分享更多这类需求的原始数据（公开帖链接）。

Best,
[署名]
```

---

## 邮件 2: Netcore Cloud（79 候选——email 基础设施/邮件营销）

**Subject**: 观察到「邮件触达/挽留」在 Reddit 上的真实讨论——Netcore 相关需求

```
Hi Netcore team,

同样在 Reddit 的邮件/电商营销话题里（无打扰的公开数据观察——
仅使用公开可见的帖子记录，联系方式来自你们官网的公开渠道），
我们注意到一个高频讨论：

- 弃单挽留时机、邮件序列+SMS 组合失效——电商邮件痛点反复出现
  （r/ecommercemarketing / r/ecommerce）
- "What's actually working for automated email flows right now"
  —— r/Emailmarketing，原文公开可查:
  https://www.reddit.com/r/Emailmarketing/comments/1w04hkm/

这类痛点讨论持续出现——与 Netcore 的邮件能力领域直接相关。

如果你们想看看这些原始讨论（公开链接——无成本），
我可以整理一份给你。也欢迎直接聊——对我们来说这是
观察客户需求的日常，对你们可能是市场洞察。

Best,
[署名]
```

---

## 发送前检查（六-b 抽验 + 红线）

```
✅ 帖 URL 公开可查（仅引用人工确认存活的 #3/#6）
✅ 证据真实（lead_pool 采集时帖真实——agent 评分 strong）
✅ 无真实用户数据 / 无方法论泄露 / 全个性化
✅ 已删帖不引用（4 条死链已从草稿移除——见抽验记录）
✅ 数据来源披露（正文注明: 公开帖记录 + 官网公开联系方式——合规定调 2026-08-29）
⚠️ 署名/落款待定（用户确认）
```

---

## 抽验记录（2026-08-29 六-b 流程）

```
✅ ① URL 结构合法（/comments/{id}/{slug}/——自动化）
✅ ② post_store 采集记录存在（6 条全有——采集时帖真实——created_utc
   1786xxx ≈ 2026-08）
✅ ③ 内容与产品相关（agent 评分 strong 90+——需求表达明确）
⚠️ ⑤ curl 层验证不可行（Reddit 全面反爬 403——www/old/.json/jina 全挡）
✅ ⑥ 人工浏览器最终确认（用户 2026-08-29 打开 6 条 URL）:
   [存活] 3. r/GrowthHacking/1ns65fr ✅   6. r/Emailmarketing/1w04hkm ✅
   [已删] 1. r/digital_marketing/1vpollz ❌   2. r/AskMarketing/1vyw3pt ❌
          4. r/ecommercemarketing/1vnc0ce ❌  5. r/ecommerce/1vt29z8 ❌
   → 存活率 2/6 — 采集(08)到发送(08-29)窗口内 4 条被删
```

### 关键教训（数据底座质量信号——需落执行日志）

```
📌 Reddit 帖存活率 = 采集质量盲区: 采集时真实 ≠ 发送时仍在
   - 删除集中在特定版块: digital_marketing/AskMarketing/ecommercemarketing/
     ecommerce 全灭 vs GrowthHacking/Emailmarketing 存活 → 版块删帖率差异
   - 对策: ① 邮件引用前人工抽验（六-b 已立）② 优先引用高存活版块
     ③ 候选池为邮件引用备 >2 条存活帖（冗余）④ 发送前 24h 内再验
📌 本机/网络受限时 Wayback 不可查（archive.org 超时）——VPS 可补查存档
   作为死链兜底（收件人可看快照）——本次 4 条已删帖 VPS 待补查
```

---

*备注: 邮件框架符合敲门砖逻辑（真实需求证据 → 轻量价值 → 软 CTA）——
证据已收敛为存活帖（Truebase #3 + Netcore #6——人工确认）。*
