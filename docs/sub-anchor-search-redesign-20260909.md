# sub 锚点 + kw 定向搜索设计草案 (v2.2, 2026-09-09)

> 状态: 方向草案 — 用户提议, 逐点疑问待解决后再动码。
> 关联: v2.1 设计 (frontend-agent-refactor-design-20260907.md)、后端职责边界
> (backend-role-boundary-audit-fix-20260909.md §5 C 组)、ArcticShift 对齐目标
> (后端 = 对齐并取代 ArcticShift 功能)。

---

## 0. 用户提议的方向 (原文要旨)

"我们的搜索模式要不要和 ArcticShift 对齐, 也用 sub 锚点 + kw 模式, 这样的话
就不用全库搜索。流程变成:

```
agent 先看 sub 清单 → 订阅词表 → 返回结果
  → 如果没有命中 → 优化词表与 sub 清单组合
```

这样如果 agent 定义的私有 sub 清单不在服务器的 sub 拉取列表,
则服务器调用 (ArcticShift 锚点 sub 内搜);
如果关键词命中且 agent 评分命中, 就将 sub 加入服务器拉取列表定期拉取。"

即: **搜索面 = agent 显式定义的 (sub 清单 × 词表)**, 不再靠"服务器广拉语料 +
全库 FTS 撞运气"。sub 清单里服务器没拉的 → 锚点定向搜 (库内优先, 库外
Arctic); 命中且 agent 评分命中 → sub 提升为定期拉取 → 语料越滚越厚。

---

## 1. 现状盘点 (搜索/语料怎么跑的 — 2026-09-09 实态)

### 1.1 当前搜索执行链
| 环节 | 现状 | 问题 |
|---|---|---|
| 语料入库 | sub_pull 60s 拉 sub_monitor/sub_reserve 池内 sub (reserve 热度 top500 + 命中≥3&入池≥40 deep 90d/其余 7d) | 广撒网: 靠热度/命中猜测哪些 sub 值得拉, 再全库搜 |
| 词表匹配 | product_match 30min: 词表词 × **全库 post_store FTS** (词原文 websearch/ts_rank, 全召回 raw 入池) | 搜索面 = "已拉到货" 的全体; 货没拉到的 sub 里再好的词也 0 命中 |
| 池外验证 | vibe_search_probe (agent 显式): 指定 sub 内 Arctic title 搜 → 命中入库 | agent 手动逐个试, 无结构性 sub 清单 |
| 词搜腿 (2h) | **2026-09-09 C-2 已退役**: internal 库内空转 (new=0); external (Arctic 池外) 从未生产启用 | 退役前 internal 白跑; 退役后池外无自动通道 |
| sub 扩展 | reserve_sync 8h (热度+命中腿) + sub_discovery 30min (新订阅词法补拉) | 服务器自动猜, agent 不参与 sub 选择 |

### 1.2 ArcticShift 能力约束 (对齐前提)
- 无全局搜索 (search_posts 返空) — 一切搜索必须 `subreddit=X + title=kw` 锚定 sub 内。
- 拉取: fetch_subreddit_posts 按 sub 拉最新帖 (时间窗)。
- **限流实测 (2026-09-09)**: `posts/search` 带 `title` 参数 (kw 定向搜) 限流重
  (上午返回 "Timeout. Maybe slow down", 且 title 搜单次 ≤5); 同一端点**不带
  title = 纯 fetch 稳定** (v4.3 代码注释早记"大版块纯 fetch 稳定")。
- **池外 bulk 拉取实测 (2026-09-09, 本机打 Arctic)**: 逐页滚动拉一个 sub 的
  7 天窗口 (limit=100, before 游标往前翻):

  | sub | 7 天量级 | 拉到 | 请求 | 耗时 | 422 | 速率 |
  |---|---|---|---|---|---|---|
  | PokemonGoRaids | 超活跃 (>3000/7d) | 3000 (封顶) | 33 | 46s | 0 | ~3900 条/分 |
  | Aquariums | 中 | 1386 (7d 全量) | 19 | 30s | 5 (退避成功) | ~2800 条/分 |
  | SquaredCircle | 较小 | 909 (7d 全量) | 15 | 19s | 5 (退避成功) | ~2900 条/分 |

  → **7 天全量或 1000-3000 条 = 20-50 秒**, 全成功零中断, 422 瞬时退避 (8/16/32s)
  后继续。结论: "整 sub 批量搬货" 替代 "title 定向搜" 是规避限流的正确手段,
  且货更全 (本地 title+body 全量 FTS 匹配, 覆盖面 > title 搜仅匹配标题)。

- 我们服务器 = Arctic 的**接入层 + 语料库**: 对齐 = agent 面向我们的体验就是
  sub+kw, Arctic 对 agent 透明。

### 1.3 "省 Arctic 配额" 论据 (修正口径, 2026-09-09)
- 不存在"每 2h 全词表池外轮询"机制 (external 从未生产启用; 退役前是 internal
  库内空转, 浪费 CPU 非 Arctic)。
- 真正的 Arctic 大头 = **sub_pull 广拉** (reserve top500 + 命中 sub 持续拉)。
- 收益来源:
  1. 避免未来走 external 老路 (全词表 × 锚点 无目标轮询);
  2. 搜索不再依赖"先广拉" — agent 指定 sub 才找货 → 拉取收敛到评分验证过的
     sub (省的是拉取配额, 大头);
  3. 库内优先 — 验证过的 sub 定期拉取后, 再搜走本地库零 Arctic。

---

## 2. 目标架构

```
agent 侧 (需求决策面):
  ┌─ vibe_sub_catalog (看 sub 名录/候选 — 已有 catalog 数据)
  ├─ vibe_sub_list_update (每订阅维护 sub 清单: 从名录选 / 私有自定)
  ├─ 词表 (vibe_keyword_add/remove — 已有)
  └─ 执行流: 定 (sub 清单 × 词表) → 触发搜索 → 读结果 → 未命中 → 调组合
server 侧 (供给执行面):
  对 agent 给定的 (sub, kw) 组合:
    ① sub 已在拉取池 (sub_monitor active) → 库内查 (post_store/comment FTS, 免费)
    ② sub 不在拉取池 → **整 sub 批量滚动拉取** (7 天窗口 / 最近 1000-3000 条,
       实测 20-50s, 纯 fetch 稳定 — 规避 title 定向搜限流) → 帖入库
    ③ 词表在本地对拉到的货做全量匹配 → 命中帖 raw 入候选 (score=0, 待 agent 评)
    ④ agent 评分 relevant 的帖所属 sub → 计数提升 (≥N 条 relevant)
       → ensure_sub 加入 60s 定期拉取列表 (纯数据规则, 无语义判断)
    ⑤ 该 sub 入池后 → 定期增量拉取 → 语料积累 → 后续 (sub,kw) 走库内
```

**与 ArcticShift 对齐的映射**: agent 的"搜索" = 我们对 Arctic 的 sub 拉取 +
我们的语料缓存 + 我们的词匹配 + 评分回流扩池。取代 = 面向 agent 的服务面
完全自持 (sub 清单/词表/命中判定/扩池都是我们的逻辑), Arctic 只是数据源
接入层。**注意: 池外取货不再用 Arctic 的 title 搜 (限流重), 而是整 sub 批量
拉 (纯 fetch 稳定) — "搬货" 而非 "搜货", 词匹配全在本地。**

> 2026-09-09 用户补充: "如果 agent 要求某个 sub, 如果哪个 sub 不在清单,
> 直接先拉 7 天全量贴 (或拉最近的 1000-3000 条)? 需要确定测试一下拉取速度"
> → 已实测 (见 §1.2 表): 20-50s / sub, 可行。设计按此 (②整 sub 批量拉)。

---

## 3. 逐点定夺记录 (2026-09-09 用户拍板)

### Q1. 词表匹配层 → **彻底 sub 锚点 (定稿)**
每订阅匹配 = 词表 × 该订阅 sub 清单 (笛卡尔积, 见 Q2), **只在这些 sub 的
语料内匹配**。全库扫描 (词表 × 整个 post_store) 废弃 —— 词命中面 =
agent 显式定义的 sub。池内 sub 走库内 FTS (免费); 池外 sub 走整 sub 批量拉
(见 §2 ②)。

### Q2. sub 清单数据面 → **订阅级 + 全局共享池 + 笛卡尔积 (定稿)**
- **订阅级清单**: 存 product_subs (新增 sub_list 字段/表), agent 用 MCP 工具
  维护 (vibe_sub_list_update / vibe_sub_catalog 查名录)。
- **拉取池全局共享**: sub_monitor/sub_pull_state 仍是全局供给池 — 清单只决定
  "该订阅搜哪些 sub", 语料/拉取是所有订阅共享的 (A 订阅拉的货 B 订阅也能搜)。
- **词 ↔ sub 笛卡尔积**: 每订阅匹配 = 清单内全部 sub × 全部词, 服务器去重
  执行。agent 不需精确到词 (工作量大), 命中率数据积累后再考虑是否细化。

### Q3. 评分命中提升 → **N=1 (定稿)**
某 sub 出现 ≥1 条 relevant 评分 → 服务器 ensure_sub 入定期高频拉取 (纯数据
规则: 该 sub 的 lead_pool relevant 计数 ≥1, 无语义判断, 属后端容量管理)。
语义: "agent 评过一个 relevant = 这个 sub 有货值得持续拉" — 低门槛快速扩池,
池子质量由 agent 评分把关 (评过 relevant 才算数, 纯拉无评分不提升)。

### Q4. 与现有自动扩池机制的关系 → **待解释后定 (见 §3.1 详解)**

### Q5. 落地顺序 → **同意 (定稿)**
1. sub 清单数据面 (product_subs 清单 + vibe_sub_list_update / catalog 查询);
2. probe/拉取升级: 池外 sub 整 sub 批量拉 (滚动 7d/1000-3000 条) + 库内优先;
3. 评分回流扩池: relevant ≥1 → ensure_sub 入定期拉取;
4. 观察命中率/交付, 逐步退役全库扫路径与旧机制 (见 Q4)。

---

## 3.1 Q4 详解: agent 驱动扩池 vs 现有自动扩池 (reserve_sync / sub_discovery)

### 3.1.1 现有两个自动扩池机制的角色 (现状)

**A. reserve_sync (8h 巡检) — "数据驱动的储备分层"**
- 作用: 决定每个 sub 在语料库里的"储备深度", 并注册进拉取池:
  - **deep (90 天深拉)**: lead_pool 命中 ≥3 个产品 且 入池 ≥40 帖 — 被多个
    订阅真实匹配到货的 sub, 值得保留 90 天完整历史;
  - **shallow (7 天浅拉)**: 其余被命中过的 sub + **num_posts 热度 top-500**
    (2026-09-09 你定稿保留的热度腿) — 覆盖高产出社区, 保证语料有新货;
- 触发: 每 8h 自动; 输入 = lead_pool 命中统计 (数据链) + sub_catalog 热度。

**B. sub_discovery (30min) — "新订阅冷启动自动补拉"**
- 作用: 新订阅 (从未发现过的 active 订阅) 用产品描述实义词在 sub_catalog
  里做纯 SQL 词法匹配 → 命中候选 sub 自动 ensure_sub + 7 天首拉。
- 触发: 每订阅一次 (sub_discovery_log 去重)。目的是"客户刚订阅, 服务器先给
  它拉点可能相关的货, 免得 0 候选"。

### 3.1.2 与 agent 驱动扩池的重叠与冲突

新机制: agent 显式定 sub 清单 → 池外 sub 整 sub 拉 → 评分 relevant ≥1 →
ensure_sub 高频拉取。**"谁来决定拉哪个 sub"从服务器数据猜测 → agent 显式指定。**

| 机制 | 决定谁拉 | 判据 | 与 agent 驱动的关系 |
|---|---|---|---|
| reserve **命中腿** (deep) | lead_pool 命中 ≥3 产品 | 数据链 | **天然一致**: agent 只搜清单 sub → 命中只来自清单 sub → deep = "agent 反复验证有货的 sub"。无冲突, 保留作深度管理 |
| reserve **热度腿** (shallow top500) | num_posts 热度 | 产出量 | **退役 (2026-09-09 定稿, 数据依据见附录 A)**: 相关命中率 4.6%, 交付几乎全在腿外 → 广拉无效且与"省配额"冲突 |
| sub_discovery 自动补拉 | 产品描述词法匹配 | 词法 | **退役自动拉 (2026-09-09 定稿)**: agent 负责定清单; 词法匹配改只读候选查询供 agent 用 |
| 词搜腿 (C-2 已退役) | — | — | 由新机制 (agent 清单 × 整 sub 拉) 取代, 不恢复 |

### 3.1.3 三个子问题 — 定稿 (2026-09-09)

**S1. reserve 热度腿 (shallow top-500) → 退役**
调查数据 (生产 PG, 2026-09-09):
- raw 命中层: top500 里 448/500 (89.6%) 被词匹配入池过 — 高是泛帖假象;
- 评分相关层: top500 里仅 **23/500 (4.6%)** 最终被评 relevant (交付);
- 被评 relevant 的 200 个 sub 里 177 个在热度腿外 (交付 88% 靠命中腿/其他);
- 热度腿内被评过的相关率 16.5% < 全体 23.2% — 大流量泛社区反而更不相关。
结论: "按产出量 top500 广拉" 对交付基本无效 → 退役, 停用 reserve_sync 热度腿
(catalog_top_heat 腿), 不再为热度 sub 广拉消耗 Arctic。

**S2. sub_discovery 自动补拉 → 退役自动拉**
词法匹配保留为**只读候选查询** (catalog 按产品描述词查候选 sub, agent 决策用);
不再自动 ensure_sub + 首拉。catalog 数据面继续由月度刷新 (C-3) 维护。

**S3. 冷启动基础存量 — 换源 (核心)**
用户定调: "重点冷启动, 我们应该保证 sub 面有最基本的存量, 而不是每一次都
从 0 开始, 原来热度腿的意义就是这个; 热度腿命中率很低, 就要用其他方式。"

基础存量不再按"产出量"选, 改按"需求相关性"选 (已有货 + 垂直面):
- **A. 历史验证面 (primary, 库内已有货)**: 当前 deep 名单 (命中 ≥3 产品,
  被产品词验证过的垂直社区) + 近 60 天被命中过的 sub — agent 新订阅选这些
  → **库内立即可搜, 零 Arctic**;
- **B. 垂直候选面 (补充, 可能无货)**: catalog 中 topic_kw 命中垂直词
  (saas/marketing/niche 等标注) 的 sub — 按需求域而非产出量, 供 agent 找新
  垂直候选; 选了无货 → 走 20-50s 批量拉;
- **C. 池外冷门**: agent 凭 catalog 描述自行指定 → 整 sub 批量拉 (实测可接受)。
冷启动流程: 新订阅 → agent 查候选 (A 有货 + B 垂直) → 定 3-10 sub 清单 →
A 立即可搜, B/C 触发批量拉 → 评分 relevant ≥1 → 该 sub 进高频定期拉取。

**基础存量的维护责任**: A 面 (历史验证) 由命中腿 + 新机制评分回流持续生长;
B 面 (垂直候选) 由 C-3 catalog 月度刷新维护标注数据。即: 冷启动存量 =
"被验证过有货的 sub 面" (数据驱动, 非产出量), 由 agent 选择 + 服务器执行。

### 3.1.4 定稿后整体图景
```
语料拉取池 (全局共享) =
   高频定期拉: agent 清单引用且评分 relevant ≥1 的 sub (60s tick 增量)
   ∪ 深储备 90d: 命中腿 deep (被多个产品反复验证的 sub — 保留)
   ∪ 基础存量 A: 近 60 天被命中过的 sub (7 天窗口, 供冷启动立即搜索)
   ∪ 正在首次验证: agent 指定池外 sub → 批量拉 7d/1000-3000 条 (一次性)
无: 热度 top500 广拉 / sub_discovery 自动补拉 / 全库扫描 / 词搜腿

候选查询 (agent 决策面, 只读):
   A (有货历史验证面) + B (垂直 topic 标注面) → vibe_sub_catalog 返回
   标注是否有货 (库内可立即搜 / 需批量拉)
```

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

## 4. 待办
- [x] Q1 彻底 sub 锚点 (定稿) / Q2 订阅级清单+全局池+笛卡尔积 (定稿)
      / Q3 N=1 (定稿) / Q4 S1 热度腿退役 + S2 discovery 退役 + S3 冷启动
      换源 (定稿, 数据见附录 A) / Q5 顺序 (定稿)
- [ ] 本文档定稿 → v2.2 设计正式版
- [ ] 实现清单 (Q5 顺序): ①sub 清单数据面 + 工具 ②池外整 sub 批量拉 +
      库内优先 ③评分回流扩池 (relevant≥1 → 定期拉) ④退役: reserve 热度腿 /
      sub_discovery 自动拉 / 全库扫描路径
- [ ] C-2 词搜退役的处置: 不恢复原样; 由新机制取代
- [ ] C-2 词搜退役的处置: 不恢复原样; 由新机制 (agent 清单 × 整 sub 批量拉 +
      评分回流) 取代
