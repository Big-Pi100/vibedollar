# vibedollar 全项目 Bug 审查（第二轮）— 核实报告

> **日期**: 2026-08-20 23:58
> **性质**: 用户提供第二轮审查报告 → 逐项代码核实 → 修复方案 → 已实施（b8112ac）
> **范围**: optimizer.py / feedback.py / monitoring.py / mcp_server 工具面 / 残留路径

---

## 核实总览（10 项 → 7 成立 / 2 不成立 / 1 部分成立）

| # | 严重度 | 标题 | 核实 | 修复方案 |
|---|--------|------|------|---------|
| F1 | 🔴 | v2 优化路径残留（maybe_optimize + 双上限）| ✅ 成立（但当前不活跃）| sub_backend 停用分支标注 |
| F2 | 🔴 | 优化上下文未按产品过滤 | ✅ 成立 | _build_kw_table 加产品过滤 |
| F3 | 🔴 | 熔断恢复死锁 | ❌ **不成立**（probe 自动探测已存在）| 排除 |
| D5 | 🟠 | 计费竞态（delivered_log 无双计防护）| ✅ 成立 | UNIQUE(api_key,url) 迁移 |
| D6 | 🟠 | cancelled 订阅 sent 锁死 | ❌ **不成立**（submit_score 不校验订阅状态）| 排除 |
| D7 | 🟠 | guard 全局配额公平性 | 🟡 部分成立（每订阅每轮 ≤1 次，实际天然分散）| 观察 |
| E4 | 🟡 | _v3_immediate env 路径 | ✅ 一致，无问题 | 排除 |
| E5 | 🟡 | free 语义 | ✅ 自洽，无问题 | 排除 |
| E6 | 🟡 | kw_feedback 词表现统计断裂 | ✅ 成立 | product_match 回填 record_kw_pooled |

---

## 🔴 F1: v2 优化路径残留（双上限 + 双写体系隐患）

**核实**（optimizer.py L23/L164-233 + sub_backend.py L562-568）：
```
maybe_optimize 调用方 = sub_backend.py L562-568（V2 后台日线任务）
→ V3_SWITCH=1 时 sub_backend 不启动（mcp_server L736-738）→ 生产不活跃
但: V3_SWITCH 回滚/或 sub_backend 被误启动 → maybe_optimize 运行:
  OPTIMIZE_DAILY_CAP=3（v2）≠ word_optimizer=6（v3）→ 同表双上限
  replace_low_value 写 keyword_monitor/kw_feedback（v2 表）≠ v3 的 product_keywords/word_queue
→ 双体系并存隐患（当前休眠，回滚即引爆）
```

**修复方案**：sub_backend.py 的 v2 优化调用段加"V3 停用"硬标注 + 防御性检查（`os.getenv("V3_SWITCH") == "1"` 时跳过 maybe_optimize/rollback_check）；或直接从 sub_backend 移除 v2 优化调用（V3 由 v3-backend 接管，v2 后台仅计费兼容）。

## 🔴 F2: 优化上下文未按产品过滤（生成词可能偏离）

**核实**（optimizer.py _build_kw_table L253-261）：
```
def _build_kw_table(product, limit=30) — product 参数未使用
SQL: WHERE status='active' AND query_count > 0 — 无产品过滤 → 全局词表
word_optimizer.optimize_product（L115）调 llm_optimize_kw_subs(product)
→ LLM 看到的词/表现 = 所有产品的词混在一起
→ 新词可能基于无关产品词生成 → 偏离该产品
（文档承诺"基于专属词表+表现表"未兑现）
```

**修复方案**：`_build_kw_table` 过滤 `source_products LIKE %<product>%`（kw_feedback.source_products 或 product_keywords 关联——取词表来源产品字段）；或改传 product_id 查 product_keywords 关联词的 kw_feedback。**需确认 kw_feedback 是否有产品关联列**（source_products 存在性）。

## 🔴 F3: 熔断恢复死锁 — ❌ 核实不成立（排除）

**核实**（monitoring.py L93-111 + sub_pull.py L240-248）：
```
报告称"tick_once 无 probe 分支"——误读:
circuit_state 返回 probe=True（open 且到探测时间）时 skip=False
→ tick_once 的 if cst["skip"]: continue 不命中 → 走正常拉取路径
→ 拉取成功 → update_circuit(ok=True) → 恢复 closed（L70）
→ 熔断自动探测恢复链路完整，无死锁
```

## 🟠 D5: 计费竞态（delivered_log 无双计防护）

**核实**（mcp_server.py L94-98）：
```
delivered_log 无 UNIQUE(api_key, url) → INSERT OR IGNORE 无约束可依
→ 并发评分同候选（竞态窗口: 两请求同时读 sent → 都通过）
→ delivered_log 双插 → 配额 COUNT 双计
（正常路径 sent→delivered 状态机已挡重复；仅并发窗口存在，低概率）
```

**修复方案**：delivered_log 加 `UNIQUE(api_key, url)`（幂等迁移：先删存量重复行再建索引）+ 状态机继续挡正常路径。

## 🟠 D6: cancelled 订阅 sent 锁死 — ❌ 核实不成立（排除）

**核实**：vibe_submit_score 校验 `WHERE id=? AND api_key=? AND status='sent'`——**不校验订阅状态** → cancelled 订阅的 sent 候选可正常评分 → 评完解锁 → 保留线索可继续领取（4.4 承诺延续到评分链）→ **不锁死**。

## 🟠 D7: guard 全局配额公平性 — 🟡 部分成立（影响极小）

**核实**：guard 每订阅每轮最多触发 1 次优化；全局 6 次配额在 ≥6 个欠产订阅时**天然分散到 6 个不同订阅**（每轮每订阅 ≤1）；仅"欠产订阅 <6"时先到先得。30min 轮询 + 次日重置 → 影响极小。
**结论**：无需修复，观察即可。

## 🟡 E4/E5 — 核实无问题（排除）

```
E4: _v3_immediate 的 env 路径 = Path(__file__).parent.parent/.env，与 v3_scheduler 一致；
    翻译失败 fallback 原文（可接受）✅
E5: free 单次 20 与文档一致；FREE_MONTHLY_CAP=30 月交付上限与 demo 语义自洽 ✅
```

## 🟡 E6: kw_feedback 词表现统计断裂

**核实**：`record_kw`/`record_kw_pooled` **无调用方**（feedback.py L111 仅注释提及）；V3 product_match 入池**不调** record 函数 → kw_feedback 的 n_pooled/n_candidates 无 V3 写入方 → 词表现统计断裂（_weak_kws 的排序依据 n_pooled 无数据）。
```
修复方案: product_match 入池后回填 record_kw_pooled(sub_id/kw 关联的 product_id 词)
  —— 词搜索命中时 feedback 已有 query/hit 写入（feedback.py L97）;
  补 n_pooled/n_candidates 回填即闭环。
```

## ✅ 已排除（核实无问题）

```
F3 熔断恢复（probe 自动探测存在）/ D6 cancelled 评分放行 /
E4 env 路径 / E5 free 语义自洽 / 前轮已验证项
```

## 修复优先级（建议）

1. **本周**：F2（优化质量）→ E6（词表现断链）→ D5（计费防护）
2. **排期**：F1（v2 残留标注）
3. **观察**：D7（公平性）
4. **排除**：F3 / D6 / E4 / E5

## 审批状态

- [x] F1 ✅ 已修复（移除 sub_backend v2 优化调用）
- [x] F2 ✅ 已修复（product_keywords JOIN kw_feedback 过滤，llm_optimize_kw_subs 加 product_id）
- [x] D5 ✅ 已修复（delivered_log UNIQUE(api_key,url)，先清重再建索引）
- [x] E6 ✅ 已修复（product_match 回填 record_kw 完整语义）
