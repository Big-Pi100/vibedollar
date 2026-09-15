# PG 生产期 Review 6 — 核实报告（2026-08-25 19:35）

> 范围: 支付/充值链路 (internal_api + payment) 与 PG 主系统一致性
> 结论预览: 架构分裂【确认】但生产【未触发】— 无资金错位 (当前零交易)

---

## 一、核实结果（架构 bug 确认 + 生产未触发）

### 🔴 支付链路 SQLite/PG 脱节 — 确认（架构真实问题）
```
确认:
  internal_api.py L92-93: DB_PATH = VIBEDOLLAR_DB_PATH (默认 mcp_store.db)
    — 无 db_conn/psycopg (grep 零命中) — 充值/置 tier 写 SQLite
  payment 回调: internal_client → POST /internal/set_tier + add_credit
    (HTTP 到 8771) → internal_api 写 SQLite
  v2 主系统 (PG): vibe_balance/限流读 PG api_keys
→ 架构: 充值写 SQLite api_keys — 主系统读 PG — 【若发生交易即脱节】
```

### 但生产【未触发】— 无资金错位（关键实测）
```
实测:
  SQLite 付费/升级账号 29 = PG 29 (一致)
  SQLite 最新 2026-08-24 17:02 = PG 17:02 (迁移快照 — 无迁移后交易)
  credit_logs SQLite 6 = PG 6
  internal_api 48h 日志: set_tier/add_credit 调用 0 次
→ 生产支付链路自迁移后【未被调用】(充值 $0/升级 0 — 测试阶段)
→ 无资金错位 — 用户未付钱场景未发生 — 当前资金安全 ✅
```

### 影响定级修正
```
用户判断"生产事故级(若已上线)" — 核实: 支付未实际交易 (产品早期)
→ 潜在事故级 (架构 bug 真实) — 但当前未造成资金/服务错位
→ 修复优先级: 高 (上线前必修 — 用户付钱前必须接通 PG)
```

## 二、修复建议（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| P1 🔴 | internal_api 改 db_conn() 双后端 (充值/置 tier 写 PG 与主系统同库) | internal_api.py | ~10 行 |
| P2 🔴 | internal_api 的 _init 建表/迁移 (api_keys/credit_logs/subscriptions) PG 兼容 | internal_api.py | ~5 行 |
| P3 🟡 | 支付网关 (payment) 回调后验证 (internal 返回后查 PG 确认生效) | payment/internal_client.py | ~3 行 |

## 三、结论
```
支付链路架构分裂真实 (充值写 SQLite 主系统读 PG) — 但生产零交易
  未触发 (无资金错位 — 29/29 一致 + 48h 零调用)
上线前必修 (P1/P2) — 修复后充值/升级写 PG — 与主系统同库
```

*状态: 核实报告 (2026-08-25 19:35) | 待审阅 — 建议上线前实施*
