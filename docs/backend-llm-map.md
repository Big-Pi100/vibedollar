# vibedollar 服务端全貌 + LLM 点 + 去 LLM 影响（代码事实版）

> 用途：纠正我此前的碎片化理解。全部结论带服务器代码行号证据。
> 关键事实：**服务端有 2 套 pipeline 目录**——根 `/opt/vibedollar/pipeline/`（含唯一 LLM 出口 llm.py / llm_scorer.py，V3 也 import 它）与 `/opt/vibedollar/vibedollar_v2/pipeline/`（V3 主逻辑）。

---

## 1. 一张图：数据怎么流

```
【采集层 · 纯数据，无 LLM】
sub_monitor (拉取池 active 1190) ──60s──▶ sub_pull.tick_once ──▶ post_store (全库 36 万帖, FTS/tsv)
sub_catalog (名录 27591, 09-03 后停更)──(手动 sub_catalog.py)──▶ 供 catalog_search 词法匹配
run_word_searches (30min)──词池词→锚点 sub 搜──▶ 真实帖 → ensure_sub 入 sub_monitor 池

【匹配打分层 · product_match 30min · 全库 FTS】
post_store ──词表词 fts_match (无 sub 过滤 = 全库)──▶ 候选帖
  ├─ 有用户评分历史 → _pool_raw 入池 (score=0, 零 LLM)   ← 344/345 已在此路径
  └─ 冷启动(无评分历史) → batch_score (服务端 LLM 打分) → 入池
空词表订阅 → word_initializer.init_product (服务端 LLM 补 25 词)

【lead_pool】──前端引擎评分──▶ scoring_feedback / delivered

【维护层 · daily 24h + guard 30min】
word_optimizer.optimize_daily / commitment_guard→optimize_product (服务端 LLM 扩词)
word_optimizer.audit_sample (服务端 LLM 抽检)
sub_system.optimize_sub_pool (服务端 LLM 猜 sub 换血)
map_products.run_unmapped (服务端 LLM 行业分类)
~~sub_discovery.run_for_new (新订阅一次: catalog 词法 + LLM 腿)~~  ⛔ 2026-09-21 模块已删
```

## 2. 三张 sub 表（我此前最混乱的地方）

| 表 | 行数 | 角色 | 写入方 | 被谁消费 |
|---|---|---|---|---|
| `sub_catalog` | 27,591 | **名录/注册表**（display_name/简介/体量/over18）| `scripts/sub_catalog.py`（手动；09-03 后无调度 → 停更）| 仅 `catalog_search`（product_match 无关；sub_discovery 词法腿用）|
| `sub_monitor` | active 1,190 / retired 196 | **拉取池**（正在被 sub_pull 拉的名单）| ensure_sub（词搜/换血/M-sub/discovery 词法腿）；sub_pull 自适应 retired/复活 | sub_pull.tick_once 60s JOIN 它拉帖 |
| `sub_pull_state` | 与 sub_monitor 1:1 | 拉取间隔/水位/空连击 | sub_pull | 调度到期判断 |

**关键**：sub_catalog 是"名录"，sub_monitor 是"拉取池"，中间必须有 ensure_sub 搭桥。桥的来源 = 词搜（数据）+ 换血/M-sub（LLM）+ discovery catalog 腿（数据）。**名录本身不会自动进拉取池。**（详见 §5b：拉取池运行是自足数据闭环，LLM 只是池外的可选补充阀。）

## 3. 搜索范围（回答你之前的问题）

- `product_match.match_posts` → `fts_match(kw)` **无 sub 参数 = 全 post_store 库搜**（L166 调用不传 sub）。
- `run_word_searches` → 词池词 × 锚点 sub **内**搜（低频补充，每轮 ≤5 词）。
- 结论：**匹配是全库的**，sub_monitor 池只决定"库里有什么"，不决定"给谁匹配"。

## 4. 服务端 LLM 调用点全清单（唯一出口 = 根 pipeline/llm.py call_llm + llm_scorer.py，均 deepseek）

| # | 调用点 | 频次 | 产出 | 产出消费方 | 真实影响 |
|---|---|---|---|---|---|
| 1 | product_match 空词表自愈 → word_initializer（LLM 25 词）| 30min × 空词订阅 | product_keywords | 自身匹配 | 停后空词订阅 0 候选，等前端 orchestrate 补词 |
| 2 | product_match 冷启动 → batch_score（LLM 打分）| 30min × 无评分订阅 | lead_pool 带预分 | 用户直接领带分候选 | 停后一律 score=0 raw 入池，前端全评（344/345 已在此路径）|
| 3 | commitment_guard.guard 30min 缺口 → optimize_product（LLM 扩词）| 30min 检查 | product_keywords 增删 | 匹配词表 | 停后扩词只由前端 health gap 驱动（Phase 1 已实现）|
| 4 | run_daily → optimize_daily（LLM 扩词，缺口最大 ≤3+冷却）| 24h | 同上 | 同上 | 同上（与 3 重叠，实际日志 n_new=0 "all candidates exhausted"）|
| 5 | run_daily → audit_sample（LLM 抽检 15%）| 24h | 信任降权 | 防作弊护栏 | 日志 sampled=0（无服务端评分可抽）→ 已空转 |
| 6 | run_daily → optimize_sub_pool（LLM 猜 sub 换血）| 每产品每日 ≤1 | sub_monitor 增删 | sub_pull 拉取池 | **每天 ~30 次真实 LLM**（日志 blood=34）|
| 7 | run_daily → map_products.run_unmapped（LLM 行业分类）| 24h × ≤5 | product_industries | 仅 post_driven_match（已停 `if False`）+ words_to_pool（无调度）| **产出无人消费**，每天 5 次纯浪费 |
| 8 | vibe_subscribe → _fetch_desc 线程 → _gen_sd_json（LLM 供需）| 每新订阅 1 | sd_json | 冷启动打分上下文 | Phase 1 前端已接管 sd；停后只保留 product_en 官网抓取（纯 HTTP）|
| 9 | ~~sub_discovery.run_for_new（新订阅）→ expand_subreddits LLM 腿~~ | ⛔ **2026-09-21 已删除**（LLM 腿 09-05 停 + 自动腿 09-09 退役 → 模块整体删）| — | — | 选 sub 只能是 agent `vibe_sub_catalog`/`vibe_sub_search` 或客户手动指定 |
| 10 | sub_backend.py（V2 引擎，6 个 LLM 点）| 已停（V3_SWITCH=0 才启）| — | — | 删除文件+复活口防回滚 |

## 5b. sub 拉取机制详解 + "数据闭环自足、LLM 仅补充阀"（2026-09-05 用户追问确认）

### 5b.1 post_store 拉什么 sub、拉多少——完整机制

**拉哪些 sub**：`sub_pull.tick_once`（sub_pull.py L274，60s/次）查：
```sql
SELECT ... FROM sub_pull_state s JOIN sub_monitor m ON m.sub=s.sub AND m.status='active'
WHERE s.last_pull_at = '' OR s.last_pull_at <= now
```
→ 只有 **active 且到拉取间隔**的 sub 被拉；优先级 = 欠产订阅关联 sub 先拉（gap DESC，L294-297）。当前 active 1,190，但每轮实际只拉到期集合（实测每 ~20min 轮 pulled=59）。

**拉多少**（三层决定）：
1. **时间窗**：冷启动按储备层——deep 90 天全量首拉 / shallow+none 7 天轻量（tick_once L325-341）；增量只拉水位之后新帖（`after=last_max_utc`）。
2. **单次条数**：`pull_sub(limit=50)` → ArcticShift `posts/search?limit=min(50×2,100)`（provider L150），不按关键词过滤。
3. **拉取间隔（自适应）**：`_adjust_interval`（L140）——新帖→提频(-5min)；重复率>20%→降频(+5min，100% 重复大步 +30min)；空结果×3→暂停 7 天观察→真死 retired。范围 5min~24h，起步 1h。实测分布：active 1,130 个 ≤1h、59 个 >6h。

**储备层怎么来**：`reserve_sync`（post_store L463，8h）从 **lead_pool 真实命中统计**生成：
| 层 | 规则 | 当前量 |
|---|---|---|
| deep | lead_pool 命中 ≥3 产品 + 入池 ≥40 帖（L283-284）| 46 |
| shallow | 被命中未达 deep + 热度 top 500（catalog.num_posts）| 869 |
| （出局）| 掉出名单 → prune 删除 | — |
巡检把名单自动注册进拉取池（L556-572 ensure_sub）。

### 5b.2 词搜锚点 = 纯数据来源（`_kw_anchor_subs` v3_scheduler L450）

```
① 词 → 关联订阅 → 该订阅 lead_pool 历史真实命中 sub（数据）
② 无历史 → ArcticShift 前缀搜 sub（真实数据源）
③ fallback → 全局 sub_pull_state 高频池（数据）
```
实测词搜轮：`searched=5 new=0 new_subs=0`——词搜不产生新 sub，只补拉库内已有词的帖。

### 5b.3 核心结论：post_store 与订阅词搜是自足数据闭环

> **post_store 拉取（tick_once）与订阅词搜/匹配的运行本身，与关于 sub 的 LLM 调用完全无关。**
> LLM（换血 #6 / M-sub #9）做且只做一件事：调 `ensure_sub` 把一个 sub 名写进 sub_monitor。
> 一旦进池：拉不拉/拉多少 → tick_once 数据决策；是否被词搜锚点选中 → lead_pool 真实命中；表现差 → 空连击暂停→retired（数据淘汰）。全与 LLM 无关。

**实证**：
- active 池构成：884 个在 reserve（数据链管理）+ 306 个不在；reserve 名单本身由 lead_pool 命中统计生成。
- post_store 411k 帖 top 来源 = SideProject/SaaS/smallbusiness/webdev/indiehackers（真实活跃社区，非 LLM 猜）。
- 词搜每轮 new_subs=0（不靠 LLM 加 sub）。

**停掉换血/M-sub 的 LLM 后**：reserve_sync（8h 数据巡检）+ 词搜 + catalog 词法仍会把真实相关 sub 拉进池。唯一代价 = 冷门新产品冷启动时池中暂无其相关 sub（等真实数据积累），且失去"LLM 凭知识猜名"的加速通道。

---

## 5. LLM 猜 sub 到底可不可靠（换血/M-sub 共用 sub_expander）

- 流程：LLM 凭知识列 10 个 sub 名 → ArcticShift 只验 **体量**（>50 万剔除）→ **不验相关性/存在性**；体量查询失败 → `size=unknown` **照样入池**。
- 实测：sub_discovery 里 catalog 词法 15 : LLM 5——LLM 腿约 1/4 且未经验证。
- 数据链替代已存在：catalog_search（名录词法，数据）→ ensure_sub；run_word_searches（真实帖 → sub）→ ensure_sub；sub_pull 自适应（空连击 retired / 复活）。

## 6. 去 LLM 后每个能力的替代与影响（诚实版）

| 能力 | 停了谁 | 替代 | 代价 |
|---|---|---|---|
| 订阅冷启动 sub 池 | #9 LLM 腿 | discovery catalog 词法腿 + reserve_sync 数据注册 | 冷门产品冷启动慢（等真实数据积累；名录 09-03 后停更加剧）|
| sub 池维护换血 | #6 | reserve_sync（8h，lead_pool 命中驱动）+ 词搜 + tick 空连击自动 retired | 无主动"换血"，靠数据链自维持（弱 sub 空连击自动退）|
| 扩词 | #3 #4 | 前端 orchestrate（Phase 1）| 需用户打开 app + 有 key（已定稿接受）|
| 冷启动评分 | #2 | 前端管道全评 | 新订阅候选无预分排序（已定稿接受）|
| 供需 | #8 | 前端 orchestrate | 同上 |
| 行业分类 | #7 | 无（产出本就无人消费）| 无 |
| 抽检 | #5 | 无 | 防作弊护栏消失（评分已全用户 key，护栏审的对象不存在了）|

**sub_catalog 停更的影响（2026-09-05 复评，有数据修正）**：名录 09-03 后停更本身**不阻塞拉取池运行**——active 池主要由 reserve_sync（lead_pool 命中，数据）维护。名录的真实用途收窄为：catalog_search 词法匹配（sub_discovery 词法腿的候选源）。停 #6/#9 后冷启动依赖它 → 名录越旧冷启动越慢。补齐 = 给 sub_catalog 加纯数据更新调度，或接受"词搜真实帖 + reserve 数据"作为唯一新 sub 通道。

---

## 我此前的错误（自省）
1. 把 sub_catalog（名录）和 sub_monitor（拉取池）混为一谈，导致"全量清单能否替代 LLM"答得反复。
2. 没先确认"匹配是全库 FTS"，绕了很久才给出准确回答。
3. 反复给你选择题而不是先把图讲清——顺序反了。

## GitNexus 独立验证（2026-09-05，6,340 节点知识图谱）

用 gitnexus 对仓库建知识图谱后交叉验证（独立工具，非自证），无一处推翻上述代码阅读结论：

| 验证点 | gitnexus 结果 | 与文档一致？ |
|---|---|---|
| `optimize_sub_pool` 调用者 | context：仅 `run_daily`（v3_scheduler L277）| ✅ |
| `init_product`（空词自愈）影响面 | impact：3 直接调用者 = product_match.run_product_pipeline + `_v3_immediate`(mcp) + run_pipelines；risk CRITICAL | ✅ |
| sub 池管理涉及文件 | query：post_store / monitor / v3_scheduler / sub_system / sub_pull（sub_discovery 已删）| ✅ |
| 词优化闭环文件 | query：word_optimizer / optimizer / word_pool / v3_scheduler / sub_backend | ✅ |
| 服务端 LLM 出口 | 根 pipeline/llm.py call_llm → deepseek（两份子代理研读 + 图谱均确认）| ✅ |

注：gitnexus 建索引时在仓库根生成了 `AGENTS.md`/`CLAUDE.md`/`.claude/skills/gitnexus/`（其自带上下文文件），可作后续代码问答入口；仓库根曾混入的 `_srv_*.py` 临时分析文件已移出仓库（`E:\WorkBuddy\2026-07-22-12-51-59\vibedollar_v2\gitnexus_cleanup\`）。

## 待你纠正/确认的点
- 上表 #1-#10 是否有我理解错的调用关系或频次？
- sub_catalog 停更是有意（等数据链）还是遗漏？
- 冷启动慢/无预分这两个"已定稿接受"的代价，你现在是否仍然接受？
