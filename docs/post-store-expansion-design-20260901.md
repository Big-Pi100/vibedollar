# post_store 扩池设计（数据底座——chat 即时线索前置）— 2026-09-01

> **来源**：2026-09-01 用户定调——"无法即时获得相关度高的帖子"的根因 =
> **post_store 规模太小**（66,868 帖——词匹配 + 订阅 sub + 90 天窗口交集）。
> 90 天窗口**不变**——重点是**扩大订阅 sub 集全量拉**——估算 VPS 容量——
> **容量范围内尽可能覆盖多的 sub**。

## 一、现状与量级（实证）

```
post_store 当前: 66,868 帖（90 天——词匹配 + 订阅 sub——交集小）
采集机制: run_word_searches（词池排期搜）+ reddit_collector（订阅 sub）
  ——非全量——池 = 词覆盖的交集

90 天帖量实测（Arctic Shift posts/search 密度推算——2026-09-01）:
  SaaS ~39,506 | smallbusiness ~25,323 | indiehackers ~11,124 | startups ~8,623
  sales ~6,675 | Entrepreneur ~3,601 | B2BMarketing ~1,947 | marketing ~1,511
  → 单 SaaS sub ≈ 当前全池 60%——扩池空间巨大
```

## 二、容量模型（每帖存储成本估算）

```
post_store 每帖存储: title/body/url/author/score/comments + FTS 索引
  + PG tsv 生成列（双索引）——保守估算 ~6KB/帖（正文 2KB + 双索引）
当前池: 66,868 帖 ≈ 400MB
扩池目标:
  100 sub × 平均 1 万帖/90天 = 100 万帖 ≈ 6GB
  250 sub × 平均 1 万帖 = 250 万帖 ≈ 15GB
  500 sub（长尾含小 sub）≈ 500-800 万帖 ≈ 30-50GB
VPS 磁盘预算（2026-09-01 确认——系统盘 80GB——post_store 预算 8-16GB = 磁盘 10-20%）:
  磁盘 40GB  → post_store 预算 4-8GB  → 覆盖 ~70-130 sub
  磁盘 80GB  → 预算 8-16GB           → 覆盖 ~130-260 sub（L1+L2+L3 部分）✅ 本机
  磁盘 160GB → 预算 16-30GB          → 覆盖 ~260-500 sub

本机定案（80GB——保守 8GB 预算起步——余量监控扩）:
  8GB / ~6KB每帖 ≈ 133 万帖（90 天窗口）→ 平均 1 万帖/sub → ~130 sub
  L1 核心 30-50（~1-2GB）+ L2 扩展 50-80（~3-5GB）+ L3 长尾余量扩
  容量监控: 巡检加 post_store 大小——接近预算告警（扩 sub 或压缩）
```

## 三、sub 覆盖策略（分层——容量内尽可能多）

```
L1 核心（需求信号密集——30 sub——2026-09-01 Arctic 实测 90 天量级）:
  SaaS 33.4k | smallbusiness 22.9k | SideProject ~123k* | buildinpublic 12.6k |
  DigitalMarketing 11.3k | webdev 10.9k | Startup_Ideas 9.8k | startups 8.8k |
  facebookads 8.4k | SEO 7.1k | sales 6.6k | NoCode 3.9k | Entrepreneur 3.6k |
  freelancing 3.2k | sidehustle 1.8k | B2BMarketing 1.9k | PPC 1.6k |
  ProductManagement 1.5k | marketing 1.5k | SaaSsales 1.4k | LeadGeneration 675 |
  growthmarketing 308 | marketresearch 307 | juststart 277 | 低量: ContentMarketing/
  salesengineering/UserResearch/product_market_fit（量 0 或极低——需求信号稀疏——
  可延后）| indiehackers/Emailmarketing（重试可达）
  合计 ~27.7 万帖/90天 ≈ 1.6GB（6KB/帖）——当前全池（66.9k）4 倍——8GB 预算内安全
  *SideProject 估算异常高（密度推算偏——实际以采集为准——大 sub 无疑）
L2 扩展（相关长尾——50-150 sub）:
  客户研究（UserResearch/product_market_fit/marketresearch）、
  工具类（webdev/Programming/freelancing/SaaSsales）、
  行业垂直（特定领域需求讨论）...
L3 长尾（容量富余时——150-500 sub）:
  更小众 sub——需求精确但量少——AI 爬虫/评论线索补充

采集: Arctic Shift posts/search 按 sub 全量拉（无词过滤——sub 全集）
  90 天窗口——post_id 幂等去重——FTS 重建
```

## 四、实施（主程序数据底座——营销试点受益）

```
① 采集改造: 按 sub 清单全量拉（fetch_subreddit_posts 已有——扩展到
   L1+L2 sub 集）——词搜保留（补充）——池从"词交集"变"sub 全集"
② 存储: post_store 幂等去重（post_id）——FTS 增量/重建——容量监控
   （巡检加 post_store 大小——接近预算告警）
③ 容量确认: VPS 磁盘 → 定 L1/L2/L3 覆盖数（用户确认磁盘后定）
④ chat 即时搜索（后续）: 输入产品介绍 → LLM 提取词 → 即时搜 post_store
   （池大 = 命中多——chat 形态成立的前置）
```

## 五、受益

```
营销试点: 候选积累从"词匹配 2 条"变"sub 全集相关"——敲门砖/内容候选供给
  根治（比服务端词表优化更根本——池大 + 判真单点化 + 即时性）
chat 形态: 输入产品介绍 → 即时相关线索（池大是前提——66k 小池搜不出）
```

## 五.5、实施状态（2026-09-02 更新）

```
✅ 扩池实施: scripts/expand_post_store.py（L1 27 sub — Arctic 90 天窗口全量
   — 2026-09-02 并行 3 — 66,868 → 174,615 帖 — VPS 验证）
✅ 补给闭环 (audit 1.6): expand 拉后 _register_sub 注册主程序 sub_pull 名单
   （60s tick 接管每日增量拉新 — 90 天 cleanup 衰减防回归）+
   C1 marketing_flow stage_6 每日 --register-only 保底 + metrics pool_replenish
📋 待续: L2/L3 sub 覆盖扩层（容量监控触发 — 见系统审查 20260902）
```

## 五.6、数据驱动 sub 目录 + 信号/复活机制（2026-09-02 rereview 定稿）

```
问题: ① L1/行业矩阵 sub 清单 = 知识驱动 (人工+LLM) — 有盲猜成分
      ② sub_pull 淘汰 (信号 1 sub_feedback 产出低 → pause→retire) 用产品
         匹配率判死供给健康 sub — 信号因客户产品不同 — 误杀共享 sub
      ③ 缺复活机制 (retire 后无自动回来通道)

修复 (A1/A3/B — 本次实施):
  A1 product_match 入池按帖 sub 聚合 → record_sub (V3 生产写入方恢复 —
     两路径: 打分/交还 — sub_feedback 计数真实累计)
  A3 sub_pull._check_pause_signals 移除信号 1 (产品信号不判拉停 — 只按
     供给侧: 空结果/窗口无新帖) + _finalize_paused retire 前查 post_store
     是否重新有新帖 → 有则复活 active (供给侧恢复) — 真死才 retire
     — retire 后 ensure_sub (词搜/扩池/L1 stage_6) 重新发现即复活
  B  sub_catalog (scripts/sub_catalog.py + marketing.db 表): Arctic
     /api/subreddits/search?min/max_subscribers 枚举全量 sub 目录 (实测
     200 — 数据驱动非盲猜) → 营销关键词过滤 (41 词 topic_hit) →
     落 sub_catalog (subscribers/created/topic_score) → --verify 试拉 90d
     帖量 (密度实证) → 选入 L2/L3 扩层

sub 信号分层 (架构定稿):
  拉取侧 (sub_pull — 产品无关): 供给侧新鲜度 (帖量/空结果) 决定拉取频率
    与停拉 — 与产品无关 — sub 全量拉下正确工作
  保留侧 (decide_sub — 产品聚合): sub_feedback 全局聚合 (sub 主键无产品
    维度 — 单产品退订不清零) — 产品匹配率只影响优先级/观测 — 不删
    sub_pull_state — 复活靠 ensure_sub 重新发现

数据驱动验证结论 (2026-09-02 VPS — 463de2e):
  ❌ Arctic subreddits/search 免费层限流严重: 连续请求即 422 — 大区间
     (5k-50k) 立即拒绝 — sub_catalog 枚举可行但限流受限 (已加 422 退避
     15s 重试 — 可选慢速用)
  ✅ 替代数据 (post_store 高频 sub top 25): 18+ 已被 L1 覆盖 (SideProject
     16475/SaaS 10589/smallbusiness 9520...) — 扩池 L1 选对了 — L2 增量
     候选少 (AI_Agents/startups 等少数)
  → 【扩池供给已充足 — L1 为主】— L2 扩层增量有限 — sub_catalog 作
    慢速补充工具 (限流窗口内) 或接受 L1 为主 (数据证明足够)
```

## 六、待确认

1. VPS 磁盘容量（决定 sub 覆盖数——L1/L2/L3 分层）
2. 首期 sub 清单（L1 30-50 个——先跑通——再扩 L2/L3）
