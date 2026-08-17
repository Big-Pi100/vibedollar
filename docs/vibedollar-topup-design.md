# vibedollar「自由充值 + max_results 超量修复」架构设计（修订版 v1.1）

> 版本：v1.1（2026-08-13，修订：固定档位 → 双渠道自由输入金额）
> 作者：架构师 高见远
> 输入：产品决策（**双渠道自由输入金额**：微信 ¥1~¥1000、Creem PWYW $1~$200，webhook 按实付入账；保留 welcome_credit $1 新客钩子）+ 调研报告（定价双轨制、套利杠杆 55×、max_results 超量失效）
> 原则：复用现有接口为主、不引入新服务；公开文档不含方法细节（保密红线）；语言中文。
> 变更说明：v1.0 的 5 个固定档位（topup_5~topup_100）**已废弃**，改为单订单类型 `topup` + 自由金额；max_results 超量修复（§2）设计不变。

---

## 0. 现状确认（读代码结论）

| 模块 | 现状 | 对本次设计的影响 |
|------|------|------------------|
| `payment/config.py` | `TIER_PRICES={starter:39, pro:79}`、`WELCOME_CREDIT_ORDER_TYPE`、`price_cny()`；订单类型白名单 = tier ∪ {welcome_credit} | 需要把 `topup` 订单类型加进白名单 + 金额范围常量 |
| `payment/order_service.py` | `create_payment` 校验 tier → 算金额 → 微信下单 → 落库；`_apply_tier_flow` 按订单类型分流（welcome_credit → `_apply_credit_flow` 调 add_credit 入账 $1） | topup 复用同一分流：新增 `_apply_topup_flow`，amount_usd 按订单实付金额换算、credit_type="" 绕过限次 |
| `payment/models.py` | `NativeOrderRequest.tier` 支持 starter/pro/welcome_credit；`amount_cents` 需 test_token 才能覆盖金额（防漏洞） | **关键点**：topup 订单需对 `amount_cents` 专门放行（白名单范围校验），不走 test_token 路径 |
| `payment/db.py` | `orders` 表用 `tier` 列承载订单类型；回调金额核对 `total_cents == order.amount_cents` 已有 | **零改动**：实付闭环复用 |
| `internal_api.py` | `add_credit` 已支持任意 `amount_usd` + `credit_type`（默认 welcome_credit 限次；传 `""` 绕过限次）；幂等键 UNIQUE(provider, provider_sub_id) | **零改动**：充值即 `credit_type=""` |
| `creem_payment/config.py` | `PLAN_TO_VARIANT_ENV` 只有 starter/pro/welcome_credit；`ALLOWED_PLANS`；`variant_id_for/price_usd_for` | 需要加 `topup` plan → 1 个 PWYW variant env 映射 + Settings 字段 |
| `creem_payment/webhook_service.py` | `_is_welcome_credit` 按 metadata.plan 分流到 `_apply_credit`（amount_usd 固定 1.0） | 扩展分流：plan="topup" → `_apply_topup`（实付金额提取+范围校验+入账）；onetime 状态事件跳过逻辑复用 |
| `creem_payment/creem.py` | `create_checkout` 动态建 checkout，metadata 携带 {api_key, plan}，`product_id` 传 variant id | **零改动**（PWYW 价格由用户在 Creem checkout 页面输入，checkout 创建不传金额） |
| `creem_payment/app.py` | lifespan 组装 `CreemCheckoutClient(variant_ids={starter, pro, welcome_credit})` | 需把 `topup` variant 加进字典 |
| `mcp_server.py` `vibe_reddit` | 超量模式 `leads_budget=None` **不 clamp**；`collect_reddit` 内部 anysearch 做 2 次搜索 → 实测 max_results=10 返回 19 帖 | **核心修复点**（§2，不变） |
| `site/js/account.js` + `site/account.html` | Step D 支付区 3 张 plan-card；Creem/微信双渠道 | 增加 Top Up 自由输入区块（金额框 + 快捷预设按钮） |
| `site/pricing.html` | Global/China 双 tab，各 3 张卡 | 增加自由充值说明 + 快捷金额展示 + 措辞统一 |
| `vibedollar-skill/SKILL.md` | 定价表/支付流程/工具说明 | 自由充值口径 + 措辞统一（"$0.05/次" vs "$0.05/call"） |

---

## 1. 充值设计（双渠道自由输入金额）

### 1.1 核心常量（双端一致）

```python
# payment/config.py 与 creem_payment/config.py 各持一份
TOPUP_PLAN = "topup"                  # 订单类型 / Creem plan 名（单一 PWYW 充值产品）

# 微信侧（金额单位：人民币分）
WECHAT_TOPUP_MIN_CENTS = 100          # 最低 ¥1
WECHAT_TOPUP_MAX_CENTS = 100_000      # 最高 ¥1000

# Creem 侧（金额单位：美元）
CREEM_TOPUP_MIN_USD = 1.0             # 最低 $1（PWYW 产品最低价）
CREEM_TOPUP_MAX_USD = 200.0           # 最高 $200（webhook 侧校验，超范围拒绝/告警）

CNY_PER_USD = 7.2                     # 固定汇率（既有，用于微信入账换算）
```

- 命名约定：充值订单类型统一 `topup`（不再是 topup_5/topup_10/…）。
- 微信入账换算：`amount_usd = amount_cents / 100 / CNY_PER_USD = amount_cents / 720`
  - ¥1 → $0.138889；¥7.2 → $1.00；¥36 → $5.00；¥720 → $100.00（精确，1 分 = 1/720 美元）
- 充值 = onetime 钱包 credit（不入 subscriptions、不置 tier、不占线索配额）；订阅 = Starter/Pro（tier）。两者解耦，`vibe_balance` 中 `tier` 与 `credit_usd` 分开展示，主服务零改动。

### 1.2 Creem 侧（海外，美元卡）—— 1 个 PWYW 产品

**需要用户在 Creem 后台创建的 1 个 onetime PWYW 产品（给用户清单）：**

| 产品名（建议） | plan | 类型 | 最低价 | 建议价 |
|----------------|------|------|--------|--------|
| vibedollar Wallet Topup | `topup` | onetime + **PWYW** | **$1.00** | **$10.00** |

- Creem 官方支持 PWYW：一次性产品开启 Pay What You Want，设最低价 + 建议价；用户在 Creem checkout 页面自行输入支付金额（≥ 最低价）。
- 创建后把 variant id 填入 env（只进 .env，不进代码/公开仓库）：

```bash
# creem_payment/.env 新增
CREEM_VARIANT_TOPUP_ID=<variant_xxx>
```

**代码映射（`creem_payment/config.py`）：**

```python
PLAN_TO_VARIANT_ENV = {
    "starter": "CREEM_VARIANT_STARTER_ID",
    "pro": "CREEM_VARIANT_PRO_ID",
    "welcome_credit": "CREEM_VARIANT_WELCOME_CREDIT_ID",
    "topup": "CREEM_VARIANT_TOPUP_ID",          # 新增：PWYW 充值产品
}
ALLOWED_PLANS = frozenset(TIER_PRICES.keys()) | {WELCOME_CREDIT_PLAN} | {TOPUP_PLAN}
```

- `Settings` 增加 `variant_topup_id` 字段，`from_env` 从 `CREEM_VARIANT_TOPUP_ID` 读取。
- `variant_id_for(plan)` 白名单自动覆盖 `topup`；`price_usd_for("topup")` **不适用**（PWYW 无固定价，webhook 按实付入账；该方法对 topup 抛 ValueError 即可，或返回 0 并注释）。
- `creem.py` / `checkout_service.py`：**零逻辑改动**——checkout 创建不传金额（PWYW 价格由用户在 Creem 页面输入），plan="topup" 直接进 metadata。

### 1.3 微信侧（国内，人民币）—— 自由输入金额

**下单（`payment/order_service.py` `create_payment`）：**

- 白名单扩展：`tier == "topup"` 放行（与 welcome_credit 同模式，不进 tier_prices）。
- **金额来源：前端传入 `amount_cents`**（用户输入的人民币 × 100，如 ¥36 → 3600）。对 `topup` 订单**专门放行** `amount_cents`（不走 test_token 路径）：

```python
if tier == cfg.TOPUP_PLAN:
    # 自由充值：前端传入人民币分，服务端白名单范围校验 [100, 100000]（¥1 ~ ¥1000）
    if amount_cents is None:
        return 400, {"ok": False, "error": "amount_cents required for topup"}
    amount = int(amount_cents)
    if amount < cfg.WECHAT_TOPUP_MIN_CENTS or amount > cfg.WECHAT_TOPUP_MAX_CENTS:
        return 400, {"ok": False, "error": "amount_cents out of range (100-100000)"}
```

- `description = f"vibedollar 钱包充值 ¥{amount / 100:.2f}"`
- 订单类型写入 `orders.tier='topup'` 列（零迁移），`amount_cents` 落库即防篡改基准。

**入账（`_apply_tier_flow` 分流扩展）：**

```python
if order.tier == cfg.WELCOME_CREDIT_ORDER_TYPE:
    return await self._apply_credit_flow(order, out_trade_no)   # 原逻辑（限次）
if order.tier == cfg.TOPUP_PLAN:
    return await self._apply_topup_flow(order, out_trade_no)    # 新增（不限次）
return await self._apply_set_tier_flow(order, out_trade_no)
```

`_apply_topup_flow` 与 `_apply_credit_flow` 同构，唯一差异：

```python
# 入账金额 = 订单实付金额换算（order.amount_cents 在回调金额核对时已与微信实付一致 → 防篡改闭环）
amount_usd = round(order.amount_cents / 100 / cfg.CNY_PER_USD, 6)   # = amount_cents / 720
result = await self._internal.add_credit(
    order.api_key,
    amount_usd=amount_usd,
    provider_sub_id=out_trade_no,
    provider="wechat",
    credit_type="",                            # 关键：绕过 welcome_credit 限次，任意次数
)
```

- **防篡改闭环**：前端传的 `amount_cents` 只用于下单落库；微信回调核对 `total_cents == order.amount_cents`（现有逻辑）保证**实付 = 订单金额**；入账用 `order.amount_cents` 换算，不是用前端值、也不是用回调报文里的金额（回调报文金额与订单核对一致，等价）。用户不可能"少付多入账"。
- 幂等/404/5xx 错误语义与 welcome_credit 完全一致。

### 1.4 回调安全（防篡改）

| 环节 | 现有防线 | 充值需新增 |
|------|----------|-----------|
| 微信下单 | 金额范围白名单校验 [100, 100000]（¥1~¥1000），服务端拒绝越界 | 新增 `WECHAT_TOPUP_MIN/MAX_CENTS` 校验 |
| 微信回调 | 验签 → 解密 → `total_cents == order.amount_cents` → 商户核对 → 幂等门闩 | 无（复用） |
| Creem checkout | `ALLOWED_PLANS` 白名单；variant id 未配置报错 | 无（复用） |
| Creem webhook | 验签（HMAC-SHA256 原始 body）→ metadata.plan → 分流 | **新增**：`_apply_topup` 从 object 提取实付金额 → 校验 ∈ [$1, $200] → 入账（详见 §3.2） |

**Creem 实付金额提取与校验（`_apply_topup`）：**

```python
# 1) 提取实付金额（字段名待 sandbox 实测校准，见 §9 #3）
paid_usd = self._extract_paid_amount(obj)        # 逐字段尝试，缺失 → 告警 + 不加钱 + 回 200（人工核查）
# 2) 范围校验 [1, 200]
if not (cfg.CREEM_TOPUP_MIN_USD <= paid_usd <= cfg.CREEM_TOPUP_MAX_USD):
    alert("topup 实付金额超范围需人工核查", paid_usd=paid_usd)   # 钱已收，不加钱，告警人工退款
    return "topup_amount_out_of_range"           # 回 200 终止重试
# 3) 入账
result = await self._internal.add_credit(api_key, amount_usd=round(paid_usd, 6),
                                         provider_sub_id=sub_id, provider="creem", credit_type="")
```

- 超范围（< $1 或 > $200）≠ 静默拒绝：钱已真实收款 → 记录事件 + 告警人工核查退款（与 welcome_credit `already_used` 同款人工退款模式），回 200 终止 webhook 重试。
- PWYW 最低价 $1 由 Creem 侧强制（用户输入低于最低价无法支付），webhook 校验是**第二道防线**（防 Creem 配置错误/字段解析错误）。

---

## 2. max_results 超量修复（套利止血）【设计不变】

### 2.1 根因（读代码确认）

1. **双倍返回**：`collect_reddit` 内部 `anysearch(reddit_only=True)` 对 `reddit_post` 和 `reddit_comment` 各做 1 次 CLI 调用，每次 `--max_results max_results` → 解析合并去重后最多接近 **2×max_results** 条（实测 max_results=10 → 19 帖）。
2. **超量不 clamp**：`vibe_reddit` 超量分支 `leads_budget=None` → 组装循环每帖 5 评论不裁剪 → 单次最多 (2×max_results) + (2×max_results)×5 = 12×max_results 条线索。
3. **叠加效应**：$0.05/次 × 120 条线索上限 → 单条成本 ≈ $0.0004，对比 Starter $0.078/条 ≈ **190× 杠杆**（报告实测 37 条 ≈ 55× 是保守值）。

### 2.2 修复设计（方案 B 为主，低成本快速止血）

| 参数 | 值 | 说明 |
|------|-----|------|
| `OVERQUOTA_MAX_RESULTS` | **5** | 超量模式下 `max_results` 硬上限（单次最多 5 帖） |
| 超量单次线索上限 | **30**（5 帖 + 5×5 评论） | 恢复线索 clamp：`leads_budget = OVERQUOTA_MAX_RESULTS × (1 + 5)` |
| 每帖评论数 | ≤5（现状不变） | 组装循环按 leads_budget 裁剪 |

**实现位置与改动（`mcp_server.py` `vibe_reddit`，约 10 行）：**

```python
# 常量区新增
OVERQUOTA_MAX_RESULTS = 5          # 超量时单次 max_results 硬上限（方案 B：限制单次返回量）
MAX_COMMENTS_PER_POST = 5          # 每帖评论数上限（现状 5，提为常量）

# 超量分支（原 else 分支）替换为：
else:
    # 超配额走 $0.05/次扣费通道，但单次返回量必须封顶（套利止血，报告 4.5/4.6-B）
    max_results_eff = max(1, min(int(max_results), OVERQUOTA_MAX_RESULTS))
    leads_budget = max_results_eff * (1 + MAX_COMMENTS_PER_POST)   # 恢复线索 clamp
```

**源头截断（`pipeline/modules/reddit_collector.py`，约 2 行）：**

```python
# collect_reddit 末尾：返回前按 max_results 截断，修复 anysearch 双搜索双倍返回
return results[:max_results]
```

> 这一行同时惠及额度内模式（搜索 2 次但只取 max_results 条，避免浪费解析/输出），且不改变任何调用方契约。

### 2.3 修复后单次成本上限（口径）

| 模式 | 单次返回量上限 | 单次扣费 | 单条线索成本下限 |
|------|----------------|----------|------------------|
| Starter 订阅 | 500 线索/月 | $39/mo | $0.078/条 |
| 超量（修复后） | 5 帖 + ≤25 评论 = 30 条 | $0.05 | ≈ $0.0017/条 |

> 说明：B 方案目标是**单次成本封顶可控 + 文档可承诺**（"超量模式每次调用最多返回 30 条线索"），并非完全对齐订阅单价（那是方案 A 长期口径，本期不做）。若后续仍嫌杠杆大，可把 `OVERQUOTA_MAX_RESULTS` 调为 3 或加 `MAX_COMMENTS_PER_POST=3`，不改结构。

---

## 3. 后端改动清单

### 3.1 `payment/`（微信网关）

| 文件 | 改动 | 程度 |
|------|------|------|
| `payment/config.py` | 新增 `TOPUP_PLAN="topup"`、`WECHAT_TOPUP_MIN_CENTS=100`、`WECHAT_TOPUP_MAX_CENTS=100_000` | 小改 |
| `payment/models.py` | `NativeOrderRequest.tier` 注释更新（增加 topup）；`amount_cents` 注释说明 topup 专用放行 | 注释 |
| `payment/order_service.py` | `create_payment`：白名单 + topup 金额范围校验 + description；`_apply_tier_flow` 分流；新增 `_apply_topup_flow`（amount_usd = amount_cents/720） | 中改 |
| `payment/db.py` / `payment/app.py` / `payment/wechat_pay.py` | 无 | 零改动 |
| `payment/.env.example` | 无新增 env（金额范围走代码常量） | 注释说明 |

### 3.2 `creem_payment/`（海外）

| 文件 | 改动 | 程度 |
|------|------|------|
| `creem_payment/config.py` | `TOPUP_PLAN`、`CREEM_TOPUP_MIN_USD=1.0`、`CREEM_TOPUP_MAX_USD=200.0`、`PLAN_TO_VARIANT_ENV` + "topup"、`ALLOWED_PLANS` + topup、`Settings` + `variant_topup_id` | 中改 |
| `creem_payment/app.py` | lifespan 组装 `CreemCheckoutClient(variant_ids=...)` 增加 topup variant | 小改 |
| `creem_payment/webhook_service.py` | 分流扩展：`_is_topup(obj)`（metadata.plan=="topup"）→ `_apply_topup`（实付金额提取 `_extract_paid_amount` + 范围校验 + credit_type="" 入账）；状态事件对 topup 跳过（把 `_is_welcome_credit` 泛化为 `_is_onetime`：plan ∈ {welcome_credit, topup}） | 中改 |
| `creem_payment/checkout_service.py` | 无逻辑改动（白名单自动覆盖） | 零/注释 |
| `creem_payment/creem.py` / `events_store.py` / `subscriptions_store.py` / `internal_client.py` | 无 | 零改动 |
| `creem_payment/.env.example` | 新增 `CREEM_VARIANT_TOPUP_ID` 占位 | 小改 |

### 3.3 `internal_api.py`（主服务内部接口）

**零改动**。`add_credit` 已支持：
- 任意 `amount_usd`（>0 校验）
- `credit_type=""` → 不触发 welcome_credit 每人一次限次 → 任意次数充值
- 幂等键 UNIQUE(provider, provider_sub_id) → 微信/ Creem 重复回调安全

### 3.4 `mcp_server.py`（主服务）

| 文件 | 改动 |
|------|------|
| `mcp_server.py` | 常量 `OVERQUOTA_MAX_RESULTS=5`、`MAX_COMMENTS_PER_POST=5`；`vibe_reddit` 超量分支强制 clamp + 恢复 leads_budget（见 §2.2） |
| `pipeline/modules/reddit_collector.py` | `collect_reddit` 返回前 `results[:max_results]` 截断（修复双倍返回） |
| `pipeline/search.py` | 无（不触碰搜索层，避免影响其他调用方） |

---

## 4. 前端改动清单

### 4.1 `site/account.html` + `site/js/account.js`

**新增 Top Up 区块**（Step D 支付区，plan-card 之下、pay-actions 之上）：

- **自由输入金额框（双输入框）**：
  - 微信：`<input type="number" id="topup-cny">`，单位 ¥，placeholder `1 ~ 1000`，步长 1
  - Creem：`<input type="number" id="topup-usd">`，单位 $，placeholder `1 ~ 200`，步长 1（支持小数）
- **快捷预设按钮**：`$5 / $10 / $20 / $50 / $100`（仅填充对应输入框，可再编辑）
  - 微信输入框填充换算值（¥36 / ¥72 / ¥144 / ¥360 / ¥720）
  - Creem 输入框填充原值（$5 / $10 / $20 / $50 / $100）
- 文案：`Wallet top-up — credit for vibe_reddit over-quota calls` + `Each call after your monthly lead quota: $0.05`
- 微信渠道底部小字（中文）：`充值金额 1~1000 元，入账按实付换算为美元额度（汇率 7.2）`

**account.js**：

- 常量：`var TOPUP_PRESETS = [5, 10, 20, 50, 100];`
- `state.plan` 增加 `'topup'`；`selectTopup()` 切换选中态（与 plan-card 互斥高亮）
- `payWechat()`：`tier: 'topup'` + `amount_cents: Math.round(cny * 100)`；前端预校验 `100 <= amount_cents <= 100000`，越界提示不请求
- `payCreem()`：`plan: 'topup'`（**金额由用户在 Creem checkout 页面 PWYW 输入**，前端美元框用于引导与校验提示；不随请求体传金额）
- `parsePlanParam()`：`?plan=topup` 跳转支持
- `renderBalance` 升级引导条条件更新（有 credit 或已订阅时不显示 free 提示）
- 成功文案：区分订阅成功 / 充值成功（"Payment successful — your wallet has been topped up"）

### 4.2 `site/pricing.html`

- Global tab：Welcome Credit 卡保留（新客钩子 $1 一次性）；**新增 Wallet Top-up 卡**：`$1 – $200, pay what you want`，说明"任意金额充值，用于 vibe_reddit 超量扣费；每次调用 $0.05"→ 按钮链到 `account.html?plan=topup`
- China tab：对应展示 `¥1 – ¥1000`（固定汇率 7.2 已在 note 注明），快捷金额 ¥36/¥72/¥144/¥360/¥720
- 措辞统一：把 `$0.05/call` 改为 **"超出额度后每次调用 $0.05"**（中英一致）

### 4.3 `vibedollar-skill/SKILL.md`

- description 前端：`...也可充值钱包额度（微信 ¥1~¥1000 / Creem $1~$200，任意次数）`
- 快速开始付费解锁说明：`订阅 Starter/Pro，或自由充值钱包额度（微信 ¥1~¥1000、Creem $1~$200，任意次数；另有 $1 Welcome Credit 新客福利，每人限一次）`
- 定价表：新增 Wallet Top-up 行（自由金额、任意次数、用于 vibe_reddit 超量扣费）
- 措辞统一：`超出额度后每次调用 $0.05`（替换 "$0.05/次" 与 "$0.05/call" 混用）
- Agent 支付工作流：Creem 渠道 `plan=topup`（用户到 Creem 页面输金额）；微信渠道 `tier: "topup"` + `amount_cents: <人民币×100>`；确认文案"充值成功（$X 额度）"
- **保密红线**：不写超量 clamp 值（max_results ≤ 5）、不写内部线索上限 30、不写金额校验的精确边界（¥1000/$200 属公开价格信息可写，但 clamp/扣费内部参数不写）、不写关键词扩展/报告阈值等任何方法细节

---

## 5. 时序图

### 5.1 微信充值全流程（自由输入金额）

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户(account.js)
    participant G as 微信网关(payment)
    participant W as 微信支付
    participant I as internal_api
    participant D as mcp_store.db

    U->>U: 输入充值金额 ¥36（或点预设 $5 → 填充 ¥36）
    U->>G: POST /api/pay/native {api_key, tier:"topup", amount_cents:3600}
    G->>G: 白名单 topup ✓ + 范围校验 100<=3600<=100000 ✓
    G->>W: 微信下单(description=钱包充值¥36.00, amount=3600)
    W-->>G: code_url
    G->>G: 落库 orders(NOTPAY, tier=topup, amount_cents=3600)
    G-->>U: {ok, out_trade_no, code_url}
    U->>U: 渲染二维码
    U->>W: 用户微信扫码付款 ¥36.00
    W->>G: 回调 TRANSACTION.SUCCESS(验签+解密)
    G->>G: total_cents(3600) == order.amount_cents ✓（实付=订单金额，防篡改闭环）
    G->>G: NOTPAY→SUCCESS(claimed)
    G->>G: amount_usd = 3600/720 = 5.00
    G->>I: add_credit(api_key, amount_usd=5.0, provider="wechat", provider_sub_id=out_trade_no, credit_type="")
    I->>D: credit_logs 插入(幂等键) + api_keys.credit_usd += 5.0
    I-->>G: {ok, credit_added:true, credit_usd:新余额}
    G->>G: mark_tier_applied(SUCCESS)
    G-->>W: 应答 SUCCESS
    U->>G: 轮询 GET /api/pay/orders/{out_trade_no}
    G-->>U: {ok:true, status:SUCCESS, tier:topup}
    U->>U: 提示"充值成功，余额已到账"
```

### 5.2 Creem 充值全流程（PWYW 自由金额）

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户(account.js)
    participant C as Creem 服务(creem_payment)
    participant K as Creem.io
    participant I as internal_api
    participant D as mcp_store.db

    U->>U: 输入充值金额 $5（或点预设 $5）
    U->>C: POST /creem/checkout {plan:"topup", api_key}
    C->>C: 白名单 topup ✓ → variant_id(CREEM_VARIANT_TOPUP_ID)
    C->>K: POST /v1/checkouts {product_id, metadata:{api_key, plan:"topup"}}
    K-->>C: checkout_url
    C-->>U: {ok, url}
    U->>K: 跳转 Creem checkout（PWYW 页面输入金额 ≥ $1 后支付）
    K->>C: webhook checkout.completed/subscription.active(验签)
    C->>C: metadata.plan=="topup" → _apply_topup
    C->>C: 提取实付金额 paid_usd → 校验 1<=paid_usd<=200 ✓
    C->>I: add_credit(api_key, amount_usd=paid_usd, provider="creem", provider_sub_id=sub_id, credit_type="")
    I->>D: credit_logs 插入(幂等键) + api_keys.credit_usd += paid_usd
    I-->>C: {ok, credit_added:true, credit_usd:新余额}
    C-->>K: 应答 200
    U->>C: 回跳 upgrade-success → 再次 vibe_balance 确认余额
```

---

## 6. 安全设计

| # | 风险 | 设计 | 落点 |
|---|------|------|------|
| S1 | 微信任意金额下单 | `amount_cents` 白名单范围校验 [100, 100000]（¥1~¥1000），越界 400；topup 订单**专门放行** amount_cents，不经过 test_token 路径 | `payment/order_service.py` |
| S2 | 少付多入账（微信） | 回调 `total_cents == order.amount_cents`（已有）→ 实付 = 订单金额 → 入账用 `order.amount_cents/720`，与前端值/回调报文解耦 | 复用 + `_apply_topup_flow` |
| S3 | 少付多入账（Creem） | webhook 按**实付金额**入账（不信任任何前端传值）；PWYW 最低价 $1 由 Creem 强制 + webhook 二次校验 [1, 200] | `webhook_service.py` |
| S4 | Creem 超范围实付 | 实付 ∉ [1, 200] → 记录 + 告警人工退款 + 回 200（不加钱，不重试风暴） | `webhook_service.py` |
| S5 | 档位外 plan 下单 | `ALLOWED_PLANS` / 网关白名单双端校验，未知 plan 400 | 双端 config |
| S6 | Creem variant 未配置 | `variant_id_for` 未配置抛 RuntimeError（启动/下单即失败，不静默） | `creem_payment/config.py` |
| S7 | 重复入账 | `credit_logs` UNIQUE(provider, provider_sub_id) + onetime 事件多触发幂等 | internal_api（已有） |
| S8 | 无限次福利（welcome_credit） | 充值 `credit_type=""` 与福利 `credit_type="welcome_credit"` 分轨；福利仍限次 | internal_api（已有） |
| S9 | 超量套利 | 超量单次 max_results≤5 + 线索 clamp≤30（方案 B） | `mcp_server.py` |
| S10 | 日志泄漏 | api_key 脱敏（前 12 位）既有；新日志沿用 | 各模块 |
| S11 | 公开文档泄方法 | SKILL/pricing 只写用户可感知口径，不写 clamp 值/内部上限/关键词扩展/报告阈值 | SKILL.md |

---

## 7. 任务分解（修订版，有序含依赖）

> 分组原则：按功能模块/层次分组，不按单文件拆分；每个任务 ≥3 文件；T01 为项目基础设施（配置/常量/模板）。

### T01：配置与常量（基础设施）

- **Source Files**：
  - `payment/config.py`（TOPUP_PLAN、WECHAT_TOPUP_MIN_CENTS、WECHAT_TOPUP_MAX_CENTS）
  - `creem_payment/config.py`（TOPUP_PLAN、CREEM_TOPUP_MIN_USD、CREEM_TOPUP_MAX_USD、PLAN_TO_VARIANT_ENV+"topup"、ALLOWED_PLANS、Settings+variant_topup_id）
  - `creem_payment/.env.example`（CREEM_VARIANT_TOPUP_ID 占位）
  - `payment/.env.example`（注释说明金额范围走代码常量）
- **Dependencies**：无
- **Priority**：P0

### T02：微信充值链路（自由输入金额）

- **Source Files**：
  - `payment/order_service.py`（create_payment：topup 白名单 + amount_cents 范围校验 + description；_apply_tier_flow 分流；新增 _apply_topup_flow 按 amount_cents/720 入账）
  - `payment/models.py`（tier/amount_cents 注释更新）
  - `payment/tests/test_topup_wechat.py`（新建：范围校验 99/100/100000/100001 边界、回调金额核对、入账换算 3600→5.0、credit_type="" 单测）
- **Dependencies**：T01
- **Priority**：P0

### T03：Creem 充值链路（PWYW 自由金额）

- **Source Files**：
  - `creem_payment/webhook_service.py`（_is_onetime 泛化、_apply_topup、_extract_paid_amount、实付范围校验、状态事件跳过）
  - `creem_payment/app.py`（lifespan variant_ids 组装 + topup）
  - `creem_payment/tests/test_topup_creem.py`（新建：checkout plan 白名单/webhook 分流/实付金额提取与范围校验/入账 credit_type 单测）
- **Dependencies**：T01
- **Priority**：P0

### T04：max_results 超量修复（套利止血）【与 v1.0 一致，不变】

- **Source Files**：
  - `mcp_server.py`（OVERQUOTA_MAX_RESULTS/MAX_COMMENTS_PER_POST 常量 + vibe_reddit 超量分支 clamp）
  - `pipeline/modules/reddit_collector.py`（返回前 results[:max_results] 截断）
  - `tests/test_vibe_reddit_clamp.py`（新建：超量 max_results=10 → 实际 ≤5 帖 ≤30 线索；额度内 clamp 回归）
- **Dependencies**：无（独立于支付链路）
- **Priority**：P0（止血，可与 T02/T03 并行）

### T05：前端 UI + 公开文档

- **Source Files**：
  - `site/account.html`（Top Up 区块：微信/ Creem 自由输入框 + 快捷预设按钮 + 文案）
  - `site/js/account.js`（TOPUP_PRESETS、金额输入与校验、payWechat 传 amount_cents、payCreem 传 plan=topup、parsePlanParam、成功文案）
  - `site/pricing.html`（Global/China 自由充值卡 + 快捷金额展示 + 措辞统一）
  - `vibedollar-skill/SKILL.md`（自由充值口径 + 措辞统一 + 保密红线检查）
- **Dependencies**：T01（金额范围常量确定后写死前端）
- **Priority**：P1

### 任务依赖图

```mermaid
graph LR
    T01[T01 配置与常量] --> T02[T02 微信充值链路]
    T01 --> T03[T03 Creem 充值链路]
    T01 --> T05[T05 前端 UI + 文档]
    T04[T04 max_results 超量修复] -. 独立并行 .- T01
```

> 并行建议：T04 与 T02/T03 无依赖，可先做止血（上线即堵套利）；T02/T03 做完即可开放充值。

---

## 8. 共享知识（工程师须知）

- **文档口径统一**：所有公开文档（SKILL/README/pricing）统一为 **"超出额度后每次调用 $0.05"**，禁止再出现 "$0.05/次" 或 "$0.05/call" 混用；充值规则统一为"自由金额、任意次数（微信 ¥1~¥1000 / Creem $1~$200）、钱包余额用于 vibe_reddit 超量扣费"。
- **保密红线**：公开文档不含方法细节——不写超量 clamp 值（max_results≤5）、不写单次线索上限（30）、不写关键词扩展、不写报告阈值。
- **金额换算只在网关**：主服务不感知人民币；`amount_usd` 由网关/Creem 服务计算后传给 internal_api。微信 `amount_usd = amount_cents / 720`（round 6 位）；Creem `amount_usd = 实付金额`（round 6 位）。
- **入账契约**：充值统一 `credit_type=""`；福利统一 `credit_type="welcome_credit"`；幂等键 `(provider, provider_sub_id)`。
- **订单类型承载**：`orders.tier` 列继续承载订单类型（starter/pro/welcome_credit/topup），零迁移。
- **Creem onetime 语义**：topup 是 onetime 产品，状态类事件（canceled/past_due/expired 等）一律跳过（同 welcome_credit），只处理支付事件。
- **测试**：新增单测必须覆盖——微信金额范围边界（99/100/100000/100001）、回调金额核对、入账换算（3600→5.0、100→0.138889）、幂等重复回调、Creem 实付范围边界（0.99/1/200/200.01）、超量 clamp 上限。

---

## 9. 待明确事项（需用户/后续确认）

1. **Creem PWYW 产品创建（给用户）**：需在 Creem Dashboard 创建 **1 个 onetime PWYW 产品**「vibedollar Wallet Topup」（最低价 $1、建议价 $10），建好把 variant id 填入 `CREEM_VARIANT_TOPUP_ID`；未创建前 topup checkout 报"variant id 未配置"。
2. **Creem 实付金额字段名**：`_extract_paid_amount` 依赖 Creem webhook object 的实付金额字段（候选：`amount` / `total` / `amount_paid` / `payment.amount`），**字段名待 sandbox 实测校准**；当前按"多候选逐字段尝试 + 缺失告警"落地，联调时锁定。
3. **Creem 是否支持 checkout 预填金额**：PWYW 模式下前端美元输入框仅作引导（用户最终在 Creem 页面输入实付金额）；若 Creem API 支持 checkout 传建议金额（待实测），可把前端输入作为预填，联调时补。
4. **微信入账精度**：amount_usd 允许非整数美元（如 ¥1 → $0.138889），余额累加用 SQLite REAL（round 6 位）；前端 `toFixed(2)` 展示。**确认**接受该精度（金额显示会四舍五入到分，实际余额按 6 位精度累计）。
5. **超量硬上限取值**：默认 `OVERQUOTA_MAX_RESULTS=5`（单次 ≤5 帖 ≤30 条线索）。若用户希望更严（如 3 帖/次）或接受方案 A（超量按线索扣费，长期口径统一），需在 T04 前拍板；B 方案改参数即可，不改结构。
6. **套利剩余面**：自由充值开放后，套利总量上限大幅放大（$1→最高 $200/次、任意次数）——B 方案封顶单次成本但不完全对齐订阅单价（§2.3）；若产品定位"超量=体验补贴"则接受现状；若需长期对齐，后续单独评估方案 A。
7. **前端 Creem 金额校验**：前端美元框预校验 [1, 200] 仅为 UX（减少用户输错）；**最终以 Creem 实付为准**，前端校验不构成安全边界（webhook 侧校验才是）。
