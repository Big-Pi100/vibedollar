# Cloudflare 隧道新增规则: mcp.vibedollar.net/creem/* → 127.0.0.1:8780

> 目标: 让 Creem.io webhook 能直达境外 VPS 本机 8780 端口的 creem_payment 服务。
> 前提: 境外 VPS 上 `~/.cloudflared/config.yml` 已存在 mcp.vibedollar.net 隧道
>       (internal/* → 127.0.0.1:8771 为既有规则, 本次不动)。

---

## 1. 查看当前隧道配置

```bash
cat ~/.cloudflared/config.yml
```

应看到类似:

```yaml
tunnel: <TUNNEL_ID>
credentials-file: /home/ubuntu/.cloudflared/<TUNNEL_ID>.json
ingress:
  - hostname: mcp.vibedollar.net
    service: http://127.0.0.1:8771        # internal_api (既有, 不动)
  - service: http_status:404               # 兜底
```

> 若当前 `mcp.vibedollar.net` 整域名都指向 8771 (无 hostname 区分), 需要先改成
> 按路径区分: `mcp.vibedollar.net/internal/*` → 8771, `mcp.vibedollar.net/creem/*` → 8780。

## 2. 新增 /creem/* 规则 (放在兜底之前)

```yaml
ingress:
  - hostname: mcp.vibedollar.net
    path: /internal/*
    service: http://127.0.0.1:8771
  - hostname: mcp.vibedollar.net
    path: /creem/*
    service: http://127.0.0.1:8780
  - hostname: mcp.vibedollar.net
    service: http://127.0.0.1:8771          # 其余路径仍走 internal_api
  - service: http_status:404
```

> 注意: cloudflared 的 ingress 匹配是**从上到下第一条命中**。`/internal/*` 在前、
> `/creem/*` 其次、最后是默认规则, 保证两个服务都可达。
> 若只想 `/creem/webhook` 暴露而 `/creem/checkout` 不暴露, 把 path 收紧为 `/creem/webhook`。

## 3. 校验配置并重载隧道

```bash
cloudflared tunnel --config ~/.cloudflared/config.yml ingress validate
sudo systemctl restart cloudflared        # 或按你的隧道服务名: cloudflared@<tunnel>
```

## 4. 验证连通

```bash
# 本机服务先确认在跑
curl -s http://127.0.0.1:8780/healthz          # → {"ok":true}
# 公网验证 (curl 走隧道)
curl -s https://mcp.vibedollar.net/creem/healthz
curl -s -X POST https://mcp.vibedollar.net/creem/webhook -d '{}'   # 期望 401 (验签失败), 说明隧道通
```

## 5. Bot Fight Mode 处理 (Creem 特有, 必须)

**背景**: Creem 无 IP 白名单可加; Cloudflare 的 Bot Fight Mode / 托管规则会拦截
Creem 服务器的自动流量 (webhook), 导致事件被拦在边缘, 退避重试也收不到。
架构 §2.4 决策 8: 二选一。

### 方案 A (推荐): 为 /creem/webhook 配置 WAF skip rule

1. Cloudflare Dashboard → 选择 `mcp.vibedollar.net` 所在 zone → **Security → WAF → Custom rules**;
2. 新建规则:
   - 名称: `skip-botfight-for-creem-webhook`
   - If: `(http.request.uri.path contains "/creem/webhook")`
   - Then: **Skip** → 勾选 `Managed Rules` (或按需勾选 Bot Fight Mode 所属的托管规则集);
3. Save。只对 webhook 路径放行, checkout 等其余路径不受影响。

### 方案 B: 关闭该 hostname 的 Bot Fight Mode

1. Dashboard → Security → Bots → Configure Bot Fight Mode;
2. 关闭 (或排除 `mcp.vibedollar.net`)。影响面更大, 不推荐。

### 验证

用真实 Creem webhook 事件测试: Dashboard → Developers → Webhook → 发送测试事件,
确认能收到 200 (可在 creem_payment 日志看到 `{"event": ...}` / `tier_set`)。
若仍被拦, 检查 **Security → Events** 中是否有被 Challenge/Block 的 /creem/webhook 请求。

## 6. Creem Dashboard Webhook 配置 (与隧道配合)

- Webhook URL: `https://mcp.vibedollar.net/creem/webhook`
- 事件订阅 (13 类全订):
  `checkout.completed, subscription.active, subscription.paid, subscription.canceled,
   subscription.scheduled_cancel, subscription.past_due, subscription.unpaid,
   subscription.expired, subscription.update, subscription.trialing, subscription.paused,
   refund.created, dispute.created`
- Secret: Dashboard → Developers → Webhook 获取 → 写入 `.env` 的 `CREEM_WEBHOOK_SECRET`
- 未处理事件: 服务端记录 `unhandled` 并回 200 (防重试风暴), 不会报错。
