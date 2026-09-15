# vibedollar 生产环境巡检报告 (review-ops)

- 巡检时间: 2026-08-13 15:45 CST (UTC+8)
- 巡检方式: SSH 只读巡检 + 公网 curl 验证; **未修改任何生产配置/数据**
- 巡检对象:
  - 境外 VPS (ssh vibedollar, VM-4-4-ubuntu): mcp-server(8769) / vibedollar-creem(8780) / internal_api(8771) / cloudflared / nginx / mcp_store.db
  - 国内 VPS (ubuntu@111.230.197.4): vibedollar-pay(8100) / mailproxy(8200) / nginx / payments.db
  - 公网: vibedollar.net / mcp.vibedollar.net / pay.keyievolution.fun

---

## 总体结论

**服务整体健康、数据基本一致、代码与本地仓库完全同步；但存在 1 个 P1 级"定时炸弹"(内部 token 三处不一致)、1 个 P1 级生产配置违规(PAY_TEST_TOKEN 非空)、1 个 P1 级计费记账 bug(超额扣费双重记账)。建议尽快由主理人决策处理，其余为 P2 运维/合规项。**

- 服务健康: ✅ 全部 active + enabled(除 vibedollar-pay 未 enable), 0 重启循环, 资源占用低
- 数据一致性: ⚠️ 订单↔入账一致; 余额对账存在可解释的审计缺口(见 P1-3/P2-9)
- 配置正确性: ⚠️ 内部 token 不一致 + PAY_TEST_TOKEN 非空(见 P1-1/P1-2)
- 安全: ⚠️ .env/证书权限 600 ✅; 日志含完整 API key(P2-8); SSH 公网暴露且存在爆破尝试(P2-12)
- 部署一致性: ⚠️ 代码哈希 100% 一致; 站点部分文件滞后 + legal 页缺失 + nginx 配置漂移(P2-4/5/7)

---

## 一、服务健康

| 项 | 状态 | 证据 |
|---|---|---|
| 境外 mcp-server (8769) | ✅ active+enabled, NRestarts=0 | 15:35 启动; RSS 85MB, CPU 0.5% |
| 境外 vibedollar-creem (8780) | ✅ active+enabled, NRestarts=0 | 14:00 启动; RSS 60MB, CPU 0.1% |
| 境外 internal_api (8771) | ✅ active+enabled, NRestarts=0 | 8-12 23:03 启动; RSS 52MB |
| cloudflared 隧道 | ✅ active+enabled | 8-13 11:27:35 起运行; 路由: /internal→8771, /creem→8780, /pay→8780, 默认→8769, 其余 404 |
| 境外 nginx | ✅ active, `nginx -t` OK | sites-enabled/vibedollar 生效 |
| 国内 vibedollar-pay (8100) | ✅ active, NRestarts=0 — ⚠️ **is-enabled=disabled** | 13:49 启动; **重启后不会自启 (P2-6)** |
| 国内 mailproxy (8200) | ✅ active+enabled, NRestarts=0 | 8-11 21:48 启动 |
| 国内 nginx | ✅ active, `nginx -t` OK, certbot.timer active | 证书有效期至 2026-11-08 |

资源: 两机磁盘均 16% 使用 (40G/6G), 负载 0.00, 内存充足 (境外 1967MB/国内 961MB)。端口暴露: 服务均只监听 127.0.0.1; 公网仅 22/80/443, 暴露面合理。

日志异常 (24h):
- 境外 mcp-server: 无 error/500; 有若干 400/405/406 (客户端 MCP 握手不规范, 非服务故障)
- 境外 creem: 8-12 曾有 `checkout 创建失败 plan=pro http 400` (当时 Pro variant 配置问题) 与 5 次 exit-code 重启; **8-13 14:00 重启后无 ALERT/error**, 已恢复
- cloudflared: 8-13 11:27 曾 2 次 YAML 解析失败退出, 11:27:35 起正常; 另有 ICMP proxy 因 GID 未在 ping_group_range 禁用 (WRN, 不影响 HTTP 隧道)
- 国内 pay/mailproxy/nginx: 24h 无 error

## 二、数据一致性

### 2.1 境外 mcp_store.db (18 个 api_keys)
- api_keys: 18 个 (16 free active + 1 starter active + 1 disabled)
- credit_logs: 2 条, 均为 welcome_credit $1.00 (provider=wechat) → 与国内 2 笔 SUCCESS welcome 订单一一对应 ✅
- usage_log: 46 条, 合计 $3.486; vibe_reddit 29 条 / knowledge 9 / cases 8
- subscriptions: 1 条 active starter (wechat, $39/mo, period_end=2026-09-11) ↔ api_keys 中 starter tier 1 个 ✅; 与国内 SUCCESS starter 订单 (8-11 支付, +30 天=9-11) 吻合 ✅

### 2.2 国内 payments.db (14 笔订单)
- 3 SUCCESS: 1 starter ¥0.01 (deploy-verify2, tier_applied=1) + 2 welcome_credit ¥0.01 → 对应 subscriptions 1 条 + credit_logs 2 条 ✅ **全部正确入账**
- 11 NOTPAY: starter 2 + welcome 6 + topup 3 (¥36×2 + ¥0.01×1... 实测 topup 2 笔 ¥36 未付) → 均未入账 ✅
- 订单↔入账匹配无缺漏。

### 2.3 余额对账 (api_keys.credit_usd vs credit_logs - usage_log)
- **15/18 个 key 显示 diff≠0**, 逐项归因后**均为可解释, 非真实余额错误**:
  - 13 个 v1.3 前注册 key: 初始 $1 免费额度发放时 credit_logs 表尚不存在, 未回填 → 恒差 $1 (审计缺口, P2-9)
  - mr.bigpi100: 差 $2.502 = $1 (未回填免费额度) + $1.5 (usage_log 双重记账, P1-3); 其真实钱包余额 0.5 = 1.0+1.0-1.502 ✅ 正确
- 结论: **钱包余额本身正确; 对账失真源于 (a) 免费额度未入流水 (b) 超额扣费双重记账。**

## 三、配置正确性

### 3.1 .env 完整性 ✅
- 境外 /opt/vibedollar/.env (权限 600): SMTP_HOST/PORT/USER/PASS、MAIL_FROM、MAIL_PROXY_URL、MAIL_PROXY_TOKEN、VIBEDOLLAR_INTERNAL_TOKEN 全部存在
- 境外 creem_payment/.env (权限 600): CREEM_API_BASE/API_KEY、CREEM_VARIANT_STARTER/PRO/TOPUP/WELCOME_CREDIT_ID、CREEM_WEBHOOK_SECRET、VIBEDOLLAR_INTERNAL_BASE_URL/TOKEN、WECHAT_PAY_BASE_URL(https://pay.keyievolution.fun) 全部存在
- 国内 /opt/vibedollar-pay/.env (权限 600): WECHAT_MCH_ID/APP_ID/API_V3_KEY/CERT_SERIAL/PUB_KEY_ID/证书路径、WECHAT_NOTIFY_URL(https://pay.keyievolution.fun/api/pay/notify) ✅、VIBEDOLLAR_INTERNAL_*; 证书文件 600 存在 ✅
- 国内 mailproxy/.env (权限 600): SMTP_* + MAIL_PROXY_TOKEN ✅; 与境外 SMTP_HOST/PORT/USER md5 完全一致, MAIL_PROXY_TOKEN md5 完全一致 ✅

### 3.2 凭据一致性
- MAIL_PROXY_TOKEN: 境外 ↔ 国内 mailproxy md5 一致 ✅
- VIBEDOLLAR_INTERNAL_TOKEN: 三处 **md5 各不相同** ❌ (见 P1-1)
- PAY_TEST_TOKEN: **生产非空 (32 字符)** ❌ (见 P1-2)

## 四、安全

- .env 权限: 三处均 600 ✅; 微信证书 600 ✅
- 日志脱敏: 国内日志 0 泄露; **境外 journalctl 7 条含完整 api_key** (GET /creem/checkout?api_key=... 被 uvicorn access log 记录) — P2-8
- 公网暴露面: 仅 22/80/443; 业务端口全 127.0.0.1 ✅
- SSH: 境外日志可见大量 `password hash unknown` / `kex_exchange_identification: Connection reset` (公网 22 爆破/探测迹象) — P2-12 建议
- 隧道路由: /internal/* 未加额外鉴权以外的保护, 但 internal_api 本身校验 X-Internal-Token ✅

## 五、部署一致性

- 代码哈希 100% 一致: mcp_server.py / internal_api.py / mailer.py / creem_payment 全部 10 文件 / payment 6 文件 / mailproxy.py, 与本地仓库 md5 全同 ✅
- 站点: pricing.html / account.html / upgrade-success.html 已同步 (15:42) ✅; **index.html / llms.txt / robots.txt / sitemap.xml 仍为 11:31 版 (本地 15:33) ❌ P2-7**
- nginx 配置: 境外/国内部署版与仓库文件 hash 均不一致 (部署版含 `try_files $uri.html`、`/api/mail/` 反代等仓库未收录内容) ❌ P2-5

---

## 问题清单

### P1-1 (严重) VIBEDOLLAR_INTERNAL_TOKEN 三处不一致 → 支付入账链路将 401 失败
- **证据**: md5 境外 mcp .env=`56874efb…`, creem .env=`bd8000ed…`, 国内 pay .env=`bf4f49ab…`, 三把 key 各不相同。internal_api 用 `secrets.compare_digest` 严格校验 X-Internal-Token (internal_api.py:185-189); creem/pay 各自用自己 .env 的 token 调 internal (creem internal_client.py:107/159, pay internal_client.py:100/153)。8-13 14:00 (creem 重启) 与 15:35 (mcp-server 重启) 后, 新 Creem webhook → add_credit、新微信支付 → set_tier **必然 401**。
- **为何未暴露**: 重启后尚无新支付/回调 (creem_events.db 0 事件; 最后成功入账 10:16 在重启前); topup 订单均 NOTPAY。属"下一次支付即爆"的定时炸弹。
- **设计依据**: docs/vibedollar-pay-t05-runbook.md:51 明确要求 `/opt/vibedollar/.env` 与 `/opt/vibedollar-pay/.env` 同 key; .env.example 也要求同 key。
- **建议**: 统一三处 VIBEDOLLAR_INTERNAL_TOKEN 为同一值后重启 internal_api+creem+pay; 增加启动自检 (启动时调 internal/health 或首次调用前校验 401 并告警)。

### P1-2 (严重) PAY_TEST_TOKEN 生产非空, 且存在 ¥0.01 starter 真实订单
- **证据**: 国内 pay .env `PAY_TEST_TOKEN` 长度 32; 设计注释 "留空=功能禁用, 生产保持空" (config.py:73, .env.example)。payments.db 存在 1 笔 **SUCCESS starter 订单 amount_cents=1 (¥0.01)** (deploy-verify2, 8-11 20:16 实付, tier_applied=1) → 该 $39/mo 订阅由测试金额覆盖路径 1 分钱购得; 对应境外 subscriptions active starter 至今有效 (period_end 2026-09-11)。
- **风险**: token 泄露则任意人可 1 分钱订阅; 也表明测试通道在生产被实际使用过, 与"生产禁测试下单"要求相悖。
- **建议**: 清空 PAY_TEST_TOKEN (功能禁用) 后重启 pay; 若需保留联调, 至少轮换 token 并限制来源 IP; 对已存在的 ¥0.01 starter 订阅做人工核账/转正处理。

### P1-3 (严重) usage_log 超额扣费双重记账 (代码 bug, 生产已实证)
- **证据**: mcp_server.py overquota 分支 `_charge()` (内部 INSERT usage_log 一行) 后又调 `_log_usage()` (再 INSERT 一行); 生产库 mr.bigpi100 同秒两条 1.5 (id=45 leads_used=0, id=46 leads_used=30)。钱包只扣一次 (余额 0.5 正确), 但 `SUM(usage_log.cost_usd)` 虚增 2 倍 → 收入/成本核算失真, 后续对账必挂。
- **建议**: 修代码 (overquota 分支去掉重复 INSERT), 补一条修复记录或校正 usage_log; 需 review-core 确认修复方案。

### P2-4 生产 /privacy.html /terms.html 404 (全站页脚断链)
- 本地仓库存在两文件 (8-11 生成), 生产 site/ 目录无; index/pricing/account/upgrade-success 页脚均链接 → 线上断链 (涉隐私政策/服务条款合规)。

### P2-5 nginx 配置与仓库漂移
- 境外部署版 `try_files $uri $uri/ $uri.html` (仓库 vibedollar.nginx.conf 无 $uri.html); 国内部署版含 `/api/mail/`→8200 反代 (仓库 payment/deploy/vibedollar-pay.nginx.conf 无) 且 listen 语法不同。仓库配置不是生产真值, 按仓库重部署会丢 mailproxy 路由/断链。

### P2-6 vibedollar-pay 未 enable (重启不自启)
- `systemctl is-enabled vibedollar-pay` = disabled; mailproxy 已 enable。建议 `systemctl enable vibedollar-pay`。

### P2-7 站点内容部分滞后
- 生产 index.html/llms.txt/robots.txt/sitemap.xml 为 11:31 版 (本地 15:33 数据流水线产物), 而 pricing/account/upgrade-success 已 15:42 同步 → 内容部署链路不一致 (SEO/内容页滞后约 4h)。

### P2-8 日志含完整 API key
- 境外 journalctl 7 条含完整 key (`GET /creem/checkout?api_key=vibedollar_54162…` 由 uvicorn access log 记录)。key 走 URL query 且明文落日志; 建议改 header 传递 (vibe_* 已用 header, 但 checkout 跳转页仍用 query)。

### P2-9 credit_logs 审计缺口 (v1.3 前免费额度未回填)
- 13 个 pre-v1.3 key 的 $1 初始额度无 credit_logs 流水, 余额无法从流水对账; 建议一次性回填 credit_logs (credit_type='legacy_free' 或类似) 使对账可闭合。

### P2-10 0 字节 payments.db 残留
- `/opt/vibedollar-pay/payments.db` (0B, 8-13 10:55) 与真实库 `payment/payments.db` (12KB) 并存; 疑似旧路径误建, 建议清理避免混淆。

### P2-11 邮件 From 两端不一致 (低风险)
- 境外 MAIL_FROM ≠ 国内 mailproxy MAIL_FROM(=SMTP_USER); 当前走代理时 From 由国内侧决定, 功能正常, 但建议统一避免歧义。

### P2-12 安全加固建议
- 公网 22 存在密码爆破/探测迹象 (境外 sshd 大量 `password hash unknown`/`kex reset`); 建议: 仅 key 登录 (已用 key, 建议禁用密码)、fail2ban/ufw 限源、cloudflared GID 提示可忽略。

### 历史问题 (已恢复, 留档)
- 8-12 21:41 creem 连续 exit-code 失败 + PRO checkout 400 (配置迭代期); 8-13 14:00 后无复发。
- 8-13 11:27 cloudflared YAML 解析 2 次失败后自愈 (现 active 4h+)。

---

## 巡检操作记录
- 全程只读: systemctl status / journalctl / sqlite3 SELECT / md5sum / curl GET/POST(仅无效参数或 dummy token, 未创建真实订单/未修改数据) / ss -tlnp / df / uptime。
- 唯一"写"风险操作: 对 /internal/set_tier 用 dummy token 测试 → 401, 无副作用; 未携带任何真实 token。

## 建议处置优先级
1. 立即: 统一 VIBEDOLLAR_INTERNAL_TOKEN 并重启三服务 (P1-1) → 验证一笔真实链路 (可选)
2. 立即: 清空 PAY_TEST_TOKEN (P1-2) + 人工核账 ¥0.01 starter 订阅
3. 尽快: 修 usage_log 双重记账 bug + 校正已产生数据 (P1-3)
4. 本周: 部署 privacy/terms、同步 nginx 配置回仓库、enable vibedollar-pay、回填 credit_logs、清理 0B db、改 checkout key 传参方式、日志脱敏复核
5. 持续: SSH 加固 (P2-12)、站点内容部署链路统一 (P2-7)
