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

## 3. 逐点待解疑问 (逐个解决后再动码)

### Q1. 词表匹配层怎么改?
现状 product_match = 词表 × 全库 (池内已拉)。新方向后:
- (A) 彻底 sub 锚点: 每订阅匹配 = 词表 × 该订阅 sub 清单; 清单内 sub 库内扫,
  池外组合锚点搜。→ 全库扫废弃?
- (B) 双轨过渡: 池内保留全库扫 (池内 sub 都 agent 验证过, 全库扫 = 在其内找
  任意词, 省 API 且等价); agent 新指定的池外 sub 走锚点定向。→ 推荐先 B。
- 待定: 全库扫是否完全退役 (取决于池内规模与 (B) 的命中率对比)。

### Q2. sub 清单的数据面?
- 粒度: 每订阅 (product_subs) 一份? vs 全局共享一份 (所有订阅共用 sub 池)?
  - 每订阅一份 = 精准 (客户 A 的美甲 sub 清单 ≠ 客户 B 的 SaaS 清单);
  - 全局共享 = 省管理 (语料是共享的, 但 agent 决策面应隔离)。
  - 倾向: **订阅级清单存 product_subs, 语料/拉取池全局共享** (清单只决定
    "该订阅搜哪些 sub", 拉取池是共享供给)。
- 词 ↔ sub 绑定: 笛卡尔积 (词表 × 清单内全部 sub) 还是 agent 给词指定 sub?
  - 笛卡尔积: agent 工作量小, 但 (词,sub) 组合可能大量无意义 (泛词 × 无关 sub);
  - 词指定 sub: 精准, agent 需维护 (sub → 词) 映射, 工作量大。
  - 待定: 初始可"清单内全 sub × 词表"由服务器去重执行, 命中率数据积累后再
    决定是否要 agent 精确到词。

### Q3. "评分命中 → 入拉取池" 的判定流?
- 锚点拉到的帖: 直接 raw 入候选可领可评 (不等 30min 管线轮)? 还是先进
  lead_pool 等管线?
- 提升规则: 某 sub 出现 relevant 评分 ≥N 条 (N=1? 3?) → ensure_sub 入定期拉取。
  纯数据判定 (count relevant per sub), 无语义, 属后端容量管理 (职责内)。
- 与词搜腿旧 §4.5 的区别: 旧版无门槛 ensure_sub (任何命中帖 sub 都入池);
  新版要 agent 评分相关才入 → 池子质量更高, 容量花在刀口上。
- 2026-09-09 修正: ②取货 = 整 sub 批量拉 (非 title 搜), 故"锚点拉到的帖" =
  该 sub 窗口内全部帖入库; 词表匹配在库内跑 (走既有 product_match 或按
  sub 过滤)。命中帖的 sub 已经 ensure_sub (拉了就要持续拉), 但**提升为
  "定期高频拉取" 仍由评分命中驱动** (拉了 7 天没被评 relevant 的 sub 不进入
  60s 高频轮, 退为低频/观察)。

### Q4. 与现有自动扩池机制的关系?
已定稿保留: reserve_sync (热度+命中腿)、sub_discovery (新订阅词法补拉)。
agent 驱动扩池 (评分回流) 上线后:
- reserve 热度腿是否逐步让位 (反正 agent 指定更准)? 还是并存?
  - 倾向: 保留观察 (它是"没人指定时的兜底语料"), 若 agent 覆盖率高了再降;
- sub_discovery (新订阅自动补拉) 是否被"agent 先看 sub 清单"取代? 还是并存
  (新订阅冷启动仍需要服务器先给点货, agent 才有东西可看/可定)?

### Q5. 搜索模式与 ArcticShift 对齐的落地顺序?
建议渐进:
1. **sub 清单数据面** (Q2 定了就建): product_subs 加 sub_list 存 agent 清单
   + MCP 工具 (vibe_sub_list_update / vibe_sub_catalog 已有数据可查);
2. **vibe_search_probe 升级**: 支持"按订阅 sub 清单批量锚点搜" (库内优先 +
   池外 Arctic fallback + source 标注 — 即 C-1 的语义, 结构化到清单级);
3. **评分回流扩池**: relevant 评分 → sub 计数 → ≥N → ensure_sub (自动规则);
4. **观察**: 命中率/交付 vs 现状; 再决定 product_match 全库扫是否收敛
   (Q1-B → Q1-A 或保持双轨)。

---

## 4. 待办
- [ ] Q1-Q5 逐条定夺 (用户拍板)
- [ ] 本文档定稿 → v2.2 设计正式版
- [ ] C-2 词搜退役的处置: 若 Q 结论需要"服务端自动池外通道", 按新语义重建
      (internal 删除, external 锚点 + 数据触发 + 评分回流), 而非恢复原样
