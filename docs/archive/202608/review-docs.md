# vibedollar 公开文档与产品行为一致性审查报告

> 审查人：review-docs ｜ 日期：2026-08-13 ｜ 范围：SKILL.md、README、site（pricing/account/index/llms/terms/privacy/upgrade-success）、docs/ 用户指南、GitHub 元数据
> 基准：`mcp_server.py`（L67 `COST_REDDIT_OVERQUOTA_PER_LEAD=0.05`、L68 `COST_AUX_CALL=0.05`、L85-113 `TIERS`、L624-799 两步注册）、`internal_api.py`（add_credit/welcome_credit 限次）、`payment/config.py`、`creem_payment/config.py`、`creem_payment/app.py`（/pay 代理）
> 原则：**只审查不修改**。

---

## 0. 总体结论

**不一致数量：严重（P0）4 项、中等（P1）4 项、轻微（P2）5 项；一致项 6 类。**

公开文档整体已向新计费口径（$0.05/条线索）、两步注册、Creem+微信支付、Welcome Credit 靠拢（SKILL.md、pricing Global tab、publish README 均正确），但存在三类突出问题：

1. **`docs/mcp-service-guide.md` 整体严重过时**（v1.2/2026-08-08，落后约 3 个产品版本），仍在教用户"注册即用 Free 档 3 线索/月、单步注册直接返回 key、超量 $0.05/次、Lemon Squeezy 接入中、联系服务方后台置档"——全是旧行为。
2. **计费单位口径不一致**：`pricing.html` 的 China tab 与 `account.html` 写"超出额度后**每次调用** $0.05"，与代码实际"**每条线索** $0.05"不符，且与同一页 Global tab（"each lead $0.05"）自相矛盾。
3. **"注册不送额度"与"Free 档 3 线索/月"两份公开文档互相矛盾**：SKILL.md 说注册不送额度，根 README 说注册即用 Free 档 3 线索，代码实际仍保留 free 档 3 线索/月。

GitHub 元数据（description/topics/homepage）已更新，无旧版 "Free 3 leads/mo" 残留，合格。

---

## 1. 不一致问题清单

### P0-1 ｜ docs/mcp-service-guide.md 整体过时（用户指南误导，最严重）

**位置**：`docs/mcp-service-guide.md`（版本头 L3 仍为 v1.2 / 2026-08-08）

| 行 | 文档（旧措辞） | 实际行为（代码） | 修复建议 |
|----|----------------|------------------|----------|
| L10 | "注册一个免费 API key（注册即用，Free 档 3 个潜在客户线索/月）" | 两步注册：`vibe_register` 只发验证码、`vibe_verify` 验证后才发 key（mcp_server L624-799）；free 档线索口径与 SKILL 冲突（见 P1-1） | 改为两步注册描述；免费档口径与 SKILL 对齐 |
| L24 | "`vibe_register` \| 新 API key（tier=free，注册即用）" | register 返回 `{ok,status:"pending"}`，**不发 key** | 改为"发 6 位验证码" |
| L27 / L88 / L120 / L165 / L204 / L239 / L242 / L245 | "超出 **$0.05/次**"（L203 还写 `$0.05/call`） | reddit 超量 **$0.05/条线索**（mcp_server L67/L1237-1247）；knowledge/cases 超量 $0.05/次（L68） | 统一为"$0.05/条线索（帖子+评论）；knowledge/cases 超量 $0.05/次" |
| L33 | "v1.2 定价落地：Free/Starter/Pro 三档配额" | 现为 Starter/Pro 订阅 + 钱包充值 + Welcome Credit | 更新版本说明 |
| L45-47 | 快速开始示例 `vibe_register(email) → {ok, api_key...}`（**单步注册直接返回 key 的错误示例**） | 两步：register→pending，verify→api_key（且邮件发 key） | 改为两步示例 |
| L152 / L160 / L237-239 | "Free 档每月 3 个线索…注册后花 $0.01（或 ¥0.01）解锁 $1 测试额度" | Welcome Credit：微信 ¥0.01→$1 额度 ✓；**Creem 现实付 $1.00**（creem_payment/config.py L37，Creem 最低价 $1），"花 $0.01" 对海外路径错误 | 改为"微信 ¥0.01 / 海外 $1.00，每人一次，得 $1 额度" |
| L160-162 | 定价表仍含 **Free $0 / 3 个/月**，且无钱包充值档 | 公开定价应为 Starter/Pro/Wallet Top-up（SKILL.md 口径） | 同步 SKILL.md 定价表 |
| L166 | "Free 档各 50 次/月" | 代码 free 档确为 50 次（mcp_server L89），但公开口径 SKILL 不再提 Free | 与 SKILL 口径统一 |
| L167 | "订阅档位开通：联系服务方在后台置档（**支付渠道接入中**）" | 支付已上线：Creem/微信自动置档（internal_api set_tier + webhook） | 改为自助支付开通 |
| §7 L175 | "SKILL（vibedollar-skill/SKILL.md）收费：**免费**" | 当前 SKILL.md 即付费产品文档（含定价/支付流程），非纯免费获客物 | 更新两栏定位 |
| §8 路线图 L189 | "支付接入：Lemon Squeezy（海外）/ 微信支付（国内）自动开通订阅"（标注规划中） | 已用 **Creem** + 微信上线 | 从路线图移除，改 Creem |
| §8 路线图 L191 | "远程部署 mcp.vibedollar.net（cloudflared 隧道）"（标注规划中） | 已上线 | 从路线图移除 |
| FAQ L252 | "支付渠道（Lemon Squeezy）接入中；当前联系服务方在后台置档" | 已 Creem/微信自动开通 | 更新 FAQ |
| L13 / L198 / L256 | "452+ 案例" | 实际 knowledge/cases 484 个 YAML、site/cases 488 页（见 P1-3） | 更新为实际数 |

### P0-2 ｜ site/pricing.html China tab 计费单位错误（与 Global tab 自相矛盾）

**位置**：`site/pricing.html` L155、L166、L181

- **实际**：`vibe_reddit` 超量按 **$0.05/条线索**（每个帖子/评论=1 线索）从钱包扣（mcp_server L67、L1237-1247）。
- **文档**：
  - China tab Welcome Credit 卡 L155："vibe_reddit 超量扣费：超出额度后**每次调用** $0.05"
  - China tab Wallet Top Up 卡 L166："vibe_reddit 超量扣费：超出额度后**每次调用** $0.05"
  - China note L181："vibe_reddit 超量：超出额度后**每次调用** $0.05 从钱包扣"
  - **同页 Global tab 却正确**：L93/L105 "each lead after your monthly quota: $0.05"、L119 "$0.05 per lead"。
- **修复建议**：China tab 三处"每次调用 $0.05"改为"每条线索 $0.05"（与 Global tab 一致）。

### P0-3 ｜ site/account.html 充值文案计费单位错误

**位置**：`site/account.html` L217

- **实际**：超量按线索计费（同上）。
- **文档**：`<p class="topup-sub">Wallet top-up — credit for vibe_reddit over-quota calls. **Each call** after your monthly lead quota: $0.05.` —— "Each call" 错误，且与定价页 Global tab（each lead）不一致。
- **修复建议**：改为 "Each lead after your monthly quota: $0.05"。

### P0-4 ｜ 根 README.md 多处过时

**位置**：`README.md`

| 行 | 文档 | 实际 | 修复建议 |
|----|------|------|----------|
| L18 | "MCP 服务（mcp.vibedollar.net 规划）…🟢 代码就绪，**待正式部署**" | 已部署（cloudflared 隧道 + Creem/微信支付） | 改"已上线" |
| L27 | "注册即用（Free 档 3 个潜在客户线索/月）" | 代码 free 档确保留 3 线索（见 P1-1），但与 SKILL.md"注册不送额度"冲突 | 与 SKILL 口径统一 |
| L33 / L39 | "超出额度后**每次调用** $0.05" | $0.05/条线索 | 改为"每条线索 $0.05" |
| L43 | "当前状态（2026-08-08）" | 已过 5 天且有大量变更 | 更新日期与状态 |
| L45 | "知识库：452 案例" | 484 个 YAML / 488 页 | 更新数量 |
| L19 | "SKILL（免费获客）" | 现 SKILL.md 即付费产品文档 | 更新定位描述 |

### P1-1 ｜ "注册不送额度"（SKILL）与 "Free 档 3 线索/月"（README/代码）公开口径冲突

**位置**：`vibedollar-skill/SKILL.md` L33/L124（publish 副本同）；`README.md` L27；`docs/mcp-service-guide.md` L10/L160

- **实际**：`mcp_server.py` L85-94 `TIERS["free"] = {leads_quota: 3, aux_quota: {knowledge:50, cases:50}}`；`vibe_verify` 建 tier=free、`credit_usd=0.0`（L769）；`docs/vibedollar-welcome-credit-design.md` L17 明确"Free tier 3 线索/月 保留不变（与钱包独立）"。
- **文档**：SKILL.md 说"注册不送额度，之后选择订阅或充值解锁"；根 README 说"注册即用（Free 档 3 个潜在客户线索/月）"。
- **判断**：两处公开文档**互相矛盾**；SKILL.md 的"注册不送额度"若指钱包额度（credit=0）则成立，若指线索额度则不成立（free 档确实给 3 线索）。代码侧 free 档仍存在。
- **修复建议**：二选一后全仓统一——(a) 若产品要取消免费线索，改代码 `TIERS["free"].leads_quota=0`，再同步所有文档；(b) 若保留免费 3 线索，SKILL.md 改为"注册送 Free 档 3 线索/月，不送钱包额度；之后订阅或充值解锁更多"。建议至少消除两份公开文档的矛盾。

### P1-2 ｜ 支付端点内部域名残留（内部设计文档，非公开物）

**位置**：`docs/vibedollar-web-selfservice-design.md` L54/L60/L238/L239/L364/L379 直接写 `pay.keyievolution.fun` 作为微信支付端点

- **实际**：最终实现为 `creem_payment/app.py` L141-188 的 `/pay/native`、`/pay/orders/{out_trade_no}` **代理**（隐藏国内网关），公网只暴露 `mcp.vibedollar.net`；SKILL.md/account.js 均无 keyievolution 泄漏 ✓。
- **判断**：公开文档（SKILL/README/pricing/account）**无泄漏，合格**；但设计文档仍引用内部域名，若该仓库对外可见属于残留。
- **修复建议**：更新该设计文档为代理口径，或移入 `docs/archive/`。

### P1-3 ｜ 案例库数量口径不一致（452 / 470+ / 483+ / 实际 484-488）

**位置**：`README.md` L45（452）；`docs/mcp-service-guide.md` L13/L198/L256（452+）；`vibedollar-skill/SKILL.md` L5/L16/L52 及 GitHub description（470+）；`site/index.html` L7/L83-84（483+）；`mcp_server.py` 注释 L875（452+）

- **实际**：`knowledge/cases/` 共 **484** 个 YAML；`site/cases/` 共 **488** 页（含生成的派生页）。
- **修复建议**：公开口径统一为实际数（如 "480+" 或 "484+"），根 README 与 service guide 的 452 明显过时。

### P1-4 ｜ llms.txt / terms.html 定价信息不完整或措辞不准确

**位置**：`site/llms.txt` L8；`site/terms.html` L44-45

- **实际**：定价含 Starter/Pro/Wallet Top-up（微信 ¥1-¥1000 / Creem $1-$200）/Welcome Credit；reddit 超量 $0.05/条线索，knowledge/cases 超量 $0.05/次。
- **文档**：
  - llms.txt L8 只列 "Starter $39/mo, Pro $79/mo, Welcome Credit $1 one-time"——缺 Wallet Top-up 与超量计费说明（AI 引用时信息不全）。
  - terms.html L44 "The Service offers a free tier..."（同 P1-1 免费档口径）；L45 "Usage beyond quota may be charged at the published **per-call** rate"——"per-call" 对 reddit 超量（按线索）不准确。
- **修复建议**：llms.txt 补 Wallet Top-up 与超量口径；terms 改为 "per-lead (for vibe_reddit) or per-call (for knowledge/cases) rate" 或笼统 "published over-quota rate"。

### P2-1 ｜ mcp_server.py 自身 docstring/instructions 仍写 "$0.05/次"（用户可见）

**位置**：`mcp_server.py` L13、L24、L126（**FastMCP `instructions` 会直接暴露给 MCP 客户端**）、L330、L1118、L1184

- **实际**：`COST_REDDIT_OVERQUOTA_PER_LEAD=0.05` 按线索计费。
- **判断**：属代码注释/指令文本，但 instructions 是产品对外文案，会误导 agent 对计费的认知。
- **修复建议**：L126 等改为"reddit 超量 $0.05/条线索；knowledge/cases 超量 $0.05/次"。

### P2-2 ｜ docs/vibedollar-marketing-plan.md 旧口径（内部营销文档）

**位置**：`docs/vibedollar-marketing-plan.md` L51/L68/L76/L87/L97/L102/L106/L139 仍宣传"免费 3 个线索""$0.05/次"

- **判断**：内部营销规划文档，与当前 SKILL 口径冲突；若仅内部参考可标注"旧版口径，待更新"。
- **修复建议**：标注已过时或同步新口径（免费档是否保留取决于 P1-1 决策）。

### P2-3 ｜ 内部设计文档中的旧措辞残留（topup/welcome-credit 设计文档）

**位置**：`docs/vibedollar-topup-design.md` L264/L279/L281/L288/L445 明确指示"措辞统一为『超出额度后每次调用 $0.05』"；`docs/vibedollar-product-decisions.md` L69/L83（$19/mo Starter、$0.05/次）

- **判断**：这些是 **P0-2/P0-3 错误措辞的根因**（pricing China tab 与 account.html 照抄了旧设计指令）。属历史设计文档，需标注已被 v1.5 取代。
- **修复建议**：在设计文档中追加"已被 v1.5 按线索计费取代"标注，防止后人再照抄。

### P2-4 ｜ GitHub 元数据（基本合格，一处可补）

**位置**：`api.github.com/repos/Big-Pi100/vibedollar-skill`

- **实际**：description = "…Paid plans: Starter $39/mo, Pro $79/mo, Welcome Credit $1."（**无旧版 Free 3 leads/mo 残留** ✓）；homepage = https://vibedollar.net ✓；topics = 12 个（agent/claude/cursor/indie-hacker/indie-saas/lead-generation/market-research/mcp/mcp-server/reddit/saas/skill）✓。
- **可补**：description 未提及 Wallet Top-up 与 $0.05/条线索超量计费；建议补 "Wallet top-up $1–$200 (WeChat ¥1–¥1000)"，与 SKILL/README 对齐。
- **版本同步**：`publish/vibedollar-skill` git 工作区干净，最新提交即"统一计费口径—vibe_reddit 超量改按线索 $0.05/条"，本地与远端一致 ✓。

### P2-5 ｜ site/index.html 与 upgrade-success.html（无实质问题）

- `site/index.html` 为 GEO 案例站首页，483+ 案例数与实际 484/488 基本一致（见 P1-3 数量口径）；无定价/计费表述，不涉及本次审查冲突。
- `upgrade-success.html` 的 plans 映射（$39/$79/$1.00/$1-$200）与定价一致 ✓。

---

## 2. 一致项（核对通过，无需修改）

1. **SKILL.md 双副本一致**：`vibedollar-skill/SKILL.md` 与 `publish/vibedollar-skill/SKILL.md` diff 完全一致 ✓（含 publish README 的 "$0.05 per lead" 英文口径 ✓）。
2. **定价金额与边界**：Starter $39/500、Pro $79/3000、微信 ¥1-¥1000（分白名单 100~100000 ✓）、Creem $1-$200（PWYW ✓）、CNY 汇率 7.2（$39→¥280.8 / $79→¥568.8 ✓）、Welcome Credit 微信 ¥0.01→$1 / Creem $1.00→$1 ✓、每人限一次（credit_type='welcome_credit' 幂等限次 ✓）——SKILL.md、pricing.html、account.js、payment/config.py、creem_payment/config.py、internal_api.py 六方一致。
3. **注册流程（两步）**：SKILL.md L33-38、publish README L12、pricing.html howto、account.html 4 步状态机、account.js 均正确描述"register 发码 → verify 拿 key + 邮件发 key" ✓；mailer.py 的 send_verification_code/send_api_key_email 佐证 ✓。
4. **支付端点**：公开文档与代码一致，全部走 `mcp.vibedollar.net`（/mcp、/creem/checkout、/pay/native、/pay/orders/{out_trade_no}），无 keyievolution 域名泄漏 ✓（cloudflared 隧道 + creem_payment 代理隐藏国内网关 ✓）。
5. **前端金额边界与快捷档**：account.js 校验 ¥1-¥1000 整数元、$1-$200 可小数、快捷档 ¥36/72/144/360/720、$5/10/20/50/100 与 pricing.html 一致 ✓；轮询 /pay/orders + "Check again" 逻辑与代码 ✓。
6. **GitHub 元数据**：description/topics/homepage 均已更新，无旧版 "Free 3 leads/mo" 残留 ✓（P2-4 仅建议补充 Wallet Top-up）。

---

## 3. 修复优先级建议（供 team-lead/QA 排期）

| 优先级 | 事项 | 涉及文件 |
|--------|------|----------|
| P0 | 重写/大改 `docs/mcp-service-guide.md`（两步注册、$0.05/条、Creem+微信、自助网页、去 Free/3 线索/Lemon Squeezy/后台置档旧措辞） | docs/mcp-service-guide.md |
| P0 | pricing.html China tab 与 account.html 计费单位改"每条线索 $0.05" | site/pricing.html、site/account.html |
| P0 | 根 README 过时项（待部署→已上线、$0.05/次→$0.05/条、452→实际数、日期） | README.md |
| P1 | 消除"注册不送额度" vs "Free 档 3 线索"矛盾（先定产品决策：保留或移除免费档） | SKILL.md、README.md、terms.html、mcp-service-guide.md |
| P1 | 案例数统一（452/470+/483+ → 实际 480+/484+） | README.md、SKILL.md、mcp-service-guide.md、index.html、GitHub description |
| P1 | llms.txt 补 Wallet Top-up/超量计费；terms.html "per-call" 措辞 | site/llms.txt、site/terms.html |
| P2 | mcp_server.py instructions/docstring "$0.05/次"（用户可见） | mcp_server.py |
| P2 | 内部设计文档标注旧口径（topup-design 的"每次调用 $0.05"指令是 P0 措辞根因） | docs/vibedollar-topup-design.md 等 |
| P2 | GitHub description 补 Wallet Top-up | GitHub repo settings |

---

## 4. 审查范围与依据

- 对读代码：`mcp_server.py`（计费/配额/注册/工具）、`internal_api.py`（set_tier/add_credit/welcome_credit 限次）、`payment/config.py` + `payment/app.py`（微信网关，真实域名隐藏）、`creem_payment/config.py` + `creem_payment/app.py`（/creem/checkout + /pay 代理）、`mailer.py`（两步邮件）、cloudflared 隧道规则。
- 对读文档：SKILL.md（双副本）、publish README、根 README、docs/mcp-service-guide.md、site/pricing.html / account.html / account.js / llms.txt / terms.html / privacy.html / upgrade-success.html / index.html、docs/ 关键设计文档、GitHub API 元数据（description/homepage/topics）。
- 未验证项（超出本文档范围）：线上 mcp.vibedollar.net 实际可访问性、Creem/微信真实回调链路（属 review-pay/review-sec 范围）。
