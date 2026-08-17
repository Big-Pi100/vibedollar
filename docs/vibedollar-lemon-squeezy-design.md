# vibedollar Lemon Squeezy 接入 — 正式架构方案 + 任务分解

> 版本：v1.0
> 角色：架构师（高见远）
> 日期：2026-08-11
> 状态：✅ 设计完成（待评审）
> 关联文档：`docs/vibedollar-payment-gateway-design.md`（微信支付网关，内部置 tier 契约 §3.1③ / subscriptions 表 / 共享知识 §7）、`docs/vibedollar-product-decisions.md`（§4.1 双轨支付 / §4.3 定价）、`internal_api.py`（复用置 tier）、`mcp_server.py`（TIERS / subscriptions 结构，只读）

---

## 0. 硬性约束自查（提交前核对）

| # | 约束 | 方案落实 | 状态 |
|---|------|---------|------|
| 1 | 复用 internal_api 置 tier，不重复实现 | LS webhook 处理层只做**验签 + 事件语义解析**，置 tier 一律调本机 `internal_api.py`（127.0.0.1:8771）；仅对 `internal_api.py` 做**最小向后兼容扩展**（SetTierRequest 增加 `provider` 字段，默认 `wechat` 不影响微信网关）；`mcp_server.py` 零改动 | ✅ |
| 2 | 保密红线：LS API key / webhook secret 只进 .env | 所有真实凭据（LS API key、webhook secret、internal token、store/variant id）只进境外 VPS 的 `.env`（systemd EnvironmentFile），代码与文档一律占位符 | ✅ |
| 3 | 与微信支付并存（双轨） | `subscriptions.provider` 区分：微信 `provider='wechat'`（已上线不变），LS `provider='lemon_squeezy'`（本期新增）；`internal_api.py` 增加 provider 白名单校验 | ✅ |
| 4 | LS webhook 接收端放境外 | 新增 `ls_payment/` 服务跑在**新加坡 VPS 本机**（127.0.0.1:8780），走既有 Cloudflare 隧道 `mcp.vibedollar.net/ls/*` 暴露公网；数据源在境外、置 tier 直连本机，零跨境 | ✅ |
| 5 | api_key 关联用 custom_data | LS Checkout **API 动态创建**（`custom_data: {api_key, plan}`）→ webhook `meta.custom_data` 解析 → 置 tier；api_key 不存在时行为与微信一致（404 透出 + 告警人工处理） | ✅ |

---

## 1. 实现方案 + 框架选型

### 1.1 总体架构

```
海外用户 ── vibedollar.net 落地页 "Subscribe" 按钮
              │
              ▼
新加坡 VPS（43.160.214.151，MCP 主服务所在，不新增机器）
  ls_payment 服务（FastAPI，127.0.0.1:8780，走 Cloudflare 隧道 mcp.vibedollar.net/ls/*）
  ① GET/POST /ls/checkout?plan=pro&api_key=xxx ──▶ LS Checkout API（api.lemonsqueezy.com/v1）
      ──▶ 302 重定向到 LS 托管 Checkout 页（MoR：税/合规/发票/退款全由 LS 负责）
  ② 用户付 $39/$79 成功，LS 服务器 ──▶ POST mcp.vibedollar.net/ls/webhook（X-Signature HMAC）
  ③ ls_payment 验签（HMAC-SHA256，标准库 hmac）→ 事件语义解析（order_created / subscription_*）
  ④ 调本机 internal_api.py（127.0.0.1:8771，X-Internal-Token，provider='lemon_squeezy'）
  ⑤ internal_api：UPDATE api_keys SET tier=? + INSERT subscriptions(provider='lemon_squeezy')（幂等）
  ⑥ 用户下次调 vibe_balance ──▶ 读到新 tier / 新配额（mcp_server.py 零改动）
```

### 1.2 关键决策与理由

| # | 决策点 | 结论 | 理由 |
|---|--------|------|------|
| 1 | **LS webhook 接收端放哪** | **境外新加坡 VPS 新增 `ls_payment/` 小服务**（不塞进国内支付网关，不复用国内 `payment/`） | ① LS 是境外服务，webhook 从美国发出直达新加坡，链路最短、无跨境墙风险；② 置 tier 目标库 `mcp_store.db` 在境外本机，webhook 处理后**直接调本机 127.0.0.1:8771**，不依赖 Cloudflare 隧道（隧道只在 LS→公网入站这一段用）；③ 国内 VPS 只跑微信支付（境内可达是硬需求），LS 无境内需求，硬塞进国内网关会让"微信网关"职责混乱；④ 故障域隔离：LS 服务挂不影响微信支付 |
| 2 | **支付入口形态：静态链接 vs API 动态创建** | **API 动态创建 checkout**（`POST /v1/checkouts` + `custom_data`） | ① **技术事实：LS 静态 variant 链接的 `custom_data` 是 variant 级全局配置，无法按用户携带不同的 api_key** —— 静态链接无法满足决策 4（api_key 关联），这是决定性理由；② API 动态创建仅需一个 LS API key（Bearer 头），同步返回 checkout URL，无 OAuth/token 轮换负担；③ 落地页只需一个跳转端点，MoR 的卡处理/税/合规仍由 LS 全托管，与静态链接体验等价 |
| 3 | **入口端点放哪** | `ls_payment` 提供 `GET /ls/checkout`（302 重定向到 LS URL）作为落地页直链；`POST /ls/checkout` 返回 `{url}` 供前端 JS 跳转 | vibedollar.net 是静态 GEO 内容站，无法承载后端；落地页"Subscribe"按钮直接指向 `mcp.vibedollar.net/ls/checkout?plan=pro&api_key=<key>`，由 ls_payment 动态创建后 302 到 LS。SKILL 定价表按钮同源 |
| 4 | **订阅取消/续费策略** | **续费：LS 自动续费触发新 order_created → 复用 set_tier 顺延 period_end**；**取消：收到 `subscription_cancelled` 只标 `status='cancelled'`（保留 period_end，用户用到当期结束），到期由每日对账任务降级 free** | ① MoR 惯例：用户已付当期费用，立即降级体验差且有争议风险；LS 的 `ends_at` 本身就是"用到周期结束"语义；② 降级是后台批处理，不走实时 webhook 路径，简单可靠；③ **技术约束：`internal_api.py` 的 `ALLOWED_TIERS` 只有 {starter, pro}，不含 free，置 tier 接口语义就是"付费升级"，降级由独立脚本直连 DB 执行（WAL + busy_timeout 与 internal_api 同款）** |
| 5 | **internal_api 最小改造** | `SetTierRequest` 增加可选 `provider` 字段（默认 `"wechat"`，白名单 `{wechat, lemon_squeezy}`），所有 subscriptions 读写改用 `req.provider` | ① 微信网关已上线、请求不带 provider，默认值保证**零回归**；② LS webhook 显式传 `provider='lemon_squeezy'`，subscriptions 双轨并存；③ 改动 < 20 行，幂等去重键变为 `(api_key, provider, provider_sub_id)`，天然隔离两渠道 |
| 6 | **api_key 传输风险** | 主推 `POST /ls/checkout`（api_key 在 body）；`GET` 直链作为 v1 落地页形态（标注风险：api_key 会出现在浏览器历史/隧道访问日志） | api_key 即 Bearer 凭据，GET URL 有泄漏面；共享知识 §8 强制日志脱敏（只记前 12 位）。待明确事项 #8 由产品拍板最终形态 |

### 1.3 为什么复用 internal_api 而不是在 ls_payment 里直接写 DB

- **单一事实源**：置 tier 的"UPDATE api_keys + INSERT subscriptions + 幂等去重"逻辑已上线验证（微信支付在用），复用零新逻辑、零回归；
- **并发安全**：`internal_api.py` 已处理 WAL / busy_timeout / 幂等，ls_payment 不重复造；
- **webhook 服务保持薄**：ls_payment 只做两件事——验签 + 把 LS 事件翻译成 `set_tier(api_key, tier, provider_sub_id, provider)` 调用，职责单一，可独立测试。

### 1.4 域名与公网暴露（复用既有 Cloudflare 隧道）

```
Cloudflare 隧道（境外 VPS 上 ~/.cloudflared/config.yml 已有 mcp.vibedollar.net）
  新增规则：mcp.vibedollar.net/ls/*  → http://127.0.0.1:8780   （ls_payment 服务）
  既有规则：mcp.vibedollar.net/internal/* → http://127.0.0.1:8771 （internal_api，不动）

LS Dashboard 配置：
  Webhook URL: https://mcp.vibedollar.net/ls/webhook
  事件订阅：order_created, subscription_created, subscription_updated, subscription_cancelled,
           subscription_expired, order_refunded（退款仅告警）
```

> 不新开公网端口、不新增域名、不碰国内 nginx：ls_payment 与 internal_api 一样只监听 127.0.0.1，公网入站全部走既有隧道，攻击面最小。

### 1.5 框架选型

| 组件 | 选型 | 理由 |
|------|------|------|
| Web 框架 | **FastAPI**（uvicorn） | 与 internal_api / 微信支付网关同栈（Starlette 生态），维护一致；Pydantic 校验 webhook 载荷 |
| LS 对接 | 自研轻封装 `lemon_squeezy.py`（~150 行） | LS 只有两个动作：创建 checkout + 查订阅；官方 SDK 是 JS/TS，Python 生态无官方 SDK，REST 直调最简 |
| 验签 | 标准库 `hmac` + `hashlib`（HMAC-SHA256） | LS 签名 = `HMAC_SHA256(secret, f"{t}.{raw_body}")`，无需 cryptography 依赖 |
| HTTP 客户端 | `httpx`（AsyncClient） | 调 LS API + 本机 internal_api 共用；与 payment/ 一致 |
| 本地存储 | SQLite（`ls_payment/ls_events.db`） | 只存 webhook 事件流水（event_id 幂等/排查重放）；业务数据仍以 mcp_store.db 的 subscriptions 为唯一事实源 |
| 部署 | systemd（`127.0.0.1:8780`）+ Cloudflare 隧道规则 | 与 internal_api.service 同款风格，不引入 nginx/certbot（TLS 由 Cloudflare 终结） |

---

## 2. 文件列表及相对路径

### 2.1 新增：境外 ls_payment 服务（新加坡 VPS，独立目录）

```
ls_payment/
├── app.py                      # FastAPI 入口：GET/POST /ls/checkout、POST /ls/webhook、GET /healthz
├── config.py                   # 配置加载（.env / systemd EnvironmentFile）：LS API key、webhook secret、
│                               #   store_id、variant_id 映射、internal base/token、DB 路径
├── models.py                   # Pydantic 模型：LSCheckoutRequest / LSWebhookPayload / 事件数据结构
├── lemon_squeezy.py            # LS 核心封装：create_checkout()（动态创建，带 custom_data）、
│                               #   get_subscription()、verify_signature()（HMAC-SHA256）
├── webhook_service.py          # 事件处理：order_created / subscription_created / subscription_updated /
│                               #   subscription_cancelled / subscription_expired / order_refunded → 置tier/标取消/告警
├── checkout_service.py         # 业务层：校验 plan/api_key → 调 LS 创建 checkout → 记录/重定向
├── internal_client.py          # 本机 internal_api 置 tier 客户端（X-Internal-Token，localhost）
├── events_store.py             # ls_events.db：webhook 事件流水（event_id 幂等去重）
├── requirements.txt            # 依赖清单
├── .env.example                # 配置模板（占位符，不含真实凭据）
├── deploy/
│   ├── vibedollar-ls.service   # systemd 单元（uvicorn 127.0.0.1:8780）
│   └── cloudflared-add-rule.md # Cloudflare 隧道新增 /ls/* 规则的步骤说明
└── tests/
    ├── conftest.py             # 测试夹具：签名密钥/事件样本/临时 DB
    ├── test_ls_webhook_sign.py # HMAC 验签向量测试（t.v1 格式 + 篡改拒绝）
    ├── test_ls_event_handlers.py  # 各事件→置tier/标取消/幂等/404 透出
    └── test_checkout_flow.py   # checkout→webhook→置tier 全流程（mock LS API 与 internal_api）
```

### 2.2 修改：境外 internal_api.py（最小向后兼容扩展，唯一改动的主服务侧文件）

```
internal_api.py                 # 修改：SetTierRequest 增加 provider 字段（默认 wechat，白名单校验）；
                                #   subscriptions 读写改用 req.provider（< 20 行改动）
tests/test_internal_api.py      # 扩展：provider='lemon_squeezy' 用例 + 默认 wechat 回归用例
```

### 2.3 新增：运维/对账脚本（境外 VPS，独立于服务进程）

```
scripts/reconcile_ls.py         # 每日对账 + 过期降级：LS API 拉订阅核对 subscriptions；
                                #   扫描 period_end < now 的 lemon_squeezy 订阅 → 置 free + status='expired'
scripts/deploy_ls.sh            # 部署脚本：安装依赖、写 .env 校验、systemd 单元、重载、隧道规则检查
scripts/e2e_ls_smoke.py         # 端到端冒烟：healthz → 创建测试 checkout → 模拟 webhook → 查 tier
```

> `mcp_server.py`、`payment/`（国内微信网关）、`pipeline/`、`knowledge/` **一律不改动**。

---

## 3. 数据结构和接口（类图）

> 图文件：`docs/ls-class-diagram.mermaid`

```mermaid
classDiagram
    class LSCheckoutClient {
        +str api_key
        +str store_id
        +dict variant_ids
        +create_checkout(plan, api_key, email) str
        +get_subscription(sub_id) dict
    }
    class LSSignatureVerifier {
        +str webhook_secret
        +verify(raw_body_bytes, x_signature) bool
        -_parse_signature(header) tuple~str,str~
        -_hmac_hex(secret, payload_str) str
    }
    class WebhookService {
        +handle_event(raw_body, headers) dict
        -_dispatch(event_name, payload) dict
        -_handle_order_created(payload) dict
        -_handle_subscription_created(payload) dict
        -_handle_subscription_updated(payload) dict
        -_handle_subscription_cancelled(payload) dict
        -_handle_subscription_expired(payload) dict
        -_handle_order_refunded(payload) dict
        -_extract_custom(payload) dict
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
    class EventsStore {
        +is_duplicate(event_id) bool
        +record(event_id, event_name, summary) bool
    }
    class LSWebhookAPI {
        +POST /ls/webhook
        +GET /ls/checkout
        +POST /ls/checkout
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

    LSWebhookAPI --> CheckoutService : /ls/checkout
    LSWebhookAPI --> WebhookService : /ls/webhook
    CheckoutService --> LSCheckoutClient
    WebhookService --> LSSignatureVerifier
    WebhookService --> EventsStore
    WebhookService --> InternalSetTierClient
    InternalSetTierClient --> InternalSetTierAPI : localhost:8771 HTTP
    InternalSetTierAPI --> subscriptions : INSERT/UPDATE provider='lemon_squeezy'
    TierCleanupJob --> subscriptions : 扫描过期 → UPDATE api_keys.tier='free'
```

### 3.1 核心接口契约

#### ① 创建 Checkout（ls_payment → LS，本期新增）

```
POST https://api.lemonsqueezy.com/v1/checkouts
Header: Authorization: Bearer <VIBEDOLLAR_LS_API_KEY>
        Accept: application/vnd.api+json
        Content-Type: application/vnd.api+json

Body: {
  "data": {
    "type": "checkouts",
    "attributes": {
      "checkout_data": {
        "email": "user@example.com",
        "custom": {"api_key": "vibedollar_xxx", "plan": "pro"}
      }
    },
    "relationships": {
      "store":   {"data": {"type": "stores",   "id": "<LS_STORE_ID>"}},
      "variant": {"data": {"type": "variants", "id": "<LS_VARIANT_PRO_ID>"}}
    }
  }
}
Resp 201: {"data": {"id": "...", "attributes": {"url": "https://<store>.lemonsqueezy.com/checkout/buy/..."}}}
```

> variant 映射（config 只读，不入代码/文档）：`starter → LS_VARIANT_STARTER_ID`、`pro → LS_VARIANT_PRO_ID`（在 LS Dashboard 的 Product/Variant 页获取）。
> `custom_data.plan` 由服务端按请求 `plan` 参数写入，**webhook 侧以 `meta.custom_data.plan` 为准判 tier**（不依赖 variant id 反向映射，避免配置漂移）。

#### ② LS Webhook 回调（LS → ls_payment，本期新增）

```
POST https://mcp.vibedollar.net/ls/webhook
Header: X-Signature: t=<unix_ts>,v1=<hex_hmac>
Body(JSON:API 原始字节):
{
  "meta": {
    "event_name": "order_created",
    "custom_data": {"api_key": "vibedollar_xxx", "plan": "pro"},
    "test_mode": false
  },
  "data": {
    "type": "orders",
    "id": "123456",
    "attributes": {"status": "paid", "total": 7900, "currency": "USD", "created_at": "2026-08-11T12:00:00.000000Z"},
    "relationships": {"subscription": {"data": {"type": "subscriptions", "id": "654321"}}}
  }
}

验签：payload_str = f"{t}.{raw_body}"；signature = HMAC_SHA256(webhook_secret, payload_str).hexdigest()
     常量时间比较 v1 == signature；t 与当前时间差 > 5 分钟视为重放（可选，P2）
处理：event_id = meta.event_name + data.id + t（events.db 幂等去重，LS 重发安全）
```

#### ③ 内部置 tier（ls_payment → internal_api，**复用 + 最小扩展**）

```
POST http://127.0.0.1:8771/internal/set_tier
Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>
Body: {"api_key": "vibedollar_xxx", "tier": "starter"|"pro",
       "provider_sub_id": "654321", "provider": "lemon_squeezy"}   # provider 为本期新增字段

Resp 200: {"ok": true, "tier": "starter"}
Resp 400: {"ok": false, "error": "invalid tier"} | "invalid provider"
Resp 401: {"ok": false, "error": "unauthorized"}
Resp 404: {"ok": false, "error": "api_key not found"}   # 决策 4：透出 → 告警 + 人工核查退款

主服务执行（幂等，键 = api_key + provider + provider_sub_id）：
  UPDATE api_keys SET tier=? WHERE api_key=?;
  INSERT/UPDATE subscriptions (provider='lemon_squeezy', provider_sub_id=LS subscription id,
    status='active', current_period_start=now, current_period_end=now+1month, plan_price_usd=tier价);
```

#### ④ ls_payment 本地 API

| 端点 | 方法 | 说明 | 请求 | 响应 |
|------|------|------|------|------|
| `/ls/checkout` | GET | 落地页直链，302 到 LS Checkout | `?plan=starter\|pro&api_key=vibedollar_xxx&email=...` | 302 Location: LS URL |
| `/ls/checkout` | POST | 前端 JS 跳转用，返回 URL | `{plan, api_key, email?}` | `{ok, url}` |
| `/ls/webhook` | POST | LS 回调（验签 + 事件处理） | LS 原始报文 | `200 {"ok":true}`（验签失败 401） |
| `/healthz` | GET | 健康检查（systemd/隧道探活） | — | `{"ok":true}` |

### 3.2 事件 → 动作映射（webhook_service 核心语义）

| LS 事件 | 语义 | ls_payment 动作 | internal_api 调用 |
|---------|------|----------------|-------------------|
| `order_created` | 支付成功（首单/续费） | 解析 custom_data → 置 tier；续费自动顺延 period_end（幂等） | `set_tier(api_key, tier, sub_id, 'lemon_squeezy')` |
| `subscription_created` | 订阅创建（与首单 order_created 并行触发） | 同上（幂等，重复无害） | 同上 |
| `subscription_updated` | 订阅变更（升级/降级/暂停/取消等状态变化） | 若 `attributes.status='cancelled'` → 走取消分支；否则置 tier | 置 tier 或标取消 |
| `subscription_cancelled` | 用户取消 | `UPDATE subscriptions SET status='cancelled'`，**保留 period_end**（到期降级由对账任务执行） | 不调 set_tier（tier 不变） |
| `subscription_expired` | 周期结束自动触发 | 置 free（立即）或交由对账任务统一处理（推荐后者，见待明确 #4） | 直连 DB 置 free（脚本路径） |
| `order_refunded` | 退款（MoR 已在 LS 侧完成） | **只告警 + 记录，不自动降级**（人工核查，防止误伤正常用户） | 不调用 |

> 幂等原则：`order_created` 与 `subscription_created` 同一订阅会触发两次 → internal set_tier 以 `provider_sub_id` 去重，重复调用无害；events.db 的 `event_id` 再去重一次，双重保险。

### 3.3 本地事件流水表（ls_payment/ls_events.db）

```sql
CREATE TABLE IF NOT EXISTS ls_webhook_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    TEXT UNIQUE,        -- meta.event_name + data.id + t（LS 重发幂等）
    event_name  TEXT,               -- order_created / subscription_cancelled ...
    api_key     TEXT,               -- 脱敏存储（前 12 位 + 尾 4 位）
    provider_sub_id TEXT,
    summary     TEXT,               -- 处理结果：tier_set / marked_cancelled / api_key_not_found
    created_at  TEXT
);
```

---

## 4. 程序调用流程（时序图）

> 图文件：`docs/ls-sequence-diagram.mermaid`

### 4.1 订阅购买主流程

```mermaid
sequenceDiagram
    autonumber
    participant U as 海外用户/落地页
    participant L as ls_payment(境外VPS :8780)
    participant LS as Lemon Squeezy(MoR)
    participant I as internal_api(:8771)
    participant D as mcp_store.db
    participant C as MCP客户端

    rect rgb(240,248,255)
    Note over U,L: ① 创建 Checkout（动态，带 custom_data）
    U->>L: GET /ls/checkout?plan=pro&api_key=vibedollar_xxx
    L->>L: 校验 plan/api_key；查 variant_id 映射
    L->>LS: POST /v1/checkouts {custom:{api_key, plan}, variant}
    LS-->>L: 201 {attributes.url}
    L-->>U: 302 Location: LS Checkout URL
    end

    rect rgb(255,250,240)
    Note over U,LS: ② 用户支付（LS 托管，MoR）
    U->>LS: LS Checkout 页完成 $79 支付
    end

    rect rgb(240,255,240)
    Note over LS,D: ③ webhook → 验签 → 置 tier
    LS->>L: POST /ls/webhook (X-Signature: t,v1) order_created
    L->>L: HMAC 验签 (secret, f"{t}.{body}")
    L->>L: events.db event_id 幂等去重
    L->>L: 解析 custom_data {api_key, plan}；sub_id=data.relationships.subscription.id
    L->>I: POST /internal/set_tier {api_key, tier, provider_sub_id, provider='lemon_squeezy'}
    I->>I: token 校验 / tier & provider 白名单
    I->>D: UPDATE api_keys SET tier='pro'
    I->>D: INSERT/UPDATE subscriptions(provider='lemon_squeezy', status='active', period_end=+1月)
    I-->>L: 200 {ok:true}
    L-->>LS: 200 {"ok":true}
    end

    rect rgb(255,245,255)
    Note over C,D: ④ 用户看到新 tier
    C->>C: vibe_balance() (Authorization: Bearer <api_key>)
    C->>D: SELECT tier FROM api_keys
    C-->>C: {tier:"pro", quota:{...}}
    end
```

### 4.2 取消订阅流程

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant LS as Lemon Squeezy
    participant L as ls_payment(:8780)
    participant I as internal_api(:8771)
    participant D as mcp_store.db
    participant R as reconcile_ls.py(每日)

    rect rgb(255,250,240)
    Note over U,LS: ① 用户在 LS 门户取消
    U->>LS: 取消订阅（LS 标 status=cancelled, ends_at=周期末）
    end

    rect rgb(240,255,240)
    Note over LS,D: ② webhook 标取消（tier 保持到 period_end）
    LS->>L: POST /ls/webhook subscription_cancelled
    L->>L: 验签 + 幂等
    L->>D: UPDATE subscriptions SET status='cancelled' WHERE provider='lemon_squeezy' AND provider_sub_id=?
    L-->>LS: 200 {"ok":true}
    Note over D: api_keys.tier 不变，用户用到当期结束
    end

    rect rgb(255,245,255)
    Note over R,D: ③ 到期降级（每日对账任务）
    R->>D: SELECT ... WHERE provider='lemon_squeezy' AND status IN('active','cancelled') AND period_end < now
    R->>D: UPDATE api_keys SET tier='free'
    R->>D: UPDATE subscriptions SET status='expired'
    end
```

### 4.3 关键分支（异常/补偿）

```
验签失败/重放     → 返回 401/400，LS 自动重试（退避），events.db 不落
api_key not found → 记录 summary='api_key_not_found' + 告警，人工核查退款（决策 4，与微信一致）
置 tier 5xx/网络  → 返回 500 让 LS 重试；events.db 标记 pending；重试成功前不重复置 tier（幂等）
order_created 与 subscription_created 双事件 → provider_sub_id 幂等，只生效一次
退款 order_refunded → 只告警不降级（人工）
```

---

## 5. 任务列表（有序，含依赖，按实现顺序）

> 硬性上限 5 个任务；T01 为项目基础设施；每任务 ≥3 个相关文件。

| 任务 ID | 任务名 | 源文件 | 依赖 | 优先级 |
|---------|--------|--------|------|--------|
| T01 | LS 支付服务项目基础设施 | `ls_payment/requirements.txt`、`ls_payment/config.py`、`ls_payment/.env.example`、`ls_payment/app.py`（仅 /healthz 骨架）、`ls_payment/deploy/vibedollar-ls.service`、`ls_payment/deploy/cloudflared-add-rule.md` | — | P0 |
| T02 | 置 tier 通道扩展 + 数据模型（internal_api provider 最小改造） | `internal_api.py`（修改）、`ls_payment/models.py`、`ls_payment/internal_client.py`、`ls_payment/events_store.py`、`tests/test_internal_api.py`（扩展） | T01 | P0 |
| T03 | LS 核心封装与 webhook 事件处理 | `ls_payment/lemon_squeezy.py`、`ls_payment/webhook_service.py`、`ls_payment/tests/conftest.py`、`ls_payment/tests/test_ls_webhook_sign.py`、`ls_payment/tests/test_ls_event_handlers.py` | T01, T02 | P0 |
| T04 | Checkout 入口与路由集成 | `ls_payment/checkout_service.py`、`ls_payment/app.py`（路由补齐 /ls/checkout、/ls/webhook）、`ls_payment/tests/test_checkout_flow.py` | T01, T02, T03 | P0 |
| T05 | 对账/过期降级与上线联调 | `scripts/reconcile_ls.py`、`scripts/deploy_ls.sh`、`scripts/e2e_ls_smoke.py`、`docs/vibedollar-ls-runbook.md` | T03, T04 | P1 |

### 5.1 各任务验收要点

- **T01**：`uvicorn app:app` 启动后 `/healthz` 返回 ok；`.env.example` 全占位符；systemd 单元语法检查通过；隧道规则文档可直接照做（在 Cloudflare 隧道加 `/ls/*` → 127.0.0.1:8780）。
- **T02**：`internal_api.py` 支持 `provider='lemon_squeezy'` 写入 subscriptions 且 `provider='wechat'` 缺省回归用例全绿（微信网关不受影响）；`internal_client.py` 复用 payment/ 同款 URL 规范化；events.db 建表幂等。
- **T03**：HMAC 验签向量测试（已知 secret/body → 正确 v1；篡改 body → 拒绝）；六类事件映射测试（order_created 置 tier / cancelled 标取消 / refunded 只告警 / api_key not found 透出 / 双事件幂等）。
- **T04**：`GET /ls/checkout` 302 到 LS URL（mock LS API）；`POST /ls/checkout` 返回 `{ok,url}`；`/ls/webhook` 验签失败返回 401、成功返回 200；全流程 `checkout→webhook→set_tier(provider='lemon_squeezy')` 单测通过。
- **T05**：`reconcile_ls.py` 能把过期订阅置 free + status='expired'；部署脚本在境外 VPS 可跑通；e2e 冒烟覆盖 healthz → 测试 checkout → 模拟 webhook → `vibe_balance` 读新 tier；runbook 记录 LS Dashboard webhook 配置步骤。

---

## 6. 依赖包列表

```
# ls_payment/requirements.txt
fastapi>=0.110            # Web 框架（与 internal_api / payment 同栈）
uvicorn[standard]>=0.29   # ASGI 服务器（监听 127.0.0.1:8780）
httpx>=0.27               # 调 LS API + 本机 internal_api
pydantic>=2.6             # 请求/响应/事件载荷校验
python-dotenv>=1.0        # 读取 .env（生产用 systemd EnvironmentFile，二选一）

# 测试
pytest>=8.0
respx>=0.21               # mock LS API / internal_api HTTP 调用
```

> 说明：HMAC 验签用标准库 `hmac`/`hashlib`，**无需 cryptography**；`internal_api.py` 的 provider 扩展零新增依赖（沿用 fastapi/pydantic）。

---

## 7. 共享知识（跨文件/跨服务约定）

1. **凭据存放（保密红线）**：`VIBEDOLLAR_LS_API_KEY`（LS API key）、`VIBEDOLLAR_LS_WEBHOOK_SECRET`（webhook 签名密钥）、`LS_STORE_ID`、`LS_VARIANT_STARTER_ID`、`LS_VARIANT_PRO_ID`、`VIBEDOLLAR_INTERNAL_TOKEN`（复用微信网关同一把内部密钥）**一律只进境外 VPS `.env`（systemd EnvironmentFile），代码/文档零真实凭据**。`.env.example` 全部占位符，`.env` 权限 600，`.gitignore` 已覆盖。
2. **custom_data 格式（webhook 关联用户的事实标准）**：`{"api_key": "vibedollar_xxx", "plan": "starter"|"pro"}`；webhook 侧以 `meta.custom_data` 为准，缺失或 api_key 非 `vibedollar_` 前缀 → 记录告警，不置 tier。
3. **provider 约定**：`subscriptions.provider` ∈ `{wechat, lemon_squeezy}`；`internal_api.py` 请求默认 `wechat`（向后兼容），LS 侧显式传 `lemon_squeezy`；幂等去重键 = `(api_key, provider, provider_sub_id)`。
4. **provider_sub_id 语义**：= LS **subscription id**（字符串，如 `"654321"`），**不是 order id**——续费时 subscription 不变、order 变，用 subscription id 才能让续费幂等顺延 period_end。
5. **时间格式**：LS webhook 时间为 ISO 8601 UTC（`2026-08-11T12:00:00.000000Z`），统一转本地 `%Y-%m-%dT%H:%M:%S` 后写入 subscriptions（与 `mcp_server.py`/`internal_api.py` 一致）；`ends_at` 同规则。
6. **响应约定**：ls_payment 与 internal 统一 `{"ok": bool, "error": str, ...}`；LS webhook 应答固定 `200 {"ok":true}`（验签失败 401，LS 会重试）；HTTP 语义：200=成功，400=业务错误，401=验签/鉴权失败，404=api_key not found，500=可重试错误。
7. **降级路径**：置 free **不走 internal_api**（其 `ALLOWED_TIERS` 只有 {starter, pro}，语义是付费升级）；由 `scripts/reconcile_ls.py` 直连 `data/mcp_store.db` 执行（初始化 `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;`，与 internal_api 同款并发策略，对 mcp_server 无侵入）。
8. **日志与脱敏**：结构化 JSON 行日志，记录 event_name / provider_sub_id / 状态流转；**api_key 只记前 12 位**（`vibedollar_xxxx…`）；**GET /ls/checkout 的 api_key 查询参数不落完整值**；不记录完整 webhook 明文、签名原文、密钥。告警关键词：`验签失败`、`api_key not found`、`置tier失败`、`退款事件`、`tier 降级`。
9. **测试模式**：LS test mode 使用独立的 API key 与 webhook secret（`.env` 分 `_TEST` 后缀或切换环境）；联调一律 test mode，上线前切正式 key/secret 并清空测试订阅。
10. **对账**：每日 `reconcile_ls.py` 用 LS API `GET /v1/subscriptions` 拉全部订阅，与 `subscriptions(provider='lemon_squeezy')` 比对状态/period_end；不一致项告警（复用微信网关告警通道，待明确 #7）。

---

## 8. 任务依赖图

```mermaid
graph LR
    T01[T01 项目基础设施<br/>requirements/config/.env/app骨架/systemd/隧道规则] --> T02[T02 置tier通道扩展+数据模型<br/>internal_api provider字段/models/internal_client/events_store]
    T01 --> T03[T03 LS封装与webhook事件处理<br/>lemon_squeezy/webhook_service/验签&事件测试]
    T02 --> T03
    T02 --> T04[T04 Checkout入口与路由集成<br/>checkout_service/app路由/全流程测试]
    T03 --> T04
    T03 --> T05[T05 对账/过期降级与上线联调<br/>reconcile/deploy/e2e/runbook]
    T04 --> T05
```

> T02 与 T03 可并行（都只依赖 T01）；T04 收口 webhook 与 checkout；T05 为运维收口。

---

## 9. 待明确事项

| # | 事项 | 建议默认值 | 影响 |
|---|------|-----------|------|
| 1 | **LS 账号是否已注册？** API key / webhook secret / store id / variant id 是否已就绪 | 未注册则先注册 LS 账号并创建 Store + Starter/Pro 两个 Variant | 阻塞 T01 联调；T02/T03 可用测试 key 先行 |
| 2 | **webhook secret 获取方式** | LS Dashboard → Settings → Webhooks → 新建 Webhook（URL=`https://mcp.vibedollar.net/ls/webhook`），订阅 order_created/subscription_* 事件后获取 secret | 影响 T03 验签配置 |
| 3 | **支付入口放哪（决策 5 落实）** | vibedollar.net 落地页"Subscribe"按钮 → `GET /ls/checkout?plan=…&api_key=…`；SKILL 定价表同源 | 影响 T04 路由形态与联调方式 |
| 4 | **取消后 tier 策略：立即降级 vs 到期降级** | **到期降级**（推荐，MoR 惯例；cancelled 保留 period_end，每日对账任务置 free） | 影响 T03 cancelled 分支与 T05 reconcile |
| 5 | **年付 8 折是否本期启用** | 本期不做（仅月付 starter/pro，与微信网关一致）；后续需新增两个年付 variant id 并扩展 plan 白名单 | 影响 T01 config 与 T03 plan 映射 |
| 6 | **退款（order_refunded）策略** | 只告警 + 记录，不自动降级（人工核查，MoR 退款已完成） | 影响 T03 refunded 分支 |
| 7 | **对账频率与告警通道** | 每日一次；告警通道复用微信网关既有通道（邮件/飞书待确认） | 影响 T05 |
| 8 | **GET /ls/checkout 的 api_key URL 传输风险** | v1 接受（静态落地页无后端），日志强制脱敏；后续可升级为 POST + 前端 JS 跳转 | 影响 T04 路由安全设计 |
| 9 | **subscription_expired 是否实时处理** | 推荐由每日 reconcile 统一处理（webhook 收到 expired 只记录，不实时置 free） | 影响 T03 expired 分支简化 |

---

## 附：与微信支付方案的对照（降低实施风险）

| 本方案模块 | 微信支付网关对应 | 复用/差异点 |
|-----------|-----------------|------------|
| `ls_payment/internal_client.py` | `payment/internal_client.py` | 复用同款 URL 规范化 + SetTierResult；差异：base_url 指向本机 `127.0.0.1:8771`，不跨境；请求体多 `provider` 字段 |
| `ls_payment/lemon_squeezy.py::verify_signature` | `payment/wechat_pay.py::verify_notify` | 同为"签名头 + 原始 body"验签思路；算法换成 HMAC-SHA256（标准库），非微信 RSA |
| `ls_payment/webhook_service.py` 事件分发 | `payment/order_service.py` 状态机 | 差异：LS 是事件驱动（order/subscription 多事件），微信是订单状态机；幂等键不同（provider_sub_id vs out_trade_no） |
| `internal_api.py` provider 扩展 | （微信侧已上线版本） | 唯一主服务侧改动：SetTierRequest + subscriptions 读写改用 req.provider，默认 wechat 零回归 |
| `scripts/reconcile_ls.py` | 微信对账脚本（T05） | 新增 LS API 拉订阅核对 + 过期降级（微信无订阅取消场景） |
