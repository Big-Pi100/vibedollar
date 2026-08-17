# 原始功能完整调查报告：「从 Reddit 抱怨帖 → 发现需求」

> 调查日期：2026-08-14 ｜ 方式：只读代码 + DB 实查（未改任何文件）
> 结论：原始功能是一套**完整的本地批量管线**（cli.py 主管线），与当前 MCP 服务（vibe_reddit/vibe_knowledge）**完全不同的架构**。

---

## 一、一句话定位

> **输入：一条 Reddit 抱怨帖（含评论）→ 输出：深度需求卡（NeedClue）+ 商业评估 + 方案卡片（SolutionCard）**
> 数据源：posts.db 里**按抱怨情绪词批量采集**的 8792 条 Reddit 帖子。

---

## 二、完整数据流（4 个阶段）

```
┌─ 采集（collector.py）──────────────────────────────────────────────┐
│  77 个"抱怨情绪词"（searched_keywords.txt）                           │
│  "why can't I" / "so disappointed" / "this is broken" / "annoying"  │
│  / "drives me crazy" / "I wish there was" / "frustrating"...        │
│    → AnySearch 搜 Reddit → 去噪（词典/翻译类机器人）→ 写 posts.db    │
│  posts.db: 8792 帖（含 body + comments）                             │
└──────────────────────────────────────────────────────────────────────┘
                    ▼
┌─ Phase 1 深度需求分析（loop.py run_loop，349 行）───────────────────┐
│  对【每一条帖子】独立执行 10 步：                                     │
│  Step 1a: M2 关键词扩展（pain/demand/intent/competitor/broad 5 类）  │
│  Step 1:  chain-of-why 需求假设生成（hypotheses + 每假设专属搜索词） │
│  Step 2:  按假设搜同类帖（OR 合并词，AnySearch）→ 导入新帖回 posts.db│
│  Step 3:  评估各角度证据 → 选定最佳角度 + 精炼 need/constraint      │
│  Step 4:  意图分类（pain_point/solution_request/purchase_intent...）│
│  Step 5:  逐帖证据判断 → 贝叶斯更新置信度（10% 起，match_rate→LR） │
│  Step 6-9: 持久化 need 卡 + 关联评论作者（users）+ 搜索到的用户      │
│  Step 10: 组装 NeedClue                                              │
│  输出 NeedClue：need / constraint / persona / angle / keywords      │
│              / confidence / user_ids / audience_estimate            │
│  副作用：搜索到的相关帖 import 回 posts.db（滚动扩充语料）           │
└──────────────────────────────────────────────────────────────────────┘
                    ▼
┌─ Phase 2 商业评估（evaluate.py run_phase2）─────────────────────────┐
│  run_benchmark: 成功 pattern 研究（搜同类产品 → promote/improve/    │
│  replace/cost_down verdict；0 产品则中止管线）                       │
│    → generate_solutions: 方案方向生成（带 benchmark 上下文）        │
│    → run_grill_loop: grill 拷问验证（多轮）                         │
│    → finalize_solution: 最终方案卡                                  │
│  输出 SolutionCard：solution / analogy / zero_cost_verify /         │
│              target_audience / key_risk / grill_rounds / confidence │
└──────────────────────────────────────────────────────────────────────┘
                    ▼
┌─ 存储（need_store.db）──────────────────────────────────────────────┐
│  needs(23) + solutions(8) + users(11905) + need_users(13690)        │
│  + 文档输出 docs/phase2_log.md                                       │
└──────────────────────────────────────────────────────────────────────┘
```

## 三、三种输入入口（cli.py）

| 入口 | 命令 | 用途 |
|------|------|------|
| **A. 批量帖子分析（默认）** | `python -m pipeline.cli` | posts.db 全部 pending 帖 → 逐条 Phase 1-3 |
| **B. 需求假设** | `--hypothesis "一句话需求"` | 人工给定假设 → 从假设出发（fabricate）|
| **C. 产品描述** | `--product x.md` | 从产品描述出发（fabricate）|

另有 `--resume`（断点续跑 Phase 2-3）、`--list`（列出已分析 needs）、`--module M1-M8`（单模块）。

## 四、核心产出物（用户价值）

| 产出 | 内容 | 存在形式 |
|------|------|---------|
| **NeedClue** | 根需求 + 约束 + 用户画像 + 角度 + 置信度 + **真实用户列表** + **市场规模估算** | need_store.db needs 表 |
| **SolutionCard** | 方案 + 类比 + 零成本验证 + 风险 | need_store.db solutions 表 |
| **用户库** | 11905 个 Reddit 用户名（触达对象）| users 表 |

## 五、关键设计特征（区别于当前 MCP）

1. **以帖子为中心**：一条抱怨帖 → 深度分析（10 步、多轮 LLM、贝叶斯更新）——不是"关键词搜一批帖子批量过一遍"
2. **采集侧是情绪词**：77 个抱怨词定向抓"被抱怨的需求"，**不是产品词**
3. **闭环语料扩充**：分析时搜到的相关帖 import 回 posts.db（下一次分析更多）
4. **置信度科学化**：贝叶斯更新（match_rate → likelihood ratio → confidence）
5. **真实用户沉淀**：评论作者 + 搜索用户名全部入库（11905 个）——**可触达资产**
6. **本地批量**：CLI 驱动、逐条跑、存 DB——**没有做成 API/服务**

## 六、当前状态

- ✅ 代码完整存在（collector / loop / evaluate / benchmark / grill / fabricate）
- ✅ DB 有历史产出（23 needs / 8 solutions / 11905 users）
- ❌ **无用户入口**：只有 CLI，未暴露为 MCP 工具 / SKILL 工作流
- ❌ 与 vibe_reddit 关系：**独立管线**（vibe_reddit 是"产品→销售线索"，此管线是"抱怨→需求→方案"）
