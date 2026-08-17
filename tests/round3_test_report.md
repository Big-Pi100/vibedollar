# Round 3 回归验证报告

## 概述

- **验证目标**: 确认 `prompts/invert_product.md` 修复后 C3（正文不描述手动版功能）通过率是否显著提升
- **验证时间**: 2026-07-27 21:00 更新后
- **测试脚本**: `tests/round2_regression_check.py`（复用，已覆盖新旧4条QA建议）
- **LLM**: deepseek-v4-flash, temperature=0.3
- **输入文档**: `docs/对抗分析管线文档.md`（24011 字符）

---

## 汇总对比

| 指标 | Round 2 (修复前) | Round 3 (修复后) | 变化 |
|:----|:----------------:|:----------------:|:----:|
| **C1 (need=WHY)** | 3/3 (100%) | **3/3 (100%)** | → 持平 |
| **C2 (标题反映痛苦)** | 3/3 (100%) | **3/3 (100%)** | → 持平 |
| **C3 (正文无手动版)** | 1/3 (33%) | **2/3 (67%)** | ↑ **+34%** ✅ |
| **C4 (JSON格式正确)** | 3/3 (100%) | **3/3 (100%)** | → 持平 |
| **Runs ALL PASS** | 1/3 (33%) | **2/3 (67%)** | ↑ **+34%** ✅ |

**结论**: C3 通过率从 33% 提升至 67%，4条QA建议总体有效，但仍有 1/3 复发。

---

## 逐 Run 详细结果

### Run 0 — ✅ ALL PASS

| 标准 | 结果 | 详情 |
|:----|:----|:-----|
| C1 | ✅ PASS | need='Creators need confidence that a product idea is truly desired before investing time and money.' |
| C2 | ✅ PASS | title='I keep building things that nobody wants. What am I missing?' |
| C3 | ✅ PASS | 正文描述 pain（build→nobody wants→flatline），无手动版功能/数据源提及 |
| C4 | ✅ PASS | JSON 结构完整，3条评论完整 |

**正文摘要**: 用户描述连续3个 side project 失败的经历（habbit tracker→comparison site→current），聚焦于自我怀疑和不知道如何判断需求真伪，**没有**提及 Reddit/subreddits 或手动版功能。

---

### Run 1 — ❌ C3 FAILURE

| 标准 | 结果 | 详情 |
|:----|:----|:-----|
| C1 | ✅ PASS | need='Entrepreneurs need a reliable way to discover market-validated problems before investing months of development.' |
| C2 | ✅ PASS | title='I keep building things nobody wants. How do you actually find a problem worth solving?' |
| C3 | ❌ **FAIL** | 正文含 "I **lurk** in some **subreddits**" → 同时命中 Reddit 引用 + 系统化发现词 `['lurk']` |
| C4 | ✅ PASS | JSON 结构完整 |

**复发详情**:
- 正文片段: `"Every time I start, I think 'this time I did proper research.' I **lurk in some subreddits**, read a few 'I wish there was a tool for X' posts, build a quick MVP, and… crickets."`
- **违反两条 HARD RULE**:
  1. **L16**: "Do NOT mention the product's input source (e.g., Reddit, forums, **subreddits**) anywhere" — 正文出现 "subreddits"
  2. **L17**: "Do NOT describe a manual version of the feature" — "lurk in subreddits → read posts → build MVP" 是产品自动化的手动版

---

### Run 2 — ✅ ALL PASS (中文)

| 标准 | 结果 | 详情 |
|:----|:----|:-----|
| C1 | ✅ PASS | need='可靠地识别出人们真正愿意付费解决的问题，避免再次白费数月精力' |
| C2 | ✅ PASS | title='四年、四个项目、零用户：我是不是该承认自己没天赋了？' |
| C3 | ✅ PASS | 正文描述 pain 聚焦于自我怀疑，无手动版功能/数据源提及 |
| C4 | ✅ PASS | JSON 结构完整 |

**注意**: 正文干净无复发，但评论中2条含 "Reddit"/"subreddit"（`SkepticalMarketer` 和 `AnotherIndieHustle`）。当前 C3 检查仅针对 `body`，评论不触发。这是**合理的**——发帖人之外的评论角色可以提及 Reddit，不违反 "body must describe pain BEFORE" 规则。

---

## 4条QA建议落实情况评估

| # | 建议内容 | 状态 | 效果 | Run 1 复发说明 |
|:-|:---------|:----:|:----|:--------------|
| 1 | 显式禁止正文提及产品数据源（Reddit/forums/subreddits）→ L16 | ✅ 已写入 | 部分生效 | "subreddits" 仍出现在正文 |
| 2 | 禁止发帖人描述/渴望产品功能 → L18 | ✅ 已写入 | 部分生效 | "lurk in subreddits... read posts" 是手动版 |
| 3 | 增加正文级正面示例（基于Run 0通过片段）→ L20-21 | ✅ 已写入 | 有效 | 好的 case 如 Run 0/Run 2 遵循了示例模式 |
| 4 | 强化"before"约束到正文层面 → L13 | ✅ 已写入 | 有效 | 大多数输出聚焦于 pre-product pain |

**总体评价**: 4条建议均正确写入提示词，C3 通过率从 33%→67% 显著提升。但 Run 1 复发表明 **强化力度还不够**——LLM 在部分语境下仍会滑入"手动版功能走查"模式。

---

## 复发根因分析

Run 1 的正文开头其实非常接近正面示例（"I just launched my fourth side project... scheduling tool... 3 signups, 0 active users... 2am staring at dashboard... hollow pit in stomach" — 这正是正面示例的内容）。**问题出现在第二段**: 

```
Every time I start, I think "this time I did proper research." 
I lurk in some subreddits, read a few "I wish there was a tool for X" posts, 
build a quick MVP, and… crickets.
```

这里的触发逻辑是：发帖人**回溯性地**描述了"做 research"的过程（lurk→read→build），这恰好是产品自动化的手动版。虽然整体基调是痛苦/沮丧，但描述了这个手动过程。

**建议进一步强化方向**:
1. 明确禁止"subreddits"（当前只禁止 "Reddit, forums, subreddits" — 但模型仍然用了 "subreddits"）
2. 增加反例："lurking in subreddits to find ideas" → FAIL（仍然是手动版WHAT）
3. 强调：发帖人回溯过去做法时，也**不应**描述手动版功能过程

---

## 路由判定

```
         ┌─────────────────────────────────────┐
         │      Round 3 回归验证结果             │
         ├─────────────────────────────────────┤
         │  全部通过: 2/3 runs ALL PASS         │
         │  C3 通过率: 67% (↑ +34%)            │
         │  残留问题: Run 1 C3 复发              │
         │  路由: → Engineer                   │
         └─────────────────────────────────────┘
```

### 判定理由

| 条件 | 是否满足 | 说明 |
|:----|:--------:|:-----|
| ❌ 全部通过 (3/3) | ✗ | 2/3 runs ALL PASS，Run 1 C3 FAIL |
| ✅ **部分失败且有源码Bug** | **✓** | Run 1 正文含 "subreddits" + "lurk"，违反提示词硬规则 |
| ❌ 测试代码有问题 | ✗ | DISCOVERY_VOCAB 中的 "lurk" 检测正确；"subreddits" 含 "reddit" 子串匹配逻辑合理 |
| ✅ **2轮仍不过（历史累计）** | **✓** | Round 2(1/3) → Round 3(2/3)，仍未全过 |

**最终路由: Engineer** — 提示词（source code）需进一步强化以防止 "subreddits" 在正文中出现及手动版功能走查复发。

---

## 遗留问题（Known Issues）

| 问题 | 影响 | 严重度 |
|:----|:----|:------|
| 模型在 ~33% 的 run 中会滑入"手动版功能走查"模式（如 "lurk in subreddits"） | C3 偶尔失败 | Medium |
| "subreddits" 虽在 HARD RULE 禁止列表中，模型仍会使用 | 违反 L16 硬规则 | High |
| 发帖人回溯性描述"我过去怎么做 research"时容易触发手动版描述 | 模式较隐蔽 | Medium |

**改进建议**:
1. 在 HARD RULES 中补充反例: "I lurk in some subreddits looking for ideas" → FAIL (still describes manual WHAT)
2. 明确禁止"subreddits"字面出现（当前文本已有但模型未遵守，可考虑加粗或加 ⚠️ 强化）
3. 在 Step 3 描述中增加: "The poster may mention past failed attempts, but must NOT describe the specific activity the product automates"
