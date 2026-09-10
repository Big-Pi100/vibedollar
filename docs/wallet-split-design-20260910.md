# 钱包按渠道拆分 + 人民币超量定价（设计稿，2026-09-10）

> 起因：owner 定调 "充值换算也调一下，钱包也把微信和 Creem 分开"。
> 背景：档位定价已与汇率解耦（Starter ¥99 / Pro ¥399 定档，见 `payment/config.py`
> `TIER_PRICES_CNY_CENTS`），但**钱包仍是单一美元余额**、微信充值仍按 `÷7.2` 折算，
> 造成两个口径打架：
> - 中国用户：Starter 含 ¥19.8/千条（¥99÷5,000），而钱包超量却是 **¥36/千条**（$5 按 7.2 折）——贵 1.82 倍；
>   美元侧这个倍数是 1.32 倍，两边不一致。
> - 账务上人民币充值经过一次汇率折算，对账/退款口径都被汇率绑架。

---

## 1. 现状（代码事实）

| 项 | 现状 |
|---|---|
| 钱包 | `api_keys.credit_usd REAL DEFAULT 0`（**单一**美元余额） |
| 入账 | `internal_api.POST /internal/add_credit{amount_usd, provider, provider_sub_id}` → `credit_logs` + `api_keys.credit_usd += amount_usd` |
| 微信充值 | `payment/order_service.py`：`amount_usd = amount_cents / (100×CNY_PER_USD)` = `amount_cents/720` |
| Creem 充值 | webhook 按**实付美元**入账（PWYW $1–$200）→ `credit_usd` |
| 超量扣费 | `pipeline/billing.py::plan_claim/split_charge` 用 `TIER_LIMITS[tier]["over_price_per_1k"]`（USD），扣 `api_keys.credit_usd` |
| 对外字段 | `vibe_balance` → `credit_usd` + `claim_quota{over_price_per_1k, wallet_usd}` |

档位与超量单价（现行 USD）：free 无超量 · starter $5/千条 · pro $3.5/千条。

---

## 2. 目标模型（提案）

### 2.1 两个钱包，各自同币种进出

| 钱包 | 资金来源 | 超量扣费币种 |
|---|---|---|
| **USD 钱包** `credit_usd`（已有） | Creem（$1–$200，实付入账） | `$5 / $3.5 每千条`（不变） |
| **CNY 钱包** `credit_cny`（新增） | 微信（¥1–¥1000，**¥1 = ¥1，不再折算**） | `¥? / 每千条`（见 §2.2，待你定） |

- 微信充值不再换算：付 ¥100 → `credit_cny += 100.00`。汇率彻底离开充值路径（只留在"档位定档"的历史说明里）。
- Creem 充值不变。

### 2.2 人民币超量单价（**待你定**）

对齐美元侧的"超量/含额度"比例（约 1.3 倍），建议：

| 档位 | 含额度单价 | 建议超量单价 | 倍数 |
|---|---|---|---|
| Starter | ¥99 ÷ 5,000 = ¥19.8/千条 | **¥25 / 千条** | 1.26× |
| Pro | ¥399 ÷ 30,000 = ¥13.3/千条 | **¥18 / 千条** | 1.35× |

（美元侧：Starter $3.8/千条 → $5 = 1.32×；Pro $2.63/千条 → $3.5 = 1.33×）

### 2.3 扣哪个钱包（**待你定**）

三个方案：

- **(A) 按档位来源渠道（推荐）**：账号用微信订阅 → 超量扣 CNY 钱包；用 Creem 订阅 → 扣 USD 钱包。
  实现：`set_tier` 时把 `provider` 记成 `api_keys.billing_currency`（wechat→cny / creem→usd）。
  **该钱包不足时回退到另一个钱包**（对老用户友好——他们可能只有旧 USD 额度）。
- **(B) 固定顺序**：先扣 USD，不够再扣 CNY（实现最简，但中国用户的人民币额度会被"美元额度"插队，语义怪）。
- **(C) 账号显式选结算币种**：账户页/接口让用户选，最明确，但要多一处 UI + 一个字段。

### 2.4 存量余额（**待你定**）

历史上微信充值过的账号（含内部测试账号）现有的是 **USD 额度**（按 7.2 折算而来）。
建议：**保持为 USD 额度不动**（历史凭证不改），并在 (A) 方案下允许"CNY 钱包不足时回退用 USD"，
两者都能花掉；不做汇率反向折算。

---

## 3. 改动清单（确认后执行）

| 层 | 改动 |
|---|---|
| DB | `api_keys` 加 `credit_cny REAL DEFAULT 0`（`_migrate_add_column` 既有机制）+ `billing_currency TEXT DEFAULT 'usd'`；`credit_logs` 加 `currency TEXT DEFAULT 'usd'` + `amount_cny REAL DEFAULT 0`（审计/对账按币种分别汇总） |
| `internal_api.py` | `add_credit` 增 `currency`（缺省由 `provider` 推导：wechat→cny / creem→usd）；写对应钱包列；`set_tier` 记录 `billing_currency` |
| `payment/order_service.py` | 微信充值入账改 `credit_cny += amount_cents/100`（去掉 `/720`）；`Settings.topup_usd_per_cny_divisor` 随之退场 |
| `creem_payment` | 不变（USD 实付入账，显式 `currency=usd`） |
| `pipeline/billing.py` | `TIER_LIMITS` 增 `over_price_per_1k_cny`（starter/pro）；`plan_claim/split_charge` 增币种参数（金额单位仍是"毫"：USD 用 mills=1/1000 美元，CNY 用 1/1000 元） |
| `mcp_server.py` | `vibe_leads` 按 `billing_currency` 选钱包（+回退）；`vibe_balance` 返回 `wallets{usd,cny}` + 币种感知的 `over_price_per_1k`；`vibe_leads` 的 `billing` 块带币种 |
| 站点 | 中国 tab：钱包说明改"充值 ¥1 = ¥1 额度，超出按 ¥25（Starter）/ ¥18（Pro）每千条扣"；Global tab 不变 |
| 文档 | 计费规范增"钱包分币种"段；`mcp-service-guide` + skill `references/billing(.zh-CN)` 同步；runbook §8 记录部署与验证 |
| 测试 | `scripts/test_billing.py`（CNY 档位的 plan_claim/split_charge）、`payment/tests`（充值入账不再换算）、新增"币种选择 + 回退"用例 |

**部署面**：境外 mcp-server + internal_api（`credit_cny` 迁移 + 计费逻辑）、国内 vibedollar-pay（充值入账）、站点；全部备份 + 断言 + 冒烟。

---

## 4. 风险与回滚

- **迁移**：`ALTER TABLE ADD COLUMN`（SQLite/PG 桥均支持，默认 0）→ 不回填、不改历史；`credit_usd` 语义不变。
- **计费逻辑**：免费额度内不涉及钱包；只有**超量**才会走到币种选择 → 影响面小且可单测覆盖。
- **回滚**：把 `billing_currency` 全置 `usd` 即恢复旧行为（新列留着不影响）。
- **对账**：`credit_logs.currency` 让"人民币充值"和"美元充值"分开汇总，退款口径清晰。

---

## 5. owner 决策（2026-09-10 晚）与实施状态

| 问题 | 决策 | 实施 |
|---|---|---|
| 人民币超量单价 | **Starter ¥25/千条 · Pro ¥18/千条** | `pipeline/billing.py::TIER_LIMITS[*].over_price_per_1k_cny` |
| 超量扣哪个钱包 | **用户自己选结算币种**（`vibe_set_currency`） | `api_keys.billing_currency` + `_settlement_currency()` 解析（未选时按"单边有钱→币种 / 订阅渠道 / 兜底 usd"自动） |
| 存量美元额度 | **折成人民币余额（按 7.2）** | `scripts/migrate_wallet_split.py`：18 个账号 $146.45 → **¥1054.44**，快照 `api_keys_wallet_snapshot_20260911_002313` |

实施范围（已上线，2026-09-11 00:22–00:23）：

- `vibedollar_v2/pipeline/billing.py`：`over_price(tier, currency)` + `limits_for()`；`plan_claim/split_charge` 参数改 `wallet` + `currency`，返回 `charge`（原 `charge_usd`）；`TIER_LIMITS` 增 `over_price_per_1k_cny`。
- `vibedollar_v2/mcp_server.py`：`api_keys.credit_cny` / `billing_currency` 迁移；`credit_logs.currency` / `amount_cny`；新工具 **`vibe_set_currency`**；`_settlement_currency()` / `_wallet_of()`；`vibe_leads` 按币种单价与钱包扣费；`vibe_balance` 返回 `wallets{}` + `settlement_currency(_source)` + `claim_quota{currency, wallet}`。
- `internal_api.py`：`AddCreditRequest` 增 `currency` + `amount_cny`（缺省按 provider 推导）；按币种写钱包与流水；单次上限 USD 200 / CNY 1000。
- `payment/`（微信）：充值入 **CNY 钱包**（`amount_cents/100`，不再 ÷7.2）；`Settings.topup_usd_per_cny_divisor` 退场。存量 welcome 单显式 `currency='usd'`。
- 站点：账户页显示双钱包 + 结算币种选择器（调 `vibe_set_currency`）；工作台侧栏余额按结算币种显示；定价页中国 tab 超量改 ¥25/¥18。
- 测试：`scripts/test_billing.py`（72 例）、`scripts/test_wallets_smoke.py`（30 例）、`payment/tests`（143）、`creem_payment/tests`（148）、`tests/test_internal_api*.py`（56）全绿。

线上验证（MCP 实测，pro 账号）：`credit_cny=0.36 / credit_usd=0`、`settlement_currency=cny(wallet)`、
`wallets.cny.over_price_per_1k=18.0`、`vibe_set_currency('usd'/'cny'/''))` 三态正确、
`vibe_leads` 返回 `billing{currency:'cny', over_price_per_1k:18.0, wallet:0.36}`；
CNY 扣费 SQL（UPDATE + credit_logs INSERT）在生产库事务内验证通过并回滚。


### 5.1 真金端到端验证：¥1 微信充值（2026-09-11 02:10）

上线后第一次用真钱跑完整链路（此前只有 DB 层事务验证）。证据：

| 环节 | 证据 |
|---|---|
| 下单（站点同款接口 `POST /pay/native`, tier=topup, amount_cents=100） | `out_trade_no=VDdffad77e96cd8d9c650f`；`code_url` 本地用 OpenCV 反解校验，与返回值逐字一致 |
| 微信回调 | `journalctl -u vibedollar-pay`: `{"event":"topup_applied", ..., "amount_cents":100, "credit_cny":1.0}`，紧跟 `POST /api/pay/notify 200 OK`（微信侧 IP 121.51.58.174） |
| 网关订单 | `payments.db`: status=SUCCESS, tier_applied=1, paid_at=2026-09-11T02:10:18, transaction_id=4500000317202609115835810702 |
| 钱包入账 | `api_keys.credit_cny` 0.36 → **1.36**（+¥1.00），`credit_usd` 保持 0 |
| 流水 | `credit_logs`: `amount_cny=1, currency=cny, provider=wechat, amount_usd=0` |
| 公网读回（`vibe_balance`, MCP） | `credit_cny=1.36`, `credit_usd=0`, `settlement_currency=cny(source=wallet)`, `wallets.cny.over_price_per_1k=18.0`, `claim_quota.currency=cny` |

结论：**付 ¥1 得 ¥1 人民币额度、不折汇率**，与对外口径一致；
同一次操作也顺带验证了轮换后的新 key 在充值链路里端到端可用。

超量扣费分支用真钱触发不了（该账号月额度 30,000 未耗尽），改用真实代码 + 真实库 + 事务回滚
验证，见下节 §5.2。

### 5.2 超量扣费真链路验证（2026-09-11，真实代码 + 真实库 + 事务全量回滚）

超量分支用真钱触发不了（该账号月额度 30,000），所以改用"真实代码 + 真实库 + 回滚"：
`scripts/overage_e2e_test.py` 直接 import 线上 `mcp_server`，把 `_init_db` 指向脚本自己开的
连接、并按实例屏蔽其内部 `commit()` 与 `finally: conn.close()`，在同一个未提交事务里造
fixture，然后调用**真实** `vibe_leads()`，断言计费/扣款/流水，最后 `rollback()`。

| 场景 | 结果 |
|---|---|
| pro + CNY 结算，月额度已用满 30,000，领 5 条 | 5 条全部超额：`charge=0.09`（¥18/千条 ×5），钱包 1.36 → **1.27**；流水 `amount_cny=-0.09 / currency=cny / provider=wallet-claim / credit_type=claim-over / provider_sub_id=371`；`usage_log` 记 `leads_used=5, cost_usd=0.09` |
| pro + CNY，月额度已用 29,998，领 5 条 | 免费 2 + 超额 3：`charge=0.054`，钱包 1.36 → **1.306**（跨过配额的一批会正确拆成免费/计费两段） |
| 强制结算币种 usd（钱包 $1.00），月额度已满，领 5 条 | `charge=0.0175`（$3.5/千条 ×5），`credit_usd` 1.00 → **0.9825**；流水走 `amount_usd` 且 `amount_cny=0` |

三个场景共 33 条断言全部通过。结束后用**新连接**复核：`credit_cny` 仍 1.36、`credit_usd` 仍 0、
`billing_currency` 仍为空、该账号 `usage_log` 仍 0 行、`credit_logs` 仍只有历史 2 条
（8-13 的 welcome_credit + 本次 ¥1 充值）—— **生产库零残留**。