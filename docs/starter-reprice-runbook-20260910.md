# Starter 改价 Runbook（$39 → $19 / ¥136.8，2026-09-10）

> 背景：owner 决定入门价 $19（含 5,000 条领取额度，超出 $5/千条）。
> 官网/对外文案已全部改为 $19（仓库，见 `docs/billing-public-copy-inventory-20260910.md`），
> **但线上站点与支付渠道仍是 $39/¥280.8** —— 必须先把支付侧改到 $19，再部署站点，
> 否则页面写 $19、实收 $39。
>
> 代码侧已改并测试通过（commit `9e133ab`）：`payment/config.py`、`internal_api.py`、
> `creem_payment/config.py`、`pipeline/geo_site_generator.py`。
> 测试：`payment/tests` 142 passed · `creem_payment/tests` 148 passed · `tests/test_internal_api.py` 41 passed。

---

## 0. 三个面分别归谁管（先看清结构）

| 面 | 真实金额来源 | 运行位置 | 本次需做 |
|---|---|---|---|
| **微信支付（国内）** | `payment/config.py` → `TIER_PRICES["starter"]` × `CNY_PER_USD(7.2)` = **¥136.8** | 国内 VPS `111.230.197.4`：`/opt/vibedollar-pay`，服务 `vibedollar-pay` | 部署该文件 + 重启服务 |
| **Creem（海外卡）** | **Creem Dashboard 上 starter variant 的定价**（代码只引用 `CREEM_VARIANT_STARTER_ID`，不决定金额） | Creem Dashboard + 境外 VPS `43.160.214.151` 的 `.env` | Dashboard 建 $19 variant → 更新 `.env` → 重启服务 |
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

## 2. Creem（海外卡）—— Dashboard 操作步骤（owner 执行）

1. 登录 Creem Dashboard → **Products** → 找到 starter 订阅产品（当前 $39/mo）。
2. 改价方式二选一（推荐新建，便于回滚与对账）：
   - **A. 新建 variant**：在该产品下新建一个 **$19.00 / month** 的 variant，命名如 `starter-19`
     （Creem 的 variant = 计费价格档，webhook 会把 variant 映射回 `metadata.plan="starter"`，
     所以档位语义不变）。
   - **B. 直接改价**：把现有 starter variant 的价格从 $39 改为 $19（简单，但历史订单对账时
     无法区分新旧价 —— 建议记录改价时间）。
3. 复制新 variant 的 **ID**（形如 `prod_xxx` / `var_xxx`，与现有 `CREEM_VARIANT_STARTER_ID` 同格式）。
4. 交给 agent（或自行执行）更新境外服务配置：
   ```bash
   ssh vibedollar "sudo cp /opt/vibedollar/creem_payment/.env /opt/vibedollar/creem_payment/.env.bak_$(date +%Y%m%d_%H%M%S)"
   # 把 CREEM_VARIANT_STARTER_ID 改成新 ID
   ssh vibedollar "sudo sed -i 's|^CREEM_VARIANT_STARTER_ID=.*|CREEM_VARIANT_STARTER_ID=<新ID>|' /opt/vibedollar/creem_payment/.env"
   ssh vibedollar "sudo systemctl restart vibedollar-creem && sleep 2 && systemctl is-active vibedollar-creem"
   ```
5. 冒烟：`curl -s -X POST https://mcp.vibedollar.net/creem/checkout -H 'Content-Type: application/json'
   -d '{"api_key":"<测试key>","plan":"starter"}'` → 返回 `url`；打开该链接确认 Creem 结账页显示
   **$19.00/mo**（不付款，直接关掉）。

---

## 3. 境外两个常量文件（agent 执行，与 §2.4 同窗口）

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
