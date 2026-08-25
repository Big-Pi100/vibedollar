# PG 生产期 Review 11 — 核实+修复报告（2026-08-25 22:30）

> 范围: _PgCursor.rowcount 恒 0 (桥接层属性未转发 — 静默腐化)
> 结论: 根因实锤 + 一处修复全群解除 (8 处业务断点)

---

## 一、根因实锤
```
db.py PgConn.execute: self.lastrowid 更新但 return _PgCursor(cur, self._conn)
  — _PgCursor.__init__ rowcount=0 硬编码 → psycopg2 真实 rowcount 从未转发
→ PG 下所有 cur.rowcount 读 0 (SQLite 正常)
```

## 二、业务断点 (8 处 — 2 P0 / 3 P1 / 3 P2)
```
🔴 P0 internal_api:407 add_credit 幂等 rowcount==0 → 充值/欢迎金
      永远命中 duplicate → 永不入账 (P1-2 语法修好后才暴露)
🔴 P0 internal_api:452 UPDATE 0 行判断 → 恒 404
🟠 P1 mcp_server:991 扣费守卫 → 配额用完恒报"余额不足" (超额评分废)
🟠 P1 mcp_server:1069 分歧回复 → 恒"未找到" (校准交互废)
🟠 P1 word_pool:106 remove_kw → 恒 not active (词表只增不减/渐进膨胀)
🟡 P2 sub_pull:106 new_subs 信号失真 | product_match 统计失真
🟡 P2 post_store:150/186/301 新帖数恒 0 (入库正常仅统计失真)
⚪ P3 报告数字失真 (scheduler/optimizer/run_log)
```

## 三、为什么 11 轮没暴露
```
营销账号 is_marketing → 不写 delivered_log → used=0 → 恒配额内免费
  → 绕开扣费守卫 | 支付零交易 → add_credit 未被调 | remove_kw 静默
  | 统计失真不阻断主流程 → "看起来正常"的日志掩盖功能性 bug
```

## 四、修复 (一处全群生效)
```
db.py execute: pc.rowcount = cur.rowcount (psycopg2 真实行数)
  + pc.lastrowid 双保险 — 语义与 SQLite 对齐
  (INSERT OR IGNORE 冲突→0 / ON CONFLICT→0 / UPDATE 未匹配→0)
验证: 5 场景全部对齐 ✅
```

*状态: 核实+修复 (2026-08-25 22:30) | R11 闭环 — 一处修复 8 断点全解*
