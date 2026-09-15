# vibedollar Welcome Credit 产品变更设计

> 变更：**取消注册送 $1 钱包（FREE_CREDIT_USD）**，改为 **「付 $0.01 得 $1 额度」（Welcome Credit）**
> 版本：v1.3-draft ｜ 作者：架构师 高见远 ｜ 状态：待评审
> 配套图：`docs/welcome-credit-sequence-diagram.mermaid` / `docs/welcome-credit-class-diagram.mermaid`

---

## 0. 变更概述（产品决策，用户已拍板）

| 项目 | 旧行为 | 新行为 |
|------|--------|--------|
| 注册 | `vibe_verify` 通过即送 `credit_usd = 1.0` | 注册不再送钱，`credit_usd = 0.0` |
| 解锁额度 | 无（注册即得） | 用户付 **$0.01（Creem / USD）** 或 **¥0.01（微信 / CNY，1 分）** → 得 **$1 钱包额度**（`credit_usd +1.0`） |
| 已送额度 | — | **保留不回收**（实际仅测试账号有 $1，无真实老用户） |
| **限购**（v1.3-draft 补充，产品已拍板） | 不限 | **每个 api_key 限购一次**（跨渠道合计一次：Creem 买过则微信不可再买，反之亦然）；重复购买不加钱，已收实付由运营退款 |
| Free tier | 3 线索/月 | **保留不变**（与钱包独立） |
| 保密红线 | — | 公开文案只讲产品行为（"花 $0.01 解锁 $1 测试额度"），**方法零提及**（不提 Creem/微信/内部接口） |

---

## 1. 变更影响面

### 1.1 受影响文件（已逐一核对代码现状）

| # | 文件 | 现状（已读代码确认） | 变更 | 兼容性 |
|---|------|----------------------|------|--------|
| 1 | `mcp_server.py` | `FREE_CREDIT_USD = 1.0`（L54）；`vibe_verify` INSERT api_keys 时写 `FREE_CREDIT_USD`（L701-702），返回 `credit_usd=FREE_CREDIT_USD`（L714）；instructions 含"注册送 $1 钱包"（L120）；`vibe_register`/`vibe_verify` docstring 含"送 $1" | 常量改 `0.0`；instructions/docstring/注释同步改文案 | 老库数据不动（已送不回收）；`_charge`/`vibe_balance` 零改动 |
| 2 | `internal_api.py` | 仅 `set_tier` 一个端点；provider 白名单 `{wechat, creem}`（L52）；WAL 初始化 + busy_timeout | **新增 `POST /internal/add_credit`** + **`credit_logs` 表**（幂等去重） | 与 `set_tier` 并列，零回归 |
| 3 | `creem_payment/config.py` | `PLAN_TO_VARIANT_ENV = {starter, pro}`（L35）；`Settings.variant_starter_id/pro_id`；`ALLOWED_TIERS = TIER_PRICES.keys()` | 新增 `welcome_credit` plan → `CREEM_VARIANT_WELCOME_CREDIT_ID`；新增 `WELCOME_CREDIT_AMOUNT_USD = 1.0`；`ALLOWED_PLANS = ALLOWED_TIERS | {welcome_credit}`；`variant_id_for`/`price_usd_for` 支持 welcome_credit | 原 starter/pro 路径不变 |
| 4 | `creem_payment/checkout_service.py` | `ALLOWED_PLANS = {starter, pro}`（L17）；`_validate` 校验 plan/api_key | 白名单加入 `welcome_credit` | 契约不变，仅扩展 |
| 5 | `creem_payment/webhook_service.py` | `checkout.completed → _apply_tier`（L138-140）；`_map_tier` 白名单 `{starter, pro}`（L308）；`_extract_sub_id` 优先 `object.subscription.id` 否则 `object.id` | `checkout.completed`（及 subscription 支付事件）按 `metadata.plan == "welcome_credit"` 分流 → **`_apply_credit`**（调 add_credit）；状态事件对 welcome_credit 跳过 | 置 tier 链路不动；13 类事件映射表保持 |
| 6 | `creem_payment/internal_client.py` | `InternalSetTierClient.set_tier`（provider='creem'）；URL 规范化 | **新增 `add_credit` 方法**（复用 `SetTierResult` 返回结构） | 原 set_tier 不动 |
| 7 | `creem_payment/app.py` | lifespan 组装 `CreemCheckoutClient(variant_ids={starter, pro})`（L55-59） | variant_ids 加 `welcome_credit` | 无其他改动 |
| 8 | `creem_payment/.env.example` | 已有 starter/pro variant env | 新增 `CREEM_VARIANT_WELCOME_CREDIT_ID` 占位符 | 无 |
| 9 | `payment/config.py` | `TIER_PRICES = {starter, pro}`；`price_cny()` 汇率换算；`MAX_TEST_AMOUNT_CENTS` | 新增 `WELCOME_CREDIT_ORDER_TYPE = "welcome_credit"`、`WELCOME_CREDIT_AMOUNT_CENTS = 1`（¥0.01 固定，**不走汇率换算**）、`WELCOME_CREDIT_CREDIT_USD = 1.0` | starter/pro 定价不动 |
| 10 | `payment/models.py` | `NativeOrderRequest.tier` 白名单 starter/pro；`Order.tier` 字段 | `tier` 字段描述扩展支持 `welcome_credit`（语义上承载"订单类型"，复用列不加列） | HTTP 契约不变 |
| 11 | `payment/order_service.py` | `create_payment` 按 tier 定价（L103-125）；`handle_notify` 金额核对 + `_apply_tier_flow` 调 set_tier（L294-327） | `create_payment`：`tier == "welcome_credit"` → 金额固定 1 分、description 更新；`_apply_tier_flow` 按订单类型分流：welcome_credit → **`_apply_credit_flow`**（调 add_credit） | 状态机/幂等门闩复用，不动 |
| 12 | `payment/internal_client.py` | `InternalSetTierClient.set_tier`（不传 provider → 默认 wechat） | **新增 `add_credit` 方法**（显式 `provider="wechat"`） | 原 set_tier 不动 |
| 13 | `payment/app.py` | 三端点已就绪 | **无代码改动**（依赖组装不变） | — |
| 14 | `vibedollar-skill/SKILL.md` | "注册送 $1 钱包" ×5 处、示例 `credit_usd: 1.0` | 新文案（见 §2.6） | 发布物 |
| 15 | `publish/vibedollar-skill/SKILL.md` | 与根 SKILL.md 同内容的发布副本 | **同步**新文案 | 发布物 |
| 16 | `README.md` | L27、L31 "注册即送 $1 钱包" | 新文案 | 文档 |
| 17 | `docs/mcp-service-guide.md` | "送 $1 钱包" 多处 | 新文案（用户指南同步） | 文档 |
| 18 | `docs/vibedollar-product-decisions.md` | 历史决策记录（v1.2 免费额度 $1 钱包） | **追加 v1.3 变更记录**（历史保留，标注已变更） | 文档 |
| 19 | 测试 | `tests/test_internal_api.py`、`creem_payment/tests/*`、`payment/tests/*` | 各渠道新增 welcome_credit 用例 | — |

### 1.2 受影响接口

| 接口 | 变更 |
|------|------|
| `POST /internal/add_credit` | **新增**（核心） |
| `POST /internal/set_tier` | **不变** |
| `POST /creem/checkout`（GET/POST） | 契约不变，`plan` 白名单扩展 `welcome_credit` |
| `POST /creem/webhook` | 契约不变，事件分发逻辑内部分支 |
| `POST /api/pay/native` | 契约不变，`tier` 白名单扩展 `welcome_credit` |
| `POST /api/pay/notify` / `GET /api/pay/orders/{no}` | 契约不变，逻辑内部分支 |
| MCP 工具 `vibe_register` / `vibe_verify` | 返回契约不变（`credit_usd` 恒为 0.0），行为变 |
| MCP 工具 `vibe_balance` / `vibe_reddit` / `vibe_knowledge` / `vibe_cases` | **零改动** |

### 1.3 受影响数据表（mcp_store.db）

| 表 | 变更 | 说明 |
|----|------|------|
| `credit_logs` | **新增** | 加钱流水 + **幂等去重**（`UNIQUE(provider, provider_sub_id)`）+ **限次约束**（`UNIQUE(api_key, credit_type)`，welcome_credit 每人一次，见 §2.2） |
| `api_keys` | 数据变化（新用户 credit_usd=0；welcome_credit 入账 +1.0） | 表结构不变 |
| `subscriptions` | 不变 | **welcome_credit 不写 subscriptions、不置 tier**（非订阅） |
| `usage_log` / `email_verifications` | 不变 | — |
| `orders`（payments.db） | 数据变化（tier 列存 `welcome_credit`） | 表结构不变（复用 tier 列承载订单类型） |
| `creem_webhook_events`（creem_events.db） | 数据变化（summary 新增 `credit_added` 等） | 表结构不变 |

### 1.4 兼容性结论

1. **不破坏现有 set_tier / 置 tier / 订阅支付链路**：welcome_credit 是纯增量——新增独立端点、独立表、独立分流分支，starter/pro 路径零改动。
2. **已送 $1 不回收**：只改发放行为（常量 0.0），不 UPDATE 老数据。
3. **Free tier 3 线索/月**：与钱包独立，不受影响。
4. **双轨边界**：Creem（海外 USD）与微信（国内 CNY）各自处理 welcome_credit，最终都调同一个 `add_credit`，入账口径统一（`credit_usd +1.0`）。

---

## 2. 实现方案

### 2.1 总体架构（增量双轨）

```
                        ┌──────────────────────────────────────────────┐
                        │  mcp_server.py（新加坡，MCP 主服务）          │
                        │  · credit_usd 钱包字段（_charge 扣 / balance 查）│
                        │  · FREE_CREDIT_USD = 0.0（注册不送）            │
                        └──────────────▲───────────────────────────────┘
                                       │ UPDATE api_keys.credit_usd
                       ┌───────────────┴────────────────┐
                       │  internal_api.py（:8771）       │
                       │  POST /internal/set_tier（既有）│
                       │  POST /internal/add_credit（新）│ ← 幂等: credit_logs
                       └───────▲───────────────▲────────┘
                               │               │
              ┌────────────────┘               └─────────────────┐
              │ add_credit(creem)                   add_credit(wechat) │
  ┌───────────┴───────────┐               ┌───────────┴───────────┐
  │ creem_payment/（境外） │               │ payment/（微信网关）    │
  │ /creem/checkout       │               │ /api/pay/native       │
  │ /creem/webhook 分流    │               │ /api/pay/notify 分流   │
  │ plan=welcome_credit   │               │ tier=welcome_credit    │
  │ $0.01 USD             │               │ ¥0.01 CNY（1 分）      │
  └───────────────────────┘               └───────────────────────┘
```

核心原则：**支付渠道只负责"收款确认"，额度发放统一收敛到 internal_api 的 add_credit**；幂等由 `credit_logs` 唯一键保证，双渠道各自再叠一层渠道内幂等（事件流水 / 订单状态机）。

### 2.2 internal_api.py：新增 `POST /internal/add_credit`

#### 接口契约（完整定义）

```
POST /internal/add_credit
Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>   # 与 set_tier 同一把密钥
Body JSON:
{
  "api_key": "vibedollar_xxx",          # 必填，vibedollar_ 前缀
  "amount_usd": 1.0,                     # 必填，> 0，入账 USD 额度（welcome credit 固定 1.0）
  "provider": "wechat" | "creem",        # 必填，白名单 {wechat, creem}（默认 "wechat"）
  "provider_sub_id": "VDxxx | checkout/subscription id"   # 必填，幂等键
  "credit_type": "welcome_credit"        # 可选，加钱场景类型，默认 "welcome_credit"；
                                         # 白名单 {"welcome_credit"}（未来充值类型扩展）
}

执行（单事务，BEGIN IMMEDIATE）：
  1. 校验 token（恒时比较）/ api_key / amount_usd>0 / provider 白名单 /
     provider_sub_id 非空 / credit_type 白名单
  2. INSERT INTO credit_logs (api_key, amount_usd, provider, provider_sub_id, credit_type, ts)
     ON CONFLICT(provider, provider_sub_id) DO NOTHING        # 幂等键
     · rowcount==1 → 本支付单首次，继续第 3 步
     · rowcount==0 → 幂等命中（同支付单重复回调），读当前余额返回 200 duplicate（不加钱）
  3. 限次检查（v1.3-draft，产品已拍板「限每人一次」）：
     SELECT 1 FROM credit_logs WHERE api_key=? AND credit_type=?
     · 已存在 → ROLLBACK（回滚本单 credit_logs）→ 200 duplicate + reason="already_used"（不加钱）
     · 不存在 → 继续第 4 步
  4. UPDATE api_keys SET credit_usd = credit_usd + ? WHERE api_key=?
     · rowcount==0 → api_key 不存在 → ROLLBACK（回滚 credit_logs）→ 404
  5. COMMIT → 200（返回新余额）

响应契约：
  200 {"ok": true, "credit_usd": 1.0, "amount_usd": 1.0,
       "duplicate": false}                                   # 首次入账成功
  200 {"ok": true, "credit_usd": 1.0, "duplicate": true,
       "reason": "idempotent"}                               # 同支付单重复回调（幂等命中）
  200 {"ok": true, "credit_usd": 1.0, "duplicate": true,
       "reason": "already_used"}                             # 该 api_key 已购过 welcome_credit（限次命中）
  400 {"ok": false, "error": "api_key required"}             # 缺 api_key
  400 {"ok": false, "error": "amount_usd must be > 0"}       # 金额非法
  400 {"ok": false, "error": "invalid provider"}             # provider 不在白名单
  400 {"ok": false, "error": "provider_sub_id required"}     # 缺幂等键
  400 {"ok": false, "error": "invalid credit_type"}          # credit_type 不在白名单
  401 {"ok": false, "error": "unauthorized"}                 # token 错误
  404 {"ok": false, "error": "api_key not found"}            # 网关透出（决策 4 同款语义）

限次语义（v1.3-draft，产品已拍板「B 方案：限每人一次」）：
  - 限次键 = (api_key, credit_type)，**跨渠道合计一次**：
    同一 api_key 先走 Creem 买过 welcome_credit → 再走微信买 → 限次命中，不加钱（duplicate + already_used）
  - 重复购买的处理：add_credit 幂等返回成功（**不报错**，避免 webhook/回调重试误判失败）；
    但第二次实付（$0.01 / ¥0.01）已真实收款 → 渠道侧必须**记录告警并走人工退款**（见 §2.4.3 / §2.5.3）
  - 幂等键与限次键是**两个独立约束**：幂等键防"同一支付单重复回调加两次钱"；
    限次键防"同一用户跨单/跨渠道多次购买"。二者缺一不可。

幂等键 / 限次键语义：
  - provider="wechat" → provider_sub_id = 网关订单号 out_trade_no（VD 前缀，网关生成，天然唯一）
  - provider="creem"  → provider_sub_id = Creem checkout/subscription id（_extract_sub_id 结果；
                          onetime 购买以 sandbox 实测校准，见 §8 待明确 #2）
  - credit_type      → 加钱场景类型（当前仅 "welcome_credit"）
```

#### credit_logs 表结构（DDL）

```sql
CREATE TABLE IF NOT EXISTS credit_logs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key          TEXT NOT NULL,              -- 收款方 MCP API key
    amount_usd       REAL NOT NULL,              -- 入账 USD 额度（welcome credit 固定 1.0）
    provider         TEXT NOT NULL,              -- wechat | creem
    provider_sub_id  TEXT NOT NULL,              -- 幂等键：out_trade_no / checkout|sub id
    credit_type      TEXT NOT NULL DEFAULT 'welcome_credit',  -- 加钱场景类型（当前仅 welcome_credit）
    ts               TEXT NOT NULL,              -- 本地时间 %Y-%m-%dT%H:%M:%S（与全栈一致）
    UNIQUE(provider, provider_sub_id),           -- 幂等唯一键：同渠道同支付单只加一次
    UNIQUE(api_key, credit_type)                 -- 限次唯一键：同一 api_key 同类型只加一次（跨渠道合计一次）
)
```

> 说明：**限次不用 `UNIQUE(api_key, provider, provider_sub_id)`**——该键无法表达"跨渠道限一次"
> （同一 api_key 走 Creem 买一次 + 微信买一次，三列不冲突会加两次钱），也无法表达
> "同用户换单号再买"（不同 provider_sub_id 不冲突）。限次必须是独立约束
> `UNIQUE(api_key, credit_type)`；幂等仍由 `UNIQUE(provider, provider_sub_id)` 承担。

#### 幂等与事务要点

1. **单事务原子性**：`INSERT credit_logs` + 限次检查 + `UPDATE api_keys` 必须同一事务；`INSERT` 成功但 `UPDATE` 命中 0 行（api_key 不存在）必须 ROLLBACK，否则会出现"流水有记录但钱没加上"，后续重试被幂等挡住造成永久漏发。**限次命中（第 3 步已存在记录）同样必须 ROLLBACK 本单 INSERT**，保证"未加钱就不留流水"。
2. **并发安全**：webhook 重试 / 双渠道并发同单号时，`INSERT ... ON CONFLICT DO NOTHING` 只有一个连接 rowcount=1；同一 api_key 并发两单（Creem + 微信几乎同时回调）时，`UNIQUE(api_key, credit_type)` 保证只有一个事务 commit 成功，另一个 `INSERT` 冲突（rowcount=0 且非幂等键冲突）→ 读余额返回 duplicate + already_used。必须用 **`BEGIN IMMEDIATE`**（写锁）包裹，防止两连接同时通过检查。实现时在 `_connect()` 后设 `conn.isolation_level = None` 以显式控制事务（兼容 Python 3.11/3.12 默认行为差异）。
3. **实现提示**：限次检查可**不单独 SELECT**，直接用第二个 `INSERT ... ON CONFLICT(api_key, credit_type) DO NOTHING` 探测：
   - 幂等键 `INSERT` rowcount=1（本单首次）→ 再执行限次 `INSERT`（同一行，此时必成功 rowcount=0，因为同 (api_key, credit_type) 刚插入）—— 此写法并发下由唯一约束兜底，等价于"先检查后插入"，且天然防竞态；若希望显式区分 reason，则用 SELECT 检查（在 BEGIN IMMEDIATE 写锁内安全）。
4. **返回值**：`credit_usd` 取 UPDATE 后 SELECT 的新余额，`round(..., 6)` 对齐 `vibe_balance` 精度。
5. **不写 subscriptions / 不置 tier**：welcome_credit 与 tier/quota 完全解耦。

### 2.3 mcp_server.py 变更（最小化）

| 位置 | 现状 | 改为 |
|------|------|------|
| L54 `FREE_CREDIT_USD` | `= 1.0  # 首次注册送 $1 钱包` | `= 0.0  # v1.3 起注册不送钱；额度改为「付 $0.01 得 $1」（Welcome Credit）` |
| L115-124 `instructions` | "Free 档 3 个潜在客户线索/月 (vibe_reddit, 注册送 $1 钱包)" | "Free 档 3 个潜在客户线索/月 (vibe_reddit)；注册后花 $0.01（或 ¥0.01）解锁 $1 测试额度，用于红迪线索超量扣费" |
| L570 `vibe_register` docstring | "验证通过后由 vibe_verify 发放 API key 并送 $1 钱包" | 去掉"并送 $1 钱包" |
| L620 `vibe_verify` docstring | "发放 API key 并送 $1 钱包 (Free 档)" | "发放 API key (Free 档)"；L623 "同一 email 只能领一次 $1" → "同一 email 只能注册一次" |
| L698 注释 | "发放 key + $1 钱包" | "发放 key" |

**不动**：`_charge`、`vibe_balance`、`_auth`、配额逻辑、`_init_db`（credit_logs 由 internal_api 负责建表，主服务不建，避免双写建表竞争）。

### 2.4 Creem 渠道（creem_payment/）

#### 2.4.1 config.py

```python
# 新增常量（与既有 TIER_PRICES 并列，welcome_credit 不是 tier）
WELCOME_CREDIT_PLAN = "welcome_credit"
WELCOME_CREDIT_PRICE_USD = 0.01        # Creem 实付：$0.01（onetime 产品）
WELCOME_CREDIT_AMOUNT_USD = 1.0        # 入账额度：credit_usd +1.0（固定，不做换算）

# plan → variant env（扩展）
PLAN_TO_VARIANT_ENV = {
    "starter": "CREEM_VARIANT_STARTER_ID",
    "pro": "CREEM_VARIANT_PRO_ID",
    WELCOME_CREDIT_PLAN: "CREEM_VARIANT_WELCOME_CREDIT_ID",   # 新增
}

# Settings 新增字段
variant_welcome_credit_id: str = ""
# from_env() 读取 CREEM_VARIANT_WELCOME_CREDIT_ID

# 白名单：checkout 用 plan 白名单 = tier ∪ {welcome_credit}
ALLOWED_PLANS = frozenset(TIER_PRICES.keys()) | {WELCOME_CREDIT_PLAN}
# variant_id_for() / price_usd_for() 分支支持 welcome_credit
#   variant_id_for("welcome_credit") → self.variant_welcome_credit_id
#   price_usd_for("welcome_credit")  → 0.01（供日志/展示；金额实为 Creem 产品定价）
```

#### 2.4.2 checkout_service.py

- `ALLOWED_PLANS` 改为 `frozenset({"starter", "pro", "welcome_credit"})`（或引用 config 的 `ALLOWED_PLANS`）。
- `_validate` 不变；`create_checkout` 不变（`CreemCheckoutClient.create_checkout` 已通用：`product_id` + `metadata {api_key, plan}` + `success_url?plan=`）。

#### 2.4.3 webhook_service.py（核心分流）

```
_handle_checkout_completed:
  obj = _get_object(payload); metadata = _extract_metadata(obj)
  plan = metadata.plan.lower()
  if plan == "welcome_credit":  → _apply_credit(obj, "checkout.completed")
  else:                         → _apply_tier(obj, "checkout.completed")   # 原逻辑

同理在支付类事件入口统一分流（checkout.completed / subscription.active /
subscription.paid / subscription.update(status in active|paid)）：
  统一先取 plan，welcome_credit → _apply_credit，否则原 _apply_tier。
  这样 onetime 产品若同时触发 subscription 事件也不漏发；重复由 add_credit 幂等兜底。

_apply_credit(obj, event_name):
  api_key = metadata.api_key（vibedollar_ 前缀校验，否则 invalid_metadata）
  provider_sub_id = _extract_sub_id(obj)     # checkout id 或 subscription id（onetime 以实测为准）
  调 internal.add_credit(api_key, amount_usd=WELCOME_CREDIT_AMOUNT_USD,
                         provider="creem", provider_sub_id=provider_sub_id,
                         credit_type="welcome_credit")          # 显式传 credit_type（限次键）
  返回 summary：credit_added / credit_duplicate / invalid_metadata / missing_sub_id /
               api_key_not_found / add_credit_failed
  - duplicate=true（reason=idempotent 或 already_used）→ summary="credit_duplicate"，
    **视为成功回 200**（防 Creem 重试风暴）；reason=already_used 时告警"重复购买需人工退款 $0.01"
  - internal 5xx/网络 → RetryableWebhookError（500，Creem 重试）
  - 404 api_key not found → 告警 + 人工核查退款，不重试
  - 400/401 → 配置/契约错误，告警，不重试

状态事件（canceled/past_due/unpaid/expired/paused/scheduled_cancel）：
  welcome_credit 是 onetime，无订阅记录 → 各 handler 开头若 metadata.plan ==
  "welcome_credit" 直接 return "recorded"（不标状态、不误告警"订阅不存在"）。
```

#### 2.4.4 internal_client.py（creem 版）

- 在 `InternalSetTierClient` 内**新增 `add_credit` 方法**（保留类名，最小侵入）：

```python
async def add_credit(self, api_key: str, amount_usd: float,
                     provider_sub_id: str, provider: str = "creem",
                     credit_type: str = "welcome_credit") -> SetTierResult:
    """POST {base}/internal/add_credit；返回 SetTierResult（ok/status_code/error 复用）。"""
    url = f"{self._base_url}/internal/add_credit"
    payload = {"api_key": api_key, "amount_usd": amount_usd,
               "provider": provider, "provider_sub_id": provider_sub_id,
               "credit_type": credit_type}
    # 与 set_tier 同款：网络错误→status_code=0；解析 JSON；200+ok → ok=True
    # duplicate=true 时同样 ok=True（幂等/限次命中均视为成功，不触发渠道重试）
```

#### 2.4.5 app.py

- lifespan 组装 `CreemCheckoutClient(variant_ids={"starter": ..., "pro": ..., "welcome_credit": settings.variant_welcome_credit_id})`。
- 其余不动。

### 2.5 微信渠道（payment/）

#### 2.5.1 config.py

```python
# 新增常量（welcome_credit 不是 tier，不污染 TIER_PRICES / price_cny）
WELCOME_CREDIT_ORDER_TYPE = "welcome_credit"
WELCOME_CREDIT_AMOUNT_CENTS = 1        # ¥0.01 = 1 分，固定写死（不经汇率换算）
WELCOME_CREDIT_CREDIT_USD = 1.0        # 入账 $1 额度（产品决策：1 分人民币买 $1 额度）
```

#### 2.5.2 models.py

- `NativeOrderRequest.tier` 描述改为 `starter | pro | welcome_credit`（字段名不变，**契约不变**，welcome_credit 复用 tier 列承载"订单类型"）。

#### 2.5.3 order_service.py

```
create_payment(api_key, email, tier, ...):
  tier 校验白名单 = tier_prices ∪ {welcome_credit}（welcome_credit 不在 tier_prices）
  if tier == "welcome_credit":
      amount = WELCOME_CREDIT_AMOUNT_CENTS   # 固定 1 分；不读 test_token 覆盖路径（保持一致防漏洞）
      description = "vibedollar Welcome Credit（¥0.01 解锁 $1 测试额度）"
  else:
      amount = cfg.price_cny(...)            # 原逻辑
  Order 落库 tier="welcome_credit"（复用 tier 列）

_apply_tier_flow(order, out_trade_no)（回调/轮询统一入口）:
  if order.tier == "welcome_credit":
      result = await self._internal.add_credit(
          order.api_key, WELCOME_CREDIT_CREDIT_USD,
          provider_sub_id=out_trade_no, provider="wechat",
          credit_type="welcome_credit")                       # 显式传 credit_type（限次键）
      # 状态流转复用：
      #   ok（含 duplicate=true）→ mark_tier_applied（业务动作已执行，终止渠道重试）
      #     · duplicate.reason=="already_used" → 日志 alert「重复购买 welcome_credit，
      #       实付 ¥0.01 需人工退款」（订单 SUCCESS，不加钱，不阻塞）
      #   404 → mark_api_key_not_found；5xx/401/网络 → mark_need_retry + 500 让微信重试
      # （tier_applied 列名保留，语义扩展为"业务动作已执行"，零迁移）
  else:
      result = await self._internal.set_tier(...)   # 原逻辑
```

幂等双保险 + 限次：① 订单状态机（NOTPAY→SUCCESS→tier_applied，条件更新门闩）防止同单重复执行；② internal `credit_logs` 幂等键兜底（即使状态机异常也不会重复加钱）；③ internal `credit_logs` 限次键兜底（同一 api_key 跨渠道/跨单再次购买 → duplicate + already_used，不加钱）。

#### 2.5.4 internal_client.py（微信版）

- 新增 `add_credit` 方法，**显式 `provider="wechat"` 与 `credit_type="welcome_credit"`**（微信网关原本 set_tier 不传 provider 走默认，add_credit 必须显式传，保证 credit_logs 渠道隔离与限次键正确）。
- duplicate=true 时同样 ok=True（幂等/限次命中均视为成功，不触发微信重试）；`already_used` 通过响应 `reason` 区分，供告警。

#### 2.5.5 金额核对说明

- 回调金额核对逻辑不变：`total_cents != order.amount_cents`（1 分）即拒绝 → 防伪造回调/金额篡改。
- **重复购买边界**（v1.3-draft）：网关下单时不查主库（架构决策：网关不直连境外 DB），无法在扫码前拦截已购用户；限次在 internal add_credit 层兜底——第二次实付的 ¥0.01 已真实收款，**需运营人工退款**（订单记 SUCCESS + 告警，见 §2.5.3）。如需前端提示，可在落地页调 `vibe_balance` 或新增查询接口判断是否已购（本期不做，见 §8 待明确 #8）。

### 2.6 文案更新（保密红线：只讲产品行为，方法零提及）

统一新文案口径（全部公开物一致）：
> **"新用户注册后，花 $0.01（或 ¥0.01）解锁 $1 测试额度，可用于 Reddit 线索超量扣费。"**

| 文件 | 旧文案示例 | 新文案 |
|------|-----------|--------|
| `mcp_server.py` instructions | "注册送 $1 钱包" | "注册后花 $0.01（或 ¥0.01）解锁 $1 测试额度" |
| `vibedollar-skill/SKILL.md` | "免费送 $1 钱包"、"注册送 $1 钱包"、"credit_usd: 1.0" | "花 $0.01 解锁 $1 测试额度"；示例响应 `credit_usd: 0.0`（注册后）+ 解锁流程说明 |
| `publish/vibedollar-skill/SKILL.md` | 同上 | 与根 SKILL.md 同步 |
| `README.md` | "注册即送 $1 钱包" | 同上口径 |
| `docs/mcp-service-guide.md` | "送 $1 钱包" ×N | 同上口径（含 FAQ 中 $1 钱包问答） |
| `docs/vibedollar-product-decisions.md` | 历史决策记录 | **追加 v1.3 变更记录**，历史保留并标注"已被 v1.3 变更取代" |

SKILL.md 具体改动点（以根 SKILL.md 为准，发布副本同步）：
- L6 description、"快速开始"L33、"可用工具"表 L45、"定价"表 L111：注册送 $1 → 花 $0.01 解锁 $1
- 示例 L59 `credit_usd: 1.0` → `0.0`；L90 `vibe_balance` 示例同理
- 新增一行解锁说明（产品行为，无方法）："注册后通过落地页花 $0.01（或 ¥0.01）解锁 $1 测试额度，余额可用于红迪超量扣费"

---

## 3. 类图

```mermaid
classDiagram
    direction LR

    class AddCreditRequest {
        +str api_key
        +float amount_usd
        +str provider = "wechat"
        +str provider_sub_id = ""
        +str credit_type = "welcome_credit"
    }

    class InternalApiApp {
        +post_set_tier(req, token) JSONResponse
        +post_add_credit(req, token) JSONResponse
        -_check_token(token) bool
        -_connect() Connection
        -_credit_limit_hit(api_key, credit_type) bool
    }

    class CreditLogsStore {
        +str db_path
        +insert_or_ignore(api_key, amount_usd, provider, provider_sub_id, credit_type, ts) int
        +has_credit_type(api_key, credit_type) bool
        +get_credit(api_key) float
    }

    class InternalSetTierClient_creem {
        +str base_url
        +str token
        +set_tier(api_key, tier, provider_sub_id, provider) SetTierResult
        +add_credit(api_key, amount_usd, provider_sub_id, provider, credit_type) SetTierResult
    }

    class InternalSetTierClient_wechat {
        +str base_url
        +str token
        +set_tier(api_key, tier, provider_sub_id) SetTierResult
        +add_credit(api_key, amount_usd, provider_sub_id, provider, credit_type) SetTierResult
    }

    class SetTierResult {
        +bool ok
        +int status_code = 0
        +str error = ""
    }

    class CheckoutService {
        +create_checkout(plan, api_key, email) dict
        -_validate(plan, api_key) str
    }

    class WebhookService {
        +handle_event(raw_body, headers) tuple
        -_dispatch(event_name, payload) str
        -_apply_tier(obj, event_name) str
        -_apply_credit(obj, event_name) str
        -_map_tier(plan) str
    }

    class CreemCheckoutClient {
        +str api_key
        +dict variant_ids
        +create_checkout(api_key, plan, success_url, cancel_url, email) str
    }

    class PaymentService {
        +create_payment(api_key, email, tier, amount_cents, test_token) tuple
        +handle_notify(headers, body) tuple
        +get_order_status(out_trade_no) tuple
        -_apply_tier_flow(order, out_trade_no) tuple
        -_apply_credit_flow(order, out_trade_no) tuple
    }

    class OrderStore {
        +create(order) Order
        +get(out_trade_no) Order
        +mark_paid(out_trade_no, transaction_id) bool
        +mark_tier_applied(out_trade_no) bool
        +mark_need_retry(out_trade_no, reason) None
        +mark_api_key_not_found(out_trade_no) None
    }

    InternalApiApp --> CreditLogsStore : 新增 add_credit 落 credit_logs
    WebhookService --> InternalSetTierClient_creem : 分流 set_tier / add_credit
    CheckoutService --> CreemCheckoutClient : plan 白名单含 welcome_credit
    PaymentService --> InternalSetTierClient_wechat : 分流 set_tier / add_credit
    PaymentService --> OrderStore : 状态机复用
```

---

## 4. 时序图

### 4.1 Creem 渠道（$0.01 USD → credit_usd +1.0）

```mermaid
sequenceDiagram
    autonumber
    actor User as 用户
    participant LP as vibedollar.net 落地页
    participant CS as CheckoutService
    participant CC as CreemCheckoutClient
    participant CREEM as Creem (MoR)
    participant WH as WebhookService
    participant IC as InternalClient(creem)
    participant IA as internal_api :8771
    participant DB as mcp_store.db
    participant MCP as mcp_server

    User->>LP: 点击「花 $0.01 解锁 $1 测试额度」
    LP->>CS: GET/POST /creem/checkout?plan=welcome_credit&api_key=vibedollar_xxx
    CS->>CS: _validate(plan="welcome_credit", api_key) 通过（白名单已扩展）
    CS->>CC: create_checkout(api_key, "welcome_credit", success_url?plan=welcome_credit)
    CC->>CREEM: POST /v1/checkouts {product_id: welcome_credit, metadata:{api_key, plan}}
    CREEM-->>CC: checkout_url
    CC-->>CS: url
    CS-->>LP: 302 / {ok, url}
    LP-->>User: 跳转 Creem Checkout
    User->>CREEM: 支付 $0.01
    CREEM->>WH: webhook checkout.completed（object.metadata.plan="welcome_credit"）
    WH->>WH: 验签(HMAC) + 事件幂等(event_id) + 取 plan
    WH->>WH: plan=="welcome_credit" → _apply_credit
    WH->>IC: add_credit(api_key, amount_usd=1.0, provider="creem", provider_sub_id=checkout/sub id)
    IC->>IA: POST /internal/add_credit (X-Internal-Token)
    IA->>DB: BEGIN IMMEDIATE; INSERT credit_logs ON CONFLICT DO NOTHING
    IA->>DB: UPDATE api_keys SET credit_usd = credit_usd + 1.0
    DB-->>IA: commit（新余额）
    IA-->>IC: 200 {ok, credit_usd: 1.0}
    IC-->>WH: ok
    WH-->>CREEM: 200 {ok, summary: "credit_added"}
    User->>MCP: vibe_balance()
    MCP-->>User: {"ok": true, "credit_usd": 1.0, "tier": "free"}
```

### 4.2 微信渠道（¥0.01 CNY → credit_usd +1.0）

```mermaid
sequenceDiagram
    autonumber
    actor User as 用户
    participant LP as vibedollar.net 落地页
    participant PS as PaymentService
    participant WX as WechatPayClient
    participant WECHAT as 微信支付
    participant IC as InternalClient(wechat)
    participant IA as internal_api :8771
    participant DB as mcp_store.db
    participant MCP as mcp_server

    User->>LP: 点击「花 ¥0.01 解锁 $1 测试额度」
    LP->>PS: POST /api/pay/native {api_key, tier: "welcome_credit"}
    PS->>PS: tier=="welcome_credit" → amount=1 分, description 更新
    PS->>WX: create_native_order(VDxxx, "Welcome Credit", 1)
    WX->>WECHAT: 微信下单
    WECHAT-->>WX: code_url
    WX-->>PS: code_url
    PS->>PS: Order(tier="welcome_credit", amount_cents=1, status=NOTPAY) 落库
    PS-->>LP: 200 {ok, out_trade_no, code_url, amount_cents: 1}
    LP-->>User: 展示二维码
    User->>WECHAT: 微信扫码付 ¥0.01
    WECHAT->>PS: POST /api/pay/notify TRANSACTION.SUCCESS（验签+解密）
    PS->>PS: 金额核对(1分) + NOTPAY→SUCCESS（门闩 claimed）
    PS->>PS: order.tier=="welcome_credit" → _apply_credit_flow
    PS->>IC: add_credit(api_key, amount_usd=1.0, provider="wechat", provider_sub_id=out_trade_no)
    IC->>IA: POST /internal/add_credit (X-Internal-Token)
    IA->>DB: BEGIN IMMEDIATE; INSERT credit_logs ON CONFLICT DO NOTHING
    IA->>DB: UPDATE api_keys SET credit_usd = credit_usd + 1.0
    DB-->>IA: commit（新余额）
    IA-->>IC: 200 {ok, credit_usd: 1.0}
    IC-->>PS: ok
    PS->>PS: mark_tier_applied(out_trade_no)（语义：业务动作已执行）
    PS-->>WECHAT: 200 {code: SUCCESS}
    User->>LP: 轮询 GET /api/pay/orders/{out_trade_no}
    LP-->>User: ok=true, tier="welcome_credit", tier_applied=true
    User->>MCP: vibe_balance()
    MCP-->>User: {"ok": true, "credit_usd": 1.0, "tier": "free"}
```

---

## 5. 任务列表（有序，含依赖）

> 硬性约束：≤5 个任务；每个任务 ≥3 个文件；按功能模块分组；第一个任务为基础层。

| 任务 | 名称 | 源文件（创建/修改） | 依赖 | 优先级 |
|------|------|---------------------|------|--------|
| **T01** | 数据层与主服务：add_credit 接口（含幂等 + 限次）+ credit_logs + 注册送钱改 0 | `internal_api.py`（+add_credit 端点、+credit_logs 建表含 `UNIQUE(provider, provider_sub_id)` + `UNIQUE(api_key, credit_type)`、+AddCreditRequest(credit_type)、+限次检查）、`mcp_server.py`（FREE_CREDIT_USD=0.0、instructions、docstring）、`tests/test_internal_api.py`（+add_credit 用例：首次入账/同单幂等/同用户跨单限次/跨渠道限次/404/401/并发） | 无 | P0 |
| **T02** | Creem 渠道 welcome_credit | `creem_payment/config.py`（+plan/env/常量）、`creem_payment/checkout_service.py`（白名单）、`creem_payment/webhook_service.py`（分流 + `_apply_credit`，传 credit_type，duplicate 处理 + already_used 告警退款）、`creem_payment/internal_client.py`（+add_credit 含 credit_type）、`creem_payment/app.py`（variant_ids）、`creem_payment/.env.example`（+CREEM_VARIANT_WELCOME_CREDIT_ID）、`creem_payment/tests/test_creem_event_handlers.py`（+welcome_credit 事件用例：首次/重复/已购限次） | T01 | P0 |
| **T03** | 微信渠道 welcome_credit | `payment/config.py`（+常量）、`payment/models.py`（tier 描述）、`payment/order_service.py`（下单分支 + `_apply_credit_flow` 传 credit_type、duplicate/already_used 处理与告警）、`payment/internal_client.py`（+add_credit 含 provider="wechat"、credit_type）、`payment/tests/test_order_flow.py`（+welcome_credit 订单/回调/幂等/限次用例） | T01 | P0 |
| **T04** | 文案与发布物更新（保密红线） | `vibedollar-skill/SKILL.md`、`publish/vibedollar-skill/SKILL.md`（同步）、`README.md`、`docs/mcp-service-guide.md`、`docs/vibedollar-product-decisions.md`（追加 v1.3 变更记录） | T01 | P1 |
| **T05** | 集成验证与联调 | `scripts/e2e_creem_smoke.py`（或新增 welcome_credit 冒烟分支）、`creem_payment/tests/test_qa_independent_round1.py`（或新增独立 QA 用例）、`payment/tests/test_test_amount.py`（回归）、`docs/vibedollar-creem-runbook.md`（部署步骤补 welcome_credit + Creem Dashboard 建 $0.01 onetime 产品说明） | T02、T03 | P1 |

### 任务依赖图

```mermaid
graph LR
    T01[T01 数据层/主服务] --> T02[T02 Creem 渠道]
    T01 --> T03[T03 微信渠道]
    T01 --> T04[T04 文案发布物]
    T02 --> T05[T05 集成验证]
    T03 --> T05
```

### 验收要点（每个任务）

- **T01**：`pytest tests/test_internal_api.py` 全绿；add_credit 同 provider_sub_id 二次调用返回 `duplicate: true, reason: idempotent` 且余额不变；同 api_key 再次购买（新单号/另一渠道）返回 `duplicate: true, reason: already_used` 且余额不变；api_key 不存在返回 404 且 credit_logs 无残留；限次命中后 credit_logs 无新增行。
- **T02**：Creem 侧 welcome_credit checkout 创建成功；webhook checkout.completed(plan=welcome_credit) → credit_usd+1.0；重复事件不重复加钱；**同 api_key 二次购买（含跨渠道）→ 告警退款路径**；starter/pro 置 tier 回归全绿。
- **T03**：微信 native 下单 tier=welcome_credit 金额 1 分；回调/轮询触发 add_credit；同单重复回调不重复加钱；**同 api_key 二次购买 → 订单 SUCCESS + already_used 告警（人工退款）**；starter/pro 置 tier 回归全绿。
- **T04**：全仓 grep 无残留"注册送 $1 / 免费送 $1 / 送 $1 钱包"（历史决策文档除外，已标注取代）；公开物零方法提及。
- **T05**：双渠道端到端冒烟通过；README/runbook 与部署一致。

---

## 6. 依赖包列表

**无需新增任何第三方包**（幂等表用 SQLite 内置；验签/加密沿用现有库）。

现有依赖（保持不动）：

```
# internal_api / mcp_server（项目根）
fastapi>=0.110
uvicorn[standard]>=0.29
pydantic>=2.6
python-dotenv>=1.0
# 测试: pytest>=8.0

# creem_payment（境外 VPS）
fastapi>=0.110
uvicorn[standard]>=0.29
httpx>=0.27              # 调 Creem API + 本机 internal_api
pydantic>=2.6
python-dotenv>=1.0
# 测试: pytest>=8.0, respx>=0.21

# payment（微信网关）
fastapi>=0.110
uvicorn[standard]>=0.29
cryptography>=42.0       # RSA 验签 + AES-256-GCM 解密
httpx>=0.27              # 调微信 API + 内部接口
pydantic>=2.6
python-dotenv>=1.0
# 测试: pytest>=8.0, respx>=0.21
```

---

## 7. 共享知识（跨任务约定）

1. **幂等键与限次键**：`credit_logs` 两个独立唯一约束——**幂等键 `UNIQUE(provider, provider_sub_id)`**（Creem = checkout/subscription id `_extract_sub_id` 结果；微信 = `out_trade_no` 网关生成天然唯一），防"同一支付单重复回调加两次钱"；**限次键 `UNIQUE(api_key, credit_type)`**，防"同一 api_key 跨单/跨渠道多次购买"（产品已拍板：welcome_credit 限每人一次）。**任何渠道不得自行更改 provider_sub_id 语义；add_credit 调用必须显式传 `credit_type="welcome_credit"`**。
2. **币种约定**：Creem 实付 **$0.01 USD**；微信实付 **¥0.01 CNY（1 分）**；入账统一 **`credit_usd +1.0`（amount_usd=1.0 固定）**，**不做汇率换算**（1 分人民币买 $1 额度是产品补贴，非 7.2 汇率）。`credit_logs.amount_usd` 存的是入账额度，与实付币种无关。
3. **事务铁律**：add_credit 的 `INSERT credit_logs` + `UPDATE api_keys` 必须在同一事务（`BEGIN IMMEDIATE`）；`UPDATE` 0 行必须 ROLLBACK。实现时 `conn.isolation_level = None` 后显式 BEGIN。
4. **边界**：welcome_credit **不写 subscriptions 表、不置 tier、不影响 quota**；`add_credit` 与 `set_tier` 完全并列互不影响；订单表 `tier_applied` 列名保留，welcome_credit 场景语义扩展为"业务动作已执行"（零迁移）。
5. **env 变更**：新增 `CREEM_VARIANT_WELCOME_CREDIT_ID`（仅 .env，不进代码/文档；生产 systemd EnvironmentFile）。微信侧 welcome_credit 金额固定写死（1 分），**不加 env**。
6. **错误语义对齐**（两渠道 + internal 一致）：5xx/网络 → 可重试（渠道重试 webhook/回调）；401 → 配置错误不重试；404 api_key not found → 告警 + 人工核查退款，终止渠道重试；400 → 契约错误不重试。**`duplicate=true`（幂等 idempotent / 限次 already_used）一律视为成功（ok=true）**，绝不触发渠道重试——否则 webhook/回调重试会造成告警风暴。
7. **重复购买退款约定**：限次命中时渠道侧订单/事件仍记 SUCCESS（业务动作已执行），但必须日志告警 `already_used`（含 provider_sub_id / 脱敏 api_key），**实付 $0.01 / ¥0.01 由运营人工退款**（welcome_credit 金额极小，不做自动退款）。
8. **日志脱敏**：api_key 只记前 12 位（沿用 `_mask` / `mask_key`）；禁止记录 X-Internal-Token、Creem/微信凭据、完整回调明文。
9. **保密红线**：所有公开文案（SKILL.md/README/落地页）只讲"花 $0.01（或 ¥0.01）解锁 $1 测试额度"，**零提及** Creem/微信/内部接口/支付网关域名。
10. **时间格式**：全栈 `%Y-%m-%dT%H:%M:%S` 本地时间（与 mcp_server/internal_api/网关一致）。
11. **发布物同步**：`vibedollar-skill/SKILL.md` 与 `publish/vibedollar-skill/SKILL.md` 必须同步修改，禁止只改一份。

---

## 8. 待明确事项（实现前需确认）

1. ~~welcome_credit 是否限每人一次？~~ **已拍板：限每人一次（B 方案）**。已落实：`credit_logs` 限次键 `UNIQUE(api_key, credit_type)` + add_credit 业务校验，重复购买幂等返回成功（`duplicate: true, reason: already_used`）不加钱，渠道侧告警 + 人工退款实付。~~（原风险提示：不限则 "$0.01→$1" 100 倍杠杆囤额度）~~
2. **Creem onetime 产品的 webhook 事件形态待 sandbox 实测校准**：`checkout.completed` 的 object 是 checkout 对象（`_extract_sub_id` 取 `object.id`）还是仍会生成 subscription（取 `object.subscription.id`）？以及是否触发 `subscription.active` 等事件。代码已按两种形态兼容（`_extract_sub_id` + add_credit 幂等兜底），但 summary 日志/告警文案需实测后微调。
3. **Creem Dashboard 需新建 $0.01 onetime 产品**（非 recurring），取得 variant id 填入 `CREEM_VARIANT_WELCOME_CREDIT_ID`——属于部署操作，需确认 onetime 产品在 Creem 平台可建且审核要求（1 分钱产品是否有最低价格限制）。
4. **成功落地页**：`success_url?plan=welcome_credit` 现有 `upgrade-success` 页是否要显示"额度已到账"引导（vibe_balance 查询），页面产品待定。
5. **微信侧轮询响应的 `tier` 字段**：welcome_credit 订单轮询返回 `tier="welcome_credit"`，前端/客户端是否需要新文案展示（"解锁成功"），需产品确认展示层。
6. **老测试账号已送的 $1**：产品已拍板不回收，无需动作；但 QA 报告/测试基线（如 `docs/QA_计费授权禁用专项测试报告.md` 中注册送 $1 的断言）需在 T04/T05 同步更新为"注册 credit_usd=0.0"。
7. **是否同步更新 `docs/vibedollar-marketing-plan.md`**（L97 含"注册送 $1 钱包"）：属营销文档，建议追加变更标注，但非发布物硬性要求，T04 顺带处理即可。
8. **（新增）重复购买的运营动作**：限次由 internal 兜底，但**下单端不拦截**（网关/落地页不直连主库）。是否需要落地页在用户已购后隐藏入口（如新增只读查询接口 `/internal/has_credit` 或在 checkout 前置校验），本期不做、待产品确认；当前重复购买仅走"告警 + 人工退款"。
