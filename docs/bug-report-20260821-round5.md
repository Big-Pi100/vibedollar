# vibedollar 全项目 Bug 审查（第五轮）— 核实报告

> **日期**: 2026-08-21 12:10
> **性质**: 用户提供第五轮报告 → 逐项代码核实 → 处置方案 → 已实施（d210603）
> **范围**: sub_expander / providers / distill / V3 生产调度交叉检查 / 前四轮复核

---

## 核实总览（5 项全部成立）

| # | 严重度 | 标题 | 核实 | 处置方案 |
|---|--------|------|------|---------|
| P3 | 🔴 | eval_pool/signal_lexicon 全链路 V3 生产断链 | ✅ 成立 | **用户决策：废弃**（标注+不接生产）|
| M1 | 🟠 | sub_expander 体量前缀匹配错标 | ✅ 成立 | limit=20 + 精确匹配 + 无匹配返回 None |
| M2 | 🟠 | distill trained 整批标记 | ✅ 成立 | 随 P3 废弃一并处置 |
| N1 | 🟡 | kevsosmooth 每次起新进程 | ✅ 成立（休眠）| 接入前进程复用改造 |
| N2 | 🟡 | prowlo init=True 每次握手 | ✅ 成立（休眠）| 接入前改 session_id 复用 |

---

## 🔴 P3: eval_pool/signal_lexicon 全链路废弃（用户决策）

### 断链事实（代码核实）

| 环节 | 消费方代码位置 | V3 生产状态 |
|---|---|---|
| 采集（写 eval_pool）| v1 `mcp_server._collect_eval_pool`（存在）+ v2 `sub_backend.eval_add`（存在）| ❌ V3_SWITCH=1 时 v1 不启动 / v2 sub_backend 不启动 |
| LLM 补判 | `tools/judge_eval_pool.py` | ❌ 手动工具，非生产调度 |
| 在线训练 | `tools/auto_iterate.py --online` | ❌ 手动工具，目标 signal_lexicon |
| 规则蒸馏 | `distill.py` L113 UPDATE eval_pool trained=1 | ❌ 仅被 v2 sub_backend 调用（V3_SWITCH=1 停）|
| **V3 主链路读 signal_lexicon?** | grep product_match / word_optimizer / v3_scheduler | **❌ 零引用**（V3 完全不读 signal_lexicon）|

### 设计层面不可达（为何废弃）
```
方法论: n-gram 正则只能捕捉表层词汇, 追不上 LLM 语义判断 (泛化 vs 枚举)
目标消失: V3.1 纯用户评分后, 系统 LLM 只剩抽检 15%, 成本 ~¥255/月 —
        "规则追赶省 LLM 成本"的最大收益已不存在
产物无消费方: V3 没有任何代码用 signal_lexicon 做判断
→ 整条线"造了没人用"
```

### 处置方案（用户拍板：废弃）
```
① 文档: signal_lexicon 生态 (eval_pool 采集/补判/训练/蒸馏) 标注废弃
   "V3 纯 LLM 评分, 规则库无消费方" — 消除"声称实现 vs 实际断链"谎报
② 代码: distill.py / judge_eval_pool.py / auto_iterate.py 头部加废弃注释
   (不删, 保留历史; 不再接生产调度)
③ eval_pool 数据保留: 作离线参考 (未来可能微调小模型时用)
④ 替代路线立项: 抽检分歧 → batch_score system prompt 校准
   (audit_sample 的 user vs sys 分歧 → 喂回评分提示词, 取代"规则追赶")
```

## 🟠 M1: sub_expander 体量前缀匹配错标

**核实**（modules/sub_expander.py L49-57）：
```python
url = f"...?subreddit_prefix={quote(sub_name)}&limit=1&sort=desc&sort_type=subscribers"
for s in data.get("data", []):
    if s["display_name"].lower() == sub_name.lower():
        return int(s["subscribers"])        # 精确匹配 ✅
if data.get("data"):
    return int(data["data"][0]["subscribers"])  # ⚠️ 前缀匹配的体量最多者 (非目标)
```
- limit=1 → ArcticShift 只返回 1 条 → 精确匹配失败时 data[0] 是**前缀匹配的体量最多者**（可能 ≠ 目标 sub）
- 影响：M-sub 体量过滤（>500k 剔除防 422）可能误判（小 sub 被标成大 sub 的体量 → 不剔除 → 422 风险；或反之误剔除）

**修复方案**：`limit=20` + 本地精确匹配 display_name；无精确匹配 → 返回 None（降级 LLM 猜测 size=unknown）：
```python
url = f"...?subreddit_prefix={quote(sub_name)}&limit=20&sort=desc&sort_type=subscribers"
for s in data.get("data", []):
    if s["display_name"].lower() == sub_name.lower():
        return int(s["subscribers"] or 0)
return None  # 无精确匹配, 降级 (原: 返回 data[0] 体量, 可能非目标 sub)
```

## 🟠 M2: distill trained 整批标记（随 P3 废弃）

**核实**（distill.py L113）：`UPDATE eval_pool SET trained=1 WHERE id IN (...)`——整批 rows 标记 trained=1，即使无候选达到 MIN_FREQ。
- 随 P3 废弃不再修（如果保留 eval_pool 作审计，可顺手改为"仅达标候选 trained=1"；否则不管）

## 🟡 N1/N2: 休眠 provider 标注

| # | 核实 | 处置 |
|---|------|------|
| N1 | kevsosmooth_provider L63 `subprocess.run(npx)` 每次起新进程 | 未接入 V3（拉取用 ArcticShift，词搜用 AnySearch）→ 接入前需进程复用改造（持久 npx 进程 + stdin/stdout 协议）|
| N2 | prowlo_provider L112 `_mcp_call(..., init=True)` 每次握手 | 未接入 V3 → 接入前改 session_id 复用（首次 init=True 拿 session，后续 init=False 复用）|

## 前四轮复核（全部 ✅）

```
B1-B3 / D1-D4 / E1-E3 / F1-F2 / D5 / E6 / G1-G3 / H1-H3 / I1 / J1 / K1-K2
35+ 项全部正确落位, 工作树仅未跟踪测试库/新工具 (非代码)
```

## 建议行动项（按优先级）

1. **文档标注 P3 废弃**（5 分钟）：signal_lexicon 生态标注废弃 + V3 无消费方证据
2. **代码废弃标注**（10 分钟）：distill/judge_eval_pool/auto_iterate 头注释加废弃标记
3. **M1 修复**（15 分钟）：sub_expander limit=20 + 精确匹配 + 无匹配返回 None
4. **替代路线立项**：抽检分歧 → 评分提示词校准（后续迭代）
5. **N1/N2**：接入前再处理（当前休眠无影响）

## 审批状态

- [x] P3 ✅ 已实施（文档废弃章节 + distill/judge_eval_pool/auto_iterate 标注 + eval_pool 保留）
- [x] M1 ✅ 已修复（limit=20 + 精确匹配 + 无匹配 None）
- [x] M2 ✅ 随 P3 废弃（不单独修）
- [x] N1/N2 ✅ 标注（接入前处理）

## 替代路线（立项）

抽检一致率分歧（audit_sample user vs sys）→ 喂回 batch_score system prompt 校准——待后续迭代实施。
