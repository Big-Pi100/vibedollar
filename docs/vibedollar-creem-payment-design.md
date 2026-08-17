# vibedollar Creem.io 接入 — 正式架构方案 + 任务分解（LS → Creem 增量调整）

> 版本：v1.0
> 角色：架构师（高见远）
> 日期：2026-08-11
> 状态：✅ 设计完成（待评审）
> 性质：本文档为 `docs/vibedollar-lemon-squeezy-design.md`（LS 原方案，532 行）的**增量调整**——架构骨架、服务形态、任务划分完全沿用 LS 方案，仅替换支付平台差异（验签 / 事件集 / 用户关联 / API / 提现合规）。
> 关联文档：`docs/vibedollar-lemon-squeezy-design.md`（LS 原方案，本方案对照基线）、`docs/vibedollar-payment-gateway-design.md`（微信支付网关，内部置 tier 契约 §3.1③ / subscriptions 表 / 共享知识 §7）、`docs/vibedollar-product-decisions.md`（§4.1 双轨支付 / §4.3 定价）、`internal_api.py`（复用置 tier，provider 扩展点已确认）、`mcp_server.py`（TIERS / subscriptions 结构，只读）

---

## 0. 硬性约束自查（提交前核对）

| # | 约束 | 方案落实 | 状态 |
|---|------|---------|------|
| 1 | 复用 internal_api 置 tier，不重复实现 | Creem webhook 处理层只做**验签 + 事件语义解析**，置 tier 一律调本机 `internal_api.py`（127.0.0.1:8771）；仅对 `internal_api.py` 做**最小向后兼容扩展**（`SetTierRequest` 增加 `provider` 字段，默认 `wechat` 不影响微信网关）；`mcp_server.py` 零改动 | ✅ |
| 2 | 保密红线：CREEM_API_KEY / CREEM_WEBHOOK_SECRET 只进 .env | 所有真实凭据（Creem API key、webhook secret、internal token、variant id）只进境外 VPS 的 `.env`（systemd EnvironmentFile），代码与文档一律占位符；`.env.example` 全占位符 | ✅ |
| 3 | 与微信支付并存（双轨） | `subscriptions.provider` 区分：微信 `provider='wechat'`（已上线不变），Creem `provider='creem'`（本期新增）；`internal_api.py` 增加 provider 白名单 `{wechat, creem}` | ✅ |
| 4 | Creem webhook 接收端放境外 | 新增 `creem_payment/` 服务跑在**新加坡 VPS 本机**（127.0.0.1:8780），走既有 Cloudflare 隧道 `mcp.vibedollar.net/creem/*` 暴露公网；数据源在境外、置 tier 直连本机，零跨境 | ✅ |
| 5 | api_key 关联用 metadata | Creem Checkout **API 动态创建**（`metadata: {api_key, plan}`）→ webhook 事件 payload `object.metadata` 原样返回（subscription 对象同样持有）→ 解析置 tier；api_key 不存在时行为与微信一致（404 透出 + 告警人工处理） | ✅ |

---

## 1. 与 LS 方案的差异对照表（核心章节）

> 结论先行：**架构骨架 100% 沿用 LS 方案**（境外小服务 + Cloudflare 隧道 + 复用 internal_api + 每日对账降级 + T01-T05 任务划分），平台差异全部收敛在 `creem_payment/` 内部与 internal_api 的一处白名单扩展。

| # | 维度 | LS 做法 | Creem 做法 | 影响面 |
|---|------|---------|-----------|--------|
| 1 | **平台/API** | `api.lemonsqueezy.com/v1`（JSON:API 格式，`data.attributes` / `relationships`） | `api.creem.io/v1`（REST JSON，`productId` / `successUrl` / `metadata`） | `lemon_squeezy.py` → `creem.py` 重写（~150 行），请求/响应字段名全换 |
| 2 | **验签算法** | header `X-Signature: t=<ts>,v1=<hex>`，`HMAC(secret, f"{t}.{raw_body}")` | header `creem-signature`，`HMAC(secret, raw_body)`——**无时间戳拼接**，hex 常量时间比较 | `verify_signature()` 简化（无 t 解析）；无时间戳防重放 → 靠事件幂等兜底（见 §4.3） |
| 3 | **用户关联** | checkout 创建传 `custom_data`，webhook 读 `meta.custom_data` | checkout 创建传 **`metadata`**，webhook 读 **`object.metadata`**（subscription 对象同样持有） | 字段名与取值路径变化；webhook 解析函数 `_extract_metadata()` 替换 `_extract_custom()` |
| 4 | **事件集** | 6 类：order_created / subscription_created / updated / cancelled / expired / order_refunded | **13 类**：checkout.completed / subscription.active / paid / canceled / scheduled_cancel / past_due / unpaid / expired / update / trialing / paused / refund.created / dispute.created | `webhook_service` 事件映射表重写；新增 scheduled_cancel / past_due / unpaid / dispute 分支 |
| 5 | **支付成功事件语义** | `order_created`（订单语义，首单/续费都触发） | **支付与订阅分离**：首单 `checkout.completed` + `subscription.active`（双事件），续费 `subscription.paid` | 首单双事件需幂等（`provider_sub_id` 去重）；续费逻辑更直接 |
| 6 | **续费顺延** | 续费新 order_created → set_tier 顺延 period_end | `subscription.paid`（同一 subscription id）→ set_tier 幂等顺延 | 续费路径更简单，幂等键不变 |
| 7 | **取消语义** | `subscription_cancelled`（单事件） | `subscription.scheduled_cancel`（计划周期末取消）+ `subscription.canceled`（已取消） | 新增 scheduled_cancel 显式分支：标 `status='cancelled'` 保留 period_end，tier 不变 |
| 8 | **扣款失败** | 无明确事件 | `subscription.past_due`（催缴中）/ `subscription.unpaid`（催缴结束） | 新增处理：**只标状态不降级**（用户已付当期费用），reconcile 到期统一置 free；可告警 |
| 9 | **退款/拒付** | `order_refunded`（退款） | `refund.created`（退款）+ `dispute.created`（拒付） | 新增 dispute 分支：只告警不降级，人工介入（拒付风险更高，告警级别上调） |
| 10 | **API key 格式** | 无前缀区分（test mode 独立环境） | `creem_test_`（sandbox）/ `creem_`（live） | env 命名 `CREEM_API_KEY`；Test Mode 是独立环境，联调用 test key |
| 11 | **重试策略** | LS 重试（退避未明示） | 非 200 → **30s→1m→5m→1h 渐进退避** | webhook 必须快速回 200；500 会多次重试 → 幂等必须可靠（events.db + provider_sub_id 双保险） |
| 12 | **IP 白名单** | LS 无 | Creem 无；**Cloudflare Bot Fight Mode 需禁用或为 /creem/* 配 skip rule** | 隧道规则文档新增 WAF 注意事项；安全面从"IP 白名单"转为"验签 + 事件幂等" |
| 13 | **MoR 提现合规** | LS 被 Stripe 收购后**不接受中国大陆新商户**（KYC 过不了） | **支持中国商户**：支付宝 CNY 提现（单次 ≤ 5 万）+ 加密提现 USDC via Polygon（2%） | 合规路径打通（选 Creem 的决定性理由）；提现额度限制记入 runbook |
| 14 | **目录/服务名** | `ls_payment/`、路由 `/ls/*`、`ls_events.db` | `creem_payment/`、路由 `/creem/*`、`creem_events.db` | 文件整体重命名；隧道规则路径改 `/creem/*` → 127.0.0.1:8780 |
| 15 | **internal_api provider** | 白名单 `{wechat, lemon_squeezy}` | 白名单 `{wechat, creem}` | `internal_api.py` 扩展点已确认（`PROVIDER="wechat"` 硬编码处改为 `req.provider`，< 20 行）；**LS 未上线 → 无需存量迁移** |
| 16 | **provider_sub_id** | = LS subscription id（非 order id） | = Creem **subscription id**（非 checkout id）——续费时订阅不变、事件变，用 sub id 幂等顺延 | 语义一致，无变化；checkout.completed 取 `object.subscription.id` |
| 17 | **事件流水** | `ls_payment/ls_events.db` | `creem_payment/creem_events.db` | 重命名；表结构相同（event_id UNIQUE 幂等） |
| 18 | **支付入口** | `GET/POST /ls/checkout?plan=…&api_key=…` | `GET/POST /creem/checkout?plan=…&api_key=…`（successUrl/cancelUrl 指向 vibedollar.net 落地页） | 路由路径换；落地页按钮指向更新（vibedollar.net 静态站无后端，仍走 302 直链） |

---

## 2. 实现方案（复用 LS 骨架 + 差异点）

### 2.1 总体架构

```
海外用户 ── vibedollar.net 落地页 "Subscribe" 按钮
              │
              ▼
新加坡 VPS（43.160.214.151，MCP 主服务所在，不新增机器）
  creem_payment 服务（FastAPI，127.0.0.1:8780，走 Cloudflare 隧道 mcp.vibedollar.net/creem/*）
  ① GET/POST /creem/checkout?plan=pro&api_key=xxx ──▶ Creem Checkout API（api.creem.io/v1）
      ──▶ 302 重定向到 Creem 托管 Checkout 页（MoR：税/合规/发票/退款全由 Creem 负责；支付宝提现）
  ② 用户付 $39/$79 成功，Creem 服务器 ──▶ POST mcp.vibedollar.net/creem/webhook（creem-signature HMAC）
  ③ creem_payment 验签（HMAC-SHA256 + 原始 body，标准库 hmac）→ 事件语义解析（checkout.completed / subscription.*）
  ④ 调本机 internal_api.py（127.0.0.1:8771，X-Internal-Token，provider='creem'）
  ⑤ internal_api：UPDATE api_keys SET tier=? + INSERT subscriptions(provider='creem')（幂等）
  ⑥ 用户下次调 vibe_balance ──▶ 读到新 tier / 新配额（mcp_server.py 零改动）
```

### 2.2 关键决策与理由（沿用 LS §1.2 的 6 项决策，平台差异更新）

| # | 决策点 | 结论 | 理由 |
|---|--------|------|------|
| 1 | **webhook 接收端放哪** | **境外新加坡 VPS 新增 `creem_payment/` 小服务**（不塞进国内支付网关，不复用国内 `payment/`） | 与 LS 完全一致：① Creem 是境外服务，webhook 直达新加坡链路最短；② 置 tier 目标库 `mcp_store.db` 在境外本机，webhook 处理后**直接调本机 127.0.0.1:8771**，不依赖隧道（隧道只在 Creem→公网入站这一段用）；③ 国内 VPS 只跑微信支付（境内可达是硬需求）；④ 故障域隔离：Creem 服务挂不影响微信支付 |
| 2 | **支付入口形态：静态链接 vs API 动态创建** | **API 动态创建 checkout**（`POST /v1/checkouts` + `metadata`） | 与 LS 同理：静态链接无法按用户携带不同 api_key；API 动态创建仅需一个 Creem API key，同步返回 checkout URL，MoR 全托管不变 |
| 3 | **入口端点放哪** | `creem_payment` 提供 `GET /creem/checkout`（302 到 Creem URL）作为落地页直链；`POST /creem/checkout` 返回 `{url}` 供前端 JS 跳转 | vibedollar.net 是静态 GEO 内容站，无法承载后端；successUrl 指向 vibedollar.net 成功页（产品待定，见 §10 #9） |
| 4 | **订阅取消/续费策略** | **续费：Creem 自动续费触发 `subscription.paid` → 复用 set_tier 顺延 period_end**；**取消：`subscription.canceled` / `subscription.scheduled_cancel` 只标 `status='cancelled'`（保留 period_end，用户用到当期结束），到期由每日对账任务降级 free** | 与 LS 一致：MoR 惯例，已付当期费用不立即降级；降级走后台批处理；**技术约束：internal_api 的 `ALLOWED_TIERS` 只有 {starter, pro}，置 tier 接口语义就是"付费升级"，降级由独立脚本直连 DB 执行** |
| 5 | **internal_api 最小改造** | `SetTierRequest` 增加可选 `provider` 字段（默认 `"wechat"`，白名单 `{wechat, creem}`），所有 subscriptions 读写改用 `req.provider` | 与 LS 一致；微信网关已上线、请求不带 provider，默认值保证**零回归**；幂等去重键变为 `(api_key, provider, provider_sub_id)`，天然隔离两渠道 |
| 6 | **api_key 传输风险** | 主推 `POST /creem/checkout`（api_key 在 body）；`GET` 直链作为 v1 落地页形态（标注风险：api_key 会出现在浏览器历史/隧道访问日志） | 与 LS 一致；共享知识 §8 强制日志脱敏（只记前 12 位）。待明确事项 #9 由产品拍板最终形态 |
| 7 | **扣款失败（新增决策）** | `subscription.past_due` / `subscription.unpaid` **只标状态 + 告警，不实时降级**（用户已付当期费用，Creem 催缴期内续费仍可能成功），period_end 到期由 reconcile 统一置 free | 与"到期降级"哲学一致；避免催缴中误降级造成争议；`subscription.paid` 会随时把状态翻回 active |
| 8 | **Bot Fight Mode（新增决策）** | Cloudflare 隧道**禁用 Bot Fight Mode** 或为 `/creem/*` 增加 WAF skip rule（Creem 无 IP 白名单可加） | Creem 官方文档明确要求；否则 Creem webhook 会被 Cloudflare 拦在边缘，重试退避仍收不到 |

### 2.3 为什么复用 internal_api 而不是在 creem_payment 里直接写 DB

- **单一事实源**：置 tier 的"UPDATE api_keys + INSERT subscriptions + 幂等去重"逻辑已上线验证（微信支付在用），复用零新逻辑、零回归；
- **并发安全**：`internal_api.py` 已处理 WAL / busy_timeout / 幂等（含 BugFix 2 的 WAL 单次初始化），creem_payment 不重复造；
- **webhook 服务保持薄**：creem_payment 只做三件事——验签、把 Creem 事件翻译成 `set_tier(api_key, tier, provider_sub_id, provider)` 调用、以及**状态类事件的标状态更新**（cancelled/past_due/unpaid/expired，走 `subscriptions_store.py` 直连 DB，同 LS 设计）。

> 说明：internal_api 语义是"付费升级"（`ALLOWED_TIERS` 无 free），因此**取消/催缴/过期等状态标记不能走 internal_api**，由 creem_payment 内 `subscriptions_store.py` 直连 `mcp_store.db` 做纯状态 UPDATE（不动 api_keys.tier），与 LS 方案的 `subscription_cancelled → UPDATE subscriptions SET status='cancelled'` 路径一致。

### 2.4 域名与公网暴露（复用既有 Cloudflare 隧道 + Bot Fight Mode 注意事项）

```
Cloudflare 隧道（境外 VPS 上 ~/.cloudflared/config.yml 已有 mcp.vibedollar.net）
  新增规则：mcp.vibedollar.net/creem/*  → http://127.0.0.1:8780   （creem_payment 服务）
  既有规则：mcp.vibedollar.net/internal/* → http://127.0.0.1:8771 （internal_api，不动）

⚠️ 隧道 WAF 配置（Creem 特有，LS 方案没有）：
  Creem 无 IP 白名单，Cloudflare Bot Fight Mode 会拦自动流量 → 必须：
    方案 A（推荐）：Dashboard → Security → WAF → 增加 skip rule：URI Path 含 /creem/webhook → Skip 托管规则；
    方案 B：直接关闭该 hostname 的 Bot Fight Mode；
  二选一在 T01 隧道规则文档中写明操作步骤（§10 #1 确认现状）。

Creem Dashboard 配置：
  Webhook URL: https://mcp.vibedollar.net/creem/webhook
  事件订阅：checkout.completed, subscription.active, subscription.paid, subscription.canceled,
           subscription.scheduled_cancel, subscription.past_due, subscription.unpaid,
           subscription.expired, subscription.update, subscription.trialing, subscription.paused,
           refund.created, dispute.created（13 类全订，未处理事件只记录不报错）
  Secret: Dashboard → Developers > Webhook 获取 → CREEM_WEBHOOK_SECRET
```

> 不新开公网端口、不新增域名、不碰国内 nginx：creem_payment 与 internal_api 一样只监听 127.0.0.1，公网入站全部走既有隧道，攻击面最小。

### 2.5 框架选型（与 LS 完全一致，无新增依赖）

| 组件 | 选型 | 理由 |
|------|------|------|
| Web 框架 | **FastAPI**（uvicorn） | 与 internal_api / 微信支付网关同栈（Starlette 生态），维护一致；Pydantic 校验 webhook 载荷 |
| Creem 对接 | 自研轻封装 `creem.py`（~150 行） | Creem 只有两个动作：创建 checkout + 查订阅（reconcile 用）；REST 直调最简 |
| 验签 | 标准库 `hmac` + `hashlib`（HMAC-SHA256） | Creem 签名 = `HMAC_SHA256(secret, raw_body)`，比 LS 更简单（无 t 拼接），无需 cryptography 依赖 |
| HTTP 客户端 | `httpx`（AsyncClient） | 调 Creem API + 本机 internal_api 共用；与 payment/ 一致 |
| 本地存储 | SQLite（`creem_payment/creem_events.db`） | 只存 webhook 事件流水（event_id 幂等/排查重放）；业务数据仍以 mcp_store.db 的 subscriptions 为唯一事实源 |
| 部署 | systemd（`127.0.0.1:8780`）+ Cloudflare 隧道规则 | 与 internal_api.service 同款风格，不引入 nginx/certbot（TLS 由 Cloudflare 终结） |

---

## 3. 文件列表及相对路径

### 3.1 新增：境外 creem_payment 服务（新加坡 VPS，独立目录，替代 ls_payment/）

```
creem_payment/
├── app.py                      # FastAPI 入口：GET/POST /creem/checkout、POST /creem/webhook、GET /healthz
├── config.py                   # 配置加载（.env / systemd EnvironmentFile）：CREEM_API_KEY、CREEM_WEBHOOK_SECRET、
│                               #   variant_id 映射、internal base/token、DB 路径
├── models.py                   # Pydantic 模型：CreemCheckoutRequest / CreemWebhookPayload / 事件数据结构
├── creem.py                    # Creem 核心封装：create_checkout()（动态创建，带 metadata）、
│                               #   verify_signature()（HMAC-SHA256 + 原始 body）、get_subscription()（reconcile 用）
├── webhook_service.py          # 事件处理：13 类事件 → 置tier / 标状态 / 告警（映射表见 §4.3）
├── checkout_service.py         # 业务层：校验 plan/api_key → 调 Creem 创建 checkout → 记录/重定向
├── subscriptions_store.py      # mcp_store.db 状态更新（cancelled/past_due/unpaid/expired/paused；不动 api_keys.tier）
├── internal_client.py          # 本机 internal_api 置 tier 客户端（X-Internal-Token，localhost）
├── events_store.py             # creem_events.db：webhook 事件流水（event_id 幂等去重）
├── requirements.txt            # 依赖清单
├── .env.example                # 配置模板（占位符，不含真实凭据）
├── deploy/
│   ├── vibedollar-creem.service   # systemd 单元（uvicorn 127.0.0.1:8780）
│   └── cloudflared-add-rule.md    # Cloudflare 隧道新增 /creem/* 规则 + Bot Fight Mode skip 步骤
└── tests/
    ├── conftest.py             # 测试夹具：签名密钥/事件样本/临时 DB
    ├── test_creem_webhook_sign.py # HMAC 验签向量测试（raw body 格式 + 篡改拒绝 + 空 header 拒绝）
    ├── test_creem_event_handlers.py # 各事件→置tier/标状态/幂等/404 透出（13 类全覆盖）
    └── test_checkout_flow.py   # checkout→webhook→置tier 全流程（mock Creem API 与 internal_api）
```

### 3.2 修改：境外 internal_api.py（最小向后兼容扩展，唯一改动的主服务侧文件）

```
internal_api.py                 # 修改：SetTierRequest 增加 provider 字段（默认 wechat，白名单校验）；
                                #   PROVIDER 硬编码处（SELECT/INSERT 三处）改用 req.provider（< 20 行改动）
tests/test_internal_api.py      # 扩展：provider='creem' 用例 + 默认 wechat 回归用例
```

### 3.3 新增：运维/对账脚本（境外 VPS，独立于服务进程）

```
scripts/reconcile_creem.py      # 每日对账 + 过期降级：扫描 provider='creem' 且 period_end < now 的订阅
                                #   → 置 free + status='expired'（可选：Creem API 拉订阅交叉核对，见 §10 #6）
scripts/deploy_creem.sh         # 部署脚本：安装依赖、写 .env 校验、systemd 单元、重载、隧道规则检查
scripts/e2e_creem_smoke.py      # 端到端冒烟：healthz → 创建测试 checkout → 模拟 webhook → 查 tier
```

> `mcp_server.py`、`payment/`（国内微信网关）、`pipeline/`、`knowledge/`、`ls_payment/`（若存在）**一律不改动**。

---

## 4. 数据结构和接口（类图）

> 图文件：`docs/creem-class-diagram.mermaid`

```mermaid
classDiagram
    class CreemCheckoutClient {
        +str api_key
        +dict product_variant_ids
        +create_checkout(variant_id, api_key, plan, success_url, cancel_url, email) str
        +get_subscription(sub_id) dict
    }
    class CreemSignatureVerifier {
        +str webhook_secret
        +verify(raw_body_bytes, signature_header) bool
        -_hmac_hex(secret, raw_body) str
    }
    class WebhookService {
        +handle_event(raw_body, headers) dict
        -_dispatch(event_name, payload) dict
        -_handle_checkout_completed(payload) dict
        -_handle_subscription_active(payload) dict
        -_handle_subscription_paid(payload) dict
        -_handle_subscription_canceled(payload) dict
        -_handle_subscription_scheduled_cancel(payload) dict
        -_handle_subscription_past_due(payload) dict
        -_handle_subscription_unpaid(payload) dict
        -_handle_subscription_expired(payload) dict
        -_handle_subscription_update(payload) dict
        -_handle_subscription_trialing(payload) dict
        -_handle_subscription_paused(payload) dict
        -_handle_refund_created(payload) dict
        -_handle_dispute_created(payload) dict
        -_extract_metadata(payload) dict
        -_extract_sub_id(payload) str
        -_map_tier(plan) str
        -_to_local_ts(iso_utc) str
    }
    class CheckoutService {
        +create_checkout(plan, api_key, email) dict
        -_validate(plan, api_key) dict
    }
    class InternalSetTierClient {
        +str base_url
        +str token
        +set_tier(api_key, tier, provider_sub_id, provider) SetTierResult
        -_normalize_base_url(base_url) str
    }
    class SubscriptionsStore {
        +mark_status(provider_sub_id, status) int
        +get_by_provider_sub_id(provider_sub_id) dict
        -_connect() sqlite3.Connection
    }
    class EventsStore {
        +is_duplicate(event_id) bool
        +record(event_id, event_name, summary) bool
    }
    class CreemWebhookAPI {
        +POST /creem/webhook
        +GET /creem/checkout
        +POST /creem/checkout
        +GET /healthz
    }
    class TierCleanupJob {
        +run() dict
        -_find_expired_subs() list
        -_downgrade_to_free(api_key) int
    }
    class InternalSetTierAPI {
        +POST /internal/set_tier
        -_check_token(header) bool
        -_check_provider(provider) bool
        -_update_tier(api_key, tier, provider) dict
    }
    class subscriptions {
        +int id
        +str api_key
        +str tier
        +str status
        +str provider
        +str provider_sub_id
        +str current_period_start
        +str current_period_end
        +float plan_price_usd
        +str created_at
    }

    CreemWebhookAPI --> CheckoutService : /creem/checkout
    CreemWebhookAPI --> WebhookService : /creem/webhook
    CheckoutService --> CreemCheckoutClient
    WebhookService --> CreemSignatureVerifier
    WebhookService --> EventsStore
    WebhookService --> SubscriptionsStore : 状态事件（cancelled/past_due/unpaid/expired）
    WebhookService --> InternalSetTierClient : 支付事件（checkout.completed/active/paid）
    InternalSetTierClient --> InternalSetTierAPI : localhost:8771 HTTP
    InternalSetTierAPI --> subscriptions : INSERT/UPDATE provider='creem'
    SubscriptionsStore --> subscriptions : 状态更新（不动 api_keys.tier）
    TierCleanupJob --> subscriptions : 扫描过期 → UPDATE api_keys.tier='free'
```

### 4.1 核心接口契约

#### ① 创建 Checkout（creem_payment → Creem，本期新增）

```
POST https://api.creem.io/v1/checkouts
Header: x-api-key: <CREEM_API_KEY>            # creem_test_xxx（sandbox）/ creem_xxx（live）；头名以 sandbox 实测为准
        Content-Type: application/json

Body: {
  "productId": "<CREEM_VARIANT_PRO_ID>",      # variant id（product 含 price + billing: recurring every-month）
  "successUrl": "https://vibedollar.net/upgrade-success?plan=pro",   # 成功页（产品待定，§10 #9）
  "cancelUrl":  "https://vibedollar.net/pricing",                    # 可选，取消返回页
  "metadata":   {"api_key": "vibedollar_xxx", "plan": "pro"},        # ← 关联用户事实标准（替代 LS custom_data）
  "customer":   {"email": "user@example.com"}                        # 可选，预填邮箱
}
Resp 201: {"id": "checkout_xxx", "url": "https://checkout.creem.io/..."}
```

> variant 映射（config 只读，不入代码/文档）：`starter → CREEM_VARIANT_STARTER_ID`、`pro → CREEM_VARIANT_PRO_ID`（审核通过后在 Creem Dashboard 的 Product/Variant 页获取）。
> `metadata.plan` 由服务端按请求 `plan` 参数写入，**webhook 侧以 `object.metadata.plan` 为准判 tier**（不依赖 variant id 反向映射，避免配置漂移）——与 LS 方案同策略。

#### ② Creem Webhook 回调 + 验签（Creem → creem_payment，本期新增）

```
POST https://mcp.vibedollar.net/creem/webhook
Header: creem-signature: <hex_hmac_sha256>        # 注意：不是 LS 的 X-Signature: t,v1 格式
Body(原始 JSON 字节，验签必须用原始字节，不得用解析后对象):
{
  "id": "evt_xxx",                                # 事件唯一 id（若 Creem 提供 → events.db 幂等主键）
  "type": "subscription.paid",                    # 事件名（13 类之一）
  "data": {
    "object": {
      "id": "sub_xxx",                            # subscription id → provider_sub_id
      "status": "active",
      "metadata": {"api_key": "vibedollar_xxx", "plan": "pro"},   # ← 原样返回，subscription 对象同样持有
      "current_period_start": "2026-08-11T00:00:00Z",
      "current_period_end":   "2026-09-11T00:00:00Z",
      "cancel_at_period_end": false
    }
  }
}
```

验签函数（`creem_payment/creem.py`，标准库实现）：

```python
import hashlib
import hmac

def verify_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Creem webhook 验签。

    header: creem-signature
    算法:   HMAC-SHA256
    key:    CREEM_WEBHOOK_SECRET（Dashboard → Developers > Webhook）
    message: 原始 request body 字节（无时间戳拼接，与 LS 的 t.v1 格式不同）
    """
    if not secret or not signature_header:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, signature_header.strip().lower())
```

> FastAPI 侧必须 `raw = await request.body()` 取原始字节再验签，验签通过后才交给 Pydantic 解析；**严禁用已解析 JSON 验签**（签名基于原始字节）。

#### ③ 内部置 tier（creem_payment → internal_api，**复用 + 最小扩展**）

```
POST http://127.0.0.1:8771/internal/set_tier
Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>
Body: {"api_key": "vibedollar_xxx", "tier": "starter"|"pro",
       "provider_sub_id": "sub_xxx", "provider": "creem"}   # provider 为本期新增字段（白名单 {wechat, creem}）

Resp 200: {"ok": true, "tier": "starter"}
Resp 400: {"ok": false, "error": "invalid tier"} | "invalid provider"
Resp 401: {"ok": false, "error": "unauthorized"}
Resp 404: {"ok": false, "error": "api_key not found"}   # 决策 4：透出 → 告警 + 人工核查退款

internal_api.py 最小扩展（已确认扩展点，< 20 行）:
  ALLOWED_PROVIDERS = frozenset({"wechat", "creem"})          # 新增
  class SetTierRequest(BaseModel):
      api_key: str
      tier: str
      provider_sub_id: str = ""
      provider: str = "wechat"                                 # 新增，默认 wechat 零回归
  # set_tier() 内：
  provider = (req.provider or "").strip().lower()
  if provider not in ALLOWED_PROVIDERS:
      return 400 {"ok": false, "error": "invalid provider"}
  # 原 PROVIDER 硬编码的三处（SELECT 幂等 ×2、INSERT ×1）全部改用 provider

主服务执行（幂等，键 = api_key + provider + provider_sub_id）：
  UPDATE api_keys SET tier=? WHERE api_key=?;
  INSERT/UPDATE subscriptions (provider='creem', provider_sub_id=Creem subscription id,
    status='active', current_period_start=now, current_period_end=now+1month, plan_price_usd=tier价);
```

#### ④ creem_payment 本地 API

| 端点 | 方法 | 说明 | 请求 | 响应 |
|------|------|------|------|------|
| `/creem/checkout` | GET | 落地页直链，302 到 Creem Checkout | `?plan=starter\|pro&api_key=vibedollar_xxx&email=...` | 302 Location: Creem URL |
| `/creem/checkout` | POST | 前端 JS 跳转用，返回 URL | `{plan, api_key, email?}` | `{ok, url}` |
| `/creem/webhook` | POST | Creem 回调（验签 + 事件处理） | Creem 原始报文 | `200 {"ok":true}`（验签失败 401） |
| `/healthz` | GET | 健康检查（systemd/隧道探活） | — | `{"ok":true}` |

### 4.2 事件 → 动作映射（webhook_service 核心语义，13 类全量）

| Creem 事件 | 语义 | creem_payment 动作 | internal_api 调用 |
|------------|------|--------------------|-------------------|
| `checkout.completed` | 支付成功（首单） | 解析 `object.metadata` {api_key, plan} → 置 tier；sub_id = `object.subscription.id`（checkout 对象关联的订阅） | `set_tier(api_key, tier, sub_id, 'creem')` |
| `subscription.active` | 订阅激活（与首单 checkout.completed 并行触发） | 同上（幂等，重复无害） | 同上 |
| `subscription.paid` | **续费成功** | 同上；同一 subscription id → internal 幂等顺延 period_end | 同上 |
| `subscription.update` | 订阅状态变更（通用） | 读 `object.status` 分发：active→置tier；canceled/scheduled_cancel→标 cancelled；past_due/unpaid/expired/paused→对应标状态；trialing→记录 | 按分发结果 |
| `subscription.scheduled_cancel` | 计划周期末取消（Creem 特有） | `subscriptions_store.mark_status(sub_id, 'cancelled')`，**保留 period_end**；tier 不变 | 不调用 |
| `subscription.canceled` | 已取消 | 同上（标 cancelled，保留 period_end；到期 reconcile 置 free） | 不调用 |
| `subscription.past_due` | 扣款失败，催缴中（Creem 特有） | 标 `status='past_due'`，**保留 tier**（已付当期费用，Creem 会重试扣款）；可告警 | 不调用 |
| `subscription.unpaid` | 扣款失败，催缴结束（Creem 特有） | 标 `status='unpaid'`，保留 tier 至 period_end；告警 | 不调用 |
| `subscription.expired` | 订阅周期结束 | 标 `status='expired'`；置 free 统一由每日 reconcile 执行（与 cancelled 一致，见 §10 #5） | 不调用（reconcile 路径） |
| `subscription.trialing` | 试用开始 | 只记录（vibedollar 产品未配置试用，若未来启用再评估） | 不调用 |
| `subscription.paused` | 订阅暂停 | 标 `status='paused'`，保留 tier（暂停期不扣费）；告警 | 不调用 |
| `refund.created` | 退款发起（MoR 已在 Creem 侧处理） | **只告警 + 记录，不自动降级**（人工核查，防止误伤正常用户） | 不调用 |
| `dispute.created` | 拒付发起（Creem 特有，风险高） | **只告警 + 记录**（告警级别最高，人工立即介入）；不自动降级 | 不调用 |

> 幂等原则：首单 `checkout.completed` 与 `subscription.active` 同订阅触发两次 → internal set_tier 以 `provider_sub_id` 去重，重复调用无害；events.db 的 `event_id` 再去重一次，双重保险。
> 未知事件：`_dispatch` 默认分支只记录 `summary='unhandled'` 并返回 200（防止 Creem 重试风暴）。

### 4.3 本地事件流水表（creem_payment/creem_events.db）

```sql
CREATE TABLE IF NOT EXISTS creem_webhook_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    TEXT UNIQUE,        -- payload.id（若 Creem 提供）否则 event_name:object.id（重发幂等）
    event_name  TEXT,               -- checkout.completed / subscription.paid ...
    api_key     TEXT,               -- 脱敏存储（前 12 位 + 尾 4 位）
    provider_sub_id TEXT,
    summary     TEXT,               -- 处理结果：tier_set / marked_cancelled / marked_past_due / api_key_not_found / unhandled
    created_at  TEXT
);
```

---

## 5. 程序调用流程（时序图）

> 图文件：`docs/creem-sequence-diagram.mermaid`

### 5.1 订阅购买主流程

```mermaid
sequenceDiagram
    autonumber
    participant U as 海外用户/落地页
    participant C as creem_payment(境外VPS :8780)
    participant CR as Creem.io(MoR)
    participant I as internal_api(:8771)
    participant D as mcp_store.db
    participant M as MCP客户端

    rect rgb(240,248,255)
    Note over U,C: ① 创建 Checkout（动态，metadata 带 api_key）
    U->>C: GET /creem/checkout?plan=pro&api_key=vibedollar_xxx
    C->>C: 校验 plan/api_key；查 variant_id 映射
    C->>CR: POST /v1/checkouts {productId, successUrl, metadata:{api_key, plan}}
    CR-->>C: 201 {url: https://checkout.creem.io/...}
    C-->>U: 302 Location: Creem Checkout URL
    end

    rect rgb(255,250,240)
    Note over U,CR: ② 用户支付（Creem 托管，MoR，支付宝提现）
    U->>CR: Creem Checkout 页完成 $79 支付
    end

    rect rgb(240,255,240)
    Note over CR,D: ③ webhook → 验签（HMAC + raw body）→ 置 tier
    CR->>C: POST /creem/webhook (creem-signature) checkout.completed / subscription.active
    C->>C: HMAC-SHA256(secret, raw_body) 常量时间比较
    C->>C: events.db event_id 幂等去重
    C->>C: 解析 object.metadata {api_key, plan}；sub_id=object.subscription.id
    C->>I: POST /internal/set_tier {api_key, tier, provider_sub_id, provider='creem'}
    I->>I: token 校验 / tier & provider 白名单
    I->>D: UPDATE api_keys SET tier='pro'
    I->>D: INSERT/UPDATE subscriptions(provider='creem', status='active', period_end=+1月)
    I-->>C: 200 {ok:true}
    C-->>CR: 200 {"ok":true}
    end

    rect rgb(255,245,255)
    Note over M,D: ④ 用户看到新 tier
    M->>M: vibe_balance() (Authorization: Bearer <api_key>)
    M->>D: SELECT tier FROM api_keys
    M-->>M: {tier:"pro", quota:{...}}
    end
```

### 5.2 取消/到期降级流程

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant CR as Creem.io
    participant C as creem_payment(:8780)
    participant D as mcp_store.db
    participant R as reconcile_creem.py(每日)

    rect rgb(255,250,240)
    Note over U,CR: ① 用户在 Creem 门户取消
    U->>CR: 取消订阅（Creem 发 scheduled_cancel / canceled，cancel_at_period_end=true）
    end

    rect rgb(240,255,240)
    Note over CR,D: ② webhook 标取消（tier 保持到 period_end）
    CR->>C: POST /creem/webhook subscription.scheduled_cancel / subscription.canceled
    C->>C: 验签 + 幂等
    C->>D: UPDATE subscriptions SET status='cancelled' WHERE provider='creem' AND provider_sub_id=?
    C-->>CR: 200 {"ok":true}
    Note over D: api_keys.tier 不变，用户用到当期结束
    end

    rect rgb(255,245,255)
    Note over R,D: ③ 到期降级（每日对账任务）
    R->>D: SELECT ... WHERE provider='creem' AND status IN('active','cancelled','past_due','unpaid') AND period_end < now
    R->>D: UPDATE api_keys SET tier='free'
    R->>D: UPDATE subscriptions SET status='expired'
    end
```

### 5.3 关键分支（异常/补偿，含 Creem 特有）

```
验签失败/缺 header  → 返回 401，Creem 按 30s→1m→5m→1h 渐进退避重试，events.db 不落
api_key not found  → 记录 summary='api_key_not_found' + 告警，人工核查退款（与微信一致）
置 tier 5xx/网络    → 返回 500 让 Creem 重试；events.db 标记 pending；重试成功前不重复置 tier（幂等）
checkout.completed 与 subscription.active 双事件 → provider_sub_id 幂等，只生效一次
past_due → 后续 subscription.paid（补扣成功）→ 标回 active + 顺延；subscription.unpaid（催缴结束）→ 标 unpaid，tier 保留
refund.created / dispute.created → 只告警不降级（人工），dispute 告警级别最高
未知事件 → 记录 unhandled 并回 200（防重试风暴）
```

---

## 6. 任务列表（有序，含依赖，按实现顺序）

> 硬性上限 5 个任务；T01 为项目基础设施；每任务 ≥3 个相关文件；结构与 LS 方案对齐，仅平台词替换。

| 任务 ID | 任务名 | 源文件 | 依赖 | 优先级 |
|---------|--------|--------|------|--------|
| T01 | Creem 支付服务项目基础设施 | `creem_payment/requirements.txt`、`creem_payment/config.py`、`creem_payment/.env.example`、`creem_payment/app.py`（仅 /healthz 骨架）、`creem_payment/deploy/vibedollar-creem.service`、`creem_payment/deploy/cloudflared-add-rule.md` | — | P0 |
| T02 | 置 tier 通道扩展 + 数据模型（internal_api provider 最小改造） | `internal_api.py`（修改）、`creem_payment/models.py`、`creem_payment/internal_client.py`、`creem_payment/events_store.py`、`tests/test_internal_api.py`（扩展） | T01 | P0 |
| T03 | Creem 核心封装与 webhook 事件处理 | `creem_payment/creem.py`、`creem_payment/webhook_service.py`、`creem_payment/subscriptions_store.py`、`creem_payment/tests/conftest.py`、`creem_payment/tests/test_creem_webhook_sign.py`、`creem_payment/tests/test_creem_event_handlers.py` | T01, T02 | P0 |
| T04 | Checkout 入口与路由集成 | `creem_payment/checkout_service.py`、`creem_payment/app.py`（路由补齐 /creem/checkout、/creem/webhook）、`creem_payment/tests/test_checkout_flow.py` | T01, T02, T03 | P0 |
| T05 | 对账/过期降级与上线联调 | `scripts/reconcile_creem.py`、`scripts/deploy_creem.sh`、`scripts/e2e_creem_smoke.py`、`docs/vibedollar-creem-runbook.md` | T03, T04 | P1 |

### 6.1 各任务验收要点

- **T01**：`uvicorn app:app` 启动后 `/healthz` 返回 ok；`.env.example` 全占位符（含 `CREEM_API_KEY` / `CREEM_WEBHOOK_SECRET` / `CREEM_VARIANT_STARTER_ID` / `CREEM_VARIANT_PRO_ID` / `VIBEDOLLAR_INTERNAL_TOKEN`）；systemd 单元语法检查通过；隧道规则文档可直接照做（加 `/creem/*` → 127.0.0.1:8780 + Bot Fight Mode skip rule 步骤）。
- **T02**：`internal_api.py` 支持 `provider='creem'` 写入 subscriptions 且 `provider='wechat'` 缺省回归用例全绿（微信网关不受影响）；`internal_client.py` 复用 payment/ 同款 URL 规范化；events.db 建表幂等。
- **T03**：HMAC 验签向量测试（已知 secret/raw body → 正确 hex；篡改 body → 拒绝；空 header → 拒绝；**无 t 拼接格式**）；13 类事件映射测试全覆盖（checkout.completed/active/paid 置 tier / scheduled_cancel/canceled 标 cancelled 且 tier 不变 / past_due/unpaid 标状态不降级 / expired 标状态 / refund/dispute 只告警 / api_key not found 透出 / 双事件幂等 / 未知事件回 200）。
- **T04**：`GET /creem/checkout` 302 到 Creem URL（mock Creem API）；`POST /creem/checkout` 返回 `{ok,url}`；`/creem/webhook` 验签失败返回 401、成功返回 200；全流程 `checkout→webhook→set_tier(provider='creem')` 单测通过。
- **T05**：`reconcile_creem.py` 能把过期订阅置 free + status='expired'；部署脚本在境外 VPS 可跑通；e2e 冒烟覆盖 healthz → 测试 checkout → 模拟 webhook → `vibe_balance` 读新 tier；runbook 记录 Creem Dashboard webhook 配置 + Bot Fight Mode 配置 + 支付宝提现额度说明。

---

## 7. 依赖包列表

```
# creem_payment/requirements.txt
fastapi>=0.110            # Web 框架（与 internal_api / payment 同栈）
uvicorn[standard]>=0.29   # ASGI 服务器（监听 127.0.0.1:8780）
httpx>=0.27               # 调 Creem API + 本机 internal_api
pydantic>=2.6             # 请求/响应/事件载荷校验
python-dotenv>=1.0        # 读取 .env（生产用 systemd EnvironmentFile，二选一）

# 测试
pytest>=8.0
respx>=0.21               # mock Creem API / internal_api HTTP 调用
```

> 说明：HMAC 验签用标准库 `hmac`/`hashlib`，**无需 cryptography**；`internal_api.py` 的 provider 扩展零新增依赖（沿用 fastapi/pydantic）。与 LS 方案依赖完全一致，无平台差异。

---

## 8. 共享知识（跨文件/跨服务约定）

1. **凭据存放（保密红线）**：`CREEM_API_KEY`（`creem_test_` sandbox / `creem_` live）、`CREEM_WEBHOOK_SECRET`（Dashboard → Developers > Webhook）、`CREEM_VARIANT_STARTER_ID`、`CREEM_VARIANT_PRO_ID`、`VIBEDOLLAR_INTERNAL_TOKEN`（复用微信网关同一把内部密钥）**一律只进境外 VPS `.env`（systemd EnvironmentFile），代码/文档零真实凭据**。`.env.example` 全部占位符，`.env` 权限 600，`.gitignore` 已覆盖。
2. **metadata 格式（webhook 关联用户的事实标准，替代 LS custom_data）**：`{"api_key": "vibedollar_xxx", "plan": "starter"|"pro"}`；checkout 创建时写入，事件 payload `object.metadata` **原样返回**（subscription 对象同样持有）；webhook 侧以 `object.metadata` 为准，缺失或 api_key 非 `vibedollar_` 前缀 → 记录告警，不置 tier。
3. **provider 约定**：`subscriptions.provider` ∈ `{wechat, creem}`；`internal_api.py` 请求默认 `wechat`（向后兼容），Creem 侧显式传 `creem`；幂等去重键 = `(api_key, provider, provider_sub_id)`。
4. **provider_sub_id 语义**：= Creem **subscription id**（如 `"sub_xxx"`），**不是 checkout id / 事件 id**——续费时 subscription 不变、事件变（checkout.completed → subscription.paid），用 subscription id 才能让续费幂等顺延 period_end。
5. **时间格式**：Creem webhook 时间为 ISO 8601 UTC，统一转本地 `%Y-%m-%dT%H:%M:%S` 后写入 subscriptions（与 `mcp_server.py`/`internal_api.py` 一致）；`current_period_end` 同规则。
6. **响应约定**：creem_payment 与 internal 统一 `{"ok": bool, "error": str, ...}`；Creem webhook 应答固定 `200 {"ok":true}`（验签失败 401，Creem 会以 **30s→1m→5m→1h 渐进退避**重试）；HTTP 语义：200=成功，400=业务错误，401=验签/鉴权失败，404=api_key not found，500=可重试错误。
7. **降级路径**：置 free **不走 internal_api**（其 `ALLOWED_TIERS` 只有 {starter, pro}，语义是付费升级）；由 `scripts/reconcile_creem.py` 直连 `data/mcp_store.db` 执行（初始化 `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;`，与 internal_api 同款并发策略，对 mcp_server 无侵入）。
8. **日志与脱敏**：结构化 JSON 行日志，记录 event_name / provider_sub_id / 状态流转；**api_key 只记前 12 位**（`vibedollar_xxxx…`）；**GET /creem/checkout 的 api_key 查询参数不落完整值**；不记录完整 webhook 明文、签名原文、密钥。告警关键词：`验签失败`、`api_key not found`、`置tier失败`、`退款事件`、`拒付事件`、`扣款失败`、`tier 降级`。
9. **测试模式**：Test Mode 是**独立环境**，API key 前缀 `creem_test_`，与 live（`creem_`）完全隔离；联调一律 test mode，上线前切 live key/secret 并清空测试订阅（`subscriptions.provider='creem'` 中的测试数据）。
10. **对账**：每日 `reconcile_creem.py` 以本地 subscriptions（provider='creem'）扫描 period_end 为主；可选用 Creem API 拉订阅交叉核对（见 §10 #6）；不一致项告警（复用微信网关告警通道，待明确 #7）。
11. **Cloudflare 隧道/WAF**：`/creem/*` → 127.0.0.1:8780；**Bot Fight Mode 必须禁用或为 /creem/webhook 配置 WAF skip rule**（Creem 无 IP 白名单，否则 webhook 被边缘拦截）；internal/* 规则不动。
12. **双轨约定**：微信 Native 扫码（国内，provider='wechat'，已上线不变）与 Creem（海外，provider='creem'，本期新增）并存；两渠道订阅在 subscriptions 表按 provider 天然隔离，置 tier 互不影响；海外用户优先走 Creem（MoR 合规 + 支付宝提现）。

---

## 9. 任务依赖图

```mermaid
graph LR
    T01[T01 项目基础设施<br/>requirements/config/.env/app骨架/systemd/隧道规则+BotFight] --> T02[T02 置tier通道扩展+数据模型<br/>internal_api provider字段/models/internal_client/events_store]
    T01 --> T03[T03 Creem封装与webhook事件处理<br/>creem/webhook_service/subscriptions_store/验签&事件测试]
    T02 --> T03
    T02 --> T04[T04 Checkout入口与路由集成<br/>checkout_service/app路由/全流程测试]
    T03 --> T04
    T03 --> T05[T05 对账/过期降级与上线联调<br/>reconcile/deploy/e2e/runbook]
    T04 --> T05
```

> T02 与 T03 可并行（都只依赖 T01）；T04 收口 webhook 与 checkout；T05 为运维收口。与 LS 方案依赖结构完全一致。

---

## 10. 待明确事项

| # | 事项 | 建议默认值 | 影响 |
|---|------|-----------|------|
| 1 | **Cloudflare 隧道 Bot Fight Mode 现状**：是否已开启？开启时对 `/creem/webhook` 走 skip rule 还是整体关闭？ | 为 `/creem/*` 配置 WAF skip rule（方案 A，不全局关） | 阻塞 T01 隧道文档与 T05 联调；Creem 无 IP 白名单，这是唯一拦截点 |
| 2 | **product/variant id**：用户注册审核中，审核通过后需在 Dashboard 创建 Starter/Pro 两个 recurring every-month product（variant），获取 variant id 配置 .env | 审核通过后立即创建；审核期间用 Test Mode 建测试 product 先行联调 | 阻塞 T04 真实 checkout；T02/T03 可用 test key 先行 |
| 3 | **Test Mode 联调步骤**：Test Mode 是否支持模拟扣款/订阅过期/拒付？如何手动触发 webhook 事件？ | 用 creem_test_ key 创建测试 checkout 完成真实测试支付；订阅过期用"缩短周期"或等待 + reconcile 验证 | 影响 T03/T04 测试策略与 T05 冒烟脚本 |
| 4 | **Creem API 字段细节**：请求头（`x-api-key` vs `Authorization`）、checkout 请求体 exact 字段名（productId/successUrl/cancelUrl/customer）、响应结构、事件 payload 顶层是否带 `id` 与 `object` 路径 | 以 sandbox 实测为准；本文档字段名已按官方事实填写，T03 联调时校准 | 影响 T03 creem.py 与 webhook 解析的精确实现 |
| 5 | **subscription.expired 是否实时处理** | 推荐由每日 reconcile 统一处理（webhook 收到 expired 只标状态，不实时置 free），与 cancelled 一致 | 影响 T03 expired 分支简化与 T05 职责 |
| 6 | **对账是否拉 Creem API 交叉核对** | 本期以本地 period_end 扫描为主；Creem API `GET /v1/subscriptions` 交叉核对列为可选增强（API 端点待确认） | 影响 T05 reconcile 复杂度 |
| 7 | **对账频率与告警通道** | 每日一次；告警通道复用微信网关既有通道（邮件/飞书待确认） | 影响 T05 |
| 8 | **退款/拒付策略** | `refund.created` / `dispute.created` 只告警 + 记录，不自动降级（人工核查，MoR 已处理）；dispute 告警级别最高 | 影响 T03 两分支 |
| 9 | **支付入口形态与成功页**：GET /creem/checkout（api_key 在 URL，有泄漏面）vs POST + 前端 JS 跳转；successUrl/cancelUrl 指向 vibedollar.net 哪个页面 | v1 接受 GET 直链（静态落地页无后端），日志强制脱敏；successUrl 待产品给 URL | 影响 T04 路由形态与联调方式 |
| 10 | **年付 8 折是否本期启用** | 本期不做（仅月付 starter/pro，与微信网关一致）；后续需新增两个年付 variant id 并扩展 plan 白名单 | 影响 T01 config 与 T03 plan 映射 |
| 11 | **Creem 事件状态字段拼写**（canceled vs cancelled / cancel_at_period_end 语义）与事件 payload 精确结构 | 以 sandbox 实际事件为准，webhook_service 状态机按实测校准 | 影响 T03 状态映射 |
| 12 | **提现合规落地**：支付宝 CNY 提现（单次 ≤ 5 万）与 USDC via Polygon（2%）的实操流程、对公/对私要求 | 记入 `docs/vibedollar-creem-runbook.md`；本期不阻塞开发 | 影响 T05 runbook |

---

## 附：与微信支付方案/与 LS 方案的对照（降低实施风险）

| 本方案模块 | 微信支付网关对应 | LS 方案对应 | 复用/差异点 |
|-----------|-----------------|------------|------------|
| `creem_payment/internal_client.py` | `payment/internal_client.py` | `ls_payment/internal_client.py` | 复用同款 URL 规范化 + SetTierResult；差异：base_url 指向本机 127.0.0.1:8771，请求体 `provider='creem'` |
| `creem_payment/creem.py::verify_signature` | `payment/wechat_pay.py::verify_notify` | `lemon_squeezy.py::verify_signature` | 同为"签名头 + 原始 body"验签思路；差异：Creem **无 t 时间戳拼接**（比 LS 更简），算法同为 HMAC-SHA256 标准库 |
| `creem_payment/webhook_service.py` 事件分发 | `payment/order_service.py` 状态机 | `ls_payment/webhook_service.py` | 差异：Creem 事件集 13 类 > LS 6 类；新增 scheduled_cancel / past_due / unpaid / paused / dispute 分支；幂等键相同（provider_sub_id） |
| `creem_payment/subscriptions_store.py` | （微信无） | （LS 隐含在 webhook_service 内） | 新增独立小模块，直连 mcp_store.db 做状态类更新（cancelled/past_due/unpaid/expired/paused），不动 api_keys.tier；比 LS 拆分更清晰 |
| `internal_api.py` provider 扩展 | （微信侧已上线版本） | 同 LS 改造 | 唯一主服务侧改动：SetTierRequest.provider 默认 wechat、白名单 {wechat, creem}；LS 未上线 → 白名单从 {wechat, lemon_squeezy} 直接改为 {wechat, creem}，无需迁移 |
| `scripts/reconcile_creem.py` | 微信对账脚本（T05） | `scripts/reconcile_ls.py` | 新增 Creem 订阅扫描 + 过期降级；可选 API 交叉核对 |
| `creem_payment/deploy/cloudflared-add-rule.md` | （无） | `ls_payment/deploy/cloudflared-add-rule.md` | 差异：新增 **Bot Fight Mode skip rule** 步骤（Creem 无 IP 白名单） |
