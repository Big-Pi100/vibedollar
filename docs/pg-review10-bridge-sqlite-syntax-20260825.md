# PG 生产期 Review 10 — 核实报告（2026-08-25 20:45）

> 范围: _convert_sql 未覆盖的 SQLite 专属行为 (lastrowid / BEGIN IMMEDIATE / 标量 MAX)
> 结论预览: 3 项🔴 全部实锤确认 — 同一根因 (桥接层方言漏网)

---

## 一、核实结果（3 项全部代码实锤 ✅）

### P0-1 🔴 sub_id 恒 0 — 确认
```
实锤: db.py L151/195 _PgCursor.lastrowid = 0 (硬编码)
  + L251 self.lastrowid = cur.lastrowid (存 PgConn 实例 — 调用方拿不到)
  + mcp_server L709 sub_id = cur.lastrowid (cur 是 _PgCursor → 恒 0)
下游: UPDATE product_subs WHERE id=0 (0 行) → 即时线程 _product_id(0) 失败
  → scheduler _product_id(真实id)=0 → 词表挂真实 products.id → 0 候选
  → 返回 subscription_id=0 → vibe_leads(0) 查空
修法: INSERT ... RETURNING id + fetchone()[0] (SQLite 3.35+/PG 双兼容)
```

### P1-2 🔴 BEGIN IMMEDIATE → PG 语法错 — 确认
```
实锤: internal_api L381-383 isolation_level=None + BEGIN IMMEDIATE
  (SQLite 写锁语义 — PG 无此修饰符 → syntax error → add_credit 500
  → 支付网关永久重试 — 支付一上线即断)
修法: PG 模式跳过 BEGIN IMMEDIATE (psycopg2 非 autocommit 自动事务
  + commit 生效 — set_tier 已验证隐式事务 OK)
```

### P1-3 🔴 MAX(a, 0) 标量 → PG 无此函数 — 确认
```
实锤: word_optimizer L326 UPDATE kw_feedback SET avg_score =
  MAX(avg_score + ?, 0) — SQLite 双参数标量 — PG max() 仅单参数聚合
  → function max(numeric, integer) does not exist → 每日回灌炸
  → sent 过期清理/rejected 清理连带不执行
修法: GREATEST(avg_score + ?, 0) (SQLite 3.38+/PG 双兼容)
```

## 二、观察项确认

```
- db.py L6 注释 LIKE→ILIKE 未实现 (doc-vs-code) — 影响面小
  (数字 ts/代码写死模式无大小写敏感 — sub_backend 非主路径)
- deploy/ 无 internal_api.service.d/pg.conf 仓库版 (生产 VPS 有 —
  上轮 P1 已建 — 仓库未入库) — 补说明
```

## 三、修复方案（待审批 — 3 项均生产必炸级）

| # | 修复 | 位置 | 改动 |
|---|------|------|------|
| P0-1 | INSERT RETURNING id (替代 lastrowid) | mcp_server L709 区 | ~4 行 |
| P1-2 | PG 跳过 BEGIN IMMEDIATE | internal_api add_credit | ~4 行 |
| P1-3 | MAX(a,0) → GREATEST(a,0) | word_optimizer L326 | 1 行 |

*状态: 核实报告 (2026-08-25 20:45) | 3 项全实锤 — 待审阅实施*
