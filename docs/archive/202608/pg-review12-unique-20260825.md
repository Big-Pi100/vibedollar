# PG 生产期 Review 12 — 核实+修复报告（2026-08-25 22:50）

> 范围: 迁移脚本丢 UNIQUE 约束 (非 PK 唯一约束全丢)
> 结论: 实锤 (lead_pool 15.1万重复正在发生) — 热修+根治完成

---

## 一、核实结果（生产实测 — 全实锤）
```
lead_pool: 仅 pkey — 无 UNIQUE(sub_id,url) | 重复行 151745 (生产正在发生)
credit_logs: 无任何约束 (连 PK 都没 — mcp 模板漏 UNIQUE + 迁移丢)
products: 无约束 (name UNIQUE 丢 — 当前 0 重名潜伏)
→ add_credit ON CONFLICT 无约束可命中 → 充值仍不可用 (四层链路之四)
```

## 二、修复（三层）
```
1) 生产热修 ✅:
   lead_pool 去重 (151745 → 0 重复, 总数 50085) + UNIQUE(sub_id,url)
   products + UNIQUE(name) | credit_logs + UNIQUE(provider,provider_sub_id)
2) 代码兜底 ✅: mcp_server credit_logs 模板补 UNIQUE (对齐 internal_api)
3) 迁移脚本根治 ✅: build_pg_schema 解析 UNIQUE (表级 UNIQUE(...) +
   列级 X TYPE UNIQUE 均转 CONSTRAINT; 去重) + import re (缺失导致
   NameError 被 except 吞 — 解析静默不生效) + BIGSERIAL 不提前 return
   重放验证: 5 场景 (lead_pool/credit/列级/无/TextPK) 全正确
```

## 三、验证
```
add_credit 全链路: 第1次 credit_added=True (入账 $0.01) | 第2次
  duplicate=True (幂等) | credit_logs 1 行 | 余额 0.01 ✅
```

## 四、为什么 11 轮没暴露
```
迁移脚本只迁列+PK (PRAGMA table_info 无 UNIQUE) — 静默丢失;
lead_pool 重复靠 INSERT OR IGNORE 去重 — 无约束则重复插入 "成功"
(看起来正常); 营销账号 is_marketing 绕过扣费 → 重复积累未触发
```

*状态: 核实+修复 (2026-08-25 22:50) | R12 闭环 — 充值链路四层全通*
