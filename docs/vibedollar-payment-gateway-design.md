# vibedollar 微信支付网关 — 正式架构方案 + 任务分解

> 版本：v1.0
> 角色：架构师（高见远）
> 日期：2026-08-10
> 状态：✅ 设计完成（待评审）
> 关联文档：`docs/vibedollar-product-decisions.md`（§4.1 支付渠道双轨 / §4.3 定价拍板）、`docs/vibedollar-marketing-plan.md`、`mcp_server.py`

---

## 0. 硬性约束自查（提交前核对）

| # | 约束 | 方案落实 | 状态 |
|---|------|---------|------|
| 1 | 数据源不能动，MCP 主服务留在境外 | 国内 VPS **只跑支付网关**，不部署/不引用 pipeline、AnySearch、知识库；境外 MCP 主服务零重构 | ✅ |
| 2 | MCP 主服务最小改动 | 仅**新增** `internal_api.py`（独立小进程，~80 行），`mcp_server.py` **零改动**；置 tier 只执行 `UPDATE api_keys SET tier=? WHERE api_key=?` | ✅ |
| 3 | 微信支付 Native / 公钥模式 / 已备案域名 | 复用 CoEvo 已验证集成（Native 统一下单 + 微信支付公钥验签）；域名复用 **keyievolution.fun**（粤ICP备2026061557号-1）子域 `pay.keyievolution.fun`，notify_url 境内可达 | ✅ |
| 4 | 复用已有集成 | 已定位参考实现：`E:\CoEvo\backend\crates\api_server\src\wechat_pay.rs`（下单/验签/解密）、`pay_handlers.rs`（回调幂等/订单查询）、`scripts\test_wechat_pay.py`（实测通过的公钥模式请求头） | ✅ |
| 5 | 保密红线 | 网关代码不含关键词扩展方法论/词表/阈值；**计费逻辑（TIERS/金额换算）仅在网关配置，不入公开仓库**；全部真实凭据走 `.env`/服务器文件，文档一律占位符 | ✅ |
| 6 | 现有 schema | 置 tier 直接写 `api_keys.tier`；回调成功后**同时写 `subscriptions` 表**（provider='wechat'，复用预留结构） | ✅ |

---

## 1. 实现方案 + 框架选型

### 1.1 总体架构（用户拍板方向，落地细化）

```
国内用户 ── 微信扫码付款
              │
              ▼
国内 VPS（最便宜档，只跑支付网关）
  ① POST /api/pay/native ──▶ 微信统一下单 API（Native）──▶ 返回 code_url 二维码
  ② 用户扫码支付后，微信服务器 ──▶ POST {pay.keyievolution.fun}/api/pay/notify（境内可达）
  ③ 网关验签（微信支付公钥）+ AES-GCM 解密 + 幂等校验
  ④ 更新本地订单状态 SUCCESS
  ⑤ HTTPS ──▶ 新加坡 MCP 主服务 /internal/set_tier（走既有 Cloudflare 隧道 + 内部密钥）
              │
              ▼
新加坡 VPS（MCP 主服务，mcp.vibedollar.net，不动）
  ⑥ internal_api.py：UPDATE api_keys SET tier=? WHERE api_key=?（幂等）
  ⑦ 用户下次调 vibe_balance ──▶ 读到新 tier / 新配额
```

### 1.2 框架选型与理由

| 组件 | 选型 | 理由 |
|------|------|------|
| 网关 Web 框架 | **FastAPI**（uvicorn 运行） | ① 与主服务 Python 栈一致（FastMCP 底层即 Starlette 生态），维护成本最低；② 自带 Pydantic 校验/异步，回调签名校验逻辑简洁；③ 参考实现（CoEvo Rust/axum）的路由/状态机语义可 1:1 迁移 |
| 微信支付对接 | 自研轻封装（`wechat_pay.py`） | 参考实现已含全部核心算法（RSA 签名 `WECHATPAY2-SHA256-RSA2048`、公钥验签、AEAD_AES_256_GCM 解密），官方 SDK 较重且引入额外依赖；沿用已验证代码逻辑，风险最低 |
| 加密库 | `cryptography` | RSA PKCS1v15-SHA256 签名/验签 + AESGCM，标准实现，与参考实现能力等价 |
| HTTP 客户端 | `httpx` | 异步、连接复用，调微信 API 与内部置 tier 接口共用 |
| 本地存储 | SQLite（`payment/payments.db`） | 只存订单状态机（幂等/对账），单机单进程，零运维 |
| 部署 | **systemd + nginx + certbot** | 与现有部署方式一致（`vibedollar.nginx.conf` 同款风格）；nginx 终结 TLS/静态健康检查，uvicorn 只监听 127.0.0.1 |
| 域名 | 复用 **`pay.keyievolution.fun`**（已备案） | 微信支付要求回调域名已备案且与商户号绑定；keyievolution.fun 已备案（粤ICP备2026061557号-1）且参考实现 notify_url 即为该域名（微信侧已验证），**零备案等待**。独立新域名（vibedollar.cn）备案状态未确认，不阻塞本期 |

### 1.3 为什么不用境外 VPS 直接接微信支付

- 微信支付 API 与回调对境内网络更友好（notify_url 需境内可达、稳定）；
- 用户已拍板国内轻量 VPS 只跑支付网关；
- 数据源（AnySearch→Reddit、知识库 YAML）在新加坡，国内 VPS 不碰，**完全隔离**。

### 1.4 域名与证书

```
pay.keyievolution.fun  A 记录 ──▶ 国内 VPS 公网 IP
  ├── /api/pay/*        → nginx → uvicorn(127.0.0.1:8100)  支付网关
  └── /.well-known/     → certbot 签发/续期 TLS（Let's Encrypt）

notify_url = https://pay.keyievolution.fun/api/pay/notify   （微信商户平台配置）
```

### 1.5 跨境内部调用（国内网关 → 新加坡主服务）

- 复用既有 Cloudflare 隧道（已覆盖 `mcp.vibedollar.net`）：在隧道配置新增一条 hostname 规则 `mcp.vibedollar.net/internal/*` → 新加坡 VPS `127.0.0.1:8771`；
- 安全：**内部密钥 `X-Internal-Token`**（强随机 32 字节，网关与主服务各持一份，`.env` 存放）；
- 幂等：置 tier 是天然幂等操作（`UPDATE` 相同值无害），主服务不做复杂事务。

---

## 2. 文件列表及相对路径

### 2.1 国内支付网关（独立 `payment/` 目录，与 MCP 主服务解耦）

```
payment/
├── app.py                      # FastAPI 入口：/api/pay/native、/api/pay/notify、/api/pay/orders/{id}、/healthz
├── wechat_pay.py               # 微信支付 v3 核心封装：签名 / 统一下单 / 验签 / AES-GCM 解密 / 订单查询
├── order_service.py            # 业务层：创建订单 / 处理回调 / 幂等状态机 / 调内部置 tier
├── internal_client.py          # 境外置 tier 接口客户端（X-Internal-Token）
├── models.py                   # Pydantic 模型：Order / NativeOrderRequest / NotifyPayload 等
├── config.py                   # 配置加载（环境变量 + .env）：商户号/密钥路径/汇率/内部密钥
├── db.py                       # 本地订单表（payments.db）：建表 + CRUD
├── requirements.txt            # 依赖清单
├── .env.example                # 配置模板（占位符，不含真实凭据）
├── deploy/
│   ├── vibedollar-pay.service  # systemd 单元（uvicorn）
│   └── vibedollar-pay.nginx.conf  # nginx 反代 + TLS 配置
└── tests/
    ├── test_wechat_sign.py     # 签名/验签向量测试（复用参考实现数据）
    ├── test_wechat_notify.py   # 回调验签 + 解密 + 幂等
    └── test_order_flow.py      # 下单→回调→置tier 全流程（mock 微信与主服务）
```

### 2.2 境外 MCP 主服务（最小改动，仅新增 3 个文件）

```
internal_api.py                 # 新增：FastAPI 小服务，POST /internal/set_tier（内部密钥鉴权，写 mcp_store.db）
deploy/internal_api.service     # 新增：systemd 单元（监听 127.0.0.1:8771，不暴露公网）
tests/test_internal_api.py      # 新增：置 tier 接口单测（token 校验 / tier 白名单 / 幂等）
```

> `mcp_server.py`、`pipeline/`、`knowledge/` **一律不改动**。

---

## 3. 数据结构和接口（类图）

> 图文件：`docs/class-diagram.mermaid`

```mermaid
classDiagram
    class WechatPayClient {
        +str mch_id
        +str app_id
        +str api_v3_key
        +str private_key_path
        +str pub_key_path
        +str pub_key_id
        +str notify_url
        +create_native_order(out_trade_no, description, amount_cents) NativeOrderResp
        +query_order(out_trade_no) str
        +verify_notify(wechatpay_signature, wechatpay_timestamp, wechatpay_nonce, body) str
        +decrypt_resource(api_v3_key, resource) dict
        -_sign(method, url, body) str
        -_load_private_key() RsaPrivateKey
        -_load_public_key() RsaPublicKey
    }
    class NativeOrderResp {
        +str prepay_id
        +str code_url
    }
    class Order {
        +str out_trade_no
        +str api_key
        +str email
        +str tier
        +int amount_cents
        +str currency
        +str status
        +str transaction_id
        +bool tier_applied
        +str created_at
        +str paid_at
    }
    class OrderStore {
        +create(order) Order
        +get(out_trade_no) Order
        +mark_paid(out_trade_no, transaction_id) bool
        +mark_tier_applied(out_trade_no) bool
    }
    class Pricing {
        +float cny_per_usd
        +price_cny(tier) int
    }
    class PaymentService {
        +create_payment(api_key, email, tier) dict
        +handle_notify(headers, body) dict
        +get_order_status(out_trade_no) dict
        -_apply_tier(order) bool
    }
    class InternalSetTierClient {
        +str base_url
        +str token
        +set_tier(api_key, tier) bool
    }
    class InternalSetTierAPI {
        +POST /internal/set_tier
        -_check_token(header) bool
        -_update_tier(api_key, tier) dict
    }
    Order --> OrderStore
    PaymentService --> WechatPayClient
    PaymentService --> OrderStore
    PaymentService --> Pricing
    PaymentService --> InternalSetTierClient
    InternalSetTierClient --> InternalSetTierAPI : HTTPS (Cloudflare 隧道)
    InternalSetTierAPI --> api_keys : UPDATE api_keys SET tier
    InternalSetTierAPI --> subscriptions : INSERT (provider=wechat)
```

### 3.1 核心接口契约

#### ① 统一下单（微信侧，参考实现已验证）

```
POST https://api.mch.weixin.qq.com/v3/pay/transactions/native
Header: Authorization: WECHATPAY2-SHA256-RSA2048 mchid="<MCH_ID>",nonce_str="...",timestamp="...",signature="...",serial_no="<CERT_SERIAL>"
        Wechatpay-Serial: <PUB_KEY_ID>      # 公钥模式：请求头用公钥ID
        Content-Type: application/json

Body: {"appid","mchid","description","out_trade_no","time_expire","notify_url","amount":{"total","currency":"CNY"}}
Resp: {"prepay_id","code_url"}              # code_url 即二维码内容
```

#### ② 支付回调（微信 → 网关 notify_url）

```
POST https://pay.keyievolution.fun/api/pay/notify
Header: Wechatpay-Signature / Wechatpay-Timestamp / Wechatpay-Nonce
Body(加密): {"id","event_type":"TRANSACTION.SUCCESS","resource":{"ciphertext","nonce","associated_data"}}
处理：① 验签（微信支付公钥 pub_key.pem，签名串 timestamp\nnonce\nbody\n）
     ② AES-256-GCM 解密 resource → {out_trade_no, transaction_id, amount, mchid, appid}
     ③ 校验 mchid/appid/金额 与本地订单一致
     ④ 幂等：status 已是 SUCCESS 直接返回
Resp: {"code":"SUCCESS"}（失败返回非 2xx，微信自动重试）
```

#### ③ 内部置 tier（网关 → 新加坡主服务，本期新增）

```
POST https://mcp.vibedollar.net/internal/set_tier
Header: X-Internal-Token: <VIBEDOLLAR_INTERNAL_TOKEN>
Body: {"api_key": "vibedollar_xxx", "tier": "starter"|"pro"}
Resp 200: {"ok": true, "tier": "starter"}
Resp 400: {"ok": false, "error": "invalid tier"}          # tier 不在白名单
Resp 404: {"ok": false, "error": "api_key not found"}     # 触发人工核查/退款流程
Resp 401: {"ok": false, "error": "unauthorized"}          # token 错误

主服务执行（幂等）：
  UPDATE api_keys SET tier=? WHERE api_key=?;
  INSERT INTO subscriptions (api_key, tier, status, provider, provider_sub_id,
                             current_period_start, current_period_end, plan_price_usd, created_at)
         VALUES (?,?, 'active', 'wechat', ?, now, now+1month, ?, now);
```

#### ④ 网关本地 API

| 端点 | 方法 | 说明 | 请求 | 响应 |
|------|------|------|------|------|
| `/api/pay/native` | POST | 创建支付订单，返回二维码 | `{api_key, email, tier}` | `{ok, out_trade_no, code_url, amount_cents}` |
| `/api/pay/notify` | POST | 微信支付回调（验签+解密+置tier） | 微信加密报文 | `{"code":"SUCCESS"}` |
| `/api/pay/orders/{out_trade_no}` | GET | 前端轮询支付结果 | — | `{ok, status, tier, paid_at}` |
| `/healthz` | GET | 健康检查（nginx 探活） | — | `{"ok":true}` |

### 3.2 本地订单表（payment/payments.db）

```sql
CREATE TABLE IF NOT EXISTS orders (
    out_trade_no    TEXT PRIMARY KEY,      -- 网关生成: "VD" + 20位随机
    api_key         TEXT NOT NULL,          -- 要升级的 MCP API key
    email           TEXT,
    tier            TEXT NOT NULL,          -- starter | pro
    amount_cents    INTEGER NOT NULL,       -- 人民币分（含 USD→CNY 换算）
    currency        TEXT DEFAULT 'CNY',
    status          TEXT DEFAULT 'NOTPAY',  -- NOTPAY | SUCCESS | CLOSED | NEED_RETRY
    transaction_id  TEXT,
    tier_applied    INTEGER DEFAULT 0,      -- 置 tier 是否成功
    created_at      TEXT,
    paid_at         TEXT
);
```

---

## 4. 程序调用流程（时序图）

> 图文件：`docs/sequence-diagram.mermaid`

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户/前端
    participant G as 支付网关(国内VPS)
    participant W as 微信支付API
    participant M as MCP主服务(新加坡)
    participant D as mcp_store.db
    participant C as MCP客户端

    rect rgb(240,248,255)
    Note over U,G: ① 下单
    U->>G: POST /api/pay/native {api_key, email, tier}
    G->>G: 生成 out_trade_no；Pricing.price_cny(tier) 换算人民币分
    G->>W: POST /v3/pay/transactions/native（RSA 签名, 公钥ID）
    W-->>G: 200 {code_url}
    G->>G: 本地落库 orders(NOTPAY)
    G-->>U: {out_trade_no, code_url, amount_cents}
    end

    rect rgb(255,250,240)
    Note over U,W: ② 扫码支付
    U->>U: 渲染二维码（code_url）
    U->>W: 微信扫码支付成功
    end

    rect rgb(240,255,240)
    Note over G,M: ③ 回调 → 验签 → 置tier
    W->>G: POST /api/pay/notify（加密报文 + 签名头）
    G->>G: verify_notify（微信支付公钥验签）
    G->>G: AES-256-GCM 解密 resource → out_trade_no/transaction_id/amount
    G->>G: 幂等校验（订单 status 非 SUCCESS）+ 金额/mchid/appid 核对
    G->>G: 本地订单 → SUCCESS, 写 transaction_id
    G->>M: POST /internal/set_tier {api_key, tier} + X-Internal-Token
    M->>M: 校验 token / tier 白名单
    M->>D: UPDATE api_keys SET tier=? WHERE api_key=?
    M->>D: INSERT subscriptions(provider='wechat', ...)
    M-->>G: 200 {ok:true}
    G->>G: 本地订单 tier_applied=1
    G-->>W: {"code":"SUCCESS"}
    end

    rect rgb(255,245,255)
    Note over C,D: ④ 用户下次调用看到新 tier
    C->>M: vibe_balance()（MCP JSON-RPC, Authorization: Bearer <api_key>）
    M->>D: SELECT tier FROM api_keys WHERE api_key=?
    M-->>C: {tier: "starter", quota: {vibe_reddit: {limit: 500, ...}}}
    end
```

### 4.1 关键分支（异常/补偿）

```
回调验签失败        → 返回 401，微信重试（默认 24h 内多次退避）
金额不一致          → 返回 400 并告警，不置 tier
置 tier 调用失败    → 本地订单置 NEED_RETRY，返回 500 让微信重试；重试成功前不重复置 tier（幂等）
api_key 不存在(404) → 本地订单标 NEED_RETRY + 告警，人工核查退款
前端轮询            → GET /api/pay/orders/{out_trade_no} 直至 SUCCESS
```

---

## 5. 任务列表（有序，含依赖）

| 任务 ID | 任务名 | 源文件 | 依赖 | 优先级 |
|---------|--------|--------|------|--------|
| T01 | 支付网关项目基础设施 | `payment/requirements.txt`、`payment/config.py`、`payment/db.py`、`payment/.env.example`、`payment/app.py`（仅 /healthz 骨架）、`payment/deploy/vibedollar-pay.service`、`payment/deploy/vibedollar-pay.nginx.conf` | — | P0 |
| T02 | 微信支付 v3 核心封装（签名/下单/验签/解密） | `payment/wechat_pay.py`、`payment/models.py`、`payment/tests/test_wechat_sign.py`、`payment/tests/test_wechat_notify.py` | T01 | P0 |
| T03 | 支付 API 与订单状态机（下单/回调/置tier 编排） | `payment/order_service.py`、`payment/internal_client.py`、`payment/app.py`（路由补齐）、`payment/tests/test_order_flow.py` | T01, T02 | P0 |
| T04 | 境外内部置 tier 接口（MCP 主服务最小改动） | `internal_api.py`、`deploy/internal_api.service`、`tests/test_internal_api.py`、`scripts/deploy_internal.sh` | T01 | P0 |
| T05 | 端到端联调与上线（域名/TLS/隧道/对账） | `scripts/e2e_smoke.py`、`docs/README.md`、`payment/deploy/*.conf`（TLS 补充）、隧道配置清单 | T02, T03, T04 | P1 |

> 说明：T04 仅依赖 T01（共享密钥/DB 约定），可与 T02/T03 并行实施；T05 为集成收口。

### 5.1 各任务验收要点

- **T01**：`uvicorn app:app` 可启动，`/healthz` 返回 ok；systemd/nginx 配置语法检查通过；`.env.example` 全部占位符。
- **T02**：签名向量测试通过（与参考实现 `test_wechat_pay.py` 一致）；回调验签失败/成功用例覆盖；AES-GCM 解密正确。
- **T03**：mock 微信与主服务，全流程 `下单→回调→验签→置tier→幂等` 单测通过；金额换算（USD→CNY）正确；NEED_RETRY 分支覆盖。
- **T04**：`POST /internal/set_tier` 正确 UPDATE `api_keys.tier` + INSERT `subscriptions`；token 错误返回 401；tier 白名单校验；`mcp_server.py` 未改动。
- **T05**：`pay.keyievolution.fun` HTTPS 可达；notify_url 在微信商户平台配置并收到真实回调；`vibe_balance` 读到新 tier；对账脚本核对订单与 subscriptions 一致。

---

## 6. 依赖包列表

```
# payment/requirements.txt
fastapi>=0.110            # Web 框架（Starlette 生态，与 FastMCP 一致）
uvicorn[standard]>=0.29   # ASGI 服务器
cryptography>=42.0        # RSA 签名/验签 + AES-256-GCM 解密（复用参考实现算法）
httpx>=0.27               # 调微信 API + 内部置 tier 接口
pydantic>=2.6             # 请求/响应模型校验
python-dotenv>=1.0        # 读取 .env（生产用 systemd EnvironmentFile，二选一）

# 测试
pytest>=8.0
respx>=0.21               # mock HTTP（微信 API / 内部接口）
```

> 境外 `internal_api.py` 依赖：`fastapi`、`uvicorn`、`pydantic`（与主服务 Python 环境共存，无需新装 cryptography）。

---

## 7. 共享知识（跨文件/跨服务约定）

1. **凭据存放（保密红线）**
   - 真实商户号/APIv3 密钥/商户私钥/微信支付公钥/内部密钥 **一律不进 git、不入文档**，只放服务器 `.env`（或 systemd `EnvironmentFile`）与证书目录（权限 600）。
   - 证书沿用已验证的 CoEvo 商户资料：`apiclient_key.pem`（商户私钥）、`apiclient_cert.pem`、`pub_key.pem`（微信支付公钥）、公钥ID `PUB_KEY_ID_*`；复制到国内 VPS `/opt/vibedollar-pay/certs/`。
   - 内部密钥 `VIBEDOLLAR_INTERNAL_TOKEN`：`openssl rand -hex 32` 生成，网关与主服务各持一份。
2. **金额与汇率**：微信支付金额单位为**分**（int）；vibedollar 定价为 USD，网关配置固定汇率 `CNY_PER_USD`（默认 7.2，待用户拍板），`amount_cents = round(price_usd × rate × 100)`；金额换算只存在于网关，主服务不感知。
3. **时间格式**：微信回调/API 使用 `YYYY-MM-DDTHH:mm:ss+08:00`；本地订单表与 `mcp_server.py` 一致使用 `%Y-%m-%dT%H:%M:%S`（本地时区）；`subscriptions.current_period_*` 用 `%Y-%m-%dT%H:%M:%S`。
4. **响应约定**：网关与内部接口统一 `{"ok": bool, "error": str, ...}`；微信回调应答固定 `{"code":"SUCCESS"}`；HTTP 状态码语义：200=成功，400=业务错误，401=验签/鉴权失败，500=可重试错误（触发微信重试）。
5. **幂等原则**：置 tier 与回调处理天然幂等；本地订单 `status`/`tier_applied` 是唯一事实源，重复回调不重复置 tier。
6. **日志**：网关结构化日志（JSON 行），记录 out_trade_no/event_type/状态流转；**不记录**完整回调明文、密钥、签名原文；告警关键词：`验签失败`、`金额不一致`、`置tier失败`、`api_key not found`。
7. **SQLite 并发**：新加坡侧 `internal_api.py` 与 `mcp_server.py` 同时访问 `data/mcp_store.db`，建议在 `internal_api.py` 初始化执行 `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;`（对 `mcp_server.py` 无侵入）。
8. **敏感字段脱敏**：日志/告警中 api_key 只记录前 12 位（`vibedollar_xxxx…`）。

---

## 8. 待明确事项

| # | 事项 | 建议默认值 | 影响 |
|---|------|-----------|------|
| 1 | 内部置 tier 密钥管理方式 | 静态强随机 token（.env），后续可轮换；本期不做动态密钥服务 | 影响 T04 实现细节 |
| 2 | 回调重试策略 | 完全依赖微信默认重试（24h 内退避）；网关仅保证幂等与 NEED_RETRY 标记 | 影响 T03 状态机 |
| 3 | 测试沙箱 | 微信支付无独立沙箱；用真实商户号小额（¥0.01）联调，完成后对账清理 | 影响 T05 联调步骤 |
| 4 | USD→CNY 固定汇率取值 | 默认 7.2；是否按商户号/时间段调整需用户拍板 | 影响 Pricing 配置 |
| 5 | 是否写 subscriptions 表 | 建议写入（provider='wechat'），与未来 Lemon Squeezy 记录同构 | 影响 T04 |
| 6 | 年付 8 折是否随本期启用 | 营销方案标注"待支付接入后启用"；本期是否提供 `tier=starter_year/pro_year` SKU 需确认 | 影响 T01/T03 定价表 |
| 7 | 钱包充值（$0.05 超量扣费通道） | 本期仅订阅置 tier；钱包充值（微信付款到 credit_usd）不在本期范围 | 影响范围界定 |
| 8 | 下单前置校验 api_key 是否存在 | 网关不下发校验（不直连境外 DB），置 tier 404 时人工处理；是否需要只读校验接口后续再议 | 影响 T03 异常分支 |
| 9 | 前端/下单入口 | 本期网关只提供 API（/api/pay/native）+ 二维码；扫码页/支付结果页由哪个站点承载（vibedollar.cn 落地页）待定 | 影响联调方式 |
| 10 | 对账频率 | 建议每日导出订单与 subscriptions 对账；告警通道（邮件/飞书）待定 | 影响 T05 运维 |

---

## 附：与参考实现的映射（降低实施风险）

| 本方案模块 | 参考实现（已验证） | 复用点 |
|-----------|-------------------|--------|
| `wechat_pay.py::create_native_order` | `wechat_pay.rs::native_order` | 签名串格式、请求头（Authorization + Wechatpay-Serial=公钥ID）、body 字段 |
| `wechat_pay.py::verify_notify` | `wechat_pay.rs::verify_notify` | 验签串 `timestamp\nnonce\nbody\n`、公钥模式 |
| `wechat_pay.py::decrypt_resource` | `pay_handlers.rs::decrypt_aes_256_gcm` | AEAD_AES_256_GCM（APIv3 密钥） |
| `order_service.py` 幂等/状态机 | `pay_handlers.rs::pay_notify_handler` | status==SUCCESS 短路、NOTPAY→SUCCESS 条件更新 |
| `internal_client.py` | （本期新增） | 复用 `query_order_status` 的 GET 签名思路 |
