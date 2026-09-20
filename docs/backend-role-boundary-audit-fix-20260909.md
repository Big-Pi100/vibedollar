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
  guard 纯查询、sub_discovery M-sub 腿已停 (n_llm 恒 0; 整个模块 2026-09-21 已删)、
  audit_sample 无调用。
- MCP 29 工具: 纯读 / 按 agent 输入落库 (verdict/score/reason/status) /
  执行显式 add/remove/update/export/probe 命令; 工具内零 LLM、零替 agent 判定。
- F2/F3/decide_kw/decide_sub/LLM 扩词: 调度调用已注释停用 (v2.1 裁决⑥)。
- sub 拉取三态 (paused/retired): 判据 = 纯供给 (连续 3 次空结果 /
  7 天窗口无新帖); 产品命中信号已于 09-02 移除。

### 1.2 职责内 (sub 拉取管理 — 从"越界"降级, 保留)
> 2026-09-09 用户定稿: **reserve_sync 热度腿保留** (num_posts top-500 → shallow
> 7 天)。理由: 后端 = 对齐并取代 ArcticShift 的语料供给层, 热度腿 = 容量/
> 产出管理 (VPS 容量约束下覆盖高产出社区, 保证语料持续有新货), 与相关性
> 无关 — 相关性 (词表/命中/判真/退役) 全归 agent。不再改动热度腿。

| 机制 | 位置 | 职责定位 | 待修 |
|---|---|---|---|
| reserve_sync 双轨储备 | post_store.py:461-594, 调度 8h | 容量/产出管理: 命中 ≥3 产品且入池 ≥40 → deep 90 天; 其余被命中 + num_posts 热度 top-500 → shallow 7 天; 自动注册/升降级/复活/prune。**决定"拉哪些 sub、拉多深、内容留多久" = ArcticShift 替代的核心** | 注释口径已修 (调度 L855 对齐代码 40; docstring 写明"热度 = 容量/产出管理, 与相关性无关") |
| ~~sub_discovery.run_for_new~~ | ~~sub_discovery.py~~ | ⛔ **2026-09-21 已删除** — 自动腿其实 2026-09-09 (v2.2 S2) 就退役了（选 sub 归 agent/客户），模块留着只剩"人工触发机械选 sub" | — |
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

### 1.4 死代码遗留 (2026-09-09 清理记录)
**已删 (git rm, 2026-09-09)**: sub_backend.py 整文件 (未部署无引用)、
tools/optimize.py (import 破损 + decide 危险 CLI — 删后 decide_kw/decide_sub
无写库入口)、tools/run_pipeline.py、pipeline/distill.py + tools/distill.py、
tools/bench_providers.py / e2e_test.py / e2e_http_test.py (过时工具)、
pipeline/modules/sub_expander.py + reddit_collector.py (仅死文件引用)。
**函数级删除 (同批)**: optimizer.py (maybe_optimize/llm_optimize_kw_subs/
replace_low_value/rollback_check + helper)、word_optimizer.py
(optimize_product/optimize_daily/audit_sample/_lead_text_by_url)、
sub_system.py (optimize_sub_pool/get_top_kws/capacity_evict)。
**裁决/文档保留**: decide_kw/decide_sub、F2/F3/rollback_pending 函数体
(裁决⑥ 口径参考)、post_driven_match.py (手动回退承诺)、word_initializer.py
(+scripts/migrate_entity_kws.py 互为依赖)、kw_feedback/sub_feedback 表不删。

> **2026-09-09 晚确认 (F 项收尾)**: 保留项维持裁决原状 —
> decide_kw/decide_sub 唯一写库 CLI (tools/optimize.py) 已删 → 函数体无入口
> 零风险 (avg 语义 bug 记录于 decide-kw-avg-semantics-bug-20260908.md, 保持停用
> 不修 — 不执行即无风险); word_initializer+migrate_entity_kws 成对保留 (存量
> 迁移已由 sub_list 回填覆盖, 如需清理待确认); post_driven_match 手动回退保留;
> F2/F3/rollback_pending 作口径参考保留。reserve low 40 个试货 sub (有清单引用)
> 观察中, 无引用无交付的已随 v2.2 池收敛 retire (1348→205)。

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
→ 死代码清理 (文件级 + 函数级, 2026-09-09) → C 组 (待用户确认方向)。

---

## 5. C 组草案: "后端取代 ArcticShift" 依赖收敛方向 (2026-09-09, 待用户拍板)

### 5.1 现状盘点 (agent 触发的 ArcticShift 直接调用面)
| 路径 | 调用 | 说明 |
|---|---|---|
| vibe_search_probe (MCP) | ⛔ **2026-09-11 已下线** | 本文撰写时它每次直接打 ArcticShift（后改纯 fetch 小窗）；最终整体移除 —— 拉取面统一到 sub 清单 → `sub_pull_request` 队列，搜索统一到 PG 内部 FTS。**本文"agent 侧保留定向探测入口"的结论作废** |
| run_word_searches 2h 腿 | internal 默认 (库内 fts 空转 new=0); external 模式才打 Arctic | 审计判 internal 冗余待退役 |
| sub_pull 60s | fetch_subreddit_posts | **核心数据源, 不可去** (我们服务器自己无 Reddit 访问, ArcticShift = 数据源接入层) |
| comment_enrich 30min | fetch_post_comments | 评论富集数据源 |
| _kw_anchor_subs fallback | search_subreddits_by_prefix | 词搜锚点 sub 前缀搜 (低频) |

**关键区分**: "取代 ArcticShift" 是对 **agent/用户的服务面** (他们经我们的 MCP 工具
完成搜索), 不是去掉数据源 — ArcticShift 仍是我们拉 Reddit 原始数据的接入层。
C 组收敛 = 把 agent 触发的搜索**优先导向自己的 PG 语料**, 减少 Arctic 配额/
限流依赖, 让语料库自增强 (拉的/探测的入库 → 库内搜索面越滚越大)。

### 5.2 方向选项 (建议组合 1+2+3)
1. **probe 库内优先 + Arctic fallback** (建议做): 先查该 sub 在 post_store/
   comment_store 的存量 (tsv @@ websearch, 秒回零 API 消耗), 库内命中即返回
   (标注 source=corpus); 库内 0/不足才 fallback ArcticShift (source=arctic)
   并入库。→ agent 的"搜索"逐步变成"查我们语料", Arctic 只在语料缺口时用。
2. **词搜 2h internal 腿退役** (建议做): internal 模式库内再捞 = 空转 (new=0,
   实证); agent 已有 vibe_search_probe (定向) + vibe_supply_status (语料状态),
   词搜腿的池外价值可被 probe 替代。→ 删 internal 空转调度 (或整体退役词搜腿,
   external 低频保留待定)。
3. **catalog 月度纯数据刷新** (建议做, 后端职责内): sub_catalog 09-03 后停更
   (只有手动 CLI scripts/sub_catalog.py --scan), 新 sub 不在名录 → reserve 热度腿吃旧数据。
   （原文还举了 sub_discovery 词法匹配 —— 该模块 2026-09-21 已删。）加月度 cron 纯数据扫描 (补新 + 更新
   体量), 非 agent 决策, 属语料供给基础设施。
4. (可缓) _kw_anchor_subs 前缀搜库内化 / comment_enrich 保持 (数据源腿不动)。

### 5.3 待确认点
- probe 库内优先的命中阈值 (库内 ≥1 即返回? 还是 ≥N 才不 fallback?)
- 词搜腿: 直接整体退役 vs 只删 internal 模式留 external 低频
- 是否要求 probe 返回 source 标注 (corpus/arctic) — agent 判据增强
  (catalog 刷新频率已定: 月度, 每月 1 日 04:10)

确认方向后单独开工 (涉及 mcp_server probe 逻辑 / v3_scheduler 词搜段)。

### 5.4 C-3 catalog 月度刷新 — 执行状态 (2026-09-09)
**实证**: sub_catalog 27,591 行, 全部 listed/updated 于 2026-09-03 单日 —
**此后零更新** (无 cron/systemd 调度; 唯一写入方 = scripts/sub_catalog.py 手动
CLI)。且 MAX(created_utc)=2026-03-07 → 09-03 全量扫描实际中断于 6 个月前,
03-07→09-03 间新 sub 从未入库。首轮补扫已入 46 行 (03-07→07-22);
剩余缺口小 (新 sub 需涨至 ≥5000 subs 才入列)。

**已落地**:
- `scripts/sub_catalog.py` 加 `--after-latest` (自动读 MAX(created_utc) 续扫,
  幂等断点续跑) + 422/超时 3 次退避重试 (20/40/60s)。commit df6ce92, 已部署。
- 月度 cron 已装: 每月 1 日 04:10 `--scan --min 5000 --after-latest`
  → /opt/vibedollar/logs/subcatalog.log。
- 2026-09-09 白天 ArcticShift 服务端 "Timeout. Maybe slow down a bit" —
  补扫暂缓; 机制幂等, 夜间/下月 cron 自动从水位续补, 无数据风险。

**C-1 probe 库内优先 / C-2 词搜腿退役**: 未开工, 等 5.3 确认。
