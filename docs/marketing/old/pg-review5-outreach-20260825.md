# PG 生产期 Review 5 — 核实报告（2026-08-25 19:00）
> **状态**: 历史（技术 review）

> 范围: 营销邮件 (outreach_mail) / 营销订阅 (subscribe.py) / 上限逻辑
> 结论预览: M1 升级(日志静默失效) / M2 降级(key 真实有效) / M3 降级(残留注释)

---

## 一、核实结果（3 项——2 项比预想乐观）

### M1 🟠 outreach_mail 日志 — 不是分裂，是【从未写入】（升级）
```
确认: scripts/outreach_mail.py _log_send 用 sqlite3.connect(
  os.environ.get("VIBEDOLLAR_DB", "")) — 且 `if not db: return` 跳过
实测: 生产 .env 无 VIBEDOLLAR_DB (0 行) → db 空 → 日志直接跳过
  SQLite outreach_log 表不存在 (从未建) | PG outreach_log 表不存在
→ 现状: 发件日志【静默全丢】(退信/回复监控前提缺失) —
  比"写 SQLite 分裂"更基础 (日志功能失效)
修法: _log_send 改 db_conn() + 幂等建表 (PG 模式写 PG outreach_log)
  — 发件日志恢复 (退信/回复自动化前提)
```

### M2 🟠 MKT_KEYS 硬编码 — 降级为🟡（key 真实有效）
```
确认: subscribe.py L19 硬编码 vibedollar_mkt_01-08_ + "m"*24
实测: mkt_01~08 全部【真实存在】于 PG api_keys — tier=pro ✅
  (is_marketing=1 共 8 个 — 真实注册的营销占位账号)
→ 订阅管线【可跑】(key 有效 — 不会 401) — M2 核心担忧不成立
剩余: 硬编码 key 可维护性/安全性 (固定格式 m×24 弱密钥) —
  建议环境变量注入 (MKT_KEYS) — 低优先级
```

### M3 🟡 订阅上限 10 vs starter 2 — 降级为残留（账号全 pro）
```
确认: subscribe.py L91 `< 10` (pro 上限) + SUBSCRIPTION_LIMIT 定义
  未用于判断 + 注释 "starter 2"
实测: 营销账号 (mkt_01-08) 全 tier=pro → 10 上限与账号真实 tier
  【一致】— 判断正确
→ 矛盾是"SUBSCRIPTION_LIMIT 定义 + 注释"残留 (文档/定义过时) —
  清理即可 (判断本身无误)
```

## 二、修复建议（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| M1 | _log_send 改 db_conn() + 幂等建表 (恢复发件日志) | scripts/outreach_mail.py | ~5 行 |
| M2 | MKT_KEYS 环境变量注入 (替代硬编码) | subscribe.py | ~3 行 |
| M3 | 清理 SUBSCRIPTION_LIMIT 残留定义/注释 | subscribe.py | ~2 行 |

## 三、结论
```
营销链路: 订阅可跑 (key 有效) ✅ — 发件日志静默失效 🔴 (M1 升级)
修复 M1 (日志恢复 — 退信/回复监控前提) 优先; M2/M3 清理
```

*状态: 核实报告 (2026-08-25 19:00) | 待审阅*