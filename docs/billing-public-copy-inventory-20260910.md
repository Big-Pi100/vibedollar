# 对外计费口径调查清单 (2026-09-10)

> 目的: owner 要求"对外口径需要全面调查, 看看哪些对外文档涉及"。
> 新口径 = `docs/billing-spec-20260910.md` (按账号首次领取条目计费; starter $19/5,000;
> pro $79/30,000; 超出 $5/$3.5 每千条; 评分/查看/导出免费; 日上限顺延)。
> **注意: Starter 价格 $39 → $19 是降价** —— 除文案外, **支付平台(Creem/微信)侧价格也必须改**,
> 否则支付金额与页面不符。

## A. Skill 仓库 (`publish/vibedollar-skill/`, 公开发布, 客户 agent 直接读)

| # | 文件 | 旧口径内容 (需改) |
|---|---|---|
| A1 | `SKILL.md` | frontmatter description "Starter 39/mo, Pro 79/mo"; 工具表: `vibe_leads` "Billed only on pass"、`vibe_submit_score` "Billed on pass"; `vibe_balance` "quota remaining"; `vibe_sub_health` "commitment line (2 × quota ÷ 30)"; 决策循环 "delivered_month vs quota"(§交付目标驱动); 响应示例 `quota_used/quota_limit: 3000`; "Pay on pass" 条目; "Costs: candidates free; relevant verdicts count against quota" |
| A2 | `SKILL.zh-CN.md` | 同上 (中文): description、工具表"评分通过才计费"、`vibe_sub_health` 承诺日线、`vibe_submit_score`"通过才扣"、响应示例、费用说明 |
| A3 | `README.md` | "Business model: pay-per-outcome"、"Only relevant scores count (1 lead = 1 quota)"、`vibe_submit_score` "Billed only on pass"、**档位表** (Free 30/mo · Starter $39 800/mo · Pro $79 3000/mo · wallet $0.05/lead)、支付表 (Creem/微信 价格) |
| A4 | `README.zh-CN.md` | 同上 (中文): 按效果付费、档位表、钱包 $0.05/条、支付表 |
| A5 | `references/billing.md` | **专项计费参考**: 档位表 (30/800/3000 + $0.05/lead)、"Lead = one scored-relevant item"、"After quota: auto-deduct $0.05"、Free tier 描述、支付方式表 |
| A6 | `references/billing.zh-CN.md` | 同上 (中文) —— **客户问价时 agent 直接读这个文件** |
| A7 | `references/use-cases.md` / `use-cases.zh-CN.md` | 轻提 "delivered leads" 作为数据源 (口径可留, 需核对是否隐含"评分通过才计费") |
| A8 | `SKILL-DESIGN-GUIDE.md` | 内部设计指南; 多处 "delivered"/"承诺" 提法 (非对外, 但建议加注"计费已改为 claim 口径") |

## B. 网站 (`site/`, 客户直接可见)

| # | 文件 | 旧口径内容 (需改) |
|---|---|---|
| B1 | `pricing.html` | meta description / og:description / JSON-LD OfferCatalog (Free 30 + Starter $39 800 + Pro $79 3000); 首屏 "free demo · 30 leads/mo"; 卡片 "30 delivered leads / month"; `$39/mo` 与 `$79/mo` 卡; **价格与计量单位全表** |
| B2 | `index.html` | 首屏 "free demo · 30 leads/mo · pay only when relevant"; 价格卡 "800 leads/month" / Pro; 钱包卡 "Pay-as-you-go credit for over-quota calls"; FAQ 相关答案 |
| B3 | `llms.txt` | Pricing 行 (free 30 / Starter $39 800 / Pro $79 3,000 / Wallet $1–200); "only `relevant` verdicts are billed (1 lead = 1 quota)"; `vibe_balance` quota 描述; Billing 段 (800/3000 + $0.05/lead) |
| B4 | `account.html` + `js/account.js` | "Monthly quota" 表 (Tool/Used/Limit/Resets); free-hint 文案 "Free tier is yours at signup: 30 delivered leads / month demo" |
| B5 | `js/i18n.js` | `quota.out` "本月配额已用完 — 超额按 $0.05/条 从钱包扣费"; `quota.demo` "免费体验：30 线索 / 月"; `top.quota` 等标签 |
| B6 | `js/app-texts.js` | `eng.partialFail` (quota/wallet 拒绝原因); `health.desc` / `health.note` "承诺日线 = 2 × (配额 ÷ 30)"; 交付区文案 |
| B7 | `js/app.js` | 顶部配额/交付显示 (`quota` block + `delivered_month`); 评分注释 "(计费)"; 词优化 prompt 里的 delivered 口径; health 渲染 |
| B8 | `app.html` | `#healthDesc` "Delivery commitment vs actual output — renews with the quota day" |
| B9 | `about.html` | 定价列表: Starter $39/mo 800 leads · Pro $79/mo 3,000 leads · Wallet $1–$200 "over-quota at $0.05/lead" (中英双语 i18n 内嵌) |
| B10 | `terms.html` | §3 "Pricing, Quotas & Billing": "Usage within your tier quota is included…; usage beyond quota may be charged at the published per-call rate, deducted from wallet"; §"bypass quotas" 条款 |
| B11 | `upgrade-success.html` | 支付成功页档位价格: `starter: {price: '$39/mo'}` / `pro: {price: '$79/mo'}` |

## C. 仓库文档 (可能被镜像/对外引用)

| # | 文件 | 问题 |
|---|---|---|
| C1 | `docs/mcp-service-guide.md` | **仍是 v1.5 口径**: `vibe_reddit` 超量 `$0.05/条线索`、Starter $39/500 线索 (与代码 800 也不一致) —— 需整体重写或标注废弃 |
| C2 | `docs/public-copy-redline-checklist.md` | 公开文案红线 (允许/禁止公开的机制清单) —— 需按新计费更新"可公开"项 (如"按首次领取计费""档位与单价") |
| C3 | `docs/copy-optimization-todo.md` | 文案待办 (前 100 客户 playbook 等) —— 非计费, 顺手核对 |
| C4 | `docs/marketing/*` (竞品/定价分析等) | 内部分析, 含"按相关线索付费=赛道唯一"叙事 —— 新模型后该叙事失效, 需更新 (影响对外定位文档) |

## D. 改写要点对照 (旧 → 新)

| 维度 | 旧 | 新 |
|---|---|---|
| 计费单位 | 评分通过(relevant)的线索 | **首次领取的候选条目** (服务端可核验) |
| 免费 | 候选免费, relevant 才计费 | 候选**领取即计费**; 评分/重复查看/导出**免费** |
| Free | 30 delivered/mo | **1,000 条/月 + 1,000 条/日** (可当天用尽) |
| Starter | **$39**/mo, 800/mo | **$19**/mo, 含 5,000/月, 超出 **$5/千条**, 1,000 条/日 |
| Pro | $79/mo, 3000/mo | **$79**/mo, 含 30,000/月, 超出 **$3.5/千条**, 3,000 条/日 |
| 超额 | $0.05/条 (钱包) | $5 / $3.5 **每千条** (钱包); free 无超额(用尽即停) |
| 日上限 | 无 | 有, 超出**顺延次日不丢货** |
| 公平使用 | 无 | 入库上限 (free 5k / starter 25k / pro 50k 条/日, 条款级, 不计费) |
| 新增口径 | — | **交付评估** (`vibe_sub_health.assessment`: 条目口径供给 vs 领取额度 + 归因) |
| 支付平台 | Starter $39 (Creem/微信) | **Starter $19** —— 需在 Creem 与微信侧同步改价 |

## E0. 调查补充 (2026-09-10 批③发现的遗漏项)

| # | 文件 | 说明 |
|---|---|---|
| B12 | `site/account.html` 三档 plan-card + `js/account.js` `PLANS` | **原清单 B4 只列了额度表与 free-hint, 漏了硬编码价格卡**: free "30 delivered leads/mo demo"、starter `$39` "800 leads/mo"、pro "3,000 leads/mo"; `account.js` `PLANS.starter.price='$39/mo'`; 钱包文案 "over-quota lead delivery … $0.05/lead" |
| B13 | `site/blog/reddit-customer-discovery-tools/index.template.html` + `index.html` + `data/competitor-tools.json` | 对比页 vibedollar 行价 `$39/mo` 来自 **JSON 数据源** (`data/competitor-tools.json`), 正文/CTA 的 "$39/mo … pay only for leads you score as relevant" 在**模板**里; `index.html` 由 `scripts/gen_competitor_page.py` 生成 —— 改模板后必须重跑生成器 (OpinionDeck 的 $39 是竞品价, **不动**) |
| B14 | `site/js/app.js` health 汇总迷你额度格 (L~2445) | 与侧栏同源旧 `b.quota`, 一并改 `claim_quota` |

## E. 建议改写顺序

1. **B1/B2/B3/B9/B11** (定价与首页/llms/关于/支付成功页) —— 客单价与单位最敏感;
2. **A1–A6** (skill 仓库) —— 客户 agent 的行为依据 (计费点、决策循环、示例);
3. **B4–B8** (工作台 UI/i18n/health 文案);
4. **B10 terms** + **C1 mcp-service-guide** + **C2 redline**;
5. **C4 营销叙事** (定位从"按效果付费"改为"按监控面 + 领取量");
6. **支付平台改价** (Creem/微信: Starter $19) —— 与 1 同步发布, 否则金额不一致。

## F. 进度记录

### 批① (commit `f86dc8a`) — 定价面
`pricing.html`(全文重写, EN+CN 卡 + JSON-LD)、`index.html`(meta/og/twitter/JSON-LD/hero/卡/FAQ)、
`about.html`(+i18n)、`upgrade-success.html`、`llms.txt`、`terms.html` §3 → **B1/B2/B3/B9/B11/B10 完成**。

### 批② (skill 仓库 `2d86d3b` + 父仓 submodule bump `edbcb16`) — 客户 agent 口径
`SKILL.md`(全量对齐)、`README.md`、`README.zh-CN.md`、`references/billing.md`、
`references/billing.zh-CN.md`(两份全量重写) → **A1/A3/A4/A5/A6 完成**;
`SKILL.zh-CN.md` **部分完成**(description、`vibe_leads`/`vibe_submit_score` 行、费用注、
goal check/perceive 段已改; `vibe_sub_health` 行 / 健康语义表 / 示例与规则块 / pending 段 /
脚本费用行 / `vibe_balance` 指引 **待改**) → **A2 未完成**。

### 批③ (commit `77707d9`) — 工作台/账户/条款/对比页
`js/app.js`(侧栏 `claim_quota` 月+日、health 汇总同口径、注释去"计费")、`js/app-texts.js`
(`top.quota`→"本月领取" + 新增 `top.daily`)、`js/i18n.js`(`quota.demo`/`quota.out`)、
`js/account.js`(free-hint + 额度表 + Starter `$19`)、`site/account.html`(三档卡/钱包文案/
"claim allowance")、`site/app.html`(`#healthDesc`)、`terms.html`§3、对比页(JSON+模板+重生成)
→ **B4/B5/B6/B7/B8/B10/B12/B13/B14 完成**。

### 剩余
- **A2** `SKILL.zh-CN.md` 余下段落; **A7** `references/use-cases*.md` 口径核对;
  **A8** `SKILL-DESIGN-GUIDE.md` 加注。
- **C1** `docs/mcp-service-guide.md`(仍是 v1.5 `$0.05/条` + Starter 500);
  **C2** `docs/public-copy-redline-checklist.md`; **C4** `docs/marketing/*` 叙事。
- **支付平台改价** (Creem + 微信 Starter $39 → $19 / ¥136.8) —— 非文案动作, 需 owner 执行或提供流程。
- 小项: `site/js/app.js` 词优化 prompt 里 delivered 口径措辞复核。

