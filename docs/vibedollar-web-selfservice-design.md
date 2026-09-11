# vibedollar 网页自助全流程 — 架构设计与任务分解

> 作者：架构师（Bob）
> 版本：v1.0
> 日期：2026-08-13
> 目标：在 vibedollar.net 上实现**手动自助链路**（注册 → 验证 → 拿 api_key → 选档位 → 支付 → 自动开通），与现有 **agent 链路**（MCP 客户端 vibe_register/vibe_verify/下单 API）共用同一套后端接口，仅前端不同。

---

## 0. 结论速览（TL;DR）

| 项 | 结论 |
|---|---|
| 页面形态 | **新增独立页 `site/account.html`**（单页多步状态机），pricing.html 保留纯展示、支付按钮改为跳转 `account.html?plan=xxx` |
| CORS（阻塞项） | 三处后端各加 CORS：mcp_server 用 `http_app(middleware=[CORSMiddleware])` 改造启动段；payment/app.py、creem_payment/app.py 用 FastAPI `add_middleware(CORSMiddleware)`。生产只允许 `https://vibedollar.net` |
| Creem 支付 | 前端**只用 POST /creem/checkout**（返回 `{ok, url}`）再 `window.location.href` 跳转；**不用 GET 302**（fetch 拿不到 Location） |
| 微信支付 | POST `/api/pay/native` → 拿 `code_url` → 本地 qrcode.js 渲染二维码 → 轮询 `GET /api/pay/orders/{out_trade_no}` |
| api_key 处理 | 只存 **sessionStorage**（关标签即清），不落 localStorage / URL / 日志；Creem 用 POST body 传 key |
| 接口复用 | **不新增任何业务接口**；前端直接调 MCP JSON-RPC（tools/call）+ 两个支付服务现有 HTTP 接口，仅 CORS 配置新增 |
| 任务分解 | 5 个任务（T01 基础设施/CORS → T02 前端骨架+注册验证 → T03 支付 → T04 账户视图打磨 → T05 安全验收），见 §6 |

---

## 1. 现状盘点（读码结论）

### 1.1 mcp_server.py（FastMCP，境外 VPS + cloudflared 隧道 → mcp.vibedollar.net/mcp）

- 鉴权方式：`vibe_register` / `vibe_verify` **无鉴权**；`vibe_balance` 等数据工具从 HTTP 请求头取 key（`Authorization: Bearer <key>` 或 `Api-Key: <key>`）。
- 三个网页流程需要的工具真实签名与响应：

| 工具 | 签名 | 鉴权 | 响应（MCP `result.content[0].text` 内的 dict） |
|---|---|---|---|
| `vibe_register` | `vibe_register(email: str)` | 无 | `{ok, status: "pending", message, email, error}`；已注册 → `ok:false, error:"email already registered"` |
| `vibe_verify` | `vibe_verify(email: str, code: str)` | 无 | `{ok, api_key, credit_usd: 0.0, tier: "free", email, error}`；失败统一 `error:"invalid or expired code"` / `"too many attempts, try again later"` |
| `vibe_balance` | `vibe_balance(headers=CurrentHeaders())` | **Bearer/API-Key header** | `{ok, api_key, credit_usd, tier, status, quota: {vibe_knowledge/vibe_reddit/vibe_cases: {used, limit, reset_in_days}}, error}` |

- 启动：`python mcp_server.py --transport http --host 127.0.0.1 --port 8769` → `mcp.run(transport="http")`。
- **CORS 现状**：FastMCP 3.4.6（本机实测版本）**不内置 CORS**；`FastMCP.http_app()` 支持 `middleware: list[ASGIMiddleware]` 参数（可挂 Starlette `CORSMiddleware`）。实测 `mcp.vibedollar.net/mcp` OPTIONS 405 无 access-control 头，与"不内置 CORS"一致。
- MCP 协议细节（前端 JSON-RPC 客户端要处理）：
  - 端点：`POST https://mcp.vibedollar.net/mcp`
  - 请求头：`Content-Type: application/json`、`Accept: application/json, text/event-stream`
  - 需先 `initialize`（有状态模式会返回 `Mcp-Session-Id` 响应头），后续 `tools/call` 带该头；会话过期报错需重建。
  - 响应可能是 **SSE 分帧**（`text/event-stream`）或单 JSON，前端解析函数需兼容两者。
  - 工具返回值包在 `result.content[0].text`（字符串），需 `JSON.parse` 后才是上面表格里的 dict。

### 1.2 creem_payment/app.py（FastAPI，境外 VPS 127.0.0.1:8780，经 cloudflared 暴露为 mcp.vibedollar.net/creem/* 或独立路径）

- `POST /creem/checkout`：body `{plan, api_key, email?}` → 200 `{ok: true, url: "https://checkout.creem.io/..."}`；400 invalid plan/api_key；502 上游失败。**前端用这个**。
- `GET /creem/checkout`：**已下线 → 405**（P1-10：api_key 进 URL 会落入隧道/访问日志与浏览器历史，生产已泄漏 7 条；一律用 POST body 传 key）。
- plan 白名单：`starter | pro | welcome_credit`（welcome_credit 实付 $1.00，入账 $1 额度）。
- webhook 已在服务端完成「验签 → 置 tier / 加额度」，网页流程无需处理。
- **CORS 现状**：无 CORS 中间件，浏览器跨域会被拦。

### 1.3 payment/app.py（微信支付网关，国内 VPS + nginx，域名 pay.keyievolution.fun）

- `POST /api/pay/native`：body `{api_key, email?, tier: starter|pro|welcome_credit, amount_cents?, test_token?}` → 200 `{ok, out_trade_no, code_url, amount_cents}`；业务错误 400/403；网关未配置 500。
- `GET /api/pay/orders/{out_trade_no}`：→ 200 `{ok, status: NOTPAY|SUCCESS|CLOSED|NEED_RETRY, tier, paid_at, tier_applied, error}`。**前端轮询用这个**；`ok=true` 当且仅当 `status==SUCCESS && tier_applied && !error`。
- `POST /api/pay/notify`：微信回调，服务端处理，网页流程无关。
- 部署：nginx `location /api/pay/` → uvicorn 127.0.0.1:8100。
- **CORS 现状**：无 CORS 中间件（实测 pay.keyievolution.fun/api/pay/native 无 access-control 头）。

### 1.4 site/pricing.html（静态站，纯 HTML，无构建）

- 双选项卡：Global（Creem USD）/ China（微信 CNY）。支付按钮目前是硬编码 Creem 直链（`https://creem.io/checkout/prod_xxx`）或跳 `#howto-cn` 说明块。
- **问题**：现有 Creem 直链不含 api_key 绑定（按钮就是裸 checkout），而 CheckoutService 的 POST 路径能绑定 api_key 并自动置 tier——网页流程应走 account.html 完成绑定后再支付。

---

## 2. CORS 方案（阻塞项，三处）

### 2.1 通用原则

- 生产 CORS 白名单只允许 `https://vibedollar.net`（静态站最终部署域），**不用 `*`**（防任意网站盗用接口；虽无 cookie 凭据，仍收窄攻击面）。
- 开发期可追加 `http://localhost:8000` 等本地源（用逗号分隔配置）。
- 三个服务都不涉及跨域 cookie 凭据，`allow_credentials` 不开启。
- CORS 只影响浏览器响应头，**服务端到服务端（webhook/notify/内部 API）完全不受影响**——这是零风险点。

### 2.2 ① mcp_server.py（FastMCP）— 主方案：http_app + CORSMiddleware

**做法**（改动集中在 `__main__` 启动段，业务工具零改动）：

```python
if args.transport == "http":
    _init_db()
    if args.cors_origins:                      # --cors-origins "https://vibedollar.net"
        from starlette.middleware import Middleware
        from starlette.middleware.cors import CORSMiddleware
        import uvicorn
        app = mcp.http_app(middleware=[
            Middleware(
                CORSMiddleware,
                allow_origins=[o.strip() for o in args.cors_origins.split(",") if o.strip()],
                allow_methods=["GET", "POST", "OPTIONS"],
                allow_headers=["mcp-protocol-version", "mcp-session-id",
                               "Authorization", "Content-Type"],
                expose_headers=["mcp-session-id"],   # 前端要读会话 id
            )
        ])
        uvicorn.run(app, host=args.host, port=args.port)
    else:
        mcp.run(transport="http", host=args.host, port=args.port)  # 原路径：agent 链路零变化
```

- 新增 CLI 参数：`--cors-origins`（逗号分隔，默认空=不启用 CORS）。
- **不传 `--cors-origins` 时行为与现状完全一致**（仍走 `mcp.run(transport="http")`），agent 链路回归成本为零。
- **不改** `json_response` / `stateless_http` / 会话语义，保持与 MCP 官方客户端（agent 链路）完全兼容；前端自行解析 SSE。
- CORSMiddleware 会拦截 OPTIONS preflight 返回 204 + CORS 头，解决实测「OPTIONS 405 无头」问题。
- 隧道不变：cloudflared 仍转发到 127.0.0.1:8769。

**风险与备选**：
- 风险 A：生产 VPS 的 fastmcp 版本未知。`http_app(middleware=...)` 是 3.x 能力（本机 3.4.6 已验证）。若 VPS 版本过旧 → 升级 fastmcp（3.x），或走备选。
- 备选 B（不改后端代码）：Cloudflare Worker 反代 `/mcp` 加 CORS 头。**不推荐**：多一个部署面、Worker 免费额度、OPTIONS 处理要自写；主方案改动更小更可控。
- 风险 C：会话超时后前端 tools/call 报 session 错误 → 前端实现「捕获 session 失效 → 重新 initialize → 重试一次」（§4.2）。

### 2.3 ② creem_payment/app.py（FastAPI）

```python
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://vibedollar.net"],   # 生产；开发追加 localhost
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
```

- 网页只用 POST /creem/checkout；GET 302 的 CORS 不在关注面。
- 风险：几乎为零（webhook 为服务端回调，不校验 Origin）。仅注意 allow_origins 精确白名单。

### 2.4 ③ payment/app.py（微信网关，FastAPI）

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://vibedollar.net"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
```

- nginx 配置**无需改动**：`location /api/pay/` 已把所有方法（含 OPTIONS）转发 uvicorn，CORSMiddleware 自动应答 preflight。
- 风险：微信 notify 是服务端到服务端回调，不受 CORS 影响；生产白名单精确到 vibedollar.net。

---

## 3. 页面方案

### 3.1 页面形态决策：新增独立页 `account.html`（建议，采纳）

理由：
1. pricing.html 是**公开营销页**（SEO `index, follow`、双选项卡已较满），承载有状态交互（sessionStorage、轮询、二维码）会严重膨胀且混职责。
2. account.html 是「账户工作台」，流程线性、状态多，独立页状态机清晰；pricing 页只做「展示 + 跳转入口」。
3. 后续可平滑扩展（订单历史、key 管理）。

pricing.html 改造：Global/Creem 与 China/微信的「支付/开通」按钮统一改为 `href="account.html?plan=starter"`（或 pro / welcome_credit），`?plan=` 参数由 account.html 读取并预选档位（降级：无参数默认显示档位选择）。

### 3.2 单页流程（状态机）

```
account.html（单页，4 步，顶部步骤指示器）
┌─────────────────────────────────────────────────────────────┐
│ Step A  注册        email 输入 → tools/call vibe_register      │
│         （pending）→ 提示「验证码已发到邮箱」（60s 内防重发）      │
├─────────────────────────────────────────────────────────────┤
│ Step B  验证        email(只读) + 6 位验证码 → vibe_verify      │
│         成功 → 展示 api_key（仅显示一次 + 复制按钮 + 保存提示）   │
│         写入 sessionStorage → 进入 Step C                     │
│         （已注册用户可直接跳到 Step C 输入已有 api_key）         │
├─────────────────────────────────────────────────────────────┤
│ Step C  账户        api_key（新注册自动带入 / 老用户手动输入）    │
│         → vibe_balance（带 Authorization header）验证并展示    │
│         tier / credit_usd / 各工具配额余量                    │
├─────────────────────────────────────────────────────────────┤
│ Step D  支付        选档位 Starter/Pro/Welcome Credit          │
│         × 支付方式：                                          │
│          · Creem（海外）：POST /creem/checkout → {url}        │
│            → window.location.href = url → Creem 支付 →        │
│            webhook 自动置 tier → 跳 upgrade-success.html       │
│          · 微信（国内）：POST /api/pay/native → code_url       │
│            → qrcode.js 渲染二维码 → 微信扫码支付 →             │
│            轮询 GET /api/pay/orders/{id} → SUCCESS 提示        │
│         支付成功后自动回调 vibe_balance 刷新显示新 tier/credit  │
└─────────────────────────────────────────────────────────────┘
```

### 3.3 技术栈

- **纯静态 HTML + 原生 JS（ES6 modules 或单文件 IIFE）**，零构建、无 npm——与 site/ 现有静态站一致，部署即上线。
- **CDN 库**（唯一第三方依赖）：
  - qrcode.js（渲染 `weixin://wxpay...` code_url 为二维码图片）。
  - **注意**：微信支付面向国内用户，CDN（jsdelivr/unpkg）在国内可能不稳定 → **建议把 qrcode.min.js 下载放 `site/js/` 本地化**，零外部依赖最稳。
- 不引入 React/Vue/MUI：交互是「表单 + 按钮 + 二维码 + 状态提示」，原生 JS 足够，避免构建链与体积。

### 3.4 api_key 安全策略（页面层）

- **只存 sessionStorage**（关标签页/会话结束即清），**不落 localStorage / cookie / URL 查询参数 / 控制台日志**。
- 新注册成功后 api_key **一次性展示**，页面明示「请立即复制保存；关闭本页后需重新注册（当前业务不支持找回）」。
- 老用户每次输入 api_key 后也仅存 sessionStorage，页面提供「退出登录」= 清 sessionStorage。
- Creem 跳转传 key 用 **POST body**（不走 GET URL），且 account.html 加 `<meta name="referrer" content="no-referrer">`，防 key 经 Referrer 泄漏到第三方。
- 前端 console 一律不打完整 key（打前 8 位即可，与后端 mask_key 口径一致）。
- 防滥用：前端做轻量节流（发验证码按钮 60s 禁用、验证按钮 loading），**但真正的防滥用靠服务端已有机制**（vibe_verify 限速 10 次/60s、失败 5 次锁 15 分钟、Gmail 归一化防批量）。

---

## 4. 前端与后端交互契约

### 4.1 MCP JSON-RPC 客户端（`site/js/mcp-client.js`）

```
POST https://mcp.vibedollar.net/mcp
Headers: Content-Type: application/json
         Accept: application/json, text/event-stream
         Mcp-Session-Id: <若已有>

① initialize
   {"jsonrpc":"2.0","id":0,"method":"initialize",
    "params":{"protocolVersion":"2025-03-26","capabilities":{},
              "clientInfo":{"name":"vibedollar-web","version":"1.0"}}}
   → 记录响应头 Mcp-Session-Id（若有）

② tools/call（vibe_register / vibe_verify / vibe_balance）
   {"jsonrpc":"2.0","id":1,"method":"tools/call",
    "params":{"name":"vibe_register","arguments":{"email":"a@b.com"}}}
   → result.content[0].text = 工具 dict 的 JSON 字符串
   → 前端 JSON.parse 后取 {ok, api_key, ...}
   → isError=true 或 HTTP 非 2xx 视为调用失败

响应解析：Content-Type 含 text/event-stream 时按 SSE 分帧
（按 \n\n 切分，取 data: 行 JSON.parse）；否则整体 JSON.parse。
会话失效（-32001 session not found 等）：重建 initialize 后重试一次。
```

### 4.2 支付交互

| 动作 | 端点 | 请求 | 成功响应 | 前端动作 |
|---|---|---|---|---|
| Creem 下单 | `POST https://mcp.vibedollar.net/creem/checkout`（或 creem 实际公网路径） | `{plan, api_key, email?}` | `{ok:true, url}` | `window.location.href = url`（顶级跳转不受 CORS 限制） |
| 微信下单 | `POST https://pay.keyievolution.fun/api/pay/native` | `{api_key, email?, tier}` | `{ok, out_trade_no, code_url, amount_cents}` | qrcode.js 渲染 code_url |
| 微信轮询 | `GET https://pay.keyievolution.fun/api/pay/orders/{out_trade_no}` | — | `{ok, status, tier, paid_at, tier_applied, error}` | 每 3s 轮询，最多 5 分钟；`ok=true` 即成功；超时显示「支付可能已成功，请点刷新查询」 |

> 说明：Creem 公网路径以实际隧道规则为准（代码里 creem_payment 监听 127.0.0.1:8780，公网入口可能是 `mcp.vibedollar.net/creem/checkout` 或独立子域——**待明确事项 §8.2**）。

---

## 5. 文件列表

### 5.1 修改（后端，仅 CORS）

| 文件 | 改动 | 风险 |
|---|---|---|
| `mcp_server.py` | `__main__` 加 `--cors-origins`；http 模式下有该参数则走 `mcp.http_app(middleware=[CORSMiddleware])` + uvicorn 启动 | 低：无参数时行为不变 |
| `payment/app.py` | `app.add_middleware(CORSMiddleware, ...)` | 极低 |
| `creem_payment/app.py` | `app.add_middleware(CORSMiddleware, ...)` | 极低 |

### 5.2 新增（前端，静态站 site/）

| 文件 | 内容 |
|---|---|
| `site/account.html` | 自助流程单页：结构 + 样式（沿用现有暗色/紫色主题）+ 步骤容器 + 二维码容器 |
| `site/js/mcp-client.js` | MCP JSON-RPC over Streamable HTTP 客户端（initialize / tools/call / SSE+JSON 双解析 / session 重建） |
| `site/js/account.js` | 状态机：注册 → 验证 → api_key 展示/保存 → vibe_balance 账户视图 → 档位选择 → Creem/微信支付 → 支付结果刷新 |
| `site/js/qrcode.min.js` | qrcode.js 本地化（避免国内 CDN 不可达；也可用国内 CDN，实施时定） |
| `site/upgrade-success.html` | Creem 支付后落地页（服务端 success_url 已指向 `/upgrade-success`）：读 sessionStorage 显示「支付受理中」，引导回 account.html 刷新 |

### 5.3 修改（前端）

| 文件 | 改动 |
|---|---|
| `site/pricing.html` | 六个「Upgrade / 微信支付 / Pay」按钮统一改为 `account.html?plan=<starter|pro|welcome_credit>` 跳转；可保留说明文案 |
| `site/index.html` | 导航加 `Account` 入口（`/account.html`）（可选，建议加） |

### 5.4 文档

| 文件 | 内容 |
|---|---|
| `docs/vibedollar-web-selfservice-design.md` | 本文档 |
| `docs/sequence-diagram.mermaid` | 网页自助注册→支付全流程时序图 |
| `docs/class-diagram.mermaid` | 前端类/模块图 |

---

## 6. 任务分解（有序，5 个任务，硬性上限内）

### T01 项目基础设施 + 三处 CORS（P0）
- **源文件**：`mcp_server.py`（启动段改造 + `--cors-origins` 参数）、`payment/app.py`（add_middleware）、`creem_payment/app.py`（add_middleware）、`docs/vibedollar-web-selfservice-design.md`（部署说明：如何传参/重启/验证）
- **依赖**：无
- **验收**：三处 OPTIONS preflight 均返回 204 + `access-control-allow-origin: https://vibedollar.net`；`mcp_server.py` 不传 `--cors-origins` 时 agent 链路（MCP 客户端）行为与改造前一致。

### T02 前端骨架 + MCP 客户端 + 注册/验证流程（P0）
- **源文件**：`site/account.html`（结构 + 样式 + 步骤 A/B 容器）、`site/js/mcp-client.js`（JSON-RPC 客户端 + SSE 解析 + session 重建）、`site/js/account.js`（注册 → 验证 → api_key 一次性展示 + sessionStorage 保存 + 节流）
- **依赖**：T01
- **验收**：输入邮箱 → 收到验证码邮件 → 输码 → 页面显示 api_key 并可复制；已注册邮箱提示「already registered」；验证码错误提示「invalid or expired code」；60s 内不能重复发码。

### T03 支付模块（Creem + 微信二维码 + 轮询）（P0）
- **源文件**：`site/js/account.js`（扩展：档位选择 + Creem POST checkout 跳转 + 微信 native + qrcode.js 渲染 + 轮询）、`site/upgrade-success.html`（新增）、`site/pricing.html`（按钮改跳 account.html?plan=xxx）
- **依赖**：T02
- **验收**：Creem 路径点击后跳转 Creem checkout 且 URL 绑定 api_key（metadata）；微信路径生成二维码图片、扫码支付后轮询到 `ok=true` 并提示成功；支付成功后账户视图刷新。

### T04 账户视图 + 集成打磨（P1）
- **源文件**：`site/js/account.js`（vibe_balance 账户视图：tier/credit/quota 展示、支付成功后自动刷新、退出登录清 sessionStorage、轮询超时引导）、`site/account.html`（Step C 账户卡片渲染）、`site/upgrade-success.html`（读 sessionStorage 显示支付受理状态 + 引导回 account.html）
- **依赖**：T03
- **验收**：老用户输入 api_key 可看到 tier/credit/quota；支付成功后余额/档位即时更新；「退出登录」清空会话。

### T05 安全审计与端到端验收（P1）
- **源文件**：三处后端 CORS 文件复查、`site/js/account.js` / `site/js/mcp-client.js` 安全审查、验收清单文档（`docs/web-selfservice-acceptance.md` 或并入设计文档）
- **依赖**：T04
- **验收**：api_key 不落 localStorage / URL / 日志 / 控制台；CORS 白名单仅 vibedollar.net（生产）；OPTIONS preflight 三处全通过；**agent 链路回归**（MCP 客户端注册/验证/下单不受影响）；防滥用节流生效。

### 任务依赖图

```mermaid
graph LR
    T01[T01 基础设施+CORS] --> T02[T02 前端骨架+注册验证]
    T02 --> T03[T03 支付模块]
    T03 --> T04[T04 账户视图打磨]
    T04 --> T05[T05 安全审计验收]
```

---

## 7. 安全注意事项（汇总）

1. **api_key 红线**：仅 sessionStorage；一次性展示；复制按钮不落剪贴板之外任何持久化；Creem 传 key 用 POST body；页面 `<meta name="referrer" content="no-referrer">` 防 Referrer 泄漏。
2. **CORS 白名单**：生产仅 `https://vibedollar.net`，不用 `*`；开发源单独追加；`allow_credentials` 不开。
3. **不新增业务接口**：全部复用 vibe_register/vibe_verify/vibe_balance + creem checkout + pay native/orders；只加 CORS 配置。
4. **防滥用**：依赖服务端既有防护（验证码限速/锁定/Gmail 归一化）；前端节流只是体验层，不作为安全边界。
5. **公开页面保密**：account.html / js 不包含内部 API 地址、内部 token、方法细节、签名逻辑；只引用公网端点。
6. **日志脱敏**：前端 console 不打完整 key；后端日志已有 mask_key（前 12 位）——本次改动不得破坏。
7. **agent 链路零回归**：mcp_server 未传 `--cors-origins` 时启动路径与改造前完全相同。

---

## 8. 待明确事项

1. **VPS 上 fastmcp 版本**：需 ≥ 3.x（支持 `http_app(middleware=...)`）；若过旧需升级或改用 Cloudflare Worker 备选方案（§2.2 备选 B）。
2. **Creem 公网路径**：creem_payment 实际公网入口（`mcp.vibedollar.net/creem/checkout` 还是独立子域/路径）——account.js 里的端点常量需按真实隧道规则填。
3. **静态站部署方式**：site/ 如何发布到 vibedollar.net（VPS nginx / Cloudflare Pages / GitHub Pages）——决定 CORS 精确 origin（`https://vibedollar.net` 若部署在子域则要加子域）。
4. **qrcode.js 来源**：本地化 `site/js/qrcode.min.js` 还是国内 CDN（如 bootcdn/staticfile）——实施时定，倾向本地化。
5. **upgrade-success.html 是否已存在**：Creem success_url 配置为 `https://vibedollar.net/upgrade-success`（服务端已固定）——确认现有 404 还是已建页面；新建需与之一致。
6. **api_key 找回**：当前业务不支持找回（vibe_verify 只发一次 key）；页面文案需明示，避免用户误解。
7. **微信轮询上限**：建议 3s 间隔 × 最多 100 次（5 分钟），超时提示「支付可能已完成，点此重新查询」——确认可接受。
8. **index.html 是否加 Account 导航**（建议加，P2 可后置）。

---

## 附：实现要点备忘（给 Engineer）

- mcp_server.py 改造仅在 `__main__`，**不要动任何 @mcp.tool 函数**。
- mcp-client.js 的 SSE 解析要同时兼容「单 JSON 响应」与「SSE 分帧」两种 Content-Type。
- Creem 路径一律 POST；GET /creem/checkout 已下线（P1-10：api_key 禁入 URL，避免日志/历史泄漏）。
- 微信轮询判成功以响应 `ok===true` 为准（服务端已定义：SUCCESS && tier_applied && !error）。
- account.html 读取 `?plan=` 参数预选档位，无参数显示全部档位。
- 所有交互文案中英双语可接受（现有站英文为主，微信页中文）——沿用现有站风格，pricing 页是英文、微信区块是中文，account.html 建议英文为主 + 微信支付区块中文提示。

---

## 附2：部署与运维清单（Engineer 交付，供部署方执行）

### 1. 三处服务端重启 + CORS 参数

| 服务 | 重启命令（示意） | CORS 参数 |
|---|---|---|
| mcp_server.py（境外 VPS, 127.0.0.1:8769, cloudflared → mcp.vibedollar.net/mcp） | `python mcp_server.py --transport http --host 127.0.0.1 --port 8769 --cors-origins https://vibedollar.net` | `--cors-origins https://vibedollar.net`（逗号分隔可追加本地开发源）；**不传 = 行为与旧版完全一致**（agent 链路零回归） |
| payment/app.py（国内 VPS, 127.0.0.1:8100, nginx → pay.keyievolution.fun） | `uvicorn app:app --host 127.0.0.1 --port 8100`（无参数变化；CORS 已在代码内） | 无需参数，白名单固定 `https://vibedollar.net` |
| creem_payment/app.py（境外 VPS, 127.0.0.1:8780） | `uvicorn creem_payment.app:app --host 127.0.0.1 --port 8780 --workers 1`（无参数变化） | 无需参数，白名单固定 `https://vibedollar.net` |

前提：生产 VPS 的 fastmcp ≥ 3.x（本机 3.4.6 已验证 `http_app(middleware=[CORSMiddleware])`；VPS 版本过旧需升级）。

### 2. site/ 静态站部署

需部署到 vibedollar.net 根域（与 CORS 白名单 `https://vibedollar.net` 一致；若部署在子域需同步追加白名单）：
- 新增：`site/account.html`、`site/js/mcp-client.js`、`site/js/account.js`、`site/js/qrcode.min.js`、`site/upgrade-success.html`
- 修改：`site/pricing.html`（6 个支付按钮 → `account.html?plan=starter|pro|welcome_credit`）、`site/index.html`（导航加 Account 入口）
- **注意**：Creem success_url 已指向 `https://vibedollar.net/upgrade-success`（无 .html）。若 nginx 未配置 extensionless 解析，需加 `try_files $uri $uri.html =404;`（或等价 rewrite），否则支付成功后 404。

### 3. 部署后验证

1. `curl -i -X OPTIONS https://mcp.vibedollar.net/mcp -H "Origin: https://vibedollar.net" -H "Access-Control-Request-Method: POST"` → 200 + `access-control-allow-origin: https://vibedollar.net`
2. `curl -i -X OPTIONS https://pay.keyievolution.fun/api/pay/native -H "Origin: https://vibedollar.net"` → 200 + ACAO
3. `curl -i -X OPTIONS https://mcp.vibedollar.net/creem/checkout -H "Origin: https://vibedollar.net"` → 200 + ACAO
4. 浏览器打开 `https://vibedollar.net/account.html?plan=starter`：注册 → 收码 → 验证 → 看到 api_key → 选档位 → Creem/微信支付
5. agent 链路回归：MCP 客户端（官方 SDK）连 mcp.vibedollar.net 注册/验证/下单不受影响（mcp_server 未传 `--cors-origins` 时路径不变；传了也只是加了 CORS 响应头）
6. 恶意源验证：`Origin: https://evil.example` 的 preflight 不返回 ACAO

### 4. 已知说明（Engineer 实测）

- Starlette `CORSMiddleware` 的 OPTIONS preflight 返回 **200**（非设计文档初稿假设的 204）；浏览器接受任意 2xx preflight，关键契约是 `access-control-allow-origin` 存在且正确。
- **恶意 Origin preflight 行为（T05 实测）**：Origin 不在白名单时 Starlette 返回 **400 空体**，**不返回 `access-control-allow-origin`**——浏览器因缺少 ACAO 拒绝跨域读取，这是核心安全契约。实现细节上响应仍可能带 `access-control-allow-methods` / `access-control-allow-headers` / `access-control-max-age` 头，但缺少 ACAO 时这些头不被浏览器采用，**无安全影响**。部署验证第 6 条断言应以「无 ACAO 头」为准，而非「无任何 access-control-* 头」。
- fastmcp 3.4.6 默认 `http_host_origin_protection=False`，`http_app()` 不插入 Host/Origin 守卫，`middleware=[CORSMiddleware]` 为唯一中间件；不传 `--cors-origins` 时仍走 `mcp.run(transport="http")` 原路径。
- 微信轮询判成功以 `ok===true` 为准（服务端语义：SUCCESS && tier_applied && !error）。
- MCP 响应为 `text/event-stream`（`event: message\r\ndata: {...}\r\n\r\n`），前端 mcp-client.js 已双解析；JSON-only Accept 会被服务端拒绝（-32600），客户端必须同时接受两种格式。

### 5. T05 安全审计记录（Engineer 交付）

| 项 | 结论 |
|---|---|
| 三处 CORS | 白名单精确 `https://vibedollar.net`、`allow_credentials=False`、无 `*`；`mcp_server.py` 不传 `--cors-origins` 走原启动路径（agent 链路零回归）。恶意 Origin preflight 400 且无 ACAO（见上）。 |
| 前端 api_key | 仅 sessionStorage；无 localStorage/URL/console 泄漏；页面 `no-referrer`；Creem 传 key 走 POST body；完整 key 默认掩码、仅主动点击 Show 展开（T04 新增）。 |
| XSS | 所有动态 innerHTML 插值均经 `escHtml`；用户可控文本一律 `textContent`。 |
| qrcode.min.js | 原为官方 jsdelivr `qrcodejs@1.0.0` 的逐字副本（MD5 `517b55d3688ce9ef1085a3d9632bcb97`）。**2026-09-11 已本地改造**以配合 `style-src 'self'`：表格渲染分支改为 `class="vibe-qr"` + 单元格 `d/l`，动态尺寸/明暗色改用容器 CSS 变量（CSSOM 注入）。**MD5 已与上游不同**，将来升级该库需重新打此补丁 —— 见 `docs/security-headers-hsts-csp-20260911.md` §10。 |
| 无注入 | account.js / mcp-client.js 无 eval / new Function / document.write / 内联脚本注入。 |
| **风险 R1（不改）** | `vibe_register` 无服务端频控：对任意**未注册**邮箱可反复调用 → 验证码/邮件轰炸。前端 60s 冷却仅约束 UI，恶意者可绕过。建议（后续独立处理）：服务端加 per-email 发送冷却（如 60s/次、10min≤3 次）+ IP 维度限速；Gmail 归一化已防批量别名。**按约束未改业务逻辑。** |
| 风险 R2（低） | `allow_headers=["*"]` 与 `allow_credentials=False` 组合无凭据风险（CORS 不阻止请求发送，只限制读取），保留。 |
| 测试 | `tests/test_cors_web_selfservice.py`（17 项：三处 CORS 恶意 origin + 源码断言 + 前端静态断言）、`scripts/test_security.js`（30 项静态断言）、`scripts/test_account_flow.js`（扩至 42 项含 key 切换/升级引导/支付成功引导）。全量 pytest 531 passed, 3 skipped（=514 基线 + 17 新增）。 |

