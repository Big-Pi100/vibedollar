# PG 生产期 Review 4 — 核实报告（2026-08-25 18:25）

> 范围: 行业词库链路 (words_to_pool) / ref_count 语义 / 脚本 PG 模式
> 结论预览: 2 bug 确认但【当前未触发】(词未分裂/ref_count 未膨胀) — 下次运行触发

---

## 一、核实结果

### W1 🔴 words_to_pool 写 SQLite — 确认（O1 同类遗漏）
```
确认: scripts/industry/words_to_pool.py L6 import sqlite3 / L11
  sqlite3.connect(DB) — 行业词→词池桥写 SQLite
对比: 同目录 seed_words/map_products/verify_mapping 已 db_conn —
  words_to_pool 漏改 (O1 只修了 startup_pipeline)
现状: SQLite 行业词入池 1880 | PG 1883 (未分裂 — 差异 3 个词)
  → 当前未实际分裂 — 下次手动跑 words_to_pool → 写 SQLite → 分裂开始
影响: 词搜 (PG 模式) 读 PG word_queue — SQLite 新行业词入池失败
```

### W2 🟠 ref_count 叠加逻辑 — 确认（潜在膨胀）
```
确认: words_to_pool L28 `SET ref_count=ref_count+?` (叠加)
  每次运行全量 COUNT 当前引用 (refs) 再 += → 词已存在时翻倍
对比: 语义应为重算 (`SET ref_count=?`) — word_pool 侧 ref_count+1
  是"新引用到来"语义 (不同), words_to_pool 全量重算应直接赋值
现状: PG 抽查 8 词 ref_count = 实际引用 (未膨胀 — 只跑过 1 次)
  → 当前未触发 — 下次运行 2 倍膨胀 → 词搜优先级错乱
```

### W3 🟡 3 脚本无显式 PG 模式 — 确认
```
seed_words/map_products 用 db_conn (默认模式=环境变量) —
  手动跑时环境未设 → 默认 sqlite → 又写 SQLite!
verify_mapping 有 setdefault("VIBEDOLLAR_DB_MODE", "postgres") ✅
→ 建议 3 脚本统一 setdefault (同 verify_mapping)
```

## 二、修复建议（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| W1 🔴 | words_to_pool sqlite3.connect → db_conn() 双后端 | words_to_pool.py L6/L11 | ~3 行 |
| W2 🟠 | `SET ref_count=ref_count+?` → `SET ref_count=?` (重算) | words_to_pool.py L28 | 1 行 |
| W3 🟡 | 3 脚本 (words_to_pool/seed_words/map_products) 显式 setdefault PG | 3 文件 | 各 1 行 |

## 三、结论
```
行业词→词池链路 (words_to_pool 是唯一桥) 有 2 个潜在 bug —
  当前未触发 (数据一致/未膨胀) — 下次手动跑时同时触发
修复 (6 行) 后可安全运行 — 且补跑一次 PG 版让行业词正式入池
```

*状态: 核实报告 (2026-08-25 18:25) | 待审阅*
