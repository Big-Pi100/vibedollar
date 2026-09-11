# 旧审计收口：review-sec / review-ops / review-pay 逐条现状（2026-09-11）

三份 review 写于 2026-08 中旬，之后代码与运维已多轮变更。本文逐条复核，标明
**已解决 / 今天刚修 / 仍未修 / 设计取舍 / 需实测**，并给出证据与剩余动作。
（`P0-x` 等编号沿用原文，便于对照。）

## 今天这轮顺手修掉的

| 项 | 动作 | 验证 |
|---|---|---|
| ops P2-6 | 国内 `vibedollar-pay` 从未 enable（重启即静默丢支付）→ `systemctl enable` | `is-enabled=enabled`；`/healthz` ok；31 条订单仍在（含今天那笔 ¥1 SUCCESS） |
| —（新发现） | 境外 `ops-server` 同样 disabled → enable | 全部 6 个服务 enabled+active |
| ops P2-10 | 删除 0 字节残留 `/opt/vibedollar-pay/payments.db`（真实库是 `payment/payments.db`） | 删除后网关健康、订单完好 |
| sec P1-2 | Creem webhook **payload 明文存完整 api_key** → 入库前深拷贝脱敏（`_mask_payload`） | 新增 4 条测试；creem 152 测试全过（后续累积至 **171 全过**）；已部署重启，日志无异常 |
| pay P1-1 | 卡单补偿脚本 `reconcile_orders.py` 存在但**国内没挂 cron** → 挂上（每 5 分钟） | dry-run 与实跑均 `scanned:0 / exit 0`，日志落地 |
| pay P1-1（境外） | `reconcile_creem.py` 虽在`0 3 * * *`清单里，但**默认走 SQLite，连生产库必失败**（`no such table: subscriptions`）→ cron 改为显式 `VIBEDOLLAR_DB_MODE=postgres` 并加载 `/opt/vibedollar/.env` | 按新写法手工跑通：`expired_count: 0`，无到期漏降级（无收入泄漏）；脚本代码未改 |
| ops P2-12 | 两台机器**仍允许密码登录**（境外还观察到爆破迹象；国内还允许 root 直登）→ 禁密码 + 禁 root 直登 | 密钥登录正常；密码登录 `Permission denied (publickey)`；root 直登被拒 |

> sshd 加固的坑：`sshd_config` 是**首次出现的值生效**，cloud-init 写的
> `50-cloud-init.conf` 里有 `PasswordAuthentication yes`，所以最初放在 `99-` 的 drop-in 被压过。
> 改名成 `10-vibedollar-hardening.conf` 排到它前面才生效（即使 cloud-init 重写自己的文件也仍有效）。

## review-sec.md

| 项 | 现状 | 证据 / 剩余动作 |
|---|---|---|
| P0-1 公开仓库历史残留 `keyievolution.fun` | **已解决** | `vibedollar-skill` 确为公开仓库（未认证 API 200、匿名 `ls-remote` 成功），但**64 个提交的全部历史**里 `keyievolution` / 两个 VPS IP / `vibedollar_<32hex>` / 微信商户号 / 私钥标记 **0 命中**；当前树亦无 `api_key=` 进 URL 的用法 |
| P0-2 磁盘留存真实密钥文件 | **已解决** | `vibedollar.pem.LEAKED-*`、`vibedollar_ed25519`、`payment/.test_token` 均已不存在；`.gitignore` 覆盖；SSH 私钥今天已轮换（`docs/security-api-key-rotation-20260911.md`） |
| P0-3 主仓库若公开则全量泄漏 | **不适用（私有）**；残留提示 | 未认证 API 404 = 私有 ✓。若将来转公开，需先处理 `deploy.yml` 里的 VPS IP、README 里的密钥文件名（见 P2-5） |
| P1-1 Creem GET 把 key 放 URL | **已解决** | `creem_payment/app.py`：GET 已下线（命中 POST 路由 → 405），站点 `account.js` 用 POST |
| P1-2 Creem webhook payload 明文存 key | **今天已修** | `_mask_payload` 深拷贝替换 `metadata.api_key`；4 条测试 + 152 全过；已部署 |
| P1-3 邮箱枚举 | **仍未修**（低危） | `mcp_server.py:537` 仍返回 `already registered`。改中性响应会牺牲注册 UX → **待你决定**（不做也合理） |
| P1-4 本地明文 test token 文件 | **已解决** | 文件不存在；`.gitignore` 新增 `payment/.test_token`、`*.test_token` |
| P2-1 验证码明文存储 | **仍未修**（建议不做） | `verification_codes.code` 仍明文；但 TTL 10 分钟、且 DB 本就按设计存明文 API key（BYOK）→ 加哈希收益有限 |
| P2-2 API key 明文存储 + `vibe_balance` 回传 key | **部分解决** | `vibe_balance` 已不回传 key（只查询）✓；明文存储属 BYOK 设计取舍，保持 |
| P2-3 限速为内存态 | **设计取舍** | 单 worker 部署；扩容前迁 Redis（`systemd --workers 1` 现已锁死语义） |
| P2-4 key 明文邮件（找回通道） | **设计取舍** | 找回是唯一通道；可选改一次性短时链接 |
| P2-5 部署文档泄漏 .env / SSH 密钥名 | **仍未清理**（低危） | `README.md` 2 处（`vibedollar_ed25519`、`VPS_SSH_KEY`）、`scripts/deploy.md` 1 处（`.env`/`ANYSEARCH_API_KEY`）；主仓库私有 → 可选清理 |
| P2-6 前端无 CSP | **今天已解决** | `script-src 'self' …` + `style-src 'self'`（均无 `unsafe-inline`）；`docs/security-headers-hsts-csp-20260911.md` |
| P2-7 MCP 未启用 Host/Origin 校验 | **仍未开** | `mcp_server.py` 只配 CORS 白名单，未开 FastMCP `host_origin_protection`；纵深防御缺口（低危）→ 可评估开启 |
| P2-8 微信订单轮询无鉴权 | **设计取舍** | `VD`+20 位 hex（128-bit 熵）不可枚举；仅回状态/tier |
| P3 验证码 6 位 | 可接受 | per-email 限速 + 5 次失败锁 15 分钟 |

## review-ops.md

| 项 | 现状 | 证据 |
|---|---|---|
| P1-1 INTERNAL_TOKEN 三处不一致 | **已解决** | 今天真金 ¥1 充值从国内网关 → 回调 → 境外 `internal_api` 入账**全程成功**（`topup_applied credit_cny=1.0`）；token 已非 review 时取值 |
| P1-2 PAY_TEST_TOKEN 非空 + ¥0.01 订单 | **已解决** | 生产 `.env` 该值为空 → 订阅场景带 `amount_cents` 一律 403；¥0.01 starter 订阅自然到期，入口已封 |
| P1-3 usage_log 超额扣费双重记账 | **已解决/不可复现** | 现行为计费 v2：每批只写 1 行 usage_log + 1 行 credit_logs；今天超量 E2E 三场景 33 条断言一致（`docs/wallet-split-design-20260910.md` §5.2） |
| P2-4 privacy/terms 404 | **已解决** | 两页 200 |
| P2-5 nginx 与仓库漂移 | **已解决** | 仓库 = 生产逐字（含 `absolute_redirect off`、410 规则）；`docs/nginx-redirect-https-fix-20260911.md` |
| P2-6 vibedollar-pay 未 enable | **今天已修** | 见上表 |
| P2-7 站点内容滞后 | **已解决** | CI 已修复（首页断言改结构标记），push 即部署；14:33 一次运行已验证站点 md5 与仓库一致 |
| P2-8 日志含完整 API key | **应用侧已修**；残留为 sudo 审计日志 | Creem GET 下线后应用不再打印 key ✓。`journalctl` 里仍有 2 条：一条是 09-05 别人用 `sudo psql … WHERE api_key='vibedollar_f696b…'`（一个真实客户 starter 账号），一条是 09-11 我排查旧 key 的 `sudo grep`。两者都属**根权限可见**，而根权限本就能直读 DB（那里 key 就是明文）→ **不构成额外暴露**。规矩：不要把 key 写进命令行；可选 `journalctl --vacuum-time=2d` 清掉旧的 |
| P2-9 credit_logs 审计缺口（pre-v1.3 免费额度） | **仍未回填** | 13 个 pre-v1.3 key 的 $1 初始额度无流水，余额无法从流水对账 → 建议一次性回填 `credit_type='legacy_free'`（低优先，需你确认口径） |
| P2-10 0 字节 payments.db | **今天已删** | 见上表 |
| P2-11 邮件 From 两端不一致 | 维持现状 | 境外 `MAIL_FROM=vibedollar`（实际由国内代理决定）vs 国内 `SMTP_USER=mr.bigpi100@qq.com`；功能正常 |
| P2-12 安全加固 | **今天已完成主要项** | 两台机器：禁密码登录、禁 root 直登。剩余可选：fail2ban / ufw 限源（现在密码通道已关，爆破收益为零） |

## review-pay.md

| 项 | 现状 | 证据 / 剩余动作 |
|---|---|---|
| **P0-1 Creem topup 金额单位** | **已确认是真 bug，并已修复（2026-09-11 晚）** | **证据（生产真实报文，2026-08-21，`creem_events.db`，mode=prod，产品标价 $1.00）**：`object.order.amount = 100`、`amount_paid = 100`、`sub_total = 100`、`product.price = 100`、`currency = USD` → **Creem 金额是最小单位（分），且金额位于 `object.order.*`**。<br>旧实现只看 `object.{amount,total,amount_paid}` 且按"元"处理 → 真实充值会**取不到金额**（`topup_amount_missing`，客户付钱不入账）；一旦上游把金额放在顶层，又会把 100 分当 $100 入账。<br>修法：按 `object.{amount,total,amount_paid} → object.order.{amount,amount_paid,sub_total} → object.payment.amount` 依次取，统一 **/100** 折美元；范围校验仍为 $1–$200（越界告警不退款、不入账，失败方向安全）；告警里带上 `raw_amounts` 便于将来一眼看出单位变化。<br>测试：新增真实报文用例 + 分→元换算用例，并把所有旧用例从"元"改成"分"，**creem 测试 160 全过**；已部署重启（备份 `webhook_service.py.bak_20260911_155042`），服务端用真实报文形状自检 $1 → 1.0 ✓ |
| **遗留核对（P0-1 相关）** | **已闭合：没丢钱** | 生产事件库里只有 1 条与钱有关的事件（2026-08-21），对应你 21 Aug 22:16 用支付宝付的 **$1.00 Welcome Credit**（订单 `ord_3OyrmsM3df4wSgLTQ2KYpH`，产品 `prod_3MdxdeZPu0L3mMLoDxeZOn`）——也就是说**你记忆里那次"$1 实测"就是这笔**，它是 **live 真钱**且**已经入账**（22:57 入 $1，provider `creem-welcome`，账号 `mr.bigpi100@qq.com`，现按 09-11 钱包拆分后为 ¥7.2）。当时记成 `unhandled` 是老代码只读 `type` 不读 `eventType`（08-21 已修）。<br>**结论：无需补账，没有客户受影响**（全库 `credit_usd > 0` 的账号数 = 0，`credit_logs` 无 creem 入账行）。但注意这笔走的是 **welcome credit 产品**，并没有验证 topup 路径 → 仍需上面第 1 条的真钱实测 |
| P0-2 PAY_TEST_TOKEN | **已解决** | 生产为空 |
| P1-1 卡单无自动恢复 | **代码三路齐全 + 今天补上 cron** | 回调 `NEED_RETRY` + 轮询恢复 + `reconcile_orders.py` 定时补偿；此前**只在文档里写了 cron、国内并未挂** → 今天挂上并验证 |
| P1-2 Creem topup 双事件双入账 | **已复核通过（2026-09-11 晚，事件回放）** | 新增 `creem_payment/tests/test_event_sequence_p1_2_p1_3.py`，用真实事件形状回放：topup 的 4 事件序列（`checkout.completed → payment.succeeded → order.paid → payment.paid`）**全部映射到同一个幂等键 `ch_seq_1`**（checkout id，不再依赖两次事件的 `provider_sub_id` 一致），只入账一次、`amount_usd == 1.0`；同 `event_id` 重放被去重短路。**creem 测试 171 全过**（160 + 11） |
| P1-3 `subscription.update(active)` 顺延周期 | **已复核通过（同上）** | 逐行确认：`set_tier` 现仅由 `checkout.completed` / `subscription.paid` 触达；`_handle_subscription_update` 的 `active/paid` 只走 `_apply_credit/_apply_topup/_sync_status`，**不再重置 `current_period_end`**。回放断言：`subscription.update(active|paid)` 从不调用 `set_tier`；`subscription.paid` 才调用（续费顺延）；`canceled/past_due/unpaid/expired/paused` 均不动档位与额度；`checkout.completed + subscription.active` 同键 `sub_rec_1` → 只升一次档。<br>**残留（低危，非本次范围）**：`internal_api.set_tier` 的 `period_end` 仍是本地 `now + 1 个月`，不采用 Creem 报文里的 `current_period_end`。因只售月付、且续费/首付都在付款时刷新，漂移被限制在付款时点内；若将来上架年付或按比例周期，需改为以 Creem 的 `current_period_end` 为准（事件表已存该字段，可直接取） |
| P1-4 add_credit 无上限 | **已解决** | `MAX_CREDIT_AMOUNT_USD=200 / CNY=1000` 并在 `add_credit` 强制 |
| P1-5 tier 跨渠道覆盖 | **已解决** | `set_tier` 文档明确"只升不降"：同级/降级保持较高档，返回 `tier_applied=false + reason=not_an_upgrade` |
| P1-6 GET /creem/checkout 明文 key | **已解决** | GET 已下线（405） |
| P2-1/2/3 回调时间戳新鲜度、`Wechatpay-Serial` 校验、轮询未核对金额 | **未复核** | 三条都是纵深防御项；建议随下次支付改动一并处理 |

## 建议的下一步（按价值排序）

1. **【等你做】$1 Creem 真钱充值实测**（唯一还没走通的路径：修好后的 Creem topup 端到端）—— 已用 2026-08-21 的生产真实报文定标并修复（见上表 P0-1），但**修复后的入账链路还没有真钱跑过一次**。你有空时按下面三步做，做完把结果发我核对：
   - ① 站点 `account.html` → 充值 → PWYW 填 **$1** → 用支付宝/卡付款（Creem live 模式）；
   - ② 付款成功后**等 30 秒**，看页面 `USD 钱包` 余额是否 +1.00（若没动，把订单号发我，我查 webhook）；
   - ③ 需要核对的三个点：`creem_events` 里该订单的事件是否 `handled`、`credit_logs` 是否出现 1 条 `creem` 入账（金额 1.0 而不是 100 或 0.01）、`api_keys.credit_usd` 是否 +1.0。
   - 失败方向是安全的：金额字段若再变形，代码会记 `topup_amount_missing` / 越界告警并**不退款不入账**，不会重复扣你额度。测完这笔 $1 会真实停在你的 USD 钱包里，可以当测试余额继续用。
2. ~~P1-2 / P1-3 两条 Creem 订阅事件语义复核~~ —— **已完成**（见上表，事件回放，不需要真钱，11 条断言 + 全套 171 过）。
3. **P2-9 credit_logs 回填**（对账闭合，需你确认口径）。
4. 可选清理：README/deploy.md 里的密钥位置描述（P2-5）、MCP `host_origin_protection`（P2-7）、`journalctl` 旧日志（P2-8）、邮件 From 统一（P2-11）。
5. 明确"不做"的：邮箱枚举（P1-3，UX 取舍）、验证码哈希（P2-1，收益低）、明文 key 存储（P2-2，BYOK 设计）。
