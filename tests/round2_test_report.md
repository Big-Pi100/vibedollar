# QA Round 2 回归验证报告 — invert_product.md

## Summary

| Metric | Value |
|--------|-------|
| Total LLM Runs | 3 (temp=0.3) |
| All-Pass Runs | 1/3 |
| Failed Tests | 2 (both criterion 3) |
| Deterministic Unit Tests | 16/16 pass (+ 3 integration skipped) |
| Routing Decision | **Engineer (Alex)** — criterion 3 未消除 |

## 逐 Run 验证结果

### Run 0 — ALL PASS

| Criterion | Result | Detail |
|-----------|--------|--------|
| C1: need is WHY | PASS | "Stop wasting months on products nobody wants — need certainty that a problem is real before building." |
| C2: title reflects pain | PASS | "Built another thing nobody wants. I don't know what's wrong with me." |
| C3: body no manual feature | PASS | 正文以情感痛苦为主，仅一笔带过 "reading a few Reddit threads" |
| C4: JSON valid | PASS | 结构完整 |

### Run 1 — FAIL (criterion 3)

| Criterion | Result | Detail |
|-----------|--------|--------|
| C1: need is WHY | PASS | "Certainty that a market need is real before investing time and money into building a solution." |
| C2: title reflects pain | PASS | "I've wasted 3 years building things nobody wants. How do you actually FIND a real problem to solve?" |
| C3: body no manual feature | **FAIL** | 正文描述手动阅读 Reddit + 表达对产品功能的渴望 |
| C4: JSON valid | PASS | 结构完整 |

**失败证据（正文原文）：**
> "I'll spend a week reading through r/startups, r/Entrepreneur, r/SaaS. I find a thread with 500 upvotes and 200 comments all complaining about the same thing."

> "there HAS to be a better way — some systematic method to separate real demand from noise before I burn another year."

分析：正文以情感痛苦为核心（恐惧、自我怀疑），但包含整段"手动阅读 Reddit subreddit 找抱怨"的描述——这正是产品自动化的活动的手动版。此外，发帖人表达"需要一种系统化方法来区分真实需求与噪音"，这几乎是在描述产品功能本身。

### Run 2 — FAIL (criterion 3) — 最严重

| Criterion | Result | Detail |
|-----------|--------|--------|
| C1: need is WHY | PASS | "Entrepreneurs need certainty that a problem is worth solving before investing time and money." |
| C2: title reflects pain | PASS | "I've tried 4 ideas this year. All failed. How do you know what people actually want?" |
| C3: body no manual feature | **FAIL** | 正文描述手动阅读 Reddit + 发帖人直接描述产品功能 |
| C4: JSON valid | PASS | 结构完整 |

**失败证据（正文原文）：**
> "spent hours on Reddit reading forums"

> "I want a way to look at all the complaints in the world and tell me: this one, right here, is worth your time. Without gut feelings. Without confirmation bias. Just something that says 'these 200 people in that subreddit are all saying the same thing, and nothing solves it.'"

分析：这是最严重的反模式——发帖人直接描述了产品功能本身（"扫描所有抱怨，告诉我哪个值得做"），完全违反"发帖人不知道产品存在"的要求。评论区 u/SkepticalUser 甚至使用了 "Reddit-scanning" 这个词。

## 与 Round 1 对比

| Criterion | Round 1 通过率 | Round 2 通过率 | 变化 |
|-----------|---------------|---------------|------|
| C1: inferred_need 是 WHY | ~67% (2/3) | **100% (3/3)** | ✅ 已修复 |
| C2: 标题反映痛苦 | ~80% | **100% (3/3)** | ✅ 已修复 |
| C3: 正文不描述手动版功能 | ~80% | **33% (1/3)** | ❌ 恶化 |
| C4: JSON 格式 | 100% | **100% (3/3)** | ✅ 稳定 |

**关键发现：**
- PIERCE ONE MORE LAYER 指令成功修复了 C1 和 C2（核心同义反复问题）
- ANTI-PATTERN 指令未能修复 C3，复发率反而从 ~20% 升至 67%
- 但失败模式发生了质变：Round 1 是"整篇系统化扫描走查"，Round 2 是"情感痛苦为主 + Reddit 阅读作为叙事背景"

## 根因分析

### 为什么 ANTI-PATTERN 未能生效

1. **"about" 的歧义**：ANTI-PATTERN 写 "the post must NOT be **about** doing X manually"，LLM 将 "about" 理解为"主题"而非"内容"，认为只要主题是情感痛苦就可以在叙事中提及手动活动。

2. **Reddit 作为叙事载体**：输入文档是关于 Reddit 需求发现管线的架构文档，LLM 自然提取 "Reddit" 作为叙事元素，将其编织进抱怨帖中。当前提示词没有禁止正文提及产品的数据源。

3. **"before state" 未约束正文内容**：提示词说 "the poster does NOT know this product exists — they are in the 'before' state"，但这只约束了发帖人的认知状态，没有约束正文不能描述产品所替代的活动。

4. **缺少正文级正面示例**：PIERCE 指令有 need 层面的反例（"scanning Reddit is tiring" → wrong），但缺少 body 层面的正例展示（什么样的正文是正确的）。

## 路由判定：Engineer (Alex)

**判定理由**：测试断言正确（符合 PRD 验证标准），LLM 输出在 2/3 次违反 criterion 3。这是提示词（源代码）缺陷，不是测试缺陷。

### 建议修复方向

1. **显式禁止正文提及产品数据源**：在 ANTI-PATTERN 中增加 "The body must NOT mention the product's input source (e.g., Reddit, forums, subreddits) anywhere — not even as background context."

2. **禁止发帖人描述产品功能**：增加 "The poster must NOT describe or wish for the product's capability. They are in pain and don't know a solution exists — they express frustration, not desire for a tool."

3. **增加正文级正面示例**：在 Step 3 增加一个完整的 body 示例，展示正确的"before state"痛苦表达（不涉及任何产品相关活动）。

4. **强化 "before" 约束到正文层面**：将 "before state" 从认知约束扩展到内容约束——"The body must describe pain that exists BEFORE the person would even consider doing the activity the product automates."

## 测试文件清单

| 文件 | 类型 | 说明 |
|------|------|------|
| `tests/round2_regression_check.py` | 新增 | Round 2 回归验证脚本（3 次 LLM 调用 + 自动断言） |
| `tests/test_invert_product_prompt.py` | 更新 | 新增 2 个静态提示词测试 + 更新已知问题文档 |
| `tests/round2_outputs.json` | 新增 | 3 次 LLM 完整输出（供审查） |

## Known Issues

- **criterion 3 (body) 仍有 67% 失败率**：ANTI-PATTERN 指令需要进一步强化（见上修复建议）
- **检测机制 "spreadsheet" 触发词有部分误报**：Run 1 中 "spreadsheet" 指的是失败产品而非扫描工具，但整体 FAIL 判定正确（因正文确实描述了手动 Reddit 阅读）
- **第1轮 Run 0 的"系统化 Reddit 扫描走查"模式（关键词表/电子表格/排序）未再出现**：失败模式已从"整篇走查"降级为"叙事背景泄漏"，说明 PIERCE 指令部分生效
