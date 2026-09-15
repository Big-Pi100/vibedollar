# PG 生产期 Review 13 — 核实+修复报告（2026-08-25 23:10）

> 范围: 帖驱动增量匹配空转 (新帖 tsv 恒 NULL) + 增量断点
> 结论: P0 实锤 (16:00 后 1888 新帖全 tsv NULL) — 生成列热修 + 代码同步

---

## 一、核实结果（生产实测 — 全实锤）
```
post_store 24087 帖 | tsv NULL 2216 (最近拉取) | 16:00 后 1888 新帖 100% tsv NULL
→ p.tsv @@ websearch 对 NULL 不匹配 → 帖驱动增量候选枯竭 (日志无异常)
代码: 建表模板无 tsv 列 | upsert 不写 tsv | 仅 pg_sync_posts 手工补存量
```

## 二、修复
```
P0 ✅ 生成列热修: tsv 改 GENERATED ALWAYS AS (to_tsvector(title||body))
  STORED — DROP 旧列 + ADD 生成列 + GIN 重建 → tsv NULL = 0 (全量重算)
  新帖写入自动算 — 匹配实测命中 ✅
P0 ✅ 代码同步: post_store 建表模板 is_pg 分支加 tsv 生成列 (重建库一致)
P1 ✅ 增量断点: backfill 模块级 _LAST_PID (原每轮 0 全扫 — 2.4万帖 ×
  2593 词每 30min — 持续负载浪费; 现断点后只扫新帖)
P2 观察: websearch 坏词整帖跳过 (潜伏) / 帖驱动候选无反馈回流 (kw='')
```

## 三、验证
```
新帖 tsv 自动算 ✅ | tsv @@ 匹配命中 ✅ | 管线心跳正常 ✅
```

## 四、为什么 12 轮没暴露
```
tsv 在 pg_sync_posts 手工补过存量 (21870 有值) — 老帖匹配正常;
新帖增量 tsv NULL 静默跳过 (NULL @@ = NULL 不匹配) — backfill 跑着
0 新候选无报错 — 日志完全正常
```

*状态: 核实+修复 (2026-08-25 23:10) | R13 闭环 — 帖驱动增量恢复*
