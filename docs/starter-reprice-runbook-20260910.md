# Starter 改价 Runbook（$39 → $19 / ¥136.8，2026-09-10）

> ⚠️ **2026-09-10 晚追加**: owner 定调人民币**不再按汇率换算**, 改为**定档 ¥99（Starter）/ ¥399（Pro）**。
> 本文 §1/§6.1 里"¥136.8 / 13680 分"是当时（当晚早些时候）的真实部署与验证记录, 已被 **§7 取代**;
> 现在的权威口径见 §7 + `payment/config.py` 的 `TIER_PRICES_CNY_CENTS`。

> 背景：owner 决定入门价 $19（含 5,000 条领取额度，超出 $5/千条）。
> 官网/对外文案已全部改为 $19（仓库，见 `docs/billing-public-copy-inventory-20260910.md`），
> **但线上站点与支付渠道仍是旧价** —— 必须先把支付侧改到 $19，再部署站点，
> 否则页面写 $19、实收更多。
> 另核实：Creem 实收一直是 **$39.99 / $79.99**（站点写 $39/$79），本次一并对齐为 **$19.00 / $79.00**。
>
> 代码侧已改并测试通过（commit `9e133ab`）：`payment/config.py`、`internal_api.py`、
> `creem_payment/config.py`、`pipeline/geo_site_generator.py`。
> 测试：`payment/tests` 142 passed · `creem_payment/tests` 148 passed · `tests/test_internal_api.py` 41 passed。

---

## 0. 三个面分别归谁管（先看清结构）

| 面 | 真实金额来源 | 运行位置 | 本次需做 |
|---|---|---|---|
| **微信支付（国内）** | `payment/config.py` → `TIER_PRICES["starter"]` × `CNY_PER_USD(7.2)` = **¥136.8** | 国内 VPS `111.230.197.4`：`/opt/vibedollar-pay`，服务 `vibedollar-pay` | 部署该文件 + 重启服务 |
| **Creem（海外卡）** | **Creem Dashboard 上该产品的定价**（代码只引用 `CREEM_VARIANT_STARTER_ID`，不决定金额） | Creem Dashboard（产品 `prod_3catlYPg3oRQ17EOVsoMHw`） | **直接改原产品价 + 描述**（无需新建、无需改 .env、无需重启） |
| **价格记录/校验常量** | `internal_api.py`（写 `subscriptions.plan_price_usd`）、`creem_payment/config.py`（网关校验/展示） | 境外 VPS `43.160.214.151`：`/opt/vibedollar/internal_api.py`、`/opt/vibedollar/creem_payment/` | 部署这两个文件（与 Creem `.env` 更新同窗口） |

> 入口链路（防混淆）：官网 `account.html` → `POST https://mcp.vibedollar.net/pay/native` →
> 境外 `creem_payment` 服务(8780) **反代**到 `WECHAT_PAY_BASE_URL=https://pay.keyievolution.fun`
> → 国内 `vibedollar-pay`(8100) → 微信。所以**金额由国内网关决定**。

---

## 1. 微信支付（国内 VPS）

### 1.1 部署（需要国内机 SSH 权限）

```bash
# ① 备份现有配置（可回滚）
ssh <国内VPS> "sudo cp /opt/vibedollar-pay/config.py /opt/vibedollar-pay/config.py.bak_$(date +%Y%m%d_%H%M%S)"

# ② 上传新 config.py（本地仓库根目录执行）
scp payment/config.py <国内VPS>:/tmp/config.py
ssh <国内VPS> "sudo cp /tmp/config.py /opt/vibedollar-pay/config.py && sudo chown <user>:<user> /opt/vibedollar-pay/config.py"

# ③ 验证换算 + 重启
ssh <国内VPS> "/opt/vibedollar-pay/venv/bin/python -c \"import sys; sys.path.insert(0,'/opt/vibedollar-pay'); from config import price_cny; print('starter cents =', price_cny('starter'))\""
#   期望输出: starter cents = 13680   （= ¥136.8）
ssh <国内VPS> "sudo systemctl restart vibedollar-pay && sleep 2 && systemctl is-active vibedollar-pay"
```

### 1.2 冒烟（公网口径，不需要真付款）

```bash
curl -s -X POST https://mcp.vibedollar.net/pay/native \
  -H 'Content-Type: application/json' \
  -d '{"api_key":"<一个测试 key>","email":"<测试邮箱>","tier":"starter"}' | head -c 300
# 期望: {"ok":true,"code_url":"weixin://...","out_trade_no":"VD..."}  —— 不实际支付即可（不扫码）
# 金额核对: 生成的订单在微信侧应为 ¥136.8；也可查国内库 payments.db 的 amount_cents=13680
```

### 1.3 回滚

```bash
ssh <国内VPS> "sudo cp /opt/vibedollar-pay/config.py.bak_<TS> /opt/vibedollar-pay/config.py && sudo systemctl restart vibedollar-pay"
```

---

## 2. Creem（海外卡）—— 直接改原产品，不用新建 ✅

### 2.1 事实核对（2026-09-10 用 API 实地读取，只读）

| 产品 | id | 当前价格 | 描述现状 |
|---|---|---|---|
| Starter | `prod_3catlYPg3oRQ17EOVsoMHw` | **3999 = $39.99** | 含 "470+ case library"、"800 leads/month, full detail view, knowledge/cases search" —— 全部失效 |
| Pro | `prod_5G6rfLqcjaQjLp2p4hex21` | **7999 = $79.99** | 含 "3,000 leads/month"、"470+ case-study library"、"opportunity scanning" —— 全部失效 |
| Wallet Topup | `prod_34k6c7iTFIWhDY6qwZs2Ic` | 100 = $1（PWYW 最低额，用户自填 $1–$200） | 含 "vibe_reddit over-quota calls at $0.05 per call" —— 旧工具名+旧计价 |
| Welcome Credit | `prod_3MdxdeZPu0L3mMLoDxeZOn` | 100 | **产品已取消（2026-08-30 入口禁）**，描述还是乱码（`1.00∗∗paymentounlocka∗∗…`）→ 建议**归档** |

> ⚠️ 顺带查出的历史偏差：站点一直写 `$39/mo`，而 Creem 实收 **$39.99**；Pro 写 `$79`，实收 **$79.99**。
> 改价时正好一次对齐：Starter 设 **1900**（$19.00），Pro 建议一并设 **7900**（$79.00）——否则继续多收 0.99。

### 2.2 结论：**改原产品即可，不要新建**

Creem 官方 `PATCH /v1/products/{id}` 的说明原文：*"Only supplied fields change; **a price change mints a new default price**."*
→ 在原产品上改价，Creem 内部生成新的 default price，**产品 id 不变**，因此：

- `CREEM_VARIANT_STARTER_ID` **不用改**、`vibedollar-creem` **不用重启**、我们的 checkout 代码零改动；
- 历史交易仍引用旧价（对账轨迹保留，比"新建产品"更好）；
- 同一产品对象上还能顺手改 **description / name**（`UpdateProductRequestEntity` 支持 `name`/`description`/`price`）。

**老订阅用户不受影响**：product 改价只作用于**新结账**；已存在订阅的价格是逐订阅记录的
（Dashboard → 该订阅 → "Modify Subscription" 可单独改）。降价场景下这是好事——不必退款、不必通知。

### 2.3 Dashboard 操作（owner）

1. Creem Dashboard → **Products** → `Starter` → Edit：
   - **Price** 改为 **19.00 USD / month**（即 1900 cents）；
   - **Description** 换成下面 §2.4 的新文案；
   - Save。
2. 同页 → `Pro`：价格改 **79.00**（可选，见 §2.1 偏差说明）+ 换描述。
3. 同页 → `vibedollar Wallet Topup`：换描述（去掉 `vibe_reddit` / `$0.05 per call`）。
4. 同页 → `Welcome Credit` → **Archive**（入口早已禁用）。
5. 冒烟：`curl -s -X POST https://mcp.vibedollar.net/creem/checkout -H 'Content-Type: application/json'
   -d '{"api_key":"<测试key>","plan":"starter"}'` → 打开返回的 `url`，确认结账页显示 **$19.00/mo** 与新描述（不付款，关掉即可）。

> 也可以用 API 做（改价 + 改描述 + 归档一次完成）：
> ```bash
> curl -X PATCH https://api.creem.io/v1/products/prod_3catlYPg3oRQ17EOVsoMHw \
>   -H "x-api-key: $CREEM_API_KEY" -H 'Content-Type: application/json' \
>   -d '{"price":1900,"description":"<新描述>"}'
> curl -X DELETE https://api.creem.io/v1/products/prod_3MdxdeZPu0L3mMLoDxeZOn -H "x-api-key: $CREEM_API_KEY"
> ```
> **是否由 agent 代跑，等 owner 确认**（属改生产支付配置）。

### 2.4 新描述文案（可直接粘贴）

**Starter：**
```
Demand-discovery data for indie developers, delivered as a remote API over the Model Context Protocol (MCP). Describe your product once and vibedollar continuously collects candidate leads from public Reddit discussions — posts and comments with the author, the full text, a system reference score and the reason it matched. A lead is billed when you first claim it; scoring, re-reading and exporting are free. Starter includes 5,000 claimed leads per month (1,000/day), then $5 per 1,000 extra from wallet credit. BYOK — relevance judging runs on your own model.
```

**Pro：**
```
Everything in Starter, scaled up. 30,000 claimed leads per month (3,000/day) from public Reddit discussions — posts and comments with the author, the full text, a system reference score and the reason it matched — then $3.50 per 1,000 extra from wallet credit. A lead is billed when you first claim it; scoring, re-reading and exporting are free. Delivered as a remote API over the Model Context Protocol (MCP). BYOK — relevance judging runs on your own model.
```

**Wallet Topup：**
```
Top up your vibedollar wallet credit — used for leads claimed beyond your monthly allowance ($5 per 1,000 on Starter, $3.50 per 1,000 on Pro). Credit never expires. Choose any amount between $1 and $200 — pay what you want.
```

> 旧描述里"no LLM dependency"改成了 "relevance judging runs on your own model"：
> 前者容易被理解为"服务端不用 LLM"，而参考分是服务端产生的；改成只陈述客户侧事实（BYOK，判定用你自己的模型），不涉及内部实现。
>
> 文案红线（见 `docs/public-copy-redline-checklist.md`）：不再提案例库数量（470+/480+ 禁写）、
> 不再提 knowledge/cases 工具（已从 API 移除）、不再用 "over-quota per call / pay-per-outcome" 措辞。

---

## 3. 境外两个常量文件（agent 执行，与 §2 同窗口）

```bash
# 备份
ssh vibedollar "cp /opt/vibedollar/internal_api.py /opt/vibedollar/internal_api.py.bak_$(date +%Y%m%d_%H%M%S)"
ssh vibedollar "cp /opt/vibedollar/creem_payment/config.py /opt/vibedollar/creem_payment/config.py.bak_$(date +%Y%m%d_%H%M%S)"
# 上传（本地仓库根目录）
scp internal_api.py vibedollar:/tmp/internal_api.py
scp creem_payment/config.py vibedollar:/tmp/creem_config.py
ssh vibedollar "cp /tmp/internal_api.py /opt/vibedollar/internal_api.py && cp /tmp/creem_config.py /opt/vibedollar/creem_payment/config.py"
# 重启两服务 + 验证
ssh vibedollar "sudo systemctl restart internal_api vibedollar-creem && sleep 2 && systemctl is-active internal_api vibedollar-creem"
ssh vibedollar "/opt/vibedollar/venv/bin/python -c \"import sys; sys.path.insert(0,'/opt/vibedollar'); import internal_api; print('internal_api starter =', internal_api.TIER_PRICES['starter'])\""
# 期望: internal_api starter = 19.0
```

---

## 4. 全部改完后再部署站点（顺序不可颠倒）

```bash
# 逐文件部署（脚本内含: 部署前 tar 备份 + md5 双端校验 + 公网冒烟）
bash scripts/deploy_site.sh \
  "site/pricing.html:pricing.html" \
  "site/index.html:index.html" \
  "site/about.html:about.html" \
  "site/account.html:account.html" \
  "site/upgrade-success.html:upgrade-success.html" \
  "site/terms.html:terms.html" \
  "site/app.html:app.html" \
  "site/llms.txt:llms.txt" \
  "site/js/app.js:js/app.js" \
  "site/js/app-texts.js:js/app-texts.js" \
  "site/js/account.js:js/account.js" \
  "site/js/i18n.js:js/i18n.js" \
  "site/blog/index.html:blog/index.html" \
  "site/blog/b2b-leadgen-reddit-demand/index.html:blog/b2b-leadgen-reddit-demand/index.html" \
  "site/blog/hookle-reddit-demand/index.html:blog/hookle-reddit-demand/index.html" \
  "site/blog/how-to-find-your-first-customers-on-reddit/index.html:blog/how-to-find-your-first-customers-on-reddit/index.html" \
  "site/blog/posthive-reddit-demand/index.html:blog/posthive-reddit-demand/index.html" \
  "site/blog/reddit-customer-discovery-tools/index.html:blog/reddit-customer-discovery-tools/index.html" \
  "site/blog/schedpilot-reddit-demand/index.html:blog/schedpilot-reddit-demand/index.html" \
  "site/blog/social-media-scheduling-reddit-demand/index.html:blog/social-media-scheduling-reddit-demand/index.html" \
  "site/blog/socialcal-reddit-demand/index.html:blog/socialcal-reddit-demand/index.html"
```

> ⚠️ 仓库里 `.github/workflows/deploy.yml` 也会在 push `site/**` 时自动 rsync 整站
> （`--delete`）。**若该 workflow 处于启用状态**，上述手动部署会被 CI 覆盖/重复；
> 请确认：要么关掉该 workflow 由手动部署，要么依赖 CI（CI 会先跑
> `pipeline/geo_site_generator.py` 重新生成 cases/sitemap；它**存在 `site/llms.txt` 时跳过生成**，
> 手工版优先）。
>
> Windows 上跑该脚本（本机没有 Linux shell，用 Git Bash；它复用 `C:\Users\Lenovo\.ssh\config`
> 里的 `vibedollar` 别名）：
> ```bash
> "D:\Program Files\Git\bin\bash.exe" -lc 'cd /e/vibedollar && bash scripts/deploy_site.sh "site/pricing.html:pricing.html" ...'
> ```

部署后核对（公网）：

```bash
curl -s https://vibedollar.net/pricing.html?v=after | grep -oE '\$(19|39|79)[^<]*' | head
curl -s https://vibedollar.net/pricing.html?v=after | grep -c 'claimed leads'   # 应 > 0
```

## 5. 验收清单

- [ ] 微信下单金额 = ¥136.8（`amount_cents=13680`）
- [ ] Creem 结账页显示 $19.00/mo
- [ ] `vibe_balance()` 的 `claim_quota` 不变（计费口径与价格无关，价格只影响支付）
- [ ] 线上 pricing/index/about/account/terms/blog 全部呈现 $19 + claim 口径
- [ ] `terms.html` §3 计费条款与 `docs/billing-spec-20260910.md` 一致

---

## 6. 执行记录

### 6.1 微信侧 —— ✅ 已部署并验证（2026-09-10 23:01–23:03）

| 项 | 值 |
|---|---|
| 目标机 | 国内 VPS `111.230.197.4`（`ubuntu@`，本机用 `~/.ssh/coevo_key` 登录） |
| 服务 | `vibedollar-pay`（`/opt/vibedollar-pay/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8100`） |
| 文件 | `/opt/vibedollar-pay/payment/config.py`（该机 `payment/` 包 = 仓库 `payment/`） |
| 备份 | `/opt/vibedollar-pay/payment/config.py.bak_20260910_230146`（原文件 6120B, starter 39.0） |
| 部署前漂移核对 | 该包 `app.py / order_service.py / models.py / db.py / wechat_pay.py / internal_client.py` 与仓库**逐字节一致**；只有 `config.py` 落后（多一个无人引用的 `WELCOME_CREDIT_AMOUNT_CENTS`），本次一并拉齐 |
| 部署后计算 | `rate=7.2 → price_cny('starter')=13680`、`price_cny('pro')=56880`（脚本内 assert 通过） |
| 服务 | `systemctl restart vibedollar-pay` → `active`；`http://127.0.0.1:8100/healthz` → `{"ok":true}` |
| 公共入口实测 | `POST /pay/native tier=starter` → `{"ok":true,"amount_cents":13680,"code_url":"weixin://…"}`（连做两单均 13680） |
| 库内对账 | `orders` 表：`VD7d6785…`/`VDc7ce13…` = **13680 CNY**；对照 2026-08-30 旧单 `VD12587a…` = **28080** |
| Pro 未受影响 | `tier=pro` → `amount_cents=56880` |
| 停售档位 | `welcome_credit` → HTTP 400 `invalid tier` |
| 轮询路径 | `GET /pay/orders/<no>`（经境外反代）→ `{"ok":false,"status":"NOTPAY",…}` 正常 |
| 可复用脚本 | `scripts/ops/check_pay_prices.sh`（不付款, 直接核对入口金额 + 停售档位） |

> 说明：两笔 smoke 单为 `NOTPAY`，未付款、到期自动失效；用的 key 是
> `vibedollar_smoketest…`，便于与真实订单区分。

### 6.2 Creem 侧 —— ✅ 已由 owner 在 Dashboard 改完并只读核对（2026-09-10 23:09/23:14）

| 项 | 核对结果 |
|---|---|
| Starter `prod_3catlYPg3oRQ17EOVsoMHw` | **price = 1900（$19.00）** ✅ · `recurring / every-month` · status active · 描述 = 新文案 ✅ |
| Pro `prod_5G6rfLqcjaQjLp2p4hex21` | **price = 7900（$79.00）** ✅ · 描述 = 新文案 ✅ |
| Wallet Topup `prod_34k6c7iTFIWhDY6qwZs2Ic` | 描述已换（不再提 `vibe_reddit` / `$0.05 per call`）✅ |
| 结账链路 | `POST /creem/checkout plan=starter` → `https://creem.io/checkout/prod_3catlYPg3oRQ17EOVsoMHw/ch_…`；checkout 对象 `product=prod_3catl…`、`units=1`、`metadata={plan:starter, api_key:…}`、`success_url=…/upgrade-success?plan=starter` ✅（金额随 product 定价 = $19.00） |
| Welcome Credit `prod_3MdxdeZPu0L3mMLoDxeZOn` | ⚠️ **仍是 `active`**，描述仍是乱码 —— 代码入口已禁（下单 400）,但 Creem 产品页仍可被带链接访问购买。建议归档（§2.3 第 4 步） |

### 6.3 境外常量 —— ✅ 已部署并验证（2026-09-10 23:09）

| 项 | 值 |
|---|---|
| 文件 | `/opt/vibedollar/internal_api.py`（服务 `internal_api`，8771）· `/opt/vibedollar/creem_payment/config.py`（服务 `vibedollar-creem`，8780） |
| 备份 | `internal_api.py.bak_20260910_230957` · `creem_payment/config.py.bak_20260910_230957` |
| 部署前漂移核对 | 两个文件与仓库**只差本次价格改动**（无其他漂移）→ 干净覆盖 |
| 验证 | `internal_api.TIER_PRICES={'starter':19.0,'pro':79.0}` ✅ `creem_payment.config.TIER_PRICES` 同 ✅ `py_compile OK` |
| 服务 | 两服务 restart → `active`；`8780/healthz` → HTTP 200；`8771/healthz` → 404（该服务无此路由，进程在响应即正常） |

### 6.4 站点部署 —— ✅ 已上线并逐页核对（2026-09-10 23:11–23:16）

| 项 | 值 |
|---|---|
| 路径 | 仓库 `site/**` → `/opt/vibedollar/site`（nginx root，已核 `sites-enabled/vibedollar:9`） |
| 方式 | `scripts/deploy_site.sh`（逐文件 scp + 备份 + md5 双端校验 + 公网冒烟） |
| 备份 | `/opt/vibedollar-ops/backups/site.bak_20260910_231153.tar.gz` |
| 文件数 | 20（index/pricing/about/account/app/upgrade-success/terms/llms.txt + js/app.js·app-texts.js·account.js·i18n.js + 8 个 blog 页；**不含** `index.template.html` —— 那是生成器输入，不该上站）<br>2026-09-11 更新：该模板已**移出部署树**至 `templates/competitor-page.template.html`（`gen_competitor_page.py` 默认路径与 `sync_nav.py` 映射同步改），并保留 nginx `*.template.html → 410` 兜底 |
| 校验 | 20/20 md5 一致；首页 title 冒烟通过；pricing 口径断言（含 `$19`）通过 |
| 线上核对 | 10 个页面逐项断言全 OK；16 页陈旧措辞扫描 **零命中**（`Candidates are free` / `pay only when` / `$0.05` / `800 leads` / `¥280.8` / `60-120 req/min` / `470+` / `knowledge/cases` 全部消失） |
| 价格展示 | `$19` · `$5 per 1,000` · `5,000 claimed leads` · `1,000 leads / day` · `¥136.8` · Pro `$79`/`30,000`/`$3.50`/`3,000/day`/`¥568.8` 全部 present |
| JS 版本 | `js/app.js?v=20260910a` · `js/app-texts.js?v=20260910a` · `js/account.js?v=20260910a` |

> 附带修好的脚本缺陷：`scripts/deploy_site.sh` 的备份步原先直接 `tar` 写
> `/opt/vibedollar-ops/backups`（root 所有、ubuntu 不可写）→ 会"备份失败即中止"，实际跑不通。
> 已改 `sudo -n tar` + 失败回退 `~/site.bak_*.tar.gz`，并新增可选口径断言
> `SITE_EXPECT_GREP`（本次用 `SITE_EXPECT_GREP='$19'` 跑）。

### 6.5 剩下的收尾项

- [x] **Welcome Credit 归档**：owner 已在 Creem Dashboard 归档；2026-09-10 核对 `status=archived`
      （两个 WC 产品 `prod_3MdxdeZPu0L3mMLoDxeZOn` / `prod_7iRZT8kN1h5Z8KTXFxdIjG` 均已归档；
      Starter 1900 / Pro 7900 / Topup 100 不受影响；`/creem/checkout` 对 starter/pro 仍 200、对
      welcome_credit 仍 400）
- [x] 站点根目录历史遗留的 `/app.js`、`/app-texts.js` 平铺副本 —— 已删（两份都在
      `site.bak_20260910_231153.tar.gz` 内）
- [ ] `.github/workflows/deploy.yml`（CI 自动 rsync）当前状态未知（仓库私有, 本机无 token 查 Actions）；
      仓库 `site/` 现已与线上一致, 即便 CI 触发也是部署同内容, 不冲突

---

## 7. 人民币改定档：¥99 / ¥399（2026-09-10 晚, owner 定调）

### 7.1 决策与影响面

owner 定调: **微信支付的档位金额不再按汇率换算**, 直接定档 **Starter ¥99 / Pro ¥399**。

```
改前: price_cny(tier) = round(TIER_PRICES[tier] × CNY_PER_USD(7.2) × 100)
      → starter 13680 (¥136.8) / pro 56880 (¥568.8)
改后: price_cny(tier) = TIER_PRICES_CNY_CENTS[tier]          # 定档, 与汇率无关
      → starter  9900 (¥99.0)  / pro 39900 (¥399.0)
```

- **汇率只作用于钱包充值入账**（`amount_usd = amount_cents / (100×CNY_PER_USD)`，默认 720）；
  档位定价与美元价**解耦** → 以后改汇率不会悄悄改收款金额。
- 未定档的 tier **不静默换算**，直接抛 `ValueError`（上层 400）：新增档位必须显式给出人民币定价。
- 美元侧不变：`TIER_PRICES` = {starter 19.0, pro 79.0}（`internal_api.plan_price_usd` 记录的是美元价）。

### 7.2 代码改动

| 文件 | 改动 |
|---|---|
| `payment/config.py` | 新增 `TIER_PRICES_CNY_CENTS = {starter: 9900, pro: 39900}`；`price_cny(tier)` 改为读定档（去汇率参数）；`Settings` 新增 `topup_usd_per_cny_divisor` 属性（充值入账换算，随 `cny_per_usd` 联动） |
| `payment/order_service.py` | 下单调用改 `cfg.price_cny(tier)`；充值入账改用 `settings.topup_usd_per_cny_divisor` |
| `payment/tests/*` | 期望金额 13680→9900 / 56880→39900 + 注释；**新增回归** `test_cny_price_ignores_exchange_rate`（把汇率改成 3.0 后档位金额仍为 9900, 而充值换算跟随汇率） |
| `site/pricing.html` | 中国 tab 卡片 ¥136.8→**¥99**、¥568.8→**¥399**；底部说明去掉"按汇率换算", 改为"定档价（不随汇率浮动）" |
| `site/js/account.js` | 删除从未被使用的 `CNY_PER_USD` 常量 |
| `docs/mcp-service-guide.md` · skill 仓库 `README(.zh-CN).md` / `references/billing(.zh-CN).md` | 中国渠道价格 ¥99/¥399；"按固定汇率换算"句改为定档说明 |
| `scripts/ops/check_pay_prices.sh` | 默认期望值 9900 / 39900 |
| `internal_api.py` | 注释同步（人民币为定档价） |

测试: `payment/tests` **143 passed**（含新增回归）。

### 7.3 部署与验证

```bash
# 国内网关（金额唯一来源）
scp payment/config.py ubuntu@111.230.197.4:/tmp/payment_config_new.py     # coevo_key
# 远程: 备份 → 覆盖 → 断言 → 重启 → 健康检查  (步骤同 §1.1)
```

| 项 | 值 |
|---|---|
| 备份 | `/opt/vibedollar-pay/payment/config.py.bak_<TS>` |
| 断言 | `price_cny('starter')=9900`、`price_cny('pro')=39900` |
| 服务 | `vibedollar-pay` restart → active，`/healthz` → `{"ok":true}` |
| 公共入口 | `POST /pay/native tier=starter` → `amount_cents=9900`；`tier=pro` → `39900`（**不付款**, 只读返回值/库内行） |
| 库内对账 | `orders` 表新单 = 9900 / 39900 CNY |
| 站点 | 中国 tab 显示 ¥99 / ¥399（线上核对） |

### 7.4 待 owner 决策（本次未动, 因为只说了档位价）

1. **充值的 ¥→$ 汇率仍是 7.2**：¥36 充值 = $5 钱包额度 = 1,000 条超量。于是中国用户的
   超量单价（¥36/千条）比 Starter 含的单价（¥19.8/千条）贵 1.82 倍 —— 美元侧这个倍数是 1.32 倍。
   要不要把充值换算也调（例如改成 ¥25/千条量级）？
2. **中国 tab 的"超出按 $5 / $3.5 每千条"仍是美元计价**（钱包额度是美元）。要不要显示等值人民币？

---

## 8. 钱包按渠道拆分（2026-09-10 晚 owner 定调, 承接 §7.4）

owner 决定: **充值换算也调 + 钱包把微信和 Creem 分开**。设计稿见
`docs/wallet-split-design-20260910.md`（含三项决策记录）：

| 决策 | 结果 |
|---|---|
| 人民币超量单价 | Starter **¥25/千条** · Pro **¥18/千条**（对齐美元侧 ~1.3 倍） |
| 超量扣哪个钱包 | **用户自己选结算币种**（`vibe_set_currency`）；未选时自动（单边有钱→该币种 / 订阅渠道 / usd） |
| 存量美元额度 | **按 7.2 折成人民币余额**（18 账号 $146.45 → **¥1054.44**，快照 `api_keys_wallet_snapshot_20260911_002313`） |

### 8.1 实施与部署（2026-09-11 00:22–00:23）

| 面 | 内容 | 备份 |
|---|---|---|
| 境外 mcp-server | `vibedollar_v2/mcp_server.py`(双钱包迁移 + `vibe_set_currency` + 币种感知计费/余额)、`vibedollar_v2/pipeline/billing.py`(`over_price(tier,currency)` + `over_price_per_1k_cny` + `wallet`/`currency` 参数) | `*.bak_20260911_002205` |
| 境外 internal_api | `add_credit` 增 `currency`/`amount_cny`（缺省按 provider 推导）+ 单次上限 USD200/CNY1000 | `internal_api.py.bak_20260911_002205` |
| 国内网关 | 微信充值入 **CNY 钱包**（`amount_cents/100`，不再 ÷7.2）；legacy welcome 单显式 `currency='usd'` | `order_service.py.bak_20260911_002330` · `internal_client.py.bak_20260911_002330` |
| DB 迁移 | `api_keys.credit_cny`/`billing_currency`、`credit_logs.currency`/`amount_cny`（启动自动迁移, PG 已核对 3+3 列） | 迁移脚本自带快照表 |
| 站点 | 账户页双钱包 + 结算币种选择器（调 `vibe_set_currency`）；工作台侧栏余额按结算币种；定价中国 tab 超量 ¥25/¥18 + 钱包 ¥1=¥1 | `site.bak_*`（部署时生成） |

### 8.2 测试与线上验证

- `payment/tests` **143** · `creem_payment/tests` **148** · `tests/test_internal_api*.py` **56** ·
  `scripts/test_billing.py` **72 例** · `scripts/test_wallets_smoke.py` **30 例** —— 全绿。
- 线上 MCP 实测（pro 账号）：`credit_cny=0.36 / credit_usd=0`、`settlement_currency=cny(source=wallet)`、
  `wallets.cny.over_price_per_1k=18.0`、`vibe_set_currency('usd'→'cny'→'')` 三态与 `source=user→wallet` 正确、
  `vibe_leads` 返回 `billing{currency:'cny', over_price_per_1k:18.0, wallet:0.36, wallet_usd:0}`。
- CNY 扣费 SQL 生产库验证：`UPDATE api_keys SET credit_cny = credit_cny - 0.025`（`UPDATE 1`）+
  `credit_logs` 插入 `(amount_cny=-0.025, currency='cny', provider='wallet-claim')` → **ROLLBACK**,
  回滚后总额仍 ¥1054.44、无残留流水。
