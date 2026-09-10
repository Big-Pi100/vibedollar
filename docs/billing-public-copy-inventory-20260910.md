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

### 批④ (本轮续做) — 全仓复扫发现的问题与处理

原清单只覆盖了 20+ 文件, 本轮对 `site/` + `publish/` + 根 `README.md` + `docs/` 做全量复扫,
又查出 7 项**清单外的对外错误**(F1–F7):

| 项 | 问题 | 处理 |
|---|---|---|
| F1 | **根 `README.md`**(公开仓库首页) 仍是旧叙事: "评分通过的才计费(按效果付费)"、"候选线索免费"、`vibe_leads` 成本"免费"、`free 档 30 条/月 demo`、`$39/$79` | 已改 claim 口径(§一/§二/§三 计费段、工具表成本列、状态段) |
| F2 | **`docs/mcp-service-guide.md`** v1.5 (2026-08-13) 整体过时: `vibe_reddit`/`vibe_knowledge`(均已不存在)、`$0.05/条`、`free 30 条/月`、`Starter $39/500 或 800`、`60/120 req/min` | **全文重写为 v3.0** (31 个工具按 `mcp_server.py` 签名核对; claim 计费 + 日上限 + 钱包 + 公平使用; 支付/评估/FAQ/取消/红线) |
| F3 | **`$1 Welcome Credit` 仍在对外文档宣传**, 但该入口 **2026-08-30 已取消**(`docs/cancel-welcome-credit-plan-20260830.md`; `payment/order_service.py` 拒 `tier=welcome_credit`; 站点三档卡已无此卡) | 已从 skill 仓库 `README.md`/`README.zh-CN.md`/`references/billing.zh-CN.md` 移除(含支付表与 `plan=` 枚举); 站点 `upgrade-success.html`/`js/account.js` 的价格映射**保留**(兼容存量 ¥0.01 订单回执), 但不再对外露出 |
| F4 | **限流数字错误**: 公开文档写 `30/60/120 req/min`, 代码实为 `_RATE_LIMIT={free:5,starter:10,pro:20}` / 60s(`mcp_server.py` L359-360) | 已改 `site/pricing.html`(4 处) + skill 仓库 `README.md`/`README.zh-CN.md`/`references/billing.md`/`billing.zh-CN.md` → 5/10/20 req/min |
| F5 | `docs/public-copy-redline-checklist.md`: "允许"项仍含"评分通过才计费/候选免费"; 定价示例 `Starter $39/800` | 已改(§1.5 行 + 新增 **§1.6 计费口径专项** 可公开/禁写/权威口径) |
| F6 | `docs/marketing/competitor-analysis-vibedollar-20260830.md`: "按相关线索付费=赛道唯一"叙事 + `$39/800/$0.05` | 已加顶部 banner + §〇/§一/§三/§四 相关段落按新口径改写(竞品价格与能力对比保留) |
| F7 | `site/js/app.js` 词优化 prompt 里 `rejected=... at claim` 措辞不准(拒绝发生在评分, 不是领取) | 已改 `at scoring` |

**历史文档处理原则**: `docs/` 下带日期的设计/评审/快照类文档(如 `vibedollar-feature-inventory.md`
(2026-08-14)、`v3.1-product-design.md`、`review-*.md`、`docs/archive/**`、`docs/marketing/old/**`)
**保持原样**——它们是当时状态的历史记录, 逐份改写会抹掉审计轨迹; 判断"当前口径"一律以
`docs/billing-spec-20260910.md` + 本清单 + `docs/mcp-service-guide.md`(v3.0) 为准。

### 批⑤ (commit `a02105e`) — 站点深扫(更严的措辞扫描)

前三批的扫描用的是"价格数字 + 旧名词"清单, 漏掉了**句式级**旧叙事。本轮改按句式扫
`site/**`, 又查出 11 个页面仍在对客户说"通过才计费":

| 面 | 旧文案 | 现文案 |
|---|---|---|
| 8 个 blog 页 + 对比页模板 | "Candidates are free; you pay only when a candidate passes your scoring"（两种措辞变体 + 2 处 JSON-LD FAQ + 2 处正文） | "A lead is billed when you first claim it; scoring it is free." |
| `account.html` | 标语 "free demo · 30 leads/mo · pay only when relevant" + 副标题 "you only pay when a lead is worth it"（含 zh/en i18n 两条） | claim 口径 |
| `about.html` | 页脚 "pay only when relevant"（中英各一） | "billed per lead you claim" |
| `pricing.html` | 首屏引语 "as long as it's per result" | "as long as I pay for the leads I take"（红线已禁 pay-per-outcome 措辞） |

> 注: `site/js/i18n.js` **已无任何页面加载**（`app-texts.js` 取代了它）——批③对它做的修改
> 实际不生效, 真正生效的是 `app-texts.js` + 各页 `data-i18n` + `lang.js`。
> 另: 批③④ 改了 JS, 已在 `app.html`/`account.html` 把 `?v=` 提升到 `20260910a`（nginx 对 /js/ 长缓存）。

### 部署现状 (关键 —— 文案"已提交"≠"已上线")

- 线上 `https://vibedollar.net/pricing.html` 经核实**仍是旧文案**（$39/800/30 条/$0.05/60-120 req/min）,
  即批①③④⑤ 全部只在仓库, **未部署**。
- 部署路径有两条, 需 owner 确认用哪条:
  1. **CI 自动部署**（`.github/workflows/deploy.yml`）: push 到 main 且改动含 `site/**` 或生成器 →
     重新生成 site → **rsync → /opt/vibedollar/site**（`--delete`）→ IndexNow。仓库是私有的,
     我无法从本机查看 Actions 运行状态(未认证 404); 线上仍是旧内容 = CI 未跑/失败/未启用。
     注意该流程会跑 `pipeline/geo_site_generator.py`, 它**存在 llms.txt 时跳过生成**(手工维护优先),
     否则用生成器文案(批④已修正其 $39/Welcome Credit 残留)。
  2. **手动**（`scripts/deploy_site.sh`）: 逐文件 scp + 部署前 tar 备份 + md5 双端校验 + 公网冒烟,
     是事故(`index-overwrite-incident`)后固化的路径。
- **支付改价状态**（先改支付、再部署站点, owner 已选定）:
  | 面 | 现状 | 谁能做 |
  |---|---|---|
  | 微信网关金额 (`payment/config.py` starter 39→19) | 代码已改+测试通过 (**未部署**) | 该文件跑在**国内 VPS** `/opt/vibedollar-pay`(服务 `vibedollar-pay`, 由境外 `creem_payment` 以 `/pay/*` 反代 `pay.keyievolution.fun`)。本机 SSH 到 `111.230.197.4` **Permission denied** → 需 owner 部署或提供访问 |
  | Creem 实际扣款 | 由 **Creem Dashboard 的 starter variant 定价**决定(代码只引用 `CREEM_VARIANT_STARTER_ID`) | owner 在 Dashboard 建/改 $19 variant → 更新境外 `/opt/vibedollar/creem_payment/.env` → 重启 `vibedollar-creem`(env+重启我可做) |
  | `internal_api.py` / `creem_payment/config.py` 定价常量 | 代码已改 (**未部署**) | 境外 VPS, 我有访问; 与 Creem env 更新同一窗口部署最干净(避免 `plan_price_usd` 记录与实收不一致) |


### 批⑥ (owner 指正"表述"后) — 句式级旧叙事的最后一轮清理

owner 指出定价页标题"为你真正领取的线索付费 / Pay for the leads you actually take"仍带旧味
→ 以此为线索做**全站句式普查**（中英两侧 + i18n 静态默认值 + 工作台文案），查出并修掉：

| 位置 | 旧 | 现 |
|---|---|---|
| `pricing.html` 标题（静态默认 + i18n 两条） | "Pay for the leads you actually take." / "为你真正领取的线索付费。" | "Pay per lead you claim." / "按领取的线索计费。" |
| **`about.html` `ab.whyc`** ⚠️ 与计费模型**直接矛盾** | "you only pay for leads that you judge relevant" / "只有你判定为相关的线索才付费。" | "a lead is billed when you claim it, and judging whether it is relevant costs nothing" / "线索在你领取时计费，判断它是否相关不花钱。" |
| **`app-texts.js` 工作台 3 处** ⚠️ 同样说"评分相关即计费" | `eng.autoHint` "相关 → 自动提交**并计费**进交付" · `eng.hint` "…**与计费绑定**…相关 → 自动提交**计费**" · `recycle.relHint` "相关线索自动提交**并计费**" | 全部改为"进交付 / 计费只在**领取**时发生，评分不花钱" |
| `index.html` / `account.html` `*.pt2` | "We monitor & score relevant posts" / "我们持续监控并**评分相关帖子**"（暗示服务端替你定相关） | "We monitor continuously and pre-score candidates" / "我们持续监控并给你参考评分" |
| "demo / 试用"口径（Free 是**正式档位** 1,000 条/月，不是试用） | pricing/index 页脚 "free demo · 1,000 leads/mo"、"免费试用"；llms.txt "1,000 leads/mo demo"；Free 卡 "For trying it out"、"先试用完整流程"；`about.cta`/`blog.cta`/博客正文 "Try it free / Try vibedollar free / 免费试用" | "Free 1,000 leads/mo · no card required"、"免费 1,000 条/月 · 无需绑卡"；llms "1,000 claimed leads/mo"；Free 卡 "1,000 leads/month — free forever"、"每月 1,000 条，永久免费"；CTA 统一 "Start free / 免费开始" |
| `app.html` JS 版本 | `app-texts.js?v=20260910a` | `?v=20260910b` |

**部署与核对**（2026-09-10 23:29–23:32）：
- 17 个文件经 `scripts/deploy_site.sh` 上线（备份 `site.bak_20260910_232937.tar.gz`，md5 17/17 一致，
  冒烟断言 `Pay per lead you claim` 通过）
- 线上逐项断言 10/10 OK（**中英两侧字符串都核**，含 i18n 字典里的中文）
- **21 个线上 URL 全站陈旧措辞扫描零命中**（含这次新增的 `judge relevant` / `并计费` / `评分通过` /
  `免费试用` / `free demo` / `actually take` 等模式）
- 另清理站点根目录两份无人引用的历史平铺副本 `/app.js`、`/app-texts.js`（`app.html` 只引用 `/js/…`；
  两份都在 `site.bak_20260910_231153.tar.gz` 里，可回滚）

> 附带发现并如实说明：`index.html`/`account.html` 的 `*.pt2` 与 `about.html` 的 `ab.whyc`
> 属于**上几批漏掉的面**（前几批只扫了"价格数字 + 旧名词"，没扫"句式"）；本次以 owner 的
> 指正为线索改为**句式级**扫描，才把它们捞出来。

### 批⑦ (2026-09-10 晚) — 人民币改为**定档** ¥99 / ¥399（不再按汇率换算）

owner 定调：微信档位金额不再按汇率折算，直接定档 **Starter ¥99 / Pro ¥399**。

| 面 | 旧 | 现 |
|---|---|---|
| `payment/config.py` | `price_cny = USD × 7.2 × 100` → ¥136.8 / ¥568.8 | 新增 `TIER_PRICES_CNY_CENTS = {starter:9900, pro:39900}`；`price_cny(tier)` 读定档；未定档 tier 直接 `ValueError`（不静默换算） |
| `payment/order_service.py` | 下单传汇率/定价表；充值入账用模块常量 `TOPUP_USD_PER_CNY_DIVISOR` | 下单改 `cfg.price_cny(tier)`；充值入账改用 `settings.topup_usd_per_cny_divisor`（随 `cny_per_usd` 联动，env 未设时 =720 行为不变） |
| `site/pricing.html` 中国 tab | 卡片 ¥136.8 / ¥568.8；底部"按固定汇率 7.2 换算（$19→¥136.8…）" | 卡片 **¥99 / ¥399**；底部改为"人民币为**定档价**（不随汇率浮动）"，并保留"充值按 7.2 折成钱包额度" |
| `site/js/account.js` | 声明了从未使用的 `CNY_PER_USD = 7.2` | 删除（保留一行注释说明档位价由网关定档） |
| `docs/mcp-service-guide.md` · skill `README(.zh-CN)` · `references/billing(.zh-CN)` | 中国渠道 ¥136.8/¥568.8 + "按固定汇率换算" | **¥99 / ¥399** + 定档说明 |
| `docs/billing-spec-20260910.md` | 只有美元价 | 加"附: 人民币定价=定档"段（权威口径） |
| `internal_api.py` / `scripts/ops/check_pay_prices.sh` | 注释/期望值 ¥136.8·13680 | 同步（期望值 9900 / 39900） |

**部署与验证**（2026-09-10 23:47–23:50）：
- 国内网关：备份 `config.py.bak_20260910_234755` + `order_service.py.bak_20260910_234755` → 覆盖 →
  `py_compile OK` → 断言 `price_cny('starter')=9900 / ('pro')=39900` + 未定档 tier 抛错 → 重启
  `vibedollar-pay` active → `/healthz` `{"ok":true}`
- **公网入口实测（不付款）**：starter `amount_cents=9900`、pro `39900`、topup `3600`（用户自填，未变）；
  库内 `orders` 三行与返回值一致
- 站点：`pricing.html` / `account.html` / `js/account.js` 上线（备份 `site.bak_20260910_234828.tar.gz`，
  md5 3/3 一致，冒烟断言含 `¥99`）；线上核对 `¥99`/`¥399`/`定档价`/`不随汇率浮动` present，
  `¥136.8`/`¥568.8`/`按固定汇率 7.2 换算` absent；`account.js` 常量声明已消失
- 测试：`payment/tests` **143 passed**（新增回归 `test_cny_price_ignores_exchange_rate`：汇率改成 3.0
  后档位金额仍 9900，而充值换算跟随汇率）

**遗留待 owner 决策**（只说了档位价，故未擅动）：
1. 充值 ¥→$ 仍是 7.2 → 中国用户超量单价 ¥36/千条 vs Starter 含的 ¥19.8/千条（贵 1.82 倍；美元侧是 1.32 倍）。
2. 中国 tab 的"超出按 $5 / $3.5 每千条"仍以美元计（钱包额度是美元）——是否显示等值人民币。

### 仍未闭环 (非文案)
- **微信网关改价**: 已完成两轮 —— ① `$39→$19` 折算 ¥136.8（批④/§6.1）；② 人民币**定档** ¥99/¥399
  （2026-09-10 晚, 见 runbook §7, 已部署验证）。
- **Creem 改价**: 需在 Creem Dashboard 把 starter variant 改成 $19/mo, 再更新境外
  `/opt/vibedollar/creem_payment/.env` 的 `CREEM_VARIANT_STARTER_ID` 并重启 `vibedollar-creem`。
- **站点部署**: `site/**` 批①③④⑤ 需部署到 `/opt/vibedollar/site` 才对用户生效
  (CI 自动部署或 `scripts/deploy_site.sh` 手动部署, 二者选一)。
- **海外/国内价格一致性**: 支付侧改完之前不要让站点先上 $19(页面与实收不一致)。



