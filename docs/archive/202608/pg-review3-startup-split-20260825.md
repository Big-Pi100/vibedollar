# PG 生产期 Review 3 — 核实报告（2026-08-25 17:40）

> 范围: 营销管线 (startup_pipeline) / V2 后台残留 / 迁移完整性
> 结论预览: 数据分裂【潜在非实际】/ V2 后台【生产已关闭】/ 迁移已含营销表

---

## 一、核实结果

### 核心确认: startup_pipeline 写 SQLite（真）+ 但【当前未分裂】
```
确认:
  scripts/startup_pipeline/db.py L19: sqlite3.connect(DB) — 营销管线
    5 脚本 (collect/extract/subscribe/email_gen) 全走 SQLite
  PG startup_pipeline 表存在 (迁移含营销表) — 111 行
实测两边:
  SQLite 111 行 | 最新 2026-08-24 12:58
  PG     111 行 | 最新 2026-08-24 12:58
  → 一致 (迁移快照) — 营销管线自迁移后【未再运行】(无调度/无调用方 —
    grep 确认 v3_scheduler/主脚本都不调 — 纯手动脚本)
→ 判定: 🔴 潜在分裂 (一旦手动跑营销脚本 → 写 SQLite → 分裂开始)
  非实际分裂 ✅ 当前数据安全
```

### V2 后台路径 — 生产已关闭 ✅
```
确认: mcp_server L1171 `if os.getenv("V3_SWITCH") != "1": start_backend()`
生产: /opt/vibedollar/.env V3_SWITCH=1 ✅ → V2 后台不启动
→ 双后台风险当前不存在 (环境变量正确)
→ 残留风险: 若未来 .env 丢失/未设 → V2 后台启动 → 双写竞争
  (建议 O2: 默认不启动, 显式 V3_SWITCH!=1 才启动 — 防环境漂移)
```

### 迁移完整性 — 营销表已迁 ✅
```
确认: PG 57 表含 startup_pipeline (111 行) + outreach_queue 等营销表
  (迁移覆盖营销表 — 分裂根源是脚本仍写 SQLite, 非迁移遗漏)
```

## 二、修复建议（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| O1 🔴 | startup_pipeline/db.py 改 db_conn() 双后端 (PG 模式写 PG — sub_id 关联成立) | scripts/startup_pipeline/db.py | ~5 行 |
| O2 🟠 | mcp_server L1171 默认不启动 sub_backend (V3 主路径 — V3_SWITCH!=1 显式回滚才启动) | mcp_server.py | ~3 行 |
| O3 🟡 | 巡检加营销管线 DB 归属检查 (SQLite vs PG 行数对比) | ops_check.py | ~6 行 |

## 三、结论
```
主系统健康 — 营销管线是独立手动脚本 (写 SQLite 但迁移后未运行)
数据当前一致 ✅ — 修复 O1 防"下次手动跑营销脚本"时开始分裂
O2 防环境漂移 (V3_SWITCH 丢失 → 双后台) | O3 监控防御
```

*状态: 核实报告 (2026-08-25 17:40) | 待审阅*
