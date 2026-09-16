# sub 锚点 + kw 定向搜索设计 (v2.2 正式版, 2026-09-09 定稿)

> 状态: **已实现 + e2e 通过 (2026-09-09 晚)** — ①-④ 全落地, 全新产品电动剃须刀
> 端到端验证走通 (见 v22-sub-anchor-e2e-test-report-20260909.md); ⑤ 观察期进行中
> (ops_check v22 段, 24h 滚动后对比)。
> 关联: v2.1 设计 (frontend-agent-refactor-design-20260907.md)、后端职责边界
> (backend-role-boundary-audit-fix-20260909.md §5 C 组)、ArcticShift 对齐目标
> (后端 = 对齐并取代 ArcticShift 功能)。
> 取代: 2026-09-09 上午 v2.2 草案的中间版本 (本文件为唯一权威版)。

---

## 0. 方向定稿 (用户提议, 已确认)

"搜索模式与 ArcticShift 对齐, 用 sub 锚点 + kw 模式, 不用全库搜索:

```
agent 先看 sub 清单 → 订阅词表 → 返回结果
  → 没有命中 → 优化词表与 sub 清单组合
```

agent 定义的私有 sub 若不在服务器拉取列表 → 服务器对该 sub 取货
(库内优先; 库外整 sub 批量拉 — 见 §1.2 实测);
关键词命中且 agent 评分命中 → 该 sub 加入服务器定期拉取列表。"

**核心**: 搜索面 = agent 显式定义的 (sub 清单 × 词表)。服务器不再"广拉语料 +
全库 FTS 撞运气"; 语料积累由 agent 的清单选择 + 评分验证驱动。

---

## 1. 背景与现状

### 1.1 当前架构问题 (2026-09-09 定稿时点)
| 环节 | 退役前状态 | 问题 / 处置 |
|---|---|---|
| 语料入库 | sub_pull 60s 拉池内 sub: reserve (热度 top500 + 命中腿 deep/shallow) | 广撒网 (热度/命中猜), 再全库搜 → **热度腿退役 (§3.1.3-S1); 命中腿判据改 delivered (相关腿, §3.1.5)** |
| 词表匹配 | product_match 30min: 词表 × **全库 post_store FTS** (全召回 raw 入池) | 搜索面 = "已拉到货"全体; 货外 sub 里好词也 0 命中 → **改 sub 锚点 (Q1)** |
| 池外验证 | vibe_search_probe (agent 显式): 指定 sub 内 Arctic title 搜 | title 搜限流重 → **池外取货改整 sub 批量拉 (§5-②); probe 保留但改纯 fetch 小窗口语义 (§5.1④)** |
| 词搜腿 (2h) | 2026-09-09 C-2 已退役 (internal 库内空转; external 从未启用) | 由新机制取代, 不恢复 |
| sub 扩展 | reserve_sync 8h + sub_discovery 30min (新订阅词法自动补拉) | **sub_discovery 自动拉退役 (S2)**; 词法匹配改只读候选查询 |

### 1.2 ArcticShift 约束与实测 (对齐前提)
- 无全局搜索 (search_posts 返空) — 一切取货必须锚定 sub。
- **限流实测 (2026-09-09)**: `posts/search` 带 `title` (kw 定向搜) 限流重
  (返回 "Timeout. Maybe slow down"); 同一端点**不带 title = 纯 fetch 稳定**。
- **池外 bulk 拉取实测 (2026-09-09)**: 逐页滚动拉 sub 的 7 天窗口
  (limit=100, before 游标往前翻):

  | sub | 7 天量级 | 拉到 | 请求 | 耗时 | 422 | 速率 |
  |---|---|---|---|---|---|---|
  | PokemonGoRaids | 超活跃 (>3000/7d) | 3000 (封顶) | 33 | 46s | 0 | ~3900 条/分 |
  | Aquariums | 中 | 1386 (7d 全量) | 19 | 30s | 5 (退避成功) | ~2800 条/分 |
  | SquaredCircle | 较小 | 909 (7d 全量) | 15 | 19s | 5 (退避成功) | ~2900 条/分 |

  → **整 sub 批量拉 = 20-50s/3000 条**, 全成功零中断 (422 瞬时退避)。
  注: 2026-09-09 后容量口径统一为 max(7d 窗口全量, 3000 条) (见 §3.1.4)。
  结论: 池外取货 = **整 sub 批量拉 (纯 fetch 稳定)**, 不用 title 定向搜
  (限流重); 且货更全 (本地 title+body 全量 FTS, 覆盖面 > title 搜仅标题)。

- **评论 sub 级拉取实测 (2026-09-09)**: ArcticShift `/comments/search?subreddit=X
  &after=...` (**不带 body/link_id**) = 按 sub 直接拉评论 — 时间窗滚动同 posts:

  | sub | 7 天评论量 | 拉到 | 请求 | 耗时 | 422 | 速率 |
  |---|---|---|---|---|---|---|
  | r/SaaS | >5000 | 5011 (cap) | 58 | 92s | 0 | ~3260 条/分 |
  | r/SmallBusiness | >5000 | 5036 (cap) | 69 | 122s | 0 | ~2480 条/分 |
  | r/Nails | >5000 | 5056 (cap) | 69 | 118s | 0 | ~2570 条/分 |

  → **活跃 sub 7 天评论 >5000 条 (评论量 ≫ 帖量)**, 字段完整 (id/link_id/
  permalink/subreddit/author/body/parent_id/created_utc/score) 可直接入
  comment_store。**评论 = 与帖子同级的语料资产 (用户定调: 价值同帖甚至更高)** —
  池外取货 = **帖 + 评论双通道滚动** (2 组 sub 级滚动, 非每帖 1 次 link_id 请求)。
  单 sub 冷启动成本: 拉帖 (20-50s) + 拉评论 (60-120s) ≈ ≤2min; 串行队列每轮
  3 sub ≈ 4-6min。评论容量也按 max(7d, 3000) 口径 (活跃 sub 7d 可能 >5000)。

- **评论 sub 锚点确认 (2026-09-09)**: Arctic `/comments/search?subreddit=X`
  按 sub 拉评论 (端点强制 sub 锚定, 无全局评论搜 — 与 posts/search 同构);
  **每条评论返回带 `subreddit` 字段** (实测 sample_subreddit: "SaaS" /
  "smallbusiness")。本地 comment_store 也有 sub 列 → 词匹配可按清单 sub
  过滤 (与帖同: WHERE sub=<清单名> AND tsv @@ 词)。⚠️ 实现注意: Arctic 返回
  的 subreddit 大小写可能与请求名不同 (SmallBusiness 返回 "smallbusiness")
  — 存库/按 sub 过滤需统一规范名 (存请求时的清单名, 或匹配时 LOWER),
  与帖通道同一归一化规则。

- **帖:评论量级比实测 (2026-09-09, r/SaaS 90d)**:
  post_store 90d 帖 11,624; sub 级拉 90d 评论 30,075 条 (触 30k cap 未拉完,
  实际更多) → **90d 评论:帖 ≥2.6:1 (实际 ~3-4:1)**; 拉取成本: 30k 评论 =
  354 请求 / 599s (~10 分钟/sub) / 0 错误。7d 比例更高 (评论 5k+ vs 帖 ~900
  ≈ 5:1)。含义: deep 90d 评论全量**首拉耗时高** (每 deep sub ~10 分钟, SaaS
  30k 评论/599s) — 容量无压力 (VPS 80GB), 拉取耗时由串行队列消化, 且只在
  升 deep 后一次性深补拉 (§3.2 深度窗口定稿 (A) 完全同帖)。

- 注意: 现有 `fetch_subreddit_posts` **单次只拉一页 (≤100 条), 无多页滚动** —
  批量拉需给 provider 加分页滚动 (before 游标); 评论同样需新增 sub 级滚动
  拉取函数 (fetch_subreddit_comments) — 见 §5-② 实现点。

### 1.3 "省 Arctic 配额" 论据 (修正口径)
- 不存在"每 2h 全词表池外轮询"(external 从未生产启用; 退役前 internal 库内
  空转, 浪费 CPU 非 Arctic)。
- Arctic 大头 = **sub_pull 广拉** (热度 top500 + 命中 sub 持续拉)。
- 收益: ① 避免无目标轮询老路; ② 搜索不依赖"先广拉" — agent 指定才取货,
  拉取收敛到评分验证过的 sub (省拉取配额, 大头); ③ 库内优先 — 验证过的 sub
  定期拉取后, 再搜走本地库零 Arctic。

---

## 2. 目标架构 (定稿)

```
agent 侧 (需求决策面):
  ├─ vibe_sub_catalog(query)     看 sub 名录/候选 (A 有货面 + B 垂直面, 标注
  │                              是否有货: 库内可搜 / 需批量拉)
  ├─ vibe_sub_list_update(sub_id, subs:[...])   每订阅维护 sub 清单 (增/删/全量替换)
  ├─ 词表 (vibe_keyword_add/remove — 已有)
  └─ 执行流: 定 (sub 清单 × 词表) → 触发匹配 → 读结果 (vibe_leads) → 未命中 →
             调 sub 清单 / 词表组合

server 侧 (供给执行面 — 对订阅清单内的 (sub × 词) 执行):
  ① 词表 × 清单 sub: 只在该订阅清单内的 sub 语料里匹配 (Q1 彻底锚点);
     清单 sub 已在拉取池 → 库内 FTS (免费, 走 30min pipeline);
     清单 sub 不在拉取池 → ②
  ② 池外 sub 取货 (**帖 + 评论双通道**): posts/search 滚动拉帖 +
     comments/search?subreddit 滚动拉评论, 各自目标 = max(7d 窗口全量,
     最近 3000 条) (评论活跃 sub 可 >5000) — 帖入 post_store, 评论入
     comment_store (link_id 关联帖) → ensure_sub 低频状态 → 本轮即可库内匹配
  ③ 命中帖/命中评论 raw 入候选 (score=0, 待 agent 评); 词/命中观测照旧
     (词在帖与评论双通道匹配 — 见 §3.2 评论匹配语义)
  ④ 评分回流 (Q3 N=1): 某 sub 出现 ≥1 条 relevant 评分 (帖或评论) →
     ensure_sub 提升为高频定期拉取 (60s tick 增量) — 纯数据规则, 无语义
  ⑤ 语料积累: 高频拉取使该 sub 帖+评论语料持续增长 → 后续走库内零 Arctic
```

**匹配执行单位**: product_match 从"词表 × 全库"改为"词表 × 订阅 sub 清单"
(清单 sub 集合去重; 池外 sub 先走 ② 取货再匹配)。同一 sub 被多订阅引用 →
语料共享, 只拉一次。**评论是匹配语料的一部分** (comment_store 与 post_store
同属清单 sub 语料, 见 §3.2)。

**与 ArcticShift 对齐映射**: agent 的"搜索" = 我们的 sub 取货 (批量拉) + 语料
缓存 + 词匹配 + 评分回流扩池。Arctic 只是数据源接入层; 对 agent 服务面完全
自持 (sub 清单 / 词表 / 命中判定 / 扩池都是我们的逻辑)。

> 2026-09-09 用户补充 (采纳): 池外 sub 直接先拉货, 容量 = max(7d 全量,
> 3000 条), 已实测 20-50s 可行 (§1.2 表)。

---

## 3. 逐点定夺 (2026-09-09 全部拍板)

### Q1. 词表匹配层 → **彻底 sub 锚点**
每订阅匹配 = 词表 × 该订阅 sub 清单 (笛卡尔积, Q2), **只在这些 sub 的语料内
匹配**。全库扫描 (词表 × 整个 post_store) 废弃。池内 sub 走库内 FTS (免费);
池外 sub 先整 sub 批量拉 (§2-②) 再匹配。

### Q2. sub 清单数据面 → **订阅级 + 全局共享池 + 笛卡尔积**
- **订阅级清单**: 存 product_subs (新增 sub_list), agent 用
  `vibe_sub_list_update` 维护 (可查名录后选 / 私有自定)。
- **拉取池全局共享**: sub_monitor/sub_pull_state 是全局供给池 — 清单只决定
  "该订阅搜哪些 sub"; 语料/拉取所有订阅共享 (A 订阅拉的货 B 订阅也能搜)。
- **词 ↔ sub 笛卡尔积**: 匹配 = 清单内全部 sub × 全部词, 服务器去重执行;
  agent 不需精确到词。命中率数据积累后再考虑是否细化到词级。

### Q3. 评分命中提升 → **N=1**
某 sub 出现 ≥1 条 relevant 评分 (lead_pool status='delivered') → ensure_sub
提升为高频定期拉取。纯数据规则, 无语义, 属后端容量管理。语义: "agent 评过
一个 relevant = 这 sub 有货值得持续拉"; 纯拉无评分不提升 (池外批量拉后只
保持低频, 见 §2-④)。

### Q4. 与现有自动扩池机制 → **定稿, 见 §3.1**

### Q5. 落地顺序 → **同意 (见 §5 实现清单)**

---

## 3.1 Q4 详解: agent 驱动扩池 vs 退役机制 (定稿)

### 3.1.1 退役前机制角色 (2026-09-09 定稿时点)
**A. reserve_sync (8h) — 数据驱动储备分层 (退役前 raw 口径, 2026-09-09 后改
delivered — 见 §3.1.5)**: deep (lead_pool 命中 ≥3 产品且
入池 ≥40 → 90d 深拉) / shallow (其余被命中 sub + num_posts 热度 top-500 → 7d)。
**B. sub_discovery (30min) — 新订阅冷启动自动补拉**: 产品描述词法匹配 catalog
→ 自动 ensure_sub + 7d 首拉 (每订阅一次)。

### 3.1.2 处置结论
| 机制 | 处置 | 依据 |
|---|---|---|
| reserve **相关腿** (原命中腿, 判据改 delivered) | **保留, 判定统一为评分相关** — 见 §3.1.5: deep = 累计 delivered ≥10; shallow = 池内其余 (清单引用/试货中)。raw 命中 (词匹配入池) 不再参与价值升降 | 用户定调 (2026-09-09): "靠命中 product 决定升降不合适, 统一语义, 以评分相关为准" + 附录 A (raw 89.6% 假象 vs relevant 4.6%) |
| reserve **热度腿** (num_posts top-500) | **退役** (S1) | 相关命中率 4.6% (附录 A): 产出量广拉 ≈ 大流量泛社区, 词 raw 命中但 95% 不相关; 交付 88% 在腿外 |
| sub_discovery 自动补拉 | **退役自动拉** (S2) | agent 负责定清单; 词法匹配改只读候选查询 (agent 决策用), 不再自动 ensure_sub |
| 词搜腿 (C-2) | 不恢复 | 由新机制 (agent 清单 × 整 sub 批量拉 + 评分回流) 取代 |

### 3.1.3 冷启动基础存量 (S3 — 核心)
用户定调: "重点冷启动, 我们应该保证 sub 面有最基本的存量, 而不是每一次都
从 0 开始, 原来热度腿的意义就是这个; 热度腿命中率很低, 就要用其他方式。"

基础存量改按**评分相关性**选 (非产出量, 非 raw 命中):
- **A. 历史验证面 (primary, 库内已有货)**: reserve 相关腿全体 — deep (累计
  delivered ≥10, 90d 历史) + shallow (其余在池 sub, 容量 = max(7d 窗口,
  3000 条))。被评分验证过的垂直社区。agent 选这些 → **库内立即可搜,
  零 Arctic**。
- **B. 垂直候选面 (补充, 可能无货)**: catalog topic_kw 命中垂直词 (saas/
  marketing/niche 等) 的 sub — 按需求域选, 供 agent 找新垂直候选; 选了无货 →
  批量拉。
- **C. 池外冷门**: agent 凭 catalog 描述自定 → 整 sub 批量拉。
冷启动流程: 新订阅 → agent 查候选 (A 有货 + B 垂直) → 定 3-10 sub 清单 →
A 立即可搜, B/C 触发批量拉 → 评分 relevant ≥1 → 该 sub 进高频定期拉取。

**维护责任**: A 面由 reserve 相关腿 (deep/shallow 按 delivered 分层) + 新机制
评分回流持续生长; B 面由 C-3 catalog 月度刷新维护 topic 标注。即: 冷启动
存量 = "被评分验证过有货的 sub 面" (数据驱动, 非产出量/非 raw 命中),
agent 选择 + 服务器执行。

### 3.1.4 定稿后语料拉取池构成
```
语料拉取池 (全局共享) =
   高频定期拉 (60s tick 增量): 清单引用且 7d 窗 relevant ≥1 的 sub (Q3/HIGH)
   ∪ 深储备 90d: reserve 相关腿 deep = 累计 delivered ≥10 (稳定产出的 sub)
   ∪ 基础存量 A: reserve 相关腿 shallow = 其余在池 sub
                 (容量 max(7d 窗口, 3000 条) — 冷启动立即搜索)
   ∪ 首次验证中: agent 指定池外 sub → 批量拉 (低频, 评分后升频)
无: 热度 top500 广拉 / sub_discovery 自动补拉 / 全库扫描 / 词搜腿

> ⚠️ **已被取代（2026-09-16，见 `core/02` §5 / unified 文档 §0.2）**：下面这段的
> `max(7d, 3000)` 是**保底（下限）**口径，实测 7 天量中位数只有 5 条 → 窗口从未生效、等于不删。
> 现改为**上限**口径：非 deep **30 天 + 上限 300**、deep **90 天 + 上限 30000**（已实现）。
> 保留原文作为**决策沿革**（拉取帽 `BULK_PULL_CAP=3000` 仍独立存在，别把两者混为一谈）。

浅储备容量口径 (2026-09-09 用户补充): "7d 容量 = 7d 或 3000 条, 以较大为准"
   → 拉取/存留目标 = max(7 天窗口全量, 最近 3000 条): 冷门 sub 7d 不足
   3000 → 往前补足 3000; 超活跃 sub 7d 已超 3000 → 拉满 7 天 (可 >3000)。
   帖子与评论同口径 (评论活跃 sub 7d 可 >5000)。
```

### 3.1.5 reserve 相关腿判定口径 (raw → delivered, 2026-09-09 用户定调)
**原则**: raw 命中 (词匹配入池) 只作试货入口, 不参与 sub 价值判定; 价值
升降统一以评分相关 (delivered/relevant) 为准。

| tier | 判据 (reserve_sync 每 8h 重算) | 存留/拉取 |
|---|---|---|
| **deep** (90d) | 该 sub 累计 **delivered ≥10** (帖或评论线索, 原: 命中 ≥3 产品 且 入池 ≥40 — raw, 弃用) | 90d 窗口历史保留 (帖+评论) + 深拉 |
| **shallow** (在池底) | 池内其余: agent 清单引用 / 首次批量拉后试货 / 未达 deep | 容量 **max(7d, 3000 条)** (帖+评论) |
| HIGH/LOW (频率) | 见 §5.1① — 7d 窗 relevant ≥1 升 HIGH, 护栏降 LOW | 60s tick vs 低频 |

- 迁移: 上线时按新口径重算 — 原 raw-deep (742 个) 中无 delivered ≥10 的
  降回 shallow (接受收缩 — 用户确认); delivered ≥10 的保留 deep。
- 语义: deep = "被评分反复验证稳定交付的 sub" — 与 agent 驱动天然一致
  (彻底锚点后, 清单内匹配 → delivered 只来自 agent 认可的 sub)。

---

## 3.2 评论语料定位 (2026-09-09)

**用户定调**: "评论的价值和帖子一样, 甚至更高" — 评论是核心语料资产,
不是可退役的旁路。

**现状实证 (2026-09-09)**:
- comment_store (PG 独立表, 非 post_store): 17,390 条评论, 367 个 sub,
  各带 tsv+GIN。post_store 帖子 539,727 条 — 评论语料仅为帖子的 ~3%。
- 来源: comment_enrich (30min) 只给 **lead_pool 已入池需求帖**拉评论
  (10 帖/轮 × fetch_post_comments link_id 单帖) — 不是 sub 级采集;
  今天日志 posts=10 comments=61 (每轮 ~50-70 条 — 量小)。
- 匹配: 只有 kw_type='comment' 的词 (全库 36 个, 大半 removed/retire) 搜
  comment_store; 近 30 天 comment 线索入池仅 6 条 vs 帖线索 ~30 万 —
  **评论通道近乎闲置** (评论价值未被利用)。

**v2.2 处置**: 评论升级为 sub 级双通道取货的一部分 (§2-②, 实测 §1.2) —
评论随清单 sub 批量入库 (comments/search?subreddit 滚动, 2min/sub 内完成),
存留窗口随 tier (deep 90d / shallow max(7d,3000), cleanup 按 tier 分窗 —
与帖子一致)。

**✅ 定稿: 评论匹配语义 = 与帖子完全一致 (2026-09-09 用户拍板)**
- **匹配层不做通道区分**: 词表所有词 (entity/tail/competitor) 同样匹配该 sub
  评论 — 同一 FTS 引擎 (tsv @@ websearch)、同一按清单 sub 过滤
  (WHERE sub=<清单 sub>)、同一全召回 raw 入池 (score=0)。无独立评论匹配
  逻辑; 噪声/相关性由 agent 词表质量与评分兜底 (v2.1 边界: 匹配层只召回
  不判, 词命中全交判官 — 评论不搞特殊)。
- **原 comment 词型机制退役**: kw_type='comment' 只搜评论的限制取消 (36 个
  comment 词兼容为普通词或清理)。
- 实现注意 (非语义, 实现时处理):
  1. 评论 = 独立线索: 同一父帖, 帖命中与评论命中是两条候选 (url: 帖 url vs
     评论 permalink), 都 raw 入池, agent 各自评分 — 不合并;
  2. 防重水位: 帖用 scored_posts, 评论沿用 comment_store matched_at (已入池
     评论不重复入) — 双通道各自防重;
  3. 噪声兜底: 评论闲聊多 → raw 命中量大 → agent 用词表质量/换词控制
     (数据后看 rejected 率), 服务端不预过滤。

**✅ 定稿: 评论深度窗口 = (A) 完全同帖 (2026-09-09 用户拍板)**
- **管理机制与深度窗口完全一致**: 帖与评绑定同一 sub 生命周期 (同一
  sub_pull_state 调度/水位、同一 sub_reserve tier、升降级、按 tier 清理 —
  cleanup 帖+评都按 tier 分窗)。一个 sub 的语料 = 帖+评, 同一管理面。
- **深度窗口同帖**: deep = 帖+评都 90d 全历史 (deep 90d 评论首拉 ~10 分钟/
  sub — 实测 SaaS 30k 评论/599s); shallow = 帖+评都 max(7d, 3000)。
- **容量**: VPS 80GB (2026-09-09 用户纠正 — 非 8GB) — 评论语料 (帖的 3-5x)
  无容量压力。唯一成本是 deep 90d 评论**首拉时间** — 由串行队列消化,
  且只发生在"升 deep 后一次性深补拉" (首次取货仍浅: agent 指定 → 取近
  max(7d,3000) 试货; 升 deep (delivered ≥10) → 触发帖+评 90d 深补拉, 队列
  逐 sub 消化, 每 sub ~10min 可接受)。
- 时序: 首次取货 (浅) → 评分验证 → 升 deep → 深补拉 90d (帖+评) → 之后
  60s 增量维持 90d 滚动窗口。



## 4. 工具契约草案 (新/增强, 待实现时细化)

| 工具 | 方向 | 契约 |
|---|---|---|
| `vibe_sub_catalog` | 读 | 候选 sub 查询: `query`(产品描述词/关键词) → 返回 sub 列表 (A 有货面: reserve 相关腿 — deep=delivered≥10 / shallow 在池; B 垂直面: topic_kw 匹配; C 名录词法) — 每条标注 `stock`(in_pool/needs_pull)、tier、**delivered 数**、体量 |
| `vibe_sub_list_update` | 写 | `subscription_id`, `subs`(list, 全量替换或增量 add/remove) → 存 product_subs.sub_list; 返回清单内各 sub 拉取状态 |
| (服务器自动) 清单 diff → 取货 | — | 清单更新后: 清单内不在池的 sub → 批量拉 (每轮上限 N 防风暴, 状态可查) |
| `vibe_sub_pull_status`(或并入 list_subs/sub_health) | 读 | agent 可见: 清单 sub 的拉取进度 (待拉/拉取中/已入池/高频) |
| `vibe_search_probe` | 读 | ⛔ **2026-09-11 已下线**（owner 定调，推翻本条"保留"结论）：它是**绕过统一拉取面的同步拉取**（≤5 sub × 7 天帖+评，单次可挂 10–20s），与 `vibe_sub_list_update` 加清单 → 服务端排队取货重复，且生产上无任何调用方。池外取货唯一入口 = sub 清单；搜索唯一入口 = PG 内部 FTS（`vibe_keywords` 命中统计 / `pipeline_recent`） |
| 词表/评分 | 已有 | vibe_keyword_add/remove、vibe_submit_score (不变) |

---

## 附录 A: 热度腿命中率调查 (生产 PG, 2026-09-09)

口径: raw 命中 = lead_pool 入池 (词匹配到货); 相关 = lead_pool
status='delivered' (agent 评 relevant; 营销舰队与客户统一写 lead_pool)。

| 层级 | 热度腿 top500 | 全体 | 说明 |
|---|---|---|---|
| raw 命中 (词匹配入池) | 448/500 = 89.6% | 1249 sub | 泛帖也会被词命中 — 高层是假象 |
| agent 真评过 (delivered+rejected) | 156/500 = 31.2% | 602 sub | 领来评的仅三成 |
| **relevant (交付)** | **23/500 = 4.6%** | 200 sub | **相关命中率极低** |
| 被评过的相关率 | 16.5% | 23.2% | 热度腿货反而更不相关 |
| relevant sub 里来自 top500 | 12% (177/200 在腿外) | — | 交付几乎全在热度腿外 |

relevant 交付 top: SaaS 524 / smallbusiness 177 / DigitalMarketing 175 /
buildinpublic 170 / SideProject 167 / b2bmarketing 152 / Entrepreneur 118
(HOT) / startups 114 / indiehackers 85 / FacebookAds 58 / AI_Agents 55 /
AppBusiness 44 / sales 43 / SEO 41 (HOT) / Startup_Ideas 37 / nocode 36 /
microsaas 33 / **Nails 30 (345 产品)** ... 绝大多数标记 [deep] (调查时点
deep = raw 命中口径; 2026-09-09 后改 delivered 判据 — §3.1.5),
[HOT] 仅 Entrepreneur/SEO/webdev 少数大 sub。

结论: 产出量 top500 广拉 ≈ 大流量泛社区, 词 raw 能命中但 agent 评 95% 不相关;
真交付来自被评分验证过的垂直社区 (deep / 评分回流) — 与"价值判定统一以
评分相关为准"一致 (2026-09-09 用户定调)。

---

## 5. 实现清单 (Q5 顺序) — 2026-09-09 晚全部完成 ✅

1. **✅ sub 清单数据面**: product_sub_list 表 + `vibe_sub_list_update`
   (replace/add/remove/list 只读) + `vibe_sub_catalog` (A/B/C + stock/tier/
   delivered/name_hits, 短领域词冷启动引导); 存量 50 订阅回填 (历史命中面);
   SKILL 决策循环 v2.2 化 (搜索面 = sub 清单)。
2. **✅ 池外取货 (帖 + 评论双通道)**: provider 滚动 (posts/comments before
   游标, cap max(7d,3000)); cleanup 帖+评按 tier (deep 90d / 浅 max(7d,3000)
   保底); sub_pull_request 串行队列 worker (独立线程, 与 60s tick 共享
   Arctic 锁); list_update 自动入队 + **返回 per-sub pull_state
   (queued/fetching/fetched/failed)**; **取货 done 即触发关联订阅匹配** (e2e
   问题⑤); probe 语义对齐 (纯 fetch 小窗 200 + 本地匹配, e2e C)。
3. **✅ 评分回流 + 分层 + 深补拉**: reserve_sync 改 delivered 口径
   (deep = 累计 delivered ≥10 / high = 7d ≥1 / low), 删热度腿, low 候选收集
   (retire 延步骤 4); 升 deep 深补拉 90d (守卫: 语料 <60d 才补); enqueue
   days 参数。
4. **✅ 退役与收敛**: product_match 改词表 × 订阅清单 (Q1, fts_match/fts_
   match_comments subs 参数 LOWER 归一); sub_discovery 自动拉停 (catalog 词法
   留 vibe_sub_catalog); comment_enrich 停 (双通道取代); **池收敛 1348→205**
   (retire_low_pool.py: deep58/high107/low40); comment 词型限制取消 (评论通道
   现由 comment 型词驱动, 全词评论匹配待语料充实后放开 — §3.2 方向)。
5. **✅ e2e 验证**: 全新产品电动剃须刀全链路走通 (见 v22-sub-anchor-e2e-
   test-report-20260909.md): subscribe→catalog→清单→取货(3-8.5min/sub)→
   词表→45s 匹配→leads→评分 2 relevant→交付。修复: WAF BIC 放行 mcp API /
   comment_id 列默认污染 (30 万行清洗) / is_comment 按 kw_type / catalog
   排序 / probe 纯 fetch。5. 观察期 (ops_check v22 段 24h 滚动后对比)。

---

## 5.1 实现细节定夺 (Review 4 留意点, 2026-09-09)

### 🟡① 升降频状态机 (N=1 升频需配降频护栏)
**问题**: 单条误评 relevant → 升频; 后续全 rejected 仍高频拉 = 浪费配额。
**方案**: sub 拉取等级状态机 (HIGH/LOW 两档 + 池外未拉状态; 存 sub_pull_state
或 sub_reserve.tier 扩展):

| 档 | 拉取策略 | 进入 | 离开 |
|---|---|---|---|
| **HIGH** (高频) | 60s tick 增量 | 7d 窗 relevant ≥1 (Q3) | 7d 窗内被评 ≥5 条且 relevant=0 → 降 LOW; 或相关率 <5% 持续 7d |
| **LOW** (低频/观察) | 批量拉一次后低频轮询 (日/周级) | 清单引用首次取货 / HIGH 降级 | 7d 窗 relevant ≥1 → 升 HIGH; 30d 无清单引用且无 relevant → 退池 (prune) |
| (池外未拉) | — | 清单引用但未取货 → 队列 (🟡③) | 取货完成 → LOW |

- 升频条件不变 (N=1 快试); **降频护栏** = 升 HIGH 后 7 天窗口被评 ≥5 条
  (足够样本) 且 relevant=0 → 降 LOW (防单条误评长期占高频)。
- 相关率 <5% 持续 7d → 降 LOW (大量评分但几乎不相关的 sub 不配高频)。
- 实现: sub_reserve.tier 扩为 `deep/high/shallow/low` 或独立 `sub_pull_level`
  表 + reserve_sync 同源规则 (相关腿 deep = delivered ≥10 作 90d 存留依据)。
- **与 reserve 相关腿的关系**: HIGH/LOW 管"是否高频 tick"; reserve deep
  管"90 天窗口内容存留"。相关腿 deep (delivered ≥10, 稳定交付验证) 天然是
  HIGH; N=1 升的 HIGH 是轻验证档, 由降频护栏收敛到 deep 或 LOW。

### 🟡② 存量订阅 sub_list 回填 (43 个存量订阅)
**问题**: 现有订阅无 sub_list; 彻底锚点后清单外 sub 不再匹配 → 不回填会断供。
**方案**: 一次性回填 (迁移脚本, 部署时跑):
- **初始 sub_list = 该订阅 lead_pool 中实际命中过的 subreddit** (去重; 按
  delivered 数 DESC 优先, pooled 数 DESC 次级 — "历史验证面"作初始清单,
  agent 接手调整)。
- 营销舰队 (140+ 订阅) 同规则回填。
- 清单上限: 初始回填封顶 N (如 20) — 防超大清单; agent 可再扩。
- SKILL 提示: 首次运行时 agent review 初始清单 (保留有货/删噪声/加候选 B/C),
  后续按需调组合。
- 彻底锚点切换时点: 回填完成 + agent 首轮确认前, 匹配按"清单 ∪ 原池内命中
  sub"过渡 (防切换瞬间 0 候选)。

### 🟡③ 全局取货队列 (防 Arctic 并发风暴)
**问题**: 多 agent/订阅同时触发多 sub bulk 拉 → 并发 422 风暴。
**方案**: 服务器**单一取货执行器 + 队列** (非每请求直接拉):
- 数据面: `sub_pull_request` 表 (sub, 请求者 api_key/sub_id, 状态
  pending/running/done, 触发时间) — 或复用 sub_monitor 加 `need_bulk`
  字段 + 队列视图。
- 执行: **独立调度段/后台线程** (不可并入 60s tick — 双通道单 sub 取货
  帖 20-50s + 评论 60-120s ≈ ≤2min, 60s tick 塞不下会卡死拉取主循环)。
  从队列取 **每轮 ≤N** (如 3) 个 sub 串行批量拉 (每 sub ≤2min, 一轮预算
  ≤6min), 与 sub_pull 的 ArcticShift 用量共享退避/熔断 (source_circuit)。
- 并发上限: 全局 1 个取货执行线程 (串行) — 最简单防风暴; 队列 FCFS +
  优先级 (先到先拉, 冷启动新订阅清单可标 priority)。
- 深补拉 (升 deep 后 90d) 走同一队列, 优先级低 (每 sub ~10min, 后台消化)。
- 状态回查: agent 经 `vibe_sub_pull_status`/sub_health 看队列进度
  (pending/取货中/已入池 LOW)。
- 幂等: 同一 sub 已在池/队列 → 跳过 (ensure_sub 语义)。

### 🟡④ vibe_search_probe 语义对齐 (弃 title 定向搜)
**问题**: probe 保留作 agent 单点验证, 但若仍走 title 搜 → 撞限流。
**方案**: probe = **纯 fetch 取货 (帖+评小窗口) + 本地词匹配**:
- 实现: `probe(sub, kw)` → fetch 该 sub 最近 K 条帖 (如 200) + 最近 K 条评论
  (如 200, 均纯 fetch 稳定) → 本地 post_store/comment_store FTS 词匹配 →
  返回 {found, 样例帖/评, new_into_store}。
- 语义: "这个 sub 最近有没有提到这个词的货 (帖或评论)" — 与双通道取货同构
  (只是小窗口), 不再打 Arctic title 搜端点。
- 命中帖/评入库 (幂等, 同现语义); 若 agent 后续把该 sub 加入清单 → 走完整
  批量拉 (队列 🟡③), 不重复。
- probe 的 Arctic 成本: 每 probe 帖+评各 1 次请求 ≈ 2-4s, 全局信号量限并发
  (现 _PROBE_SEM 保留)。

**4 留意点小结**: ①升降频状态机 (HIGH/LOW + 降频护栏) → §5 步骤 3;
②存量回填 (历史命中面 + 过渡并集) → §5 步骤 1;
③全局串行取货队列 (独立调度段, 每轮 ≤3, 双通道 ≤2min/sub) → §5 步骤 2;
④probe 纯 fetch 语义 (帖+评小窗口) → §5 步骤 2。
均已在 §5 实现清单对应步骤中落实。

## 6. 边界重申 (与后端职责边界一致)
- 服务端零语义决策: 词表/相关性/退役 = agent; sub 拉取管理 (清单执行/取货/
  扩池) = 后端容量管理 (评分 relevant 计数是纯数据规则)。
- 候选查询只读; 取货/扩池由 agent 清单与评分数据驱动, 无语义猜测。
