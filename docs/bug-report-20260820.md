# vibedollar V3.1 全项目 Bug 审查报告（核实版 + 修复方案）

> **日期**: 2026-08-20 23:30
> **性质**: 用户提供审查报告 → 逐项代码核实 → 本文件为核实结论 + 修复方案（待审批）
> **状态**: 全部修复完成（B1-D3: 0d77cb0 / E1-E3: 5e64108 / D4 核实自愈）

---

## 核实总览

| # | 严重度 | 标题 | 核实 | 修复方案 |
|---|--------|------|------|---------|
| B1 | 🔴 | guard 与 optimize_daily 双闸门冲突 → 每日优化超上限 | ✅ **成立（比报告更重）** | guard 复用全局闸门 |
| B2 | 🔴 | rollback 产品名精确匹配 → 回滚静默失败 | ✅ 成立 | LOWER(TRIM) 归一 |
| B3 | 🔴 | trust_downgraded 返回类型错误 → 监控数字虚高 | ✅ **成立（比报告更重）** | 返回 downgraded 名单 |
| D1 | 🟠 | 增量水位 + 提频矛盾 → 5min 拉取风暴 | ✅ 成立 | 增量模式跳过提频 |
| D2 | 🟠 | ensure_sub 无条件复活 paused | ✅ 成立 | 仅 retired 复活 |
| D3 | 🟠 | interval==3600 误判 new_subs | ✅ 成立 | 加 created 字段 |
| D4 | 🟠 | weak 空配对空转 + 写误导日志 | ✅ 成立 | 空 weak → 新增模式 |
| E1-E3 | 🟡 | 抽检文本兜底 / FTS 双写窗口 / daily_output 无 sub_id 隔离 | 部分成立 | 见下 |

---

## 🔴 B1: guard 双闸门冲突 → 每日优化超上限（成本失控）

**核实**（commitment_guard.py L62-104 + word_optimizer.py L377-382 + v3_scheduler.py L331）：
```
guard（每 30min 在管线循环内跑）: _today_opt_count(api_key) ≥ DAILY_OUTPUT_CAP(6) 才停
  → 直接调 word_optimizer.optimize_product（不经全局闸门）
optimize_daily（每日 1 次）: _optimize_available()（全局 date 计数）≥ OPTIMIZE_DAILY_CAP(6) 才停

两闸门独立、同一 optimize_log 表、口径不同（api_key 级 vs 全局）
→ guard 每 30min 可对不同 api_key 各触发 ≤6 次 → 全局上限被绕过
→ 实际每日 LLM 优化调用 ≤ 6 × 活跃key数（如 6×10=60 次/天 vs 承诺 6）
```

**修复方案**：`commitment_guard.guard` 触发优化前先调 `word_optimizer._optimize_available()` 检查全局剩余配额（`today_done >= OPTIMIZE_DAILY_CAP → 跳过`）；或 guard 不再直接调 optimize_product，改为调 optimize_daily（统一闸门 + 缺口优先级）。

## 🔴 B2: rollback 产品名精确匹配 → 回滚静默失败

**核实**（word_optimizer.py L216）：
```
rollback_pending: "SELECT product_id FROM products WHERE name=?" — 精确匹配
optimize_product 写 kw_backup 的 product 参数可能含大小写/空格差异
（冷却查询做了 LOWER(TRIM) 归一，但 products.name 是原始名）
→ WHERE name=product 查不到 → continue → 该词永不回滚（kw_backup 永远 pending）
```

**修复方案**：`WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))`。

## 🔴 B3: trust_downgraded 返回类型错误 → 监控数字虚高

**核实**（word_optimizer.py L345-360）：
```
audit_sample 返回 "trust_downgraded": trusts（dict = 所有有 sys 评分的用户聚合，
  含未降权用户）；实际降权名单在本地 downgraded list 但未返回
v3_scheduler L176: len(au.get('trust_downgraded') or {}) → = 全部抽检用户数（虚高）
（报告称"巧合正确"——不成立：trusts 含全部用户，数字显著虚高，误导监控）
```

**修复方案**：返回 `"trust_downgraded": downgraded`（list，仅被降权用户）。

## 🟠 D1: 增量水位 + 提频矛盾 → 5min 拉取风暴

**核实**（sub_pull.py L135-165）：
```
增量模式（after=水位）: cur 全为新帖, prev 为旧水位帖 → inter≈0 → rate≈0
→ 走 "rate <= 0 → 提频 -5min" 分支（L160-162）
is_incremental 只在 cur_ids 空分支生效（L146-148），非空分支未跳过提频
→ 活跃 sub（持续有新帖）每轮都提频 → 快速降到 MIN_INTERVAL(5min)
→ 每 5min 打一次 ArcticShift → 422 限流风暴（正是 V3 要防的）
```

**修复方案**：`rate <= 0` 分支加 `is_incremental` 判断——增量模式且有新帖时**维持**当前间隔（新帖=节奏正常，不需要提频）；只有冷启动（非增量）才提频。

## 🟠 D2: ensure_sub 无条件复活 paused

**核实**（sub_pull.py L94-95）：
```
if row[0] != "active": UPDATE status='active' — paused/retired 无条件复活
词搜（每 30min run_word_searches）对命中帖调 ensure_sub → 被暂停的 sub 立即复活
→ 三态机制失效（低产 sub 永远 pause 不住）
```

**修复方案**：`if row[0] == "retired"` 才复活；paused 保持观察状态。

## 🟠 D3: interval==3600 误判 new_subs

**核实**（v3_scheduler.py L253-264 + sub_pull.py L81-110）：
```
ensure_sub 返回 {"sub", "interval"}，无 created 标志
run_word_searches 用 r.get("interval") == 3600 判"新入池"
→ 已 active 且当前间隔恰为 3600 的 sub 被误报 new；刚复活的也误报
→ run_log 的 new_subs 数据失真
```

**修复方案**：ensure_sub 返回 `"created": bool`（INSERT OR IGNORE rowcount>0 时 True），调用方据此判定。

## 🟠 D4: weak 空配对空转 + 写误导日志

**核实**（word_optimizer.py L127-129）：
```
weak = _weak_kws(c, product_id, limit=len(new_kws))
for i, new_kw in enumerate(new_kws[:len(weak)]):
→ weak 空（词表全清洗/新初始化表现全 0）→ 0 对替换 → 新词不入池
→ 仍写 optimize_log（n_replaced=0）→ 空转 + LLM 白跑 + 日志误导
```

**修复方案**：weak 空时改为**新增模式**（全部新词 add_kw 入池，不替换）；日志区分 `mode: replace|append`。

## 🟡 E1-E3（资源/边界）

| # | 核实 | 结论/方案 |
|---|------|-----------|
| E1 抽检文本兜底 | 成立（post_store 90 天清理后 _lead_text_by_url 回退 url）| 兜底加 lead_pool.title/subreddit（低成本）|
| E2 FTS 双写窗口 | 低概率成立（崩溃窗口主表有 FTS 缺）| 每日调度加 `_rebuild_fts`（秒级）|
| E3 daily_output 无 sub_id 隔离 | **成立**（L90 `WHERE api_key=? AND created_at LIKE today%` 无 sub_id → 多订阅用户总产出补平单订阅缺口 → 欠产订阅不优化）| 按 sub_id 粒度统计 |

## ✅ 已排除（核实无问题）

```
after_override 参数（provider 已支持 v5.0）/ 批次闸门 / scored_posts 排除 /
sent 过期 + rejected 清理 / MIN_SAMPLE_FOR_TRUST / run_log 清理 / 迁移幂等
```

## 修复优先级（建议）

1. **立即（成本/稳定性）**: B1（优化成本失控）→ D1（拉取风暴 422）→ B3（监控失真）
2. **本周**: B2（回滚失败）→ D2（paused 复活）→ D3（new_subs 误判）→ D4（空转）
3. **排期**: E3 → E1 → E2

## 审批状态

- [x] B1 ✅ 已修复（guard 全局闸门检查）
- [x] B2 ✅ 已修复（LOWER(TRIM) 归一）
- [x] B3 ✅ 已修复（返回 downgraded list）
- [x] D1 ✅ 已修复（增量分档提频）
- [x] D2 ✅ 已修复（仅 retired 复活）
- [x] D3 ✅ 已修复（created 字段）
- [x] D4 ✅ 核实自愈（扩词追加已存在，kw_feedback 命中自动建行）
- [x] E3 ✅ 已修复（daily_output 按 sub_id 粒度）
- [x] E1 ✅ 已修复（抽检文本兜底 lead_pool title/subreddit）
- [x] E2 ✅ 已修复（每日 FTS 重建）
