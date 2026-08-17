# vibedollar 支付链路安全审查报告（review-pay）

> 审查人：review-pay（资深支付系统审查员）
> 审查范围：`payment/`（国内微信网关）、`creem_payment/`（境外 Creem 网关）、`internal_api.py`（置 tier / 加额度）
> 审查方式：静态代码审查（只审查，不修改）
> 审查日期：2026-08-13

---

## 一、审查范围与方法

| 模块 | 文件 | 审查重点 |
|------|------|----------|
| 微信网关 | `payment/order_service.py`、`payment/app.py`、`payment/db.py`、`payment/wechat_pay.py`、`payment/internal_client.py`、`payment/config.py`、`payment/models.py` | 下单（starter/pro/welcome_credit/topup）、回调验签+金额核对、幂等状态机、轮询兜底、测试金额 token |
| Creem 网关 | `creem_payment/webhook_service.py`、`creem_payment/app.py`、`creem_payment/creem.py`、`creem_payment/checkout_service.py`、`creem_payment/events_store.py`、`creem_payment/subscriptions_store.py`、`creem_payment/internal_client.py`、`creem_payment/config.py` | 13 类事件分发、PWYW 实付提取、topup 范围校验、HMAC 验签、事件幂等、微信转发代理 |
| 内部服务 | `internal_api.py` | `set_tier`（tier+subscriptions 幂等）、`add_credit`（credit_logs 唯一键 + welcome_credit 限次 + BEGIN IMMEDIATE 事务） |
| 辅助材料 | `.env.example` ×2、`payment/.test_token`、systemd/nginx 部署文件、`.workbuddy/memory/*`、`README.md`、`tests/` | 配置泄漏面、生产部署形态、测试覆盖印证 |

**结论先行**：支付链路整体设计扎实——验签、金额核对、幂等、状态机、限次、事务等核心资金安全要素均已覆盖且测试充分。但存在 **2 个 P0 级风险**（Creem topup 实付金额单位/字段语义未经验证可能导致 100× 多入账；测试金额 token 违反"生产保持空"红线且明文存放于仓库工作区）和 **若干 P1 级问题**（业务动作中断后订单永久卡死无自动恢复、Creem 双事件 topup 双入账风险、订阅周期被非支付事件免费顺延、add_credit 无金额上限等）。**建议：Creem 渠道与微信渠道在修复 P0/P1 前不宜全量开放充值。**

---

## 二、问题清单

### P0-1 ｜ Creem topup 实付金额「字段/单位语义」未经验证，存在 100× 多入账风险

- **位置**：`creem_payment/webhook_service.py::_extract_paid_amount`（L476-517）、`_apply_topup`（L315-344）；`creem_payment/config.py::CREEM_TOPUP_MIN/MAX_USD`（L44-45）
- **根因**：topup 入账金额完全依赖 webhook 的 `amount/total/amount_paid/payment.amount` 字段，按 **USD 元**处理。代码注释自认「若 Creem 实际返回分为单位，超范围校验会拦截（≥$1 场景自动发现）」，但该推断**只对 $3 以上成立**：
  - 若 Creem 返回**分**：实付 $1 → 100（分），`100 ∈ [1,200]` 校验**通过** → 入账 `round(100,6)=100 USD`（应为 $1）→ **100 倍多入账**；实付 $2 → 200 → 校验通过 → 入账 $200（应为 $2）→ **100 倍多入账**。
  - 只有 $3+ 才会被范围校验拦下（300 > 200 → 告警人工退款）。**金额最小的 $1~$2 恰恰是免费资金通道**。
- **影响**：一旦 Creem 实际以分返回（或字段名拼写不同、`amount` 实为数量/其他货币），用户只需 $1~$2 即可刷出 $100~$200 余额并消费，直接资金损失。这是全链路金额语义唯一未经 sandbox 实测确认的入账路径。
- **修复建议**：
  1. **上线前必须用 sandbox 实测确认** Creem 支付类 webhook 的金额字段名与单位（元/分）；在代码中显式记录字段契约，并加注释说明实测结论与日期。
  2. 增加单位自校验：若提取值 > 阈值（如 >100）且为整数，告警并拒绝（防分误当元）。
  3. 创建 checkout 时记录期望金额/产品 variant，webhook 处理时用 Creem 官方 API（`get_subscription`/订单查询）交叉核对实付金额，而非仅信 webhook 字段。
  4. 在 `internal_api.add_credit` 增加金额上限（见 P1-4），作为最后一道防线。

---

### P0-2 ｜ 测试金额 token（PAY_TEST_TOKEN）违反「生产保持空」红线，且 token 明文存放于仓库工作区

- **位置**：`payment/config.py` L73/L101（注释明确「留空=功能禁用, 生产保持空」）；`payment/.test_token`（文件内容 `TEST_TOKEN=70fb1002432db22d93611f7273a39370`）；`.workbuddy/memory/2026-08-10.md`（明确记录「PAY_TEST_TOKEN 已配置到 /opt/vibedollar-pay/.env」）；`payment/order_service.py::create_payment` L143-154（test_amount 路径）
- **根因**：按记忆文档，生产 .env 已配置 `PAY_TEST_TOKEN`（与 `payment/.test_token` 中明文 32 位 hex 一致），且该文件存在于仓库工作区（未 git 跟踪，但**未被 .gitignore 忽略**，属 untracked 状态，随时可能被误提交；工作区对任何可读该目录的进程/备份均暴露）。
- **影响**：持有该 token 的任何人可 POST `/api/pay/native` 传 `tier=pro, amount_cents=1, test_token=<token>` → 微信 ¥0.01 真实支付 → 网关置 pro（$79 档）。测试 token 是 128-bit 随机值本身不可爆破，但**明文文件 + 生产启用**的组合使泄漏后果直接变现。且记忆文档显示该 token 已用于生成真实 ¥0.01 测试单，攻击者若截获可复用同一 token 低价购买任意档位。
- **修复建议**：
  1. **生产环境立即清空 `PAY_TEST_TOKEN`**（保持为空=功能禁用），测试金额覆盖只在内网联调环境使用。
  2. 删除 `payment/.test_token` 明文文件，并加入 `.gitignore`（`*.test_token`）；轮换该 token 值（若确需保留功能，用独立高熵 token 且仅存于服务器 .env 权限 600）。
  3. 给测试金额覆盖增加更严约束：仅允许特定内部来源 IP / 额外签名，且测试单必须在订单上标记 `test_order=1` 便于对账剔除。

---

### P1-1 ｜ 微信回调业务动作执行中断 → 订单永久卡死（SUCCESS/NEED_RETRY + tier_applied=0），无自动恢复

- **位置**：`payment/order_service.py::handle_notify` L247-286；`get_order_status` L296-312；`payment/db.py::mark_paid` L111-124
- **根因**：状态机在 `mark_paid`（NOTPAY→SUCCESS，**先提交**）之后才执行 `_apply_tier_flow`（置 tier/加额度，含 10s 网络调用）。若该流程抛出**未捕获异常**（如 `mark_tier_applied` 遇 SQLite 锁超时、`internal_client` 意外异常、进程被杀），订单停留在 `SUCCESS + tier_applied=0 + last_error=''`。此后：
  - 微信重试回调 → L248 幂等短路不命中 → 金额核对通过 → `order.status != "NOTPAY"` → `claimed=False` → `status != "NEED_RETRY"` → **L284-286 直接 return 200，不重试业务动作**；
  - 轮询兜底 → 仅对 `NOTPAY` 生效（L296），`SUCCESS` 订单不处理；
  - `NEED_RETRY` 状态若由**轮询路径**触发（`mark_paid` → apply 失败 → mark_need_retry），微信侧并未收到 500，不会重试回调 → 同样永久卡死。
- **影响**：用户真实付款后**永久拿不到 tier/额度**，无任何自动补偿/告警（仅 `last_error` 可查），只能人工 DB 修复；属于资金安全级别的静默故障，且**复现窗口不只是进程崩溃**——任何 `_apply_tier_flow` 内未捕获异常即可触发。
- **修复建议**：
  1. 将 `_apply_tier_flow` 调用包在 `try/except` 中，任何异常 → `mark_need_retry`（保证进入可重试状态）。
  2. 回调幂等逻辑增加恢复分支：`status == "SUCCESS" and not tier_applied and last_error != "api_key not found"` 时**重新尝试** `_apply_tier_flow`（而非短路 200）。
  3. 轮询路径同理：`SUCCESS/NEED_RETRY + tier_applied=0` 时也触发重试。
  4. 增加定时补偿任务（类似 `reconcile_creem.py`）：扫描 `status='SUCCESS' and tier_applied=0 and paid_at 超过 N 分钟` 的订单，自动重试或告警人工介入。

---

### P1-2 ｜ Creem topup 双事件（checkout.completed + subscription.active/paid/update）双入账风险

- **位置**：`creem_payment/webhook_service.py::_extract_sub_id` L541-548、`_handle_checkout_completed` L151-158、`_handle_subscription_active/paid` L160-180、`_apply_topup` L338-344；`internal_api.py::add_credit`（credit_logs 唯一键 `UNIQUE(provider, provider_sub_id)`，L124-134）
- **根因**：设计上允许 onetime 产品同时触发 checkout 与 subscription 支付事件（注释：「onetime 产品若同时触发 subscription 支付事件也不漏发, add_credit 幂等兜底」）。幂等兜底**仅当两次事件的 `provider_sub_id` 一致时成立**：
  - checkout.completed：`_extract_sub_id` 取 `object.subscription.id`（**若缺失则取 checkout 自身 id**）；
  - subscription.active/paid：取 `object.id`（subscription id）。
  - 若 Creem checkout webhook 未携带 `object.subscription`（或字段拼写不同），则同一次付款产生两个不同 `provider_sub_id` → credit_logs 唯一键不冲突 → **topup（credit_type=''，无限次）入账两次**。
  - welcome_credit 不受影响（有每人一次限次兜底），starter/pro 不受影响（set_tier 幂等）。
- **影响**：一次 Creem topup 付款被双倍入账（用户花 $5 得 $10 余额），直接资金损失；取决于 Creem 实际 payload 是否总是携带 subscription 嵌套字段。
- **修复建议**：
  1. **实测确认** checkout.completed 的 `object.subscription.id` 是否恒定存在；若不确定，用 checkout 自身 id 作为统一幂等键（并确保 subscription 事件也引用同一 id），或在 internal 侧增加 `checkout_id → subscription_id` 映射表。
  2. 更稳妥：`internal_api.add_credit` 增加同 `api_key` 短时间窗（如 5 分钟）同金额的防重（`(api_key, round(amount_usd,2), ts窗口)` 去重），或对 onetime topup 用「同一 payment/checkout id」做唯一键。
  3. 事件处理侧：checkout.completed 后，将同 checkout 的 subscription 事件标记为派生事件（record 里带 `derived_of`），派生事件仅做记录不重复入账。

---

### P1-3 ｜ Creem subscription.update（status=active/paid）非支付事件触发 set_tier → 订阅周期被免费顺延

- **位置**：`creem_payment/webhook_service.py::_handle_subscription_update` L390-413（status in ("active","paid") → `_apply_tier` → `set_tier`）；`internal_api.py::set_tier` L243-244（`period_end = _add_one_month(datetime.now())`，无条件 +1 月）
- **根因**：`subscription.update` 是通用状态变更事件（卡片更新、元数据变更、催缴恢复等都可能触发），代码将其按支付事件处理并调用 `set_tier`；而 `set_tier` 无条件把 `current_period_end` 重置为 `now + 1 个月`，覆盖原周期。另外 `checkout.completed` 与 `subscription.active` 对同一笔首付会各触发一次 `set_tier`（同 now 计算同值，暂无害，但语义重复）。
- **影响**：任何非续费类 `subscription.update(active)` 都会把用户订阅周期顺延到「当前时间 + 1 个月」，用户可免费获得额外订阅时长；若 Creem 对频繁变更（如改支付方式）发多次 update，周期可无限延展 → 订阅收入流失。
- **修复建议**：
  1. `subscription.update(active/paid)` 不应调 `set_tier` 重置周期，只应同步状态；**仅 `checkout.completed`（首付）与 `subscription.paid`（续费）** 允许延长周期。
  2. `internal_api.set_tier` 增加可选 `extend_period` 标志（默认 false），或接受 webhook 下发的 `current_period_end` 作为权威值（不要自己 now+1month），与 Creem 账单周期对齐。
  3. 至少把「update 触发的周期延长」改为「仅当原 period_end 已过期或剩余 <1 天时才 +1 月」，避免非续费事件误延。

---

### P1-4 ｜ internal_api.add_credit 仅校验 amount_usd > 0，无金额上限（纵深防御缺失）

- **位置**：`internal_api.py::add_credit` L298-299（`amount_usd > 0`）
- **根因**：金额上限只存在于两个网关侧（微信 topup [100,100000] 分、Creem [1,200] USD）。`internal_api` 是公共内部接口（经 `mcp.vibedollar.net/internal/*` 隧道公开可达，仅靠 X-Internal-Token 保护），对任何 `amount_usd>0` 直接累加 `credit_usd`。
- **影响**：若任一网关的金额校验被绕过（如 P0-1 的单位误判、网关被攻破、token 泄漏后被直接调用），内部接口可无限加额度。当前 P0-1 场景（100 分误当 100 USD）恰好在 internal 侧没有任何拦截。
- **修复建议**：`internal_api.add_credit` 增加业务上限校验（如 `amount_usd <= 200`，与 Creem 上限一致；welcome_credit 固定 1.0 白名单）；对超上限请求返回 400 并告警。同时建议 `/internal/*` 端点加来源 IP 白名单/限流（见 P2-7）。

---

### P1-5 ｜ api_keys.tier 单字段被多渠道无条件覆盖，跨渠道订阅并存时错误降级

- **位置**：`internal_api.py::set_tier` L220-221（`UPDATE api_keys SET tier=? WHERE api_key=?`，无「是否已有更高级别活跃订阅」判断）
- **根因**：用户可在微信（¥ 渠道）和 Creem（$ 渠道）分别购买订阅；`api_keys.tier` 是单值字段，后到者直接覆盖先到者。例如用户微信买了 pro，随后在 Creem 买 starter → tier 被降为 starter，但 pro 的微信订阅仍在扣费。
- **影响**：用户为 pro 付费却得到 starter 服务 → 信任受损 + 潜在退款/拒付风险；对账困难（subscriptions 表有多行活跃，api_keys.tier 只反映最后一次）。
- **修复建议**：
  1. 至少增加「只升不降」或「按剩余周期价值取最高档」策略：降级仅在原活跃订阅到期后由 reconcile 执行。
  2. 中长期：tier 派生自 subscriptions 表聚合（活跃订阅中最高档），`api_keys.tier` 只作缓存。

---

### P1-6 ｜ GET /creem/checkout 将 MCP API key 明文放在查询串

- **位置**：`creem_payment/app.py::creem_checkout_get` L117-126（`?plan=&api_key=&email=`）；`creem_payment/checkout_service.py` L33-65
- **根因**：为支持落地页直链 302，api_key 作为查询参数传递；文档虽注明「存在泄漏面」但仍实现。该服务经 cloudflared 隧道暴露（无 nginx 层 Referrer-Policy 头，与微信网关 nginx 的 `Referrer-Policy: no-referrer` 不同），api_key 会出现在：隧道访问日志、宿主访问日志、浏览器历史、可能的代理/中间日志。api_key 是用户 MCP 计费凭据（可消费余额/配额）。
- **影响**：凭据经 URL 传播 = 凭据泄漏面扩大；日志脱敏只保护了应用内日志，保护不了访问日志。
- **修复建议**：
  1. 下线 GET 直链，仅保留 POST（body 传参）；落地页用 JS POST。
  2. 若必须保留 GET，用一次性短时签名 token（如 HMAC(api_key, exp)）替代明文 api_key，webhook 侧还原。
  3. 至少在 cloudflared/隧道层配置 Referrer-Policy 与访问日志脱敏，并对 `/creem/checkout` 请求日志做 URL 参数脱敏。

---

### P2 级问题（建议修复，非阻断）

| # | 问题 | 位置 | 影响与建议 |
|---|------|------|-----------|
| P2-1 | 微信/Creem 回调均未校验时间戳新鲜度（重放窗口） | `payment/wechat_pay.py::verify_notify` L205-229；`creem_payment/creem.py::verify_signature` L22-37 | 重放已被幂等缓解（同单短路/event_id 去重），但缺少 `|now - timestamp| < N 分钟` 校验不符合支付最佳实践；建议补上 |
| P2-2 | 微信回调未校验 `Wechatpay-Serial` 头与 `pub_key_id` 一致 | `payment/wechat_pay.py` L205-229 | 公钥轮换/多公钥场景应校验 serial；当前单公钥固定风险低 |
| P2-3 | 轮询路径 `mark_paid(out_trade_no, "")` 空 transaction_id，且 `query_order` 不核对金额 | `payment/order_service.py` L303-309；`payment/wechat_pay.py::query_order` L180-202 | 对账缺 transaction_id；查询返回仅 trade_state，未核对 amount；建议查询接口返回金额并核对，transaction_id 落库 |
| P2-4 | `set_tier` 的 subscriptions SELECT-then-INSERT 无唯一约束，并发可插重复行 | `internal_api.py` L232-263；`creem_payment/subscriptions_store.py` L54-65（表无 UNIQUE） | 并发 checkout.completed + subscription.active 同 sub_id 可能插入两行；建议 `UNIQUE(provider, provider_sub_id)` + `INSERT ... ON CONFLICT DO UPDATE` |
| P2-5 | `EventsStore.is_duplicate` 与 `record` 非原子，同 event_id 并发双派发 | `creem_payment/events_store.py` L59-146 | 窗口内两次 dispatch 均执行，靠 internal 幂等兜底；建议对 event_id 先 `INSERT OR IGNORE` 抢占再处理 |
| P2-6 | 敏感数据明文落库：`payments.db.orders.api_key`、`creem_events.db.payload`（含完整 api_key） | `payment/db.py` L15-30；`creem_payment/events_store.py` L100-116 | DB 泄漏 = api_key 泄漏；建议 api_key 加密/哈希落库，payload 脱敏后再存 |
| P2-7 | `/internal/*` 端点经公共隧道可达，无来源 IP 白名单/限流 | `internal_api.py` L198/L271；部署文档（`/internal/*` → 127.0.0.1:8771） | 仅靠单 token 防暴力/滥用；建议隧道层 IP 白名单（仅网关出口 IP）+ 失败限速 |
| P2-8 | 转发代理 `/pay/native` 不转发 `X-Test-Token` 头、不转发客户端 IP | `creem_payment/app.py` L141-168 | 功能一致性（body test_token 可走通，Header 丢失）；可观测性（网关看不到真实来源 IP）；建议透传关键头 |
| P2-9 | 公开端点无速率限制（/pay/native、/creem/checkout、notify） | `payment/app.py`、`creem_payment/app.py` | 可被刷订单/日志放大/资源消耗；建议按 IP 限速 |
| P2-10 | 微信非 SUCCESS 事件（如退款/关闭）静默 200 且不落结构化日志 | `payment/order_service.py` L224-226 | 退款等事件不可追溯；建议记录事件流水（类似 creem_events.db） |
| P2-11 | CLOSED 订单收到 SUCCESS 回调 → 200 应答但不入账 | `payment/order_service.py` L284-286 | 边界极罕见（微信不会对已关闭单发成功）；建议记告警人工核查 |
| P2-12 | 金额用浮点累计（credit_usd REAL），长期充值有精度漂移 | `internal_api.py` L320-406；`mcp_server.py` L383 | 建议余额用整数分/微元存储，展示层换算 |
| P2-13 | 关联：`mcp_server._charge` 扣费是读-改-写无事务，并发可扣成负余额 | `mcp_server.py` L370-393 | 与充值链路同库，建议改 `BEGIN IMMEDIATE` + 条件 UPDATE（同 add_credit 风格） |
| P2-14 | `subscriptions` 表 `current_period_end` 由内部 now+1month 计算，与 Creem 实际周期可能不一致 | `internal_api.py` L243-244 | 建议以 Creem webhook 的 `current_period_end` 为权威，内部只同步 |

---

## 三、做得好的地方（正向确认）

1. **微信回调资金核对闭环正确**：`total_cents == order.amount_cents`（落库金额）+ `mchid/appid` 校验，且入账金额用落库 `amount_cents` 换算而非回调/前端值（`order_service.py` L253-273、L463）——「少付多入账」被阻断。
2. **topup 白名单边界正确**：微信 [100, 100000] 分（¥1~¥1000）在服务层二次校验（Pydantic 之外）；Creem [1, 200] USD 边界测试覆盖 0.99/1/200/200.01（`test_topup_creem.py`）。
3. **add_credit 事务与幂等设计成熟**：`BEGIN IMMEDIATE` + `INSERT ON CONFLICT DO NOTHING` + 限次回滚 + UPDATE 0 行回滚，三重防「流水有记录但钱没加/重复加」（`internal_api.py` L305-395）。
4. **welcome_credit 每人一次限次跨渠道**（credit_type 计数），且 `already_used` 触发人工退款告警（防重试风暴）。
5. **claimed 门闩防并发双置 tier**：`mark_paid` 条件更新 + claimed 单方执行业务动作，回调/轮询并发不重复入账。
6. **签名/验签实现规范**：微信 RSA 验签 + AES-GCM 解密用原始 body；Creem HMAC-SHA256 用原始字节 + `hmac.compare_digest` 常量时间比较。
7. **日志脱敏基本到位**：api_key 统一前 12 位掩码；错误消息不落签名/明文回调。
8. **Creem 事件流水完整**（`creem_events.db` 存 payload/status/period_end），可追溯重放与对账；微信侧也有 orders 表状态机。

---

## 四、对账/追溯性评估

| 维度 | 微信渠道 | Creem 渠道 |
|------|----------|-----------|
| 订单/支付单 | `payments.db.orders`（out_trade_no, transaction_id, amount_cents, paid_at）✅ | `creem_events.db` + `subscriptions`（provider_sub_id, payload）✅ |
| 入账流水 | `credit_logs`（provider=wechat, provider_sub_id=out_trade_no）✅ | `credit_logs`（provider=creem）✅ |
| 消费流水 | `usage_log`（mcp_server）✅ | 同左 ✅ |
| 回调原文留痕 | **仅 stdout 日志行**（notify 成功路径无结构化事件表）⚠️ | `creem_events.db.payload` 全量 ✅ |
| 退款/拒付 | **无处理、无留痕**（非 SUCCESS 事件静默 200）❌ | 只告警不自动处理（refund/dispute）⚠️ |
| 时间戳 | 本地时间非 UTC ⚠️ | 本地时间非 UTC ⚠️ |

**结论**：正向入账链路可追溯（订单→credit_logs→usage_log 可串联）；**退款/拒付/非支付事件的留痕与自动化处理是最大对账缺口**（微信侧尤甚），建议补齐退款回调记录与定期对账脚本（微信账单 vs orders vs credit_logs）。

---

## 五、建议优先级路线图

1. **上线阻断（立即）**：P0-1 Creem topup 金额语义实测确认；P0-2 生产清空 PAY_TEST_TOKEN + 删除明文 token 文件。
2. **高优（1 周内）**：P1-1 业务动作异常兜底与自动恢复；P1-2 Creem 双事件入账去重；P1-3 订阅周期延长仅限支付事件；P1-4 add_credit 金额上限。
3. **中优（2 周内）**：P1-5 多渠道 tier 只升不降；P1-6 checkout 下线明文 api_key 查询串；P2 清单按对账/安全优先级逐项修复。

---

## 六、审查声明

- 本报告基于静态代码与部署/记忆文档审查，未运行生产环境、未发起真实支付。
- Creem 侧多个字段语义（金额单位、checkout 是否携带 subscription 嵌套、event_id 稳定性）标注「待 sandbox 实测」，相关 P0/P1 的最终判定以实测为准；**在实测确认前，建议 Creem topup 保持关闭或人工审核放行**。
- 只审查不修改：本报告未改动任何代码文件。
