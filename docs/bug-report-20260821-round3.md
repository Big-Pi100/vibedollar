# vibedollar 全项目 Bug 审查（第三轮）— 核实报告

> **日期**: 2026-08-21 00:54
> **性质**: 用户提供第三轮审查报告 → 逐项代码核实 → 修复方案 → 已实施（2ad8e33）
> **范围**: metrics.py / llm_scorer / providers / post_store FTS / sub_system / run_log / 根 mcp_server 计费 / 前轮修复复核

---

## 核实总览（8 项 → 7 成立 / 1 无问题）

| # | 严重度 | 标题 | 核实 | 修复方案 |
|---|--------|------|------|---------|
| G1 | 🔴 | get_delivered_detail 回访计数滞后 1 | ✅ 成立 | UPDATE 后重读/返回 +1 |
| G2 | 🔴 | 双 mcp_server 并发写计费表 | ✅ 成立（低概率）| v2 扣费加原子守卫 |
| G3 | 🔴 | v2 超额扣费无余额守卫（可负余额）| ✅ 成立 | UPDATE ... AND credit_usd >= ? |
| H1 | 🟠 | 换血可能替换刚生成的新 sub | ✅ 成立 | 替换前排除交集 |
| H2 | 🟠 | run_log n2 .format 风格不一致 | ✅ 无害 | 可选统一 f-string |
| H3 | 🟠 | llm_usage caller 归因失真 | ✅ 成立 | batch_score 显式传 caller |
| I1 | 🟡 | mark_leads 空列表 SQL 崩 | ✅ 成立 | 空列表早返回 |
| I2 | 🟡 | _v3_immediate LLM 翻译 | ✅ 无问题（线程内不阻塞）| 排除 |

---

## 🔴 G1: 回访计数滞后 1（数据不一致）

**核实**（pipeline/metrics.py L61-79）：
```
SELECT row[7]=revisit_count（旧值）→ UPDATE revisit_count+1 → 返回 row[7]（旧值）
→ 每次返回"更新前"的值，永远滞后 1
→ 北极星指标（回访率）系统性偏小；e2e 测试 0→1 恰好掩盖（第一次返回 0 对）
```

**修复方案**：返回 `row[7] + 1`（或 UPDATE 后重读）。

## 🔴 G2 + G3: 双 server 并发写 + v2 扣费无原子守卫（合并处理）

**核实**（vibedollar_v2/mcp_server.py L673 vs 根 mcp_server.py L567）：
```
根 v1:  UPDATE api_keys SET credit_usd = credit_usd - ? WHERE api_key=? AND credit_usd >= ?（原子守卫 ✅）
v2 扣费: UPDATE api_keys SET credit_usd = credit_usd - ? WHERE api_key=?（无守卫）
→ 并发（v2 扣费 + v1 充值 / 两请求同时扣费）: 先读后扣（if bal < price: error）
  → 两请求同时读到 bal=0.06 → 都扣 → credit_usd = -0.04（负余额）
两进程同库（SQLite WAL 写锁串行化，无数据损坏；扣费精度问题真实）
```

**修复方案**（G3 为主，G2 缓解）：
```python
cur = conn.execute(
    "UPDATE api_keys SET credit_usd = credit_usd - ? "
    "WHERE api_key=? AND credit_usd >= ?",
    (OVER_QUOTA_PRICE, key, OVER_QUOTA_PRICE))
if cur.rowcount == 0:
    errors.append({...余额不足...}); continue
```

## 🟠 H1: 换血可能替换刚生成的新 sub

**核实**（sub_system.py）：
```
replace_targets = 低效 sub 列表 → for sub in replace_targets[:len(new_subs)] → retired
LLM 生成的新 sub 可能与被替换 sub 相同（低效 sub 恰好被推荐）
→ retired 后 ensure_sub 立即复活（词搜发现）→ 换血空转
```

**修复方案**：`replace_targets = [s for s in replace_targets if s not in new_subs]`（排除交集）。

## 🟠 H3: llm_usage caller 归因失真

**核实**（pipeline/llm_scorer.py L77-129）：
```
_score_one 内调 _record_usage → _record_usage 用 inspect.stack()[2].function
→ ThreadPoolExecutor 线程内 stack[2] 恒为 _score_one/线程包装 → caller 失真
→ llm_usage 的 caller 聚合全归 _score_one，无法区分产品/调用方
```

**修复方案**：`_record_usage(..., caller="score:" + product[:20])` 显式传参（batch_score 内传 product）。

## 🟡 I1: mark_leads 空列表 SQL 崩

**核实**（pipeline/metrics.py L50-53）：
```
"IN (%s)" % ",".join("?" * len(lead_ids)) — lead_ids 空 → IN () 语法错误 → 500
```

**修复方案**：`if not lead_ids: return {"ok": True, "updated": 0}`。

## 🟠 H2 / 🟡 I2 — 核实结论

```
H2: run_log cleanup n2 用 .format()（参数化正确，无注入风险）— 仅风格不一致，无害
I2: _v3_immediate 在 daemon 线程内（含 LLM 翻译），不阻塞订阅响应 — 无问题
```

## ✅ 前轮修复复核（全部正确）

```
B1-D4 / E1-E3 / F1-F2 / D5 / E6 / 1ebd775 / d184a1e — 20+ 项全部正确落位
（D5 幂等 / F1 废弃标注 / E6 无匹配词记录 — 复评 3 小修 ✅）
```

## 修复优先级（建议）

1. **立即**：G3（负余额，计费核心）→ G1（北极星指标偏差）
2. **本周**：H3（成本归因）→ I1（空列表崩）→ H1（换血空转）
3. **可选**：H2（风格统一）

## 审批状态

- [x] G1 ✅ 已修复（返回 row[7]+1）
- [x] G3 ✅ 已修复（ROUND 原子守卫 + rowcount==0 区分判定）
- [x] H1 ✅ 已修复（替换前排除交集）
- [x] H3 ✅ 已修复（_record_usage 加 caller 参数，_score_one 显式传）
- [x] I1 ✅ 已修复（空列表早返回）
- [x] H2 ✅ 已修复（f-string 统一）
