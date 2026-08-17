# vibedollar 支付网关 T05 联调上线 Runbook

> 版本：v1.0（2026-08-10）
> 状态：进行中 — 国内网关已通，境外 internal_api 待 fail2ban 解封后执行
> 关联：`docs/vibedollar-payment-gateway-design.md`（架构）、`payment/`（网关代码）

---

## 0. 当前进度快照（2026-08-10 15:07）

| 项 | 状态 |
|----|------|
| 国内 VPS（111.230.197.4） | ✅ Ubuntu 24.04 / nginx 1.24 / Python 3.12 venv |
| 支付网关代码 + 证书 + .env | ✅ /opt/vibedollar-pay/ 部署完成，healthz 200 |
| TLS 证书（Let's Encrypt） | ✅ pay.keyievolution.fun，2026-11-08 到期，自动续期 |
| 域名 DNS（灰云朵） | ✅ pay.keyievolution.fun → 111.230.197.4 |
| 腾讯云安全组 | ✅ 80/443 已放通 |
| 真实微信 API 下单 | ✅ 返回 code_url（time_expire RFC3339 已修复）|
| 境外 internal_api | ⏸ /tmp 已传文件，fail2ban 封禁中（约 19:00 解封）|
| 微信商户平台 notify_url | ⏸ 待配置 |
| ¥0.01 全链路实测 | ⏸ 未做 |

---

## 1. 境外 internal_api 部署（fail2ban 解封后执行）

> ⚠️ 境外 SSH（43.160.214.151）当前被 fail2ban 封禁（SSH 连续操作触发），约 19:00 自动解封。
> **解封后第一次连接前等 5 分钟**，避免再次触发。连接用 `ssh vibedollar`（SSH config 别名）。

### 1.1 前置确认

```bash
ssh vibedollar "ls -la /tmp/internal_api.py /tmp/internal_api.service"   # 应看到 186 行 / 28 行
```

> 若文件丢失（被清 /tmp），从本地重传：
> ```bash
> cat "e:/WorkBuddy/2026-07-22-12-51-59/internal_api.py" | ssh vibedollar "cat > /tmp/internal_api.py"
> cat "e:/WorkBuddy/2026-07-22-12-51-59/deploy/internal_api.service" | ssh vibedollar "cat > /tmp/internal_api.service"
> ```

### 1.2 安装依赖 + 放置文件

```bash
ssh vibedollar "
  # 1. 放置代码
  sudo cp /tmp/internal_api.py /opt/vibedollar/internal_api.py
  sudo chown ubuntu:ubuntu /opt/vibedollar/internal_api.py

  # 2. 创建 .env（token 与国内网关一致，值已记录在本地记忆，这里用占位符）
  #    VIBEDOLLAR_INTERNAL_TOKEN=<与国内 /opt/vibedollar-pay/.env 相同>
  echo 'VIBEDOLLAR_INTERNAL_TOKEN=<TOKEN>' | sudo tee /opt/vibedollar/.env >/dev/null
  sudo chown ubuntu:ubuntu /opt/vibedollar/.env && sudo chmod 600 /opt/vibedollar/.env

  # 3. 安装 fastapi/uvicorn（首次）
  /opt/vibedollar/venv/bin/pip install -q fastapi uvicorn

  # 4. 验证导入
  /opt/vibedollar/venv/bin/python -c 'import fastapi, uvicorn; print(\"OK\", fastapi.__version__)'
"
```

### 1.3 配置 systemd

```bash
ssh vibedollar "
  # 适配实际环境：User=ubuntu、venv 无点前缀、DB 在 data/mcp_store.db
  sudo cp /tmp/internal_api.service /etc/systemd/system/internal_api.service
  sudo sed -i 's/User=vibedollar/User=ubuntu/; s/Group=vibedollar/Group=ubuntu/' /etc/systemd/system/internal_api.service
  sudo systemctl daemon-reload
  sudo systemctl enable --now internal_api
  sleep 2
  sudo systemctl status internal_api | grep Active
"
```

### 1.4 本地验证 internal_api

```bash
ssh vibedollar "
  # healthz（internal_api 是否有？若无则跳过，直接测 set_tier）
  curl -s http://127.0.0.1:8771/healthz
  # 错误 token → 401
  curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8771/internal/set_tier -H 'X-Internal-Token: wrong' -d '{\"api_key\":\"x\",\"tier\":\"starter\"}'
  # 正确 token + 无效 key → 404（预期）
  curl -s -w '\n%{http_code}\n' -X POST http://127.0.0.1:8771/internal/set_tier -H \"X-Internal-Token: <TOKEN>\" -d '{\"api_key\":\"vibedollar_test123\",\"tier\":\"starter\"}'
"
```

---

## 2. Cloudflare 隧道规则（面板操作）

> 隧道是 remote-managed（`cloudflared tunnel run vibedollar-mcp`），配置在 Cloudflare 面板。

1. 登录 [Cloudflare Dash](https://dash.cloudflare.com) → Zero Trust → Networks → Tunnels → `vibedollar-mcp`
2. **Public Hostname → Add a public hostname**
3. 配置：

| 字段 | 值 |
|------|-----|
| Subdomain | `mcp` |
| Domain | `vibedollar.net` |
| Path | `internal`（注意：填到 path 后 URL 为 mcp.vibedollar.net/internal/*）|
| Service | `http://127.0.0.1:8771` |

4. 保存后等待 30s 生效

> 验证：从公网访问
> ```bash
> curl -s -o /dev/null -w '%{http_code}\n' -X POST https://mcp.vibedollar.net/internal/set_tier -H 'X-Internal-Token: wrong' -d '{"api_key":"x","tier":"starter"}'
> # 期望 401（隧道通、token 校验生效）
> ```

---

## 3. 微信商户平台 notify_url 配置（面板操作）

1. 登录 [微信支付商户平台](https://pay.weixin.qq.com) → 产品中心 → Native 支付 → 开发配置
2. **支付回调通知**：填 `https://pay.keyievolution.fun/api/pay/notify`
3. 保存（可能需要 1-2 分钟生效）

> 注意：notify_url 必须是已备案域名 + https（pay.keyievolution.fun 满足：粤ICP备2026061557号-1）

---

## 4. ¥0.01 全链路实测（最终验证）

### 4.1 准备真实 api_key

```bash
# 在境外主服务注册一个测试 key（或用已有真实 key）
# 方式：调 MCP vibe_register，或直接查 mcp_store.db
ssh vibedollar "
  /opt/vibedollar/venv/bin/python -c \"
import sqlite3
db = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
print(db.execute('SELECT api_key, tier FROM api_keys LIMIT 5').fetchall())
\"
"
```

### 4.2 下单（真实金额，用户确认不退）

```bash
# 用真实 api_key 下单 starter（¥280.8 进自己商户号，测试后无需退款）
# 注：金额由 tier 决定（starter=28080分），无自定义金额参数；¥0.01 小额实测已排除
curl -s -X POST https://pay.keyievolution.fun/api/pay/native \
  -H "Content-Type: application/json" \
  -d '{"api_key":"<真实KEY>","email":"<邮箱>","tier":"starter"}'
# → {"ok":true,"out_trade_no":"VD...","code_url":"weixin://wxpay/bizpayurl?pr=...","amount_cents":28080}
```

### 4.3 扫码支付

- 用微信扫码 code_url 对应二维码（可用 `qrencode` 或在线工具把 `weixin://wxpay/bizpayurl?pr=...` 转二维码）
- 完成支付

### 4.4 验证回调 + 置 tier

```bash
# 等 5-10s（微信回调有延迟）
# 1. 查国内网关订单状态
curl -s https://pay.keyievolution.fun/api/pay/orders/VD... 
# → {"ok":true,"status":"SUCCESS","tier":"starter",...}

# 2. 查境外 mcp_store.db 的 tier 是否更新
ssh vibedollar "
  /opt/vibedollar/venv/bin/python -c \"
import sqlite3
db = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
print(db.execute('SELECT api_key, tier FROM api_keys WHERE api_key=?', ('<真实KEY>',)).fetchall())
print(db.execute('SELECT api_key, tier, status, provider FROM subscriptions').fetchall())
\"
"

# 3. 用 MCP 客户端调 vibe_balance 确认新 tier
# → {"tier":"starter","quota":{"vibe_reddit":{"limit":500,...}}}
```

### 4.5 测试后清理

- **用户确认：不退**（¥280.8 进自己商户号，真实首单验证记录）
- 该订单同时作为首个真实订阅记录保留

---

## 5. 对账脚本（上线后每日）

```bash
# 国内网关订单表 vs 境外 subscriptions 表
# 国内: /opt/vibedollar-pay/payment/payments.db orders(status=SUCCESS)
# 境外: /opt/vibedollar/data/mcp_store.db subscriptions(provider='wechat')
# 校验: 每个 SUCCESS 订单都有对应 subscription 记录，金额一致
```

---

## 6. 回滚方案

| 场景 | 操作 |
|------|------|
| internal_api 异常 | `sudo systemctl stop internal_api`（不影响 mcp_server）|
| 网关异常 | `sudo systemctl stop vibedollar-pay`；微信回调 500 → 微信自动重试 |
| 隧道规则误配 | Cloudflare 面板删除该 Public Hostname |
| 证书问题 | `sudo certbot renew` 或 `sudo certbot --nginx` 重新签发 |

---

## 7. 遗留风险清单

| # | 风险 | 等级 | 处理 |
|---|------|------|------|
| 1 | 真实微信回调 nonce 格式（代码按 12 字节处理，与 CoEvo 参考一致）| P2 | 4.4 实测确认 |
| 2 | currency 未核对（只核对 total 金额）| P3 | 后续迭代 |
| 3 | 轮询兜底空 transaction_id 影响对账 | P2 | 联调前源码加防护 |
| 4 | 邮箱未绑定 certbot 账号（无续期提醒）| P3 | 后续补 --email |
| 5 | fail2ban 封禁期间无法远程 | P2 | 等解封；已记录教训：境外 SSH 单次会话内少连 |
