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

> ⚠️ **2026-09-02 用户定稿取代**：本节 L1/L2/L3 分层（知识驱动——人工+LLM
> 选 sub）已被 §5.6 双轨储备架构取代（全量注册表 + 热度/命中动态分层——
> 关键词不预设——vibe 客户各行业）。本节保留作历史 + 容量估算依据。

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

## 五.6、数据驱动 sub 目录 + 双轨储备架构（2026-09-02 用户定稿）

```
⚠️ 本节替代早前 463de2e 的"营销词过滤 + L1 为主"结论 — 用户指正: vibe
客户 = 所有行业初创公司 (户外帐篷/厨房用品/软件/蛋糕...) — 不局限
SaaS/marketing — 关键词不预设 — 扩池按热度 + 订阅动态, 非营销词窄集。
```

### 5.6.1 sub_catalog = 全量 sub 注册表（非过滤窄集）

```
目的: 完整 sub 清单 — name + 活跃度 + 简介 (真实 Reddit 热度 — 非 post_store
      反推) — 供订阅匹配 + 储备分层依据
数据: Arctic subreddits/search 返回全字段 (实测 200):
      display_name / subscribers / active_user_count (真实活跃度) /
      description + public_description (简介) / title / created_utc / over18
入库: 全量 (剔 NSFW/黑名单即可 — 关键词不预设不过滤)
      topic_kw 降级为【标注】(可选项 — 仅供人工参考 — 不挡入库)
落点: 【主程序库】 (2026-09-03 B1 迁主库 — 用户定稿: 主产品数据资产 —
      服务所有客户 — 消费者 reserve_sync 热度排名 / B3 订阅匹配 均主侧 —
      原 marketing.db 落点 (工具历史) 作废 — sub_catalog.py 扫描改经
      vibedollar_v2.pipeline.post_store helpers 写主库 — 与 expand_post_store
      同模式 — 生产强制 PG)
更新频率: 低频 (月度级可接受 — 数天分片慢拉 OK — sub 清单不需经常变动)
      — 探索增量更新可能 (Arctic _meta/retrieved_on)
```

### 5.6.2 储备双轨（post_store 两窗口 — 核心定稿 — 2026-09-03 修正）

```
🟢 7 天浅储备 = 【热度高的 sub】— 只看热度 (subscribers/num_posts/活跃度 —
   不看命中 — 用户定稿): 广谱覆盖 — 任意行业客户订阅第一时间有基础结果
   — 轻量轮拉 (7 天窗口 — 容量许可内尽可能多的热度高 sub)
🔵 90 天深储备 = 【被订阅产品高命中的 sub】— 名单规则 (用户认可):
   命中 ≥3 产品 (lead_pool 实际入池 — COUNT(DISTINCT sub_id) ≥3)
   + 帖量门槛 (post_store 存量 ≥500 — 防长尾小命中占深储备)

动态调整 (热度 ↔ 命中联动):
  热度高 sub + 被订阅产品高命中 → 升级 90 天深储备
  命中低 (高热度但无产品命中) → 保持/降回 7 天浅储备
  (90 天窗口持续补给; 7 天窗口轻量轮拉 — 容量不浪费在低命中深度)

90 天 vs 7 天 = 两层储备 (非替换): 7 天纯热度广谱; 90 天命中名单深度 —
  热度入 7 天 (不考察命中) — 命中升级 90 天 (名单规则 + 巡检)
```

### 5.6.3 订阅驱动（动态匹配 + 清单巡检）

```
客户订阅产品 (帐篷/厨房/软件/蛋糕...) → 产品描述匹配 sub 目录:
  - 相关 sub 已在储备 (7/90 天) → 评估命中 → 高命中升级 90 天
  - 相关 sub 欠缺 → 补拉 (先 7 天浅储备 → 命中高再升 90 天深储备)
机制: M-sub LLM 扩 sub (订阅时) + sub_catalog 目录查询 (补数据) 结合

动态清单巡检 (2026-09-03 用户定稿): 定期 (每日/低频) 跑命中统计 →
  90 天深储备名单动态更新 (新达标的加入 / 跌出者降 7 天) — 不手工维护
```

### 5.6.4 sub 信号分层（保留 — 早前定稿）

```
拉取侧 (sub_pull — 产品无关): 供给侧新鲜度 (帖量/空结果) 决定拉取频率
  与停拉 — 与产品无关 — 双轨储备下正确工作 (A3: 移除产品信号判停 —
  retire 前供给复活检查 — 已实施 5a0fe76)
保留侧 (decide_sub — 产品聚合): sub_feedback 全局聚合 — 产品匹配率影响
  储备层级 (升降 7/90 天) 与优先级 — 不删 sub_pull_state
```

### 5.6.5 实施状态

```
✅ 已实施: sub_catalog.py 游标翻页 (created_utc+after — 零 422 实测) +
   topic 标注函数 + verify 帖量 (8618c3b/3764bed)
✅ 已实施: A1 record_sub 恢复 + A3 复活机制 (5a0fe76)
✅ 已实施: L1 27 全 active (stage_6 真实注册 — 手动补跑 09-03 —
   14 未注册/retired 全复活 — indiehackers/sales 等 interval 3600)
✅ 调查 (09-03 VPS 实测): 命中广度分布 (幂律 — SideProject 131 产品) +
   90 天深储备候选 202 (≥3 产品) = L1 27 + 非 L1 175; 容量分层:
   大 sub (≥3000帖) 14 + 中 (500-3000) 29 + 小 (<500) 159 →
   90 天名单建议 43 (≥500帖); 小命中 sub 走 7 天浅储备观察
✅ 调查: Arctic 增量检测 = _meta.num_posts_updated_at 批次戳 (全库统一
   2026-06-29/07-27 — 月度刷新) — 1 请求探测批次戳变化才重扫目录
✅ 已实现 (843ddd8): 双轨储备 D1-D4 + B1
   D1 sub_reserve 表 (sub/tier shallow|deep/none + hit_products/pooled_posts)
   D2 cleanup_expired 按 tier 分窗口 (deep 90 天 / 其余 7 天 — 实测: deep
      20 天帖保留 — shallow 删)
   D3 reserve_sync 8h 巡检 (命中≥3 + 入池≥500 → deep; 被命中+热度 → shallow;
      动态升降级 — 实测: SideProject/SaaS deep / small shallow)
   D4 v3_scheduler 8h 接线 (RESERVE_INTERVAL — run_log reserve) + --reserve CLI
   B1 sub_catalog 全量注册表 (去营销词过滤 — +active_users/num_posts/
      public_description — topic_kw 降标注)
✅ 已实现 (2026-09-03 B2/B3 — 用户 4 项定稿: catalog 迁主库 / B2 并入
   sub_pull_state / B3 30min 段 / 词法目录匹配+M-sub):
   B1b sub_catalog 迁主库 (post_store.init_tables DDL — reserve_sync 热度源
      切 catalog.num_posts (空表降级 post_store 近似) — heat_posts 落库 —
      sub_catalog.py 改主库写 (生产强制 PG) — marketing_db DDL 移除)
   B2 浅储备拉取调度: reserve_sync 巡检末把储备名单内非 paused 的 sub
      ensure_sub 注册 → 60s tick 自适应增量接管 (三态/水位/熔断复用);
      tick 冷启动窗口按 tier 推导 (deep 90 / 其余 7 — 防浅储备拉 90 天浪费)
   B3 订阅驱动补拉: sub_discovery.py (新) — 30min 管线段前跑 run_for_new:
      未发现订阅 (sub_discovery_log 去重 — 每订阅一次) → 产品描述实义词
      (非预设行业词 — 停用词过滤) ↔ catalog name/简介 LOWER LIKE → 命中词/
      活跃度排名 + M-sub LLM (expand_subreddits) 补充 → 欠缺 sub (非
      active/paused) ensure_sub + 7 天窗口首拉 → 命中高由 8h 巡检升 90 天。
      大小写变体防护: catalog 原 case + 存量名 (LOWER 查找) 防双拉同 sub。
      CLI: python -m vibedollar_v2.v3_scheduler --discover [--limit N]
   ✅ 本地逻辑测试 17/17 (SQLite 隔离库 — catalog/热度/搜索/分层/注册/
      发现记档/补拉 fake/窗口推导) + py_compile + AST globcheck
✅ 已实现 (2026-09-03 复评 F1-F4 — VPS 部署实证后修复):
   F1 deep 帖量门槛定稿 = lead_pool 入池 ≥40 (原 500 过严 — VPS 实证仅 2;
      40 → 38 个干净需求 sub — 防 Music/TooAfraidToAsk 等入池个位泛 sub)
   F2 catalog 热度腿启用门槛 CATALOG_HEAT_MIN_ROWS=3000 (冒烟/半扫 <3000
      行 → 禁用 num_posts 排名 → 降级 post_store 近似 — 防 120 行微型 sub
      样本污染浅储备 68 行垃圾注册实证)
   F3 discover desc 归一化 (product_en 字面量 ''/垃圾值回落 product —
      VPS 实证 278/283 product_en="''" → 词法空+LLM 空串静默空转) +
      leg 异常逐腿记 err (sub_discovery_log.err 可观测)
   F4 reserve_sync ⑧ prune — 掉出当前名单的旧 reserve 行删除 (防残留
      垃圾 sub 永存 + 持续被 tick 拉) — 返回 pruned/pruned_n
   F5 (运维一次性 — VPS): retire 不在 reserve 且无命中 (lead_pool) 的
      pull-state 伪影 39 个 (零内容小写变体/死注册 — saas/sideproject 等
      case 重复行) — ensure_sub 可复活
   F6 discover _lookup_monitor ORDER BY status 优先 (active→paused→retired)
      — 原 LIMIT 1 无排序命中 retired 死变体 → 误复活小写孪生 (VPS 实证
      discover 复活 'saas' 于 'SaaS' active 旁) — 生产验证 n_llm=7/pulled=0
部署实证 (2026-09-03): deep 38 (入池≥40 名单) / shallow 480 / B2 注册后
  pull_state 504 / 冒烟 catalog 120 行仍为热度腿禁用态 (真扫后接管 —
  伪 heat sub 届时自动出局)
📋 待续 (部署阶段):
  sub_catalog 全量首扫 (VPS 慢拉 — 月度级 — 批次戳增量 — 扫完热度 top N
     自动接管浅储备排名)
  deep 名单首灌 + B2 注册 (VPS 部署后立即跑 --reserve — 必须在每日 06:00
     cleanup 前 — 防非 deep 存量 90 天帖被 7 天窗口误删)
  存量订阅 B3 发现消化 (VPS 跑 --discover --limit 大 数轮 — 27 active)
  v3-backend 重启 (D1-D4+B2+B3 全量上线 — 用户确认 unit 名)
  容量实测调: SHALLOW_TOP_N=500 / 浅储备拉取频率 / LLM 腿每订阅成本
  ⚠️ 早前"营销词过滤 + L1 为主"方向作废 — 见本节头
```

## 六、待确认

1. ✅ 90 天深储备规则定稿: 命中 ≥3 产品 + 入池 ≥500 (动态 — 符合即入)
2. ✅ 7 天浅储备定稿: num_posts 热度 top N (N 按容量 — 8GB 起步 — SHALLOW_TOP_N=500)
3. ✅ 动态清单巡检频率定稿: 8h (v3_scheduler reserve 段)
