# vibedollar Creem 支付服务 Runbook（运维手册）

> 版本：v1.0 ｜ 角色：运维 ｜ 关联：`docs/vibedollar-creem-payment-design.md`（架构）、`creem_payment/deploy/cloudflared-add-rule.md`（隧道/WAF 步骤）
> 范围：境外新加坡 VPS 上 Creem 支付服务的日常运维、上线联调、异常处置。

---

## 1. 服务拓扑

```
海外用户 → vibedollar.net 落地页 "Subscribe"
             │ POST mcp.vibedollar.net/creem/checkout   (P1-10: GET 直链已下线)
             ▼
新加坡 VPS (43.160.214.151)
  creem_payment  (FastAPI, 127.0.0.1:8780, systemd: vibedollar-creem)
     ├── POST /creem/webhook ← Creem.io (Cloudflare 隧道 mcp.vibedollar.net/creem/*)
     ├── POST /creem/checkout → Creem Checkout API (api.creem.io/v1) → {ok, url}
     └── 调本机 internal_api (127.0.0.1:8771, X-Internal-Token, provider='creem')
  internal_api    (FastAPI, 127.0.0.1:8771, systemd: internal_api)
  mcp_store.db    (data/mcp_store.db — api_keys / subscriptions 唯一事实源)
  creem_events.db (creem_payment/creem_events.db — webhook 事件流水)
```

## 2. 上线联调清单（等 Creem test key）

| # | 步骤 | 命令 / 位置 | 完成 |
|---|------|------------|------|
| 1 | 部署服务 | `sudo bash scripts/deploy_creem.sh` | ☐ |
| 2 | 配置隧道规则 `/creem/*` → 127.0.0.1:8780 | `~/.cloudflared/config.yml` + 重载 cloudflared | ☐ |
| 3 | Cloudflare WAF skip rule（Bot Fight Mode） | Dashboard → Security → WAF → Custom rules → `/creem/webhook` Skip | ☐ |
| 4 | Creem Dashboard 配 Webhook | URL=`https://mcp.vibedollar.net/creem/webhook`，13 类事件全订，Secret 填 `CREEM_WEBHOOK_SECRET` | ☐ |
| 5 | Creem 创建 Starter/Pro 测试 product（variant id） | Dashboard → Products → 记入 `.env` 的 `CREEM_VARIANT_STARTER_ID/PRO_ID` | ☐ |
| 6 | Test Mode 冒烟 | `scripts/e2e_creem_smoke.py --api-key <测试key> --plan pro` | ☐ |
| 7 | 真实测试支付 | Test Mode 下单 → 确认 webhook 200 + `api_keys.tier` 生效 | ☐ |
| 8 | 取消/过期联调 | Creem 门户取消 → 确认 `subscriptions.status='cancelled'`；等 period_end 到期 → reconcile 置 free | ☐ |
| 9 | 切 live | 换 `creem_` 前缀 key/secret；清空测试订阅（`DELETE FROM subscriptions WHERE provider='creem'` 中的测试数据） | ☐ |

## 3. 日常运维

### 3.1 服务状态
```bash
systemctl status vibedollar-creem          # 服务状态
journalctl -u vibedollar-creem -f          # 实时日志
curl -s http://127.0.0.1:8780/healthz      # 本机探活
curl -s https://mcp.vibedollar.net/creem/healthz   # 公网探活（走隧道）
```

### 3.2 每日对账 / 过期降级
```bash
# cron: 0 3 * * * cd /opt/vibedollar && .venv/bin/python scripts/reconcile_creem.py >> /var/log/reconcile_creem.log 2>&1
.venv/bin/python scripts/reconcile_creem.py --dry-run      # 先看报告
.venv/bin/python scripts/reconcile_creem.py                # 实际执行
```
对账语义：`provider='creem'` 且 `period_end < now` 且状态 ∈ {active, cancelled, past_due, unpaid} → `api_keys.tier='free'` + `subscriptions.status='expired'`。

### 3.3 事件流水排查
```bash
sqlite3 creem_payment/creem_events.db "SELECT id,event_id,event_name,summary,provider_sub_id,created_at FROM creem_webhook_events ORDER BY id DESC LIMIT 20;"
```
`summary` 取值：`tier_set` / `marked_cancelled` / `marked_past_due` / `marked_unpaid` / `marked_expired` / `marked_paused` / `recorded` / `refund_recorded` / `dispute_recorded` / `api_key_not_found` / `invalid_metadata` / `invalid_plan` / `missing_sub_id` / `set_tier_failed` / `unhandled` / `pending`（置 tier 失败待重试）。

## 4. 告警关键词（日志检索）

| 关键词 | 含义 | 处置 |
|--------|------|------|
| `验签失败` | webhook 签名不匹配 | 检查 `CREEM_WEBHOOK_SECRET` 是否与 Creem Dashboard 一致；攻击探测可忽略（401 不落库） |
| `api_key not found` | metadata 关联的 api_key 不存在 | 人工核查订单，确认是否退款（与微信网关同策略） |
| `置tier失败` | internal_api 400/401（契约/配置） | 检查 internal token / tier 白名单 |
| `退款事件` / `拒付事件` | MoR 已处理退款 / 拒付 | 人工核查（拒付告警级别最高，立即介入） |
| `扣款失败` | past_due / unpaid | 观察补扣；`subscription.paid` 会翻回 active |
| `tier 降级` | reconcile 已置 free | 正常到期降级，核对是否应续费 |

## 5. 提现合规（MoR，Creem 侧操作）

- **支付宝 CNY 提现**：单次 ≤ 5 万元人民币；由 Creem Dashboard → Payouts 发起。
- **加密提现**：USDC via Polygon，费率 2%。
- 提现额度限制与对公/对私要求以 Creem 后台实际展示为准；大额提现建议拆批。
- 每月核对 Creem 后台销售额 vs 本地 `subscriptions.provider='creem'` 新增数。

## 6. 常见问题

| 现象 | 原因 | 处置 |
|------|------|------|
| webhook 一直收不到 | Cloudflare Bot Fight Mode 拦截 | 按 cloudflared-add-rule.md 方案 A 配 skip rule；检查 Security → Events |
| webhook 收到但 401 | secret 不一致 | 重新复制 Creem Dashboard 的 Secret 到 `.env`，`systemctl restart vibedollar-creem` |
| checkout 创建失败 401 | `CREEM_API_KEY` 无效（test/live 前缀混用） | Test Mode 用 `creem_test_` key；live 用 `creem_` key |
| 事件 summary=pending | 置 tier 瞬时失败 | Creem 会按 30s→1m→5m→1h 重试；`journalctl` 查 `置tier失败` |
| 用户已付款但 tier 未变 | metadata 缺失 / api_key 不存在 / 双事件竞争 | 查 events.db summary → `api_key_not_found` 走人工核查；`invalid_metadata` 查 checkout 创建端 |

## 7. 安全红线

- `CREEM_API_KEY` / `CREEM_WEBHOOK_SECRET` 只进 `/opt/vibedollar/creem_payment/.env`（权限 600）。
- 日志中 api_key 只记前 12 位；`GET /creem/checkout` 已下线（api_key 禁入 URL），
  uvicorn access log 配 query string 脱敏 filter（兜底防任何 query 落日志）。
- 隧道只暴露 `/creem/*` → 127.0.0.1:8780；不新增公网端口。
- 切 live 前务必清空测试订阅数据，避免测试订阅污染正式配额。
