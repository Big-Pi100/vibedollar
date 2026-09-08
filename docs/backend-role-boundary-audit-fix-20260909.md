# 后端职责边界审计与修正方案 (2026-09-09)

> 状态: 方案定稿 → 按序执行 (A1→A2→A3→B4→部署验证)
> 关联: v2.1 设计 (docs/frontend-agent-refactor-design-20260907.md)、裁决⑥⑦、
> decide-kw-avg-semantics-bug-20260908.md
> 审计方法: 4 个干净上下文子 agent 分模块深审 (匹配/搜索、词生命周期、拉取摄入、MCP 工具)
> + 主 agent 逐行亲读热路径 + 生产 PG 取证 + 服务器 crontab/systemd 实证。全程只读。

---

## 0. 视角修正 (用户定调 2026-09-09)

**我们后端的目标 = 对齐并取代 ArcticShift 功能**: 用户从我们的服务器完成
ArcticShift 能做的事, 规避其限制; 同时因 ArcticShift 限制与 VPS 容量,
**我们管理 sub 拉取而非全量拉取**。

→ 分类基准从"服务端零决策"(词表侧)调整为:

```
后端 = ArcticShift 替代的语料供给层 + 状态/统计层
 ├─ 拉帖入库 (原始帖去重, 零内容过滤)            ✅ 职责
 ├─ ★ sub 拉取管理 (容量约束): 拉哪些 sub、拉多深、
 │    存 7 天还是 90 天                            ✅ 职责 (非越界)
 ├─ PG 原生搜索 (词原文 FTS 全召回 → agent)       ✅ 职责
 ├─ 状态/统计 (词表状态由 agent 工具驱动;
 │    反馈聚合 avg_score 返回 agent)              ✅ 职责
 └─ MCP 工具: 语料查询 + 数据返回 + 执行 agent 显式命令 ✅ 职责

agent = 词表质量 / 相关性 / 扩词退役 / 领取交付 (全部需求侧)
```

**sub 拉取管理是后端存在的理由, 不是越界。**
**词表生命周期/候选语义永远不是后端的决定。**

---

## 1. 审计结论 (四模块, 逐项)

### 1.1 达标确认 (主路径)
- 拉贴入库: `sub_pull.tick_once` / `upsert_posts` / ArcticShift 拉取适配
  零 score/upvotes/时长/类型内容过滤 (仅剔 [Removed]/[Deleted]/无作者)。
- PG 原生搜索: 词原文 → `tsv @@ websearch_to_tsquery` / `phraseto_tsquery`
  + `ts_rank` 排序 (FTS 相关性, 非红迪热度); 主路径全召回
  (`product_match.match_posts` → `fts_match` 无 limit); SCORE_BUDGET/
  MATCH_LIMIT 弃用。
- 服务端零 LLM: product_match raw 入池 (score=0)、desc_fetch 纯 HTTP、
  guard 纯查询、sub_discovery M-sub 腿已停 (n_llm 恒 0)、audit_sample 无调用。
- MCP 29 工具: 纯读 / 按 agent 输入落库 (verdict/score/reason/status) /
  执行显式 add/remove/update/export/probe 命令; 工具内零 LLM、零替 agent 判定。
- F2/F3/decide_kw/decide_sub/LLM 扩词: 调度调用已注释停用 (v2.1 裁决⑥)。
- sub 拉取三态 (paused/retired): 判据 = 纯供给 (连续 3 次空结果 /
  7 天窗口无新帖); 产品命中信号已于 09-02 移除。

### 1.2 职责内 (sub 拉取管理 — 从"越界"降级, 保留)
| 机制 | 位置 | 职责定位 | 待修 |
|---|---|---|---|
| reserve_sync 双轨储备 | post_store.py:461-594, 调度 8h | 容量/产出管理: 命中 ≥3 产品且入池 ≥40 → deep 90 天; 其余被命中 + num_posts 热度 top-500 → shallow 7 天; 自动注册/升降级/复活/prune。**决定"拉哪些 sub、拉多深、内容留多久" = ArcticShift 替代的核心** | 注释口径漂移: 调度 L855 "帖量≥500" vs 代码实值 40; 文档语义写明"热度 = 容量/产出管理, 与相关性无关" |
| sub_discovery.run_for_new | sub_discovery.py:143-255, 调度 30min | 新订阅冷启动供给: 产品描述实义词 → catalog 纯 SQL 词法 (零 LLM 零热度, 不突破名录) → 欠缺 sub ensure_sub + 7 天首拉 | 无 |
| sub_pull 自适应频率/三态 | sub_pull.py | 供给健康调度 (重复率 ±频、空结果暂停、7 天观察) | 无 |
| cleanup_expired/cleanup_comments | post_store.py:245-277/597 | 容量窗口滚动清理 (deep 90d / 其余 7d) | 随 reserve 注释口径 |

### 1.3 越界/残留 (agent 面 — 需清理)
| # | 项 | 位置 | 问题 | 处置 |
|---|---|---|---|---|
| A1a | **rollback_pending 每日自动换词** | v3_scheduler.py:448 → word_optimizer.py:250-309 | 自动扫 kw_backup pending → `add_kw(旧词复活)`+`remove_kw(新词→removed)` 直接迁移 product_keywords; F2/F3/decide 全停了唯独它漏; 裁决⑥明禁; 生产取证 924 回滚/14 天, kw_backup pending=1916 | **停用调度** (注释, 与 F2/F3 同款); 函数保留可手动/供 agent 数据 |
| A1b | 行业词 --retire 子进程 | v3_scheduler.py:367-373 | 每日自动退役 industry_keywords; 消费方 post_driven_match 已 if-False 停用 → 对产品词表零影响, 纯残留空跑 | **停用调度** (注释) |
| A2a | 评论入池预分级 | product_match.py:448-450 | score=50/intent=medium 硬编码, 与 09-08 "score 唯一语义=引擎回传分 raw=0" 矛盾; 领取 ORDER BY score DESC 使评论恒先于 0 分帖被评 | 去预分级: score=0/intent=unknown (与帖 raw 对齐) |
| A2b | 评论通道 10 条/词截断 | product_match.py:426 + post_store.py:787-822 | 评论命中未全交 agent (每词每轮 ≤10, 排序无确定性) | 对齐全召回 (水位制已防重) |
| A2c | 取词排序 avg_score | word_pool.py:207-208 | 降权分参与取词排序 → 词表 >30 时被反馈降权的词被挤出匹配 (服务端悄悄生效降权) | 排序删 avg_score (只按 monitor/hit/created); LIMIT 30 属性能预算保留 |
| A3a | fts_match 潜伏热度排序 | post_store.py:679-682/709-710 | phrase/SQLite 分支带 limit 仍 ORDER BY p.score; 当前无活路径丢帖 | 注释标注弃用 + 统一 rel 排序 (防将来误接) |
| A3b | MCP 文档承诺漂移 | mcp_server.py L1113-1115 (护栏 docstring)、L1258 score_discuss、文件头计数 28→29 | 护栏 (audit_sample) 已停 → docstring 承诺失效; sys_verdict 无写入者 → score_discuss 空转 | 修 docstring (护栏句删除/改口径) + 计数 |

### 1.4 死代码遗留 (不存活, 建议后续清理, 不在本次执行)
decide_kw/decide_sub (手动 CLI tools/optimize.py 且 import 破损)、F2/F3 函数体、
optimize_product/optimize_daily、audit_sample、sub_backend.py 整文件 (未部署)、
sub_system.optimize_sub_pool/capacity_evict、sub_expander、post_driven_match、
word_initializer、reddit_collector 词过滤链。

### 1.5 待用户裁决 (不在本次执行)
- rejected >30 天物理 DELETE lead_pool (word_optimizer.py:392-398) — 容量 vs 回收闭环。
- 是否逐步去掉对 ArcticShift 的直接依赖 (internal 词搜已默认; external 腿/desc 域名探测)。
- 营销 cron 族 (marketing_flow/lead_judge_sync/mkt_keyword_seed/sub_operator) —
  经 MCP 工具的消费方 agent, 限 vibedollar_mkt_ 账号, 是否纳入零决策审查。

---

## 2. 行动清单 (本次执行)

- **A1** (v3_scheduler.py): 注释 L367-373 (行业词 --retire) + L448 (rollback_pending),
  加 v2.1 同款说明注释。
- **A2a** (product_match.py `_match_comments`): score=50 → 0, intent=medium → unknown
  (或省略 intent 语义与帖一致), reason 保留 "评论线索 (词: kw)" 溯源。
- **A2b** (product_match.py + post_store.py): 评论通道对齐全召回 — 看
  `fts_match_comments` limit 语义 (only_new 水位已防重; 若语料小可整批返回)。
- **A2c** (word_pool.py `get_product_kws`): ORDER BY 删 `avg_score DESC`。
- **A3a** (post_store.py `fts_match`): phrase/SQLite 分支限时排序统一为 rel /
  标注弃用。
- **A3b** (mcp_server.py): 修护栏 docstring + 工具计数 (若文件头有)。
- **B4** (本文档 + 设计文档/SKILL 备注): reserve_sync/sub_discovery 定位为
  "后端语料供给管理 (ArcticShift 替代)" — 职责内, 非越界; 修正注释口径 (40 vs 500)。

## 3. 部署与验证
1. 本地改码 → `python -m py_compile` 语法验证。
2. git commit (主仓库, 含本方案文档)。
3. 服务器: 备份受影响文件 `.bak_20260909` → scp → 重启 v3-backend (调度) →
   `systemctl status` + run_log 验证。
4. 验证: daily 段下次运行时 rollback/行业 retire 不再触发; 评论入池 score=0;
   pipeline 取词正常。

## 4. 执行顺序
A1 (今晚 03:01 daily 前) → A2a/A2b/A2c → A3a/A3b → B4 文档 → 部署验证。
