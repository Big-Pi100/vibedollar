# PG 生产期 Review 2 — 核实报告（2026-08-25 17:15）

> 范围: 词驱动 FTS 残留 / 熔断 429 冲突 / run_log 清理 / DB 归属
> 结论预览: B1 潜伏(管线已绕过) / B2 确认(静默失败) / D1 影响有限 / D2 无问题

---

## 一、核实结果

### B1 🔴 词驱动 FTS5 在 PG 下失效 — 确认但【管线层已绕过】
```
确认:
  fts_match PG 实测: syntax error at or near "MATCH" — 被调即炸
  post_store_fts PG 表 = 普通表 (title, body) — 无 FTS 语义
  兼容桥吞 VIRTUAL TABLE 建表 → 影子表从未在 PG 建
但: run_pipelines PG 模式走 post_driven_match (帖驱动, L61-64) —
  product_match (词驱动 fts_match) 不被调用 ✅
→ 影响: 潜伏风险 (SQLite 模式/手动调 --pipeline/未来误调才炸)
  当前生产 PG 管线不触发 ✅
```

### B2 🔴 rebuild_fts_daily PG 下炸 — 确认（静默被吞）
```
实测: rebuild_fts_daily → column "rowid" does not exist
  (INSERT INTO post_store_fts(rowid,...) — PG 无 rowid)
run_daily 里 try/except 吞掉 → 每日静默失败 (无害空转 — 帖驱动不用 FTS)
→ 应修: PG 分支跳过 (帖驱动无需 FTS 重建) 或 tsvector 重建
```

### D1 🟠 429 vs 熔断 — 影响有限（语义修正建议）
```
修正: 词搜 429 快速失败【不写熔断】(grep 确认 word_pool/providers
  无 update_circuit — 熔断只在 sub_pull 拉取路径)
熔断: 连续失败≥阈值 → open; 首次成功即恢复 (无固定冷却)
→ 影响: 仅当限流窗口覆盖拉取时段 → 拉取计失败 → 可能误熔断
  (但 429 期间反正拉不到 — 熔断跳过等价; 解除后首次成功即恢复)
→ 建议: 拉取路径 429 不计失败 (限流≠故障) — 低优先级优化
```

### D2 🟠 run_log 清理 SQL — 实测【无问题】
```
cleanup PG 模式实测: {detail_deleted: 0, summary_deleted: 0} — 正常
(IN (?,?,...) 占位符兼容桥转换正确 ✅)
```

### O3 📋 run_log DB 归属 — 实测【在 PG】（文档过时）
```
run_log 实际已迁 PG (迁移 50 表含 run_log — PG 6257 行)
文档 §五-l "run_log 留 SQLite" 过时 → 需更新
(本会话已修巡检心跳查询 SQLite→PG)
```

## 二、修复建议（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| B1+B2+O4 | fts_match/_rebuild_fts/init_tables 加 is_pg() 分支 (PG 跳过 FTS5 路径) | post_store.py | ~10 行 |
| D1 | 拉取 429 不计熔断失败 (pull_sub ok 判定区分 429) | sub_pull.py | ~4 行 |
| O3 | 文档 run_log 归属更新 (PG) | scaling-architecture 五-l | ~2 行 |

## 三、结论
```
B1/B2 是"潜伏/静默"问题 (PG 帖驱动主路径不受影响 — 每日 rebuild 空转无害)
D1 影响有限 (熔断首次成功即恢复) | D2 无问题
生产安全 ✅ — 建议修复 (防 SQLite 回切/手动调用路径踩雷)
```

*状态: 核实报告 (2026-08-25 17:15) | 待审阅*
