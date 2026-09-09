# sub 锚点 + kw 定向搜索设计 (v2.2 正式版, 2026-09-09 定稿)

> 状态: **设计定稿** — Q1-Q5 全部拍板 (2026-09-09), 待实现 (见 §5 实现清单)。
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
| 语料入库 | sub_pull 60s 拉池内 sub: reserve (热度 top500 + 命中腿 deep/shallow) | 广撒网 (热度/命中猜), 再全库搜 → **热度腿退役 (§3.1.3-S1)** |
| 词表匹配 | product_match 30min: 词表 × **全库 post_store FTS** (全召回 raw 入池) | 搜索面 = "已拉到货"全体; 货外 sub 里好词也 0 命中 → **改 sub 锚点 (Q1)** |
| 池外验证 | vibe_search_probe (agent 显式): 指定 sub 内 Arctic title 搜 | title 搜限流重 → **升级为整 sub 批量拉 (§5-②)** |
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

  → **7 天全量或 1000-3000 条 = 20-50s**, 全成功零中断 (422 瞬时退避)。
  结论: 池外取货 = **整 sub 批量拉 (纯 fetch 稳定)**, 不用 title 定向搜
  (限流重); 且货更全 (本地 title+body 全量 FTS, 覆盖面 > title 搜仅标题)。

- 注意: 现有 `fetch_subreddit_posts` **单次只拉一页 (≤100 条), 无多页滚动** —
  批量拉需给 provider 加分页滚动 (before 游标) — 见 §5-② 实现点。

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
  ② 池外 sub 取货: 整 sub 批量滚动拉 (7d 窗口 / 1000-3000 条, 实测 20-50s)
     → 入库 (ensure_sub, 低频状态) → 本轮即可库内匹配
  ③ 命中帖 raw 入候选 (score=0, 待 agent 评); 词/命中观测照旧
  ④ 评分回流 (Q3 N=1): 某 sub 出现 ≥1 条 relevant 评分 →
     ensure_sub 提升为高频定期拉取 (60s tick 增量) — 纯数据规则, 无语义
  ⑤ 语料积累: 高频拉取使该 sub 语料持续增长 → 后续 (sub × 词) 走库内零 Arctic
```

**匹配执行单位**: product_match 从"词表 × 全库"改为"词表 × 订阅 sub 清单"
(清单 sub 集合去重; 池外 sub 先走 ② 取货再匹配)。同一 sub 被多订阅引用 →
语料共享, 只拉一次。

**与 ArcticShift 对齐映射**: agent 的"搜索" = 我们的 sub 取货 (批量拉) + 语料
缓存 + 词匹配 + 评分回流扩池。Arctic 只是数据源接入层; 对 agent 服务面完全
自持 (sub 清单 / 词表 / 命中判定 / 扩池都是我们的逻辑)。

> 2026-09-09 用户补充 (采纳): 池外 sub 直接先拉 7 天全量/最近 1000-3000 条,
> 已实测 20-50s 可行 (§1.2 表)。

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
**A. reserve_sync (8h) — 数据驱动储备分层**: deep (lead_pool 命中 ≥3 产品且
入池 ≥40 → 90d 深拉) / shallow (其余被命中 sub + num_posts 热度 top-500 → 7d)。
**B. sub_discovery (30min) — 新订阅冷启动自动补拉**: 产品描述词法匹配 catalog
→ 自动 ensure_sub + 7d 首拉 (每订阅一次)。

### 3.1.2 处置结论
| 机制 | 处置 | 依据 |
|---|---|---|
| reserve **命中腿** (deep/shallow 被命中面) | **保留** — 天然与 agent 驱动一致: 彻底锚点后命中只来自清单 sub → deep = "多个 agent 验证有货的 sub" (90d), shallow = "被命中兜底面" (7d) | 数据链, 无冲突 |
| reserve **热度腿** (num_posts top-500) | **退役** (S1) | 相关命中率 4.6% (附录 A): 产出量广拉 ≈ 大流量泛社区, 词 raw 命中但 95% 不相关; 交付 88% 在腿外 |
| sub_discovery 自动补拉 | **退役自动拉** (S2) | agent 负责定清单; 词法匹配改只读候选查询 (agent 决策用), 不再自动 ensure_sub |
| 词搜腿 (C-2) | 不恢复 | 由新机制 (agent 清单 × 整 sub 批量拉 + 评分回流) 取代 |

### 3.1.3 冷启动基础存量 (S3 — 核心)
用户定调: "重点冷启动, 我们应该保证 sub 面有最基本的存量, 而不是每一次都
从 0 开始, 原来热度腿的意义就是这个; 热度腿命中率很低, 就要用其他方式。"

基础存量改按**需求相关性**选 (非产出量):
- **A. 历史验证面 (primary, 库内已有货)**: reserve 命中腿全体 (deep 90d +
  shallow 被命中 7d) — 被产品词验证过的垂直社区。agent 选这些 → **库内立即可
  搜, 零 Arctic**。
- **B. 垂直候选面 (补充, 可能无货)**: catalog topic_kw 命中垂直词 (saas/
  marketing/niche 等) 的 sub — 按需求域选, 供 agent 找新垂直候选; 选了无货 →
  批量拉 (20-50s)。
- **C. 池外冷门**: agent 凭 catalog 描述自定 → 整 sub 批量拉。
冷启动流程: 新订阅 → agent 查候选 (A 有货 + B 垂直) → 定 3-10 sub 清单 →
A 立即可搜, B/C 触发批量拉 → 评分 relevant ≥1 → 该 sub 进高频定期拉取。

**维护责任**: A 面由 reserve 命中腿 (deep/shallow 分层) + 新机制评分回流
持续生长; B 面由 C-3 catalog 月度刷新维护 topic 标注。即: 冷启动存量 =
"被验证过有货的 sub 面" (数据驱动, 非产出量), agent 选择 + 服务器执行。

### 3.1.4 定稿后语料拉取池构成
```
语料拉取池 (全局共享) =
   高频定期拉 (60s tick 增量): 清单引用且评分 relevant ≥1 的 sub (Q3)
   ∪ 深储备 90d: reserve 命中腿 deep (多个 agent 验证的 sub)
   ∪ 基础存量 A: reserve 命中腿 shallow = 被命中兜底面 (7d, 冷启动立即搜索)
   ∪ 首次验证中: agent 指定池外 sub → 批量拉 7d/1000-3000 条 (低频, 评分后升频)
无: 热度 top500 广拉 / sub_discovery 自动补拉 / 全库扫描 / 词搜腿
```

---

## 4. 工具契约草案 (新/增强, 待实现时细化)

| 工具 | 方向 | 契约 |
|---|---|---|
| `vibe_sub_catalog` | 读 | 候选 sub 查询: `query`(产品描述词/关键词) → 返回 sub 列表 (A 有货面: reserve 命中腿 + 近 60 天命中; B 垂直面: topic_kw 匹配; C 名录词法) — 每条标注 `stock`(in_pool/needs_pull)、reserve tier、命中产品数、体量 |
| `vibe_sub_list_update` | 写 | `subscription_id`, `subs`(list, 全量替换或增量 add/remove) → 存 product_subs.sub_list; 返回清单内各 sub 拉取状态 |
| (服务器自动) 清单 diff → 取货 | — | 清单更新后: 清单内不在池的 sub → 批量拉 (每轮上限 N 防风暴, 状态可查) |
| `vibe_sub_pull_status`(或并入 list_subs/sub_health) | 读 | agent 可见: 清单 sub 的拉取进度 (待拉/拉取中/已入池/高频) |
| `vibe_search_probe` | 读 | 保留 (agent 临时单点验证) — 但库外走批量拉语义 (见 §5-②) |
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
microsaas 33 / **Nails 30 (345 产品)** ... 绝大多数标记 [deep] (命中腿验证),
[HOT] 仅 Entrepreneur/SEO/webdev 少数大 sub。

结论: 产出量 top500 广拉 ≈ 大流量泛社区, 词 raw 能命中但 agent 评 95% 不相关;
真交付来自被产品词验证过的垂直社区 (命中腿 deep / 评分回流)。

---

## 5. 实现清单 (Q5 顺序, 待开工)

1. **sub 清单数据面**: product_subs 加 sub_list 列/表; MCP 工具
   `vibe_sub_list_update` + `vibe_sub_catalog` 增强 (A/B/C 候选 + stock 标注);
   SKILL 文档同步 (决策循环: 先看 sub 清单 → 词表 → 未命中调组合)。
2. **池外取货**: ArcticShift provider 加分页滚动 (before 游标, 7d 窗口/
   1000-3000 条封顶); 清单 diff 自动取货 (每轮上限 N); probe 语义对齐。
3. **评分回流扩池**: lead_pool delivered 计数 → sub 提升高频定期拉 (Q3 N=1);
   reserve_sync 移除热度腿 (catalog_top_heat 不再调用), 保留命中腿。
4. **退役与收敛**: sub_discovery 自动拉停 (词法匹配留 catalog 查询);
   product_match 改词表 × 订阅清单 (Q1); 全库扫描路径停用; 观察命中率/交付。
5. **验证**: 单订阅端到端 (定清单 → 取货 → 匹配 → 评分 → 升频) + 交付对比。

## 6. 边界重申 (与后端职责边界一致)
- 服务端零语义决策: 词表/相关性/退役 = agent; sub 拉取管理 (清单执行/取货/
  扩池) = 后端容量管理 (评分 relevant 计数是纯数据规则)。
- 候选查询只读; 取货/扩池由 agent 清单与评分数据驱动, 无语义猜测。
