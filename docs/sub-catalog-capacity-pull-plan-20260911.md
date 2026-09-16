# sub 目录：容量规划 + 取货时间规划（2026-09-11）

> **状态**：规划稿 — 参数已按 2026-09-11 决策定稿，**待你过目后实施**。
> **范围**：语料/目录侧（80G 盘怎么放、全量目录入池要多久、稳态刷新怎么排）。
> app 端侧的配套改动（sub 清单管理 UI、pending 跨端模型）见
> `docs/app-data-ui-refactor-design-20260911.md`（v2.2 增补）。
> **一句话结论**：**磁盘不是瓶颈，取货时间也不是**（全量目录冷启动 ≈ **1–2 天**，稳态 ≈ **2,000 请求/小时**）；
> 真正的成本在 **lead_pool 增长**（3.9 KB/行）与 **大 sub 的噪音**。

---

## 0. 结论摘要

| 问题 | 实测结论 |
|---|---|
| 简介字段丢了吗？ | **没丢**：27,637 条里 0 个 NULL、25,583 条有文本（92.6%，avg 150 字，Reddit 上限 500）。空的 2,054 条平均 7.3 万订阅，是 Reddit 侧本来没写。**是 `catalog_search` 查了字段却没放进返回** → 加字段即可 |
| 80G 盘放得下多少 sub？ | 全量目录 27,566 个 sub 的近 90 天帖 ≈ **10.0 GB**（不封顶）/ **8.2 GB**（每 sub 封顶 300 帖）；含索引与评论 **≈ 8–13 GB**。当前盘 `79G 总 / 13G 已用 / 64G 可用` → **完全放得下**，全量入池后总占用 ~23–26 GB |
| 全量入池要拉多久？ | 需 **≈ 76–91k 次请求**（100 帖/请求）→ 实测单请求 **0.08–1.2 s**（串行、1 在途）→ **≈ 21–50 小时**，即 **1–2 天** |
| 稳态刷新扛得住吗？ | 分层频率（hot 1h / warm 6h / tail 24h）≈ **2,000 请求/小时 ≈ 0.56 req/s** → 现有「1 在途 + 60s tick」机制**放得下**，只需把 `TICK_BATCH` 40 → 60–80 |
| 真正要管的 | ① **lead_pool**：3,931 B/行（含正文副本），现在 31 万行/1.16 GB；② **大 sub 噪音**（体量与相关性无关）；③ `posts_90d` 从未回填 → 目录没有真实体量，无法排序与预估 |

---

## 1. 实测基线（全部来自 2026-09-11 生产实测）

### 1.1 磁盘与库

| 项 | 值 |
|---|---|
| 磁盘 | `/dev/vda2` **79 GB 总量 / 13 GB 已用 / 64 GB 可用（17%）** |
| 库总大小 | **2,335 MB** |
| 主要目录 | `/var/lib/postgresql` 2.5G · `/opt/vibedollar` 2.4G · 日志 730M · 备份 554M |

| 表 | 行数 | 总大小（含索引） |
|---|---|---|
| **lead_pool** | 310,597 | **1,165 MB** ← 最大表 |
| post_store | 536,034 | 769 MB（heap 402 + idx 367） |
| source_health | — | 95 MB |
| comment_store | 50,016 | 89 MB |
| scored_posts | — | 56 MB |
| run_log | — | 54 MB |
| sub_catalog | 27,637 | 9.2 MB |

### 1.2 单价（含索引）

| 对象 | 单价 | 推导 |
|---|---|---|
| 帖 | **1,505 B** | 769 MB ÷ 536,034 |
| 评论 | **1,859 B** | 89 MB ÷ 50,016 |
| **候选行（lead_pool，含正文副本）** | **3,931 B** | 1,165 MB ÷ 310,597（body 平均 1,458 字，body 合计 335 MB） |

评论密度：**0.093 评论/帖**（50,016 ÷ 536,034）—— 因为评论只对 comment 词通道富集。

### 1.3 语料现状

- 覆盖 **1,271 个 sub**，536,034 帖，**全部在 90 天内**（最老 2026-07-24）→ post_store 是 90 天滚动窗口。
- 帖量分布：`p50 203 / p90 786 / p99 5,596 / max 20,903`，均值 422。
- **在池（`sub_monitor` active）= 234 个 sub**，覆盖 209,109 帖（39% 语料）。
- 储备分层：`sub_reserve` 232 个（**deep 60 / high 62 / low 110**）；`product_sub_list` 有 1,021 条清单引用。
- 取货队列 `sub_pull_request`：**29 done / 0 pending**（当前无积压）。

### 1.4 取货能力实测

| 项 | 值 |
|---|---|
| 单请求延迟（posts，limit=100） | 2.00 / 1.14 / 1.13 / 0.73 / **0.077 s**（冷启动 2s，热态 ~0.1s） |
| 单请求延迟（comments，limit=100） | 0.83 / **0.086 s** |
| 响应体（100 帖） | **302 KB** / （100 评论）188 KB |
| 页大小 | **limit ≤ 100**（ArcticShift 单次上限）→ 分页靠 `before` 滚动 |
| 并发 | 代码内 **全局信号量 = 1 请求在途**（2026-08-18 实测 2+ worker → 422 风暴） |
| 限流处理 | 429 = 持久限流 → 快速失败 + `break` 整轮；422 = 瞬时限流 → 退避重试 5/15/30s |
| 入库吞吐（近期） | 最近 12 小时 **29–71 帖/小时**（含一次突发 400）；24h 1,907 帖；7d 237,211 帖（均 1,412/小时） |

> 说明：近期 12 小时的低吞吐是**自适应降频的结果**（无新帖的 sub 被拉长间隔），不是被限流卡住 —— 7 天均值 1,412 帖/小时说明链路本身跑得动。

### 1.5 目录（`sub_catalog`）

- **27,637 条**；可用（`num_posts ≥ 50` 且非 over18）**27,566 条**；**25,583 条有简介**。
- 订阅数分桶（**没有 5k 以下的小 sub**）：

| 桶 | sub 数 | 实测 90 天帖量均值 |
|---|---|---|
| 5k–20k | 13,095 | 140 |
| 20k–100k | 9,069 | 252 |
| 100k–500k | 3,874 | 557 |
| >500k | 1,528 | 463 |

- ⚠️ **`posts_90d` 全表 = -1、`fetched` = 0** → 试拉回填从未执行 → 目录里**没有真实体量**。
- ⚠️ `num_posts` 是扫描期累计值（命中均值 **516,027**，比实测 90 天量高 3 个数量级）→ **不能用来排序或预估取货时间**（这正是 `vibe_sub_catalog` 里"泛大 sub 挤上来"的根因之一）。
- ⚠️ 目录**缺 5k 订阅以下的长尾**（独立开发者产品的高相关低噪音来源）。

---

## 2. 容量规划

### 2.1 三层池

| 层 | 定义 | 目标 | 成本 |
|---|---|---|---|
| **L0 全量浅池** | catalog 全部 27,566 个 sub 的**近期帖**（大 sub 封顶） | **任意产品都能秒出结果**（库内即搜） | **8.2–10.0 GB** + 索引评论 ≈ **11–13 GB** |
| **L1 深池** | 被订阅清单引用 / 有真实交付的 sub 拉满 90 天（≤3,000 帖/sub） | 品质层：相关性与召回都够 | +2–4 GB（约 1,000 个 sub） |
| **L2 按需取货** | 目录外或未入池的 sub，用户/agent 加清单时入队 | 长尾覆盖 | 0（用时才拉） |

### 2.2 封顶口径（已定）

| 桶 | 每 sub 90 天保留 | 理由 |
|---|---|---|
| 5k–20k | ~~不封顶（实测均值仅 140 帖）~~ ⚠️ **未实现**（2026-09-16 核实）：代码是**两档 + `small_cap`**，5k–20k 也吃 `small_cap`（2026-09-16 起 = 300） | 便宜且高相关 |
| 20k–100k | **≤1,500 帖** | 均值 252，封顶只对异常大 sub 生效 |
| 100k–500k | **≤800 帖** | 均值 557，封顶压掉噪音巨头 |
| >500k | **≤800 帖** | 体量与相关性无关（r/AskReddit 类） |

> 注意：**封顶不是为了省盘**（封顶只省 1.8 GB），而是为了**噪音控制与取货时长**。

### 2.3 磁盘账（80G 盘）

| 项 | 现状 | 全量入池后 |
|---|---|---|
| 系统 + 服务 + 站点 | ~5 GB | ~5 GB |
| 日志 | 0.7 GB | 0.7 GB（需配轮转） |
| 备份 | 0.55 GB | ≤3 GB（保留 2 个轮转） |
| 数据库 | 2.3 GB | ~18 GB（语料 11 + lead_pool 增长 5 + 其他 2） |
| WAL / vacuum 余量 | — | 预留 10 GB |
| **合计** | **~13 GB** | **~37 GB**，剩 **40+ GB** 余量 |

**结论：80G 盘足以容纳"全量目录 90 天 + 现有用户规模"，且留有 40 GB 余量。**

### 2.4 lead_pool 才是增长点（必须治理）

- 单价 **3,931 B/行**，现在 **31 万行 / 1,165 MB**；`sub_id=321` 一个订阅就占 166,652 行 / 179 MB。
- 一个用户订阅匹配 8,671 条候选 ≈ **34 MB**（sub 371 实测）。
- 若 1,000 个订阅各留 5,000 条 → **≈ 20 GB**。

**实测构成（2026-09-11）**：

| status | 行数 | 行占用 | 其中 body | body 占比 |
|---|---|---|---|---|
| **new**（未领取候选） | **291,082（94%）** | **408 MB** | 302 MB | 73.9% |
| rejected | 16,053 | 35 MB | 28 MB | 80.8% |
| **delivered**（客户交付物） | **3,015** | **6.2 MB** | 4.6 MB | 74.5% |
| expired / closed / sent | 545 | 1.3 MB | 0.9 MB | — |
| 合计 | 310,597 | — | 335 MB | — |

空间分布：**heap 804 MB + 索引 156 MB + TOAST 205 MB**（大 body 被 TOAST 出表）≈ 1,165 MB。

#### 2.4.1 正文留存口径（为什么不能"只存 id 去查池"）

| 数据 | 留存 | 可当正文源？ |
|---|---|---|
| `post_store` | **90 天滚动**（按 tier 清理：deep 90d / shallow 7d） | ❌ 会删 |
| `comment_store` | 同族按 tier 清理 | ❌ 会删 |
| `delivered_log` | 永久 | ❌ **没有 body 列** |

证据：`metrics.get_delivered_detail` 靠 `LEFT JOIN lead_pool lp` 取 `lp.body`
（源码注释明写"delivered_log 无 body 列 — 完整正文在 lead_pool (40000)"）
→ **已交付线索的正文只有 lead_pool 这一份**。若只存 id，交付物会在池清理后变成"（无正文）"。

**所以采用"按状态"的正文策略**（省掉 94% 的冗余，同时不丢交付物）：

| status | 正文策略 | 理由 |
|---|---|---|
| `new` | **不存**；`vibe_leads` 领取时按 `post_id`/`comment_id` JOIN 池取正文并附着 | 占 94% 行数 / 302 MB，且可重建；若池已清理 → 说明候选陈旧，跳过并清理（不交付无正文候选） |
| `sent` | 领取时附着（来自池） | 判定需要；行数极少（103） |
| `delivered` | **永久保留**（附着后不再删） | 交付物唯一持久副本；成本仅 6.2 MB |
| `rejected` | 保留，建议 90 天后再裁 | `vibe_rejected_body` / `recover_lead` 复审需要（现 35 MB） |

**收益（实测推算）**：`new` 行 408 MB → **106 MB**；TOAST 205 MB → ~3 MB；
`lead_pool` 总量 **1,165 MB → ~310 MB（−73%）**，同时消掉匹配期的正文写入放大（WAL/TOAST）。

#### 2.4.2 其余治理项

1. 单订阅候选上限（**5,000**，超出按"词命中数 + 新近度"保留）；
2. `status='new'` 超 **30 天**清理（未领即过期，与"池已清理则跳过"同一口径）；
3. `url` 索引瘦身：`UNIQUE(sub_id, url)` 的 url 全文索引占 29 MB（可改存 url hash）；
4. 报表监控 `lead_pool` 日增与按状态分布。

---

## 3. 取货时间规划（详细）

### 3.1 现有机制盘点（在它之上做，不另起一套）

| 机制 | 位置 | 现状 |
|---|---|---|
| **自适应频率（AIMD）** | `sub_pull.py:24-29, 368-403` | `INIT 3600s` 起步；**新帖 → −5min 提频**；重复率 >20% → +5min；100% 重复 → +30min；空结果 ×3 → 暂停 7 天 → retired；边界 **5min–24h** |
| **60s tick** | `sub_pull.tick_once` | 每轮处理**到期** sub，`TICK_BATCH = 40`（`sub_pull.py:39`，防单轮瘫痪） |
| **增量水位** | `sub_pull_state.last_max_utc`（v5.0） | 只拉水位之后的新帖 → 稳态 1 次请求/sub |
| **池外批量取货队列** | `sub_pull_request`（`sub_pull.py:84-94`） | **全局串行**执行；帖:评双通道；每通道目标 `max(7d 窗口, BULK_PULL_CAP=3000)` |
| **分层储备** | `reserve_sync`（8h，`post_store.py` 461-594） | 命中 ≥3 产品且入池 ≥40 → **deep 90 天**；被命中 + `num_posts` 热度 top-500 → **shallow 7 天**；自动注册/升降级/复活/prune |
| **限流韧性** | `arctic_shift_provider.py:20-88` | 全局信号量 1 在途；429 → 快速失败 + break 整轮；422 → 退避 5/15/30s；读超时显式覆盖 |

### 3.2 请求预算模型

```
请求数 = ceil(目标帖数 / 100) + ceil(目标评论数 / 100)      # limit ≤ 100
耗时   = 请求数 × 单请求延迟 ÷ 有效并发                       # 实测延迟 0.08–1.2s，规划取 1.0s（保守）
稳态   = Σ (1 / interval_i) × 3,600  (sub/h)  ≤ 可用预算
```

**可用预算（建议）**：串行 1 在途时理论 ≈ 3,600 请求/小时；留 50% 给词搜/评论富集/用户触发取货与 422 退避 → **规划预算 1,800–2,000 请求/小时**。

### 3.3 冷启动三阶段（全量目录）

| 阶段 | 做什么 | 请求数 | 串行耗时（1.0s/req） | 两倍并发 |
|---|---|---|---|---|
| **P0 目录体检** | 27,566 个 sub 各拉**最新 100 帖**（1 请求/sub）+ 回填**真实体量** `posts_90d` | **27,566** | **≈ 7.7 h** | 3.8 h |
| **P1 浅池达标** | 按封顶口径把 L0 补齐（均值 253 帖/sub → ~3 请求/sub，大 sub 封顶） | **≈ 55,000** | ≈ 15 h | 7.6 h |
| **P2 深池** | 清单引用/交付命中的 ~1,000 个 sub 拉满 3,000 帖 + 评论（30+30 请求/sub） | **≈ 60,000** | ≈ 17 h | 8.3 h |
| **评论富集（可选）** | comment 词通道覆盖 30% 语料 → 210 万评论 | **≈ 21,000** | ≈ 6 h | 3 h |
| **合计** | | **≈ 164,000** | **≈ 45 h（≈ 2 天）** | ≈ 23 h（1 天） |

> 关键洞察：因为**页大小 100 且延迟低**，"全量目录 90 天"其实比直觉便宜 —— 平均每 sub 只要 **3 次请求**。
> 真正的开销在 **P2 深池**（60% 的请求花在 4% 的 sub 上）→ 深池必须按价值排序、分批做。

### 3.4 稳态刷新预算（池子变大后的核心问题）

池内 27,566 个 sub 若都用同一间隔：请求/小时 = 27,566 ÷ I。

| 方案 | 间隔策略 | 请求/小时 | 是否可行（预算 2,000） |
|---|---|---|---|
| 均匀 24h | 全部 24h | 1,148 | ✅ 轻松 |
| 均匀 16h | 全部 16h | 1,723 | ✅ 接近上限 |
| 均匀 6h | 全部 6h | 4,594 | ❌ 超预算 2.3 倍 |
| **分层（推荐）** | hot 500 个 @1h + warm 3,000 @6h + tail 24,066 @24h | **2,003** | ✅ 刚好（约 56% 占空比） |
| 分层（保守） | hot 300 @1h + warm 2,000 @6h + tail 25,266 @24h | 1,853 | ✅ 有 ~8% 余量 |

**分层判据（建议）**：`hot` = 被任一订阅清单引用 或 近 7 天有 delivered；`warm` = 近 30 天有入池命中；`tail` = 其余。
→ 这也修正了 `v2-revival-phase2-plan.md` §44 指出的**负反馈问题**（欠产订阅关联的 sub 被自适应降到低频 → 更欠产）：分层由**业务价值**驱动，而不是只看重复率。

### 3.5 需要改的常量与机制

| 项 | 现状 | 建议 | 理由 |
|---|---|---|---|
| `TICK_BATCH` | 40 | **60–80**（池 <10k 时保持 40） | 池到 27.5k、tail 24h 时每小时到期 1,148 个，40×60=2,400 够但没余量；且要留出 hot/warm 的优先位 |
| tick 内的排序 | 到期即拉（无优先级） | **按价值分层排序**：hot > warm > tail | 防热门 sub 被 tail 淹没（负反馈） |
| `sub_pull_request` 并发 | 全局串行 | **保持 1 在途**，但**去掉任何固定 sleep**；观察 422 率，若 <1% 可评估 2 在途（配置开关 + 自动回退） | 实测热态 0.077s/请求，串行本身不慢；并发是 422 的唯一诱因 |
| 429 处理 | 快速失败 + break 整轮 | 保持；但**退避后按指数延长**（当前 break 后下轮立即重试） | 防 2 小时 120 请求全 429 的旧症状 |
| `posts_90d` | 全 -1 | **P0 阶段顺手回填**（拉到的帖数/窗口即真实体量） | 目录排序、取货预估、用户选 sub 都需要它 |
| 取货进度可见性 | 表里有 `status/n_posts/n_comments/started_at` | **透出到 MCP 与 app**（`vibe_sub_list_update` 已返 `pull_state`；app 需显示百分比） | 用户看不到"在拉/还要多久"就会以为坏了 |
| 目录健康 | `sub_catalog` 09-03 后停更 | 加**纯数据**月度刷新调度（无 LLM） | 冷启动依赖它 |

### 3.6 优先级与排期规则

**取货优先级**（P0/P1 阶段同一套排序，队列按此取货）：

1. **被订阅清单引用**（`product_sub_list`）—— 用户正在等结果；
2. **交付命中过**（`lead_pool.status='delivered'` 的 subreddit）—— 已被验证有货；
3. **目录 topic 词命中 + 体量适中**（5k–100k 订阅）—— 高相关低噪音区；
4. **catalog 热度 top-N** —— 兜底覆盖；
5. 其余按 sub 名字典序（保证可续跑、不重复）。

**限流与韧性**：
- 任何 429 → 立即 `break` 当前批，**记录 `_RATE_LIMITED`**，下轮从断点继续（现有机制）；连续 3 轮 429 → 暂停队列 30 分钟并告警。
- 422 → 退避 5/15/30s 重试（现有）；同 sub 连续 3 次 422 → 该 sub 降到队尾。
- 单 sub 单轮请求上限（如 40 次）→ 防大 sub 独占队列。

### 3.7 要打点的观测指标

| 指标 | 用途 |
|---|---|
| 请求/小时（posts / comments 分开） | 对照预算 2,000 的占空比 |
| 422 / 429 率 | 并发是否可提；限流是否恶化 |
| 队列深度 & 预计完成时间（剩余请求 ÷ 实测速率） | app 展示"还要多久" |
| 每 sub 取货耗时分布 | 验证 9 min/大 sub 的假设 |
| 每桶（5k/20k/100k/500k+）入池进度 | 全量覆盖的百分比 |
| `lead_pool` 日增与总大小 | 触发治理阈值 |

### 3.8 C2 运行手册（体量回填 / 语料一次性入池）

**脚本**：`scripts/backfill_sub_catalog.py`（仓库），部署于 `/opt/vibedollar/scripts/`。
**必须用包路径运行**（`python -m scripts.…`）—— 服务器上有个**仓库里没有的** `scripts/inspect.py`
（服务器侧漂移文件），从该目录直接运行会**遮蔽标准库 `inspect`**，任何触发 `dataclasses` 的导入
都会炸（实测 `AttributeError: module 'inspect' has no attribute 'get_annotations'`）。

```bash
# 启动（后台、可反复调用做续跑）
bash /opt/vibedollar/_c2_run.sh            # → /opt/vibedollar/_c2_backfill.log
# 进度（日志只在进程退出时整体刷出；运行中看 DB）
sudo -u postgres psql -d vibedollar -Atc 'SELECT count(1) FROM sub_catalog WHERE fetched=1'
# 停止
pkill -f scripts.backfill_sub_catalog
# 手工小批（先在 dry-run 看目标与预算）
cd /opt/vibedollar && set -a && . .env && set +a && VIBEDOLLAR_DB_MODE=postgres \
  ./venv/bin/python -m scripts.backfill_sub_catalog --dry-run
```

**默认行为与安全阀**：每 sub 1 请求（`limit≤100, days=90`）；**默认不入活跃拉取池**
（只入语料 + 回填体量 —— "可立即搜"取决于库内有没有帖，不需要进池；2.7 万 sub 若按自适应 1h
起步会抢爆限流）；`--min-interval` 塑形速率（默认 2.0s）；撞 429 立即停批（退出码 3），重跑自动续；
`--register-in-pool --pool-interval 86400` 才显式提升为活跃拉取（tail 24h）。

**实测速率校正**：规划阶段按"单请求 1.0s"估 P0 ≈ 7.7 小时；实测单请求约 0.6–1.2s，加上 1.5s 节流
→ **≈2.4s/请求 → 全量 27,566 个 ≈ 18 小时**。磁盘影响不变（100 帖/sub ≈ 275 万帖 ≈ 4 GB）。


---

## 4. 分阶段实施

| 阶段 | 内容 | 可验证结果 |
|---|---|---|
| **C1 接口补字段** ✅ **已完成（2026-09-11）** | `catalog_search` 返回 `public_description`（新增 `desc_short` 截断成一行）；`vibe_sub_catalog` B/C 候选透出 `description`，A 面回填（A 面来自 lead_pool，无 catalog 字段）；新增只读工具 **`vibe_sub_search(query, offset, limit, sort)`** = 目录面（名称+简介 OR 并集检索、全量 27,566 条分页、每条带 description/subscribers/posts_90d+volume_measured/stock/tier/delivered/listed） | 生产已部署（`mcp-server` 重启无错，`tools/list` 33 工具）；服务端实测：`vibe_sub_catalog(query='shav')` 带简介 ✓；`vibe_sub_search(query='dog walking')` total=240 ✓；分页位移正确（total=27,566）✓；A 面 4/5 带简介 ✓。提交 `7cad2e1` |
| **C2 体量回填** 🚀 **运行中（2026-09-11 21:11 启动）** | P0 目录体检：27,566 sub 各 1 请求 → 回填 `posts_90d`/`fetched`，入池最新 100 帖。脚本 `scripts/backfill_sub_catalog.py`（可续跑；选择条件 `fetched=0/posts_90d<0` 即进度） | 首 40 个验证批次：40/40 成功、入库 1,877 帖、0 失败、**无 sub 误入活跃拉取池**；放量后实测 **1,530 请求/小时 → 全量 ≈ 18 小时**（见 §3.8 运行手册） |
| **C3 全量浅池** ✅ **调度层已完成（2026-09-11）；P1 取货脚本就绪待跑** | P1 按封顶口径补齐 L0；`TICK_BATCH` 提到 60；tick 按价值排序 | 调度层实测：**0 次 429（10 分钟）**、`hot/warm/tail=34/6/0`、C2 预算回暖到 632 请求/小时；P1 dry-run：待补 358 sub ≈ **1,395 请求**（详见 §4.2） |
| **C4 深池 + 稳态分层** ✅ **分层频率已完成（2026-09-12）** | P2 深池（清单引用/交付命中）；稳态分层频率（hot/warm/tail）；观测打点 | 分层实测 **hot 190 / warm 39 / tail 2**，请求量 **212.6/小时**（先前恒定 ~1,100/h）；顺带修掉"到期判定没用 `current_interval`"（详见 §4.3）。P2 深池执行与 P1 同批（等 C2 结束，共用限流预算） |
| **C5 lead_pool 治理** ✅ **已完成（2026-09-11，含存量清理）** | 按状态定正文策略（`new` 不存正文 → 领取时按 `post_id`/`comment_id` JOIN 池附着；`sent`/`delivered` 附着并永久保留；`rejected` 保留 90 天）+ 单订阅候选上限 5,000 + `new` 超 30 天清理 + url hash 索引 | **实测 `lead_pool` 1,166 MB → 93 MB（−92%）**；库 2,406 → 1,336 MB；行 310,597 → 104,174；交付物正文不受影响（见 §4.1 实施记录） |
| **C6 小 sub 目录扩展**（可选） | 按 topic 词扫描 500–5,000 订阅的 sub，补长尾 | 冷启动覆盖面向独立开发者产品 |

---

## 4.1 C5 实施记录（2026-09-11 完成并上线）

**代码改动**

| # | 改动 | 位置 |
|---|---|---|
| 1 | 入池不再写正文：`new` 行的 `body` 恒为 `''`（标题仍保留；评论候选的 title 仍是评论片段） | `pipeline/product_match.py`（帖/评论两处 INSERT） |
| 2 | **领取时附着正文**：`vibe_leads` 对正文为空的候选按 `post_id` → `post_store`、`comment_id` → `comment_store` 批量取一次，写回本行（`sent` 可判定、`delivered` 之后永久保留）；**池里已无正文 → 不交付**：**删行**清出池（owner 2026-09-11 定调；原先写 `closed`，但 `closed` 会让该 URL 因唯一键永久作废 —— 删行后只有帖重新进池才会被重新匹配，天然自愈），不计费、响应带 `skipped_no_body` 与文案提示 | `vibedollar_v2/mcp_server.py::vibe_leads` |
| 3 | 每日治理（`consume_feedback`）新增：`new` 超 30 天清理（每轮 ≤20,000）、单订阅 `new` 上限 5,000（每 sub 每轮 ≤5,000，按 `score DESC, created_at DESC` 留头部）；`rejected` 保留 30 → **90 天**；`sent` 过期继续跳过 `claimed_by='web'` | `pipeline/word_optimizer.py` |
| 4 | **url 唯一键瘦身**：`url_hash = md5(url)`，唯一键 `(sub_id, url_hash)` 取代 `UNIQUE(sub_id, url)`；写入端 3 处补 `url_hash`，`metrics` 按 url 查 `lead_pool` 改按 hash；`post_driven_match` 不再重建废索引 `idx_lead_sub_url`；`ops_check` 的完整性检查改为查 `pg_indexes` + 按 `url_hash` 判重 | `mcp_server.py::_init_db`、`product_match.py`、`post_driven_match.py`、`metrics.py`、`scripts/ops/ops_check.py` |
| 4b | **关联回归修复（同日复核发现）**：`delivered_log` 加 `url_hash` 冗余列（865 行回填），三处 `lead_pool ↔ delivered_log` 关联（`vibe_delivered` 列表 / `vibe_keywords` 词级统计 / `metrics` 详情）从 `lp.url=dl.url` 改走 `(sub_id, url_hash)` —— 否则 url 索引一换，这些关联全部退化成 `lead_pool` 全表扫描。实测 EX- PLAIN：`vibe_keywords` 那条 **48.8 ms / 7,365 buffers → 1.2 ms / 495 buffers（约 40×）** | `mcp_server.py`、`pipeline/metrics.py`、`pipeline/db.py::url_hash` |
| 4c | `url_hash` 实现从 4 个模块各写一份收敛到 `pipeline/db.py::url_hash()`（必须与 SQL 侧 `md5(url)` 同值，分散易漂移） | `pipeline/db.py` + 4 处 import |
| 5 | 一次性存量清理脚本（**默认 dry-run**，`--apply` 才写；分批 + 批间 sleep + `--vacuum`） | `scripts/cleanup_lead_pool.py` |

**上线实绩（命令与数字都是实测）**

```bash
# dry-run（先看数）
python -m scripts.cleanup_lead_pool --phase all
#   before: new=291387 (带正文 280269) 表 1166 MB | 超上限待裁 207093 | 超 30 天 0 | rejected>90d 0
# 执行（owner 2026-09-11 批准）
python -m scripts.cleanup_lead_pool --phase all --apply --batch 20000 --vacuum
#   cap:   删除 207,120 行（11 个订阅超上限, sub=321 一个就 166k）
#   stale: 0 行（new 全部 ≤7 天）    body: 清空 82,923 行正文     用时 25s
# url_hash 受控迁移: ALTER + 回填 104,174 行 + 建唯一索引 + 删旧约束/索引（68 MB + 67 MB）
# VACUUM FULL lead_pool → 5s, heap 804 MB → 55 MB
```

| 指标 | 清理前 | 清理后 |
|---|---|---|
| `lead_pool` 总大小 | **1,166 MB** | **93 MB（−92%）** |
| 其中 heap | 804 MB | 55 MB |
| 其中索引 | 156 MB（含 68+67 MB 两个 url 索引） | 8 MB（pkey 2.3 + url_hash 唯一 6.0） |
| 行数 | 310,597 | **104,174**（new 84,309 / rejected 16,305 / delivered 3,015 / expired 337 / closed 105 / sent 103） |
| 库总大小 | 2,406 MB | **1,336 MB** |
| 磁盘占用 | 13 GB | 12 GB（余 64 GB） |

**正文可附着率实测**（清理前抽样，决定"跳过无正文候选"的风险）：整体 5 万行中
**97.7%** 可附着（帖 48,770 + 评论 2,303；两者皆无 1,151）；活跃客户订阅
sub=367/366 100%、371 98.5%、355 97.3%、345 96.3%、362 96%。即 C5 不会让交付率下降。

**验证**

1. `tests/test_pending_model.py` **53/53 PASS**（PG 集成，临时库）：§13 全部条目 + C5 的
   正文附着（T8）、无正文不交付/不计费/清出池（T9）、上限裁尾与 30 天清理（T10）。
2. 迁移幂等复跑：`_init_db()` 在已有全量唯一索引的库上不重建（`pg_indexes` 判定），
   空 `url_hash` 行 = 0、旧索引 = 0。
3. 公面 `tools/list` = **32 工具**、`vibe_leads.source` / `vibe_submit_score.override` 在位；
   重启 `mcp-server` + `v3-backend` 无 traceback。

**待议 / 残留**

- 领取时若池中无正文（当前 ~2.3%），该候选**直接删行**（owner 2026-09-11 定调）：只有当这篇帖重新进池
  才会被重新匹配。不再有"永久作废"的 `closed` 占位；`closed` 仅作为防御分支保留（已计费行不删）。
- 上限裁尾顺序实测等价于**按新近度**（`new` 行 `score` 恒为 0），与计划写的"词命中数 + 新近度"
  有差异；owner 2026-09-11 确认就用新近度。
- C5 只覆盖"候选池增长"，**不含** `post_store`/`comment_store` 的滚动清理策略复核（那是 C3/C4 的范围）。
- 边缘复核里另外两项**保持不改**（owner 2026-09-11）：web 领新货仍受 agent 闸门预算约束（C-3，口径待并 C3 一起看）；
  override 翻转的词降权不追溯撤销（C-4，将来做时只做消费者侧校验最终态）。

---

## 4.2 C3 实施记录（2026-09-11 调度层）

### 4.2.1 事故性发现：429 被当成「空结果」在判死 sub

排查 C3「限流韧性」时发现摄入停滞的**根因不在限流本身，而在错误处理**：

```
provider._get 429 → 返回 None 并置 _RATE_LIMITED
  → fetch_subreddit_posts → _fail("empty: sub")
  → post_store.pull_sub 捕获 → 返回 {err: 'empty: sub', fetched: 0}
  → tick_once 走**正常分支**: cur_ids=[] → _adjust_interval(空) → empty_streak+1
  → 连续 3 次 → _check_pause_signals → pause_sub('dead_sub: 3 empty')  ← 活 sub 被判死
```

且 tick 撞 429 后**不 break**，继续打下一个 sub（每个都是 429，60s 后再来一轮）→
把限流窗口烧光，同时把并行的 C2 体量回填一起挤死（实测 C2 单批只跑了 46 个 sub 就 429）。
唯一挡住风暴的是熔断器（连续失败 → `circuit open (skip)`，这就是日志里"5 个 429 后突然安静"的原因）。

**生产实测污染**：`sub_pull_state.empty_streak=3` 的 sub **1 个**（被误判 dead_sub），
`sub_monitor` paused **2 个**（规模有限，因为熔断器先挡住了）。

### 4.2.2 改动（`pipeline/sub_pull.py` + `v3_scheduler.py`）

| # | 改动 | 说明 |
|---|---|---|
| 1 | **429 → 整轮立即停止** | 每个 sub 拉取后检查 provider 的 `_RATE_LIMITED` 是否变新；是则 `break` 整轮（不再打下一个） |
| 2 | **429 不写任何状态** | 不 `empty_streak+1`、不动自适应间隔、不判死 —— 那只是"没拿到数据"，不是"没内容" |
| 3 | **指数退避** | 连续限流轮数 → 1h → 2h → 4h → 6h（上限）；退避窗口内 tick **一个请求都不发**（直接 `skipped='rate_backoff'` 返回）；成功一轮即复位。§3.6 的"连续 3 轮 → 暂停 30 分钟"被这条覆盖（第 3 轮退避已 ≥4h）并在 ≥3 轮时打印告警 |
| 4 | **非限流错误（422/超时）顺延排队尾** | 原实现让它保持"已到期"→ 下一轮又排队首反复失败；现在把该 sub 的 `last_pull_at` 写成 now+15min（到期判定是 `<= now`，写未来即"不到期"，不需要新列），且**不**计入空结果 |
| 5 | **价值分层排序** | 新增 `_value_tiers()`：`hot`(清单引用 ∪ 近 7 天交付) > `warm`(近 30 天入池) > `tail`；与原"欠产缺口 → 到期先后"串成三级排序（修正 §3.4 的负反馈：分层由业务价值驱动，不看重复率） |
| 6 | **TICK_BATCH 动态化** | 池 < 10,000 → 40（旧值，防单轮瘫痪）；池 ≥ 10,000 → **60**。当前池 231 → 实际用 40 |
| 7 | **观测打点** | `run_log` 的 `pull` 事件新增 `hot/warm/tail`、`batch`、`rl`（是否限流）、`rl_warn`；退避期单独记 `rate_backoff streak=N next_in=Ns`（不刷屏） |

### 4.2.3 上线实效（部署 2026-09-12 00:47，重启 v3-backend）

| 指标 | 上线前 | 上线后（实测） |
|---|---|---|
| tick 的 429 | 每轮 5 个（直到熔断挡住） | **10 分钟 0 次** |
| tick 打点 | `pulled=40 paused=0 retired=0 prioritized=37` | `pulled=40 … hot/warm/tail=34/6/0 batch=40 rl=0` |
| 拉到的是谁 | 无优先级（按缺口/到期） | **清单引用的热 sub**（SaaSSales/NoCodeSaaS/productivityapps… 刚被拉） |
| C2 体量回填 | 单批 46 个 sub 就撞 429（2.9 分钟） | 单批 **168 请求 / 16 分钟 / 0 失败（632 请求/小时）** |

### 4.2.4 P1「浅池达标」脚本（`scripts/shallow_pool_sweep.py`，就绪待跑）

- 目标 = `min(posts_90d, cap(subscribers))`，cap = 100k+ → 800 / 20k+ → 1,500 / 其余 → ~~3,000~~ **`small_cap`（2026-09-16 起 300）**；
  缺口按页（100/页）换算请求数，排序与 tick 的价值分层一致；复用 provider 既有的 `_roll` 多页滚动。
- **安全阀**：默认 dry-run；`--apply` 时若检测到 **C2 回填在跑 → 直接拒绝**（两者共用同一份额度，
  实测总预算 ~1,800–2,000 请求/小时，而 tick ≈1,000/h + C2 ≈630/h 已占大半）；
  `--max-requests` 硬上限 + `--min-interval` 按页塑形 + 撞 429 停批（退出码 3，重跑自动续）。
- **生产 dry-run 实测**：待补 **358 个 sub / ≈1,395 请求**（hot 0 / warm 1 / tail 357）
  —— 数量小是因为 `sub_catalog` 里只有 1,240/27,637 有真实体量（其余 `posts_90d=-1` → 目标 0 → 跳过），
  **P1 天然被 P0(C2) 的完成度门控**：C2 每回填一批体量，P1 的待补集合才长出来。
- hot 集合不在待补名单里，因为它们由 tick + `reserve_sync` 的 deep 层负责加深（分工如 §2.1 三层池）。

### 4.2.5 验证与提交

- `tests/test_pull_resilience.py`（PG 集成，临时库）**18/18 PASS**：价值分层四类、
  hot 排序优先、429 整轮停止（provider 只被调用 1 次）、**不写 empty_streak/不改间隔**、
  退避窗口内零请求、成功一轮 streak 复位、非限流错误顺延排队尾。
  （测试本身踩到两个坑并修复：熔断器是跨进程共享状态 → 开测先复位；测试 sub 前缀清理要用 `LEFT(sub,3)` 以免误伤/漏清。）
- 部署：备份 → 双端 md5 → py_compile + 导入自查（断言四条新逻辑都在）→ 重启 v3-backend → 观测 3 分钟。

**待办**：① P1 执行（等 C2 结束或显式 `--allow-concurrent`）；② C4 的稳态分层频率（hot 1h/warm 6h/tail 24h）
—— 现在 tick 用的是各自历史自适应间隔，还没有按分层**设定**间隔。

---

## 4.3 C4 实施记录（2026-09-12 稳态分层频率）

### 4.3.1 又一个更根本的发现：到期判定**没用** `current_interval`

排查 §3.4「稳态分层频率」时发现：tick 的到期查询只有

```sql
WHERE s.last_pull_at = '' OR s.last_pull_at <= :now          -- 旧
LIMIT 40
```

—— **`current_interval` 从来没参与判定**。拉完写 `last_pull_at=now`，60s 后"又到期"，
于是每轮恒定拉 `LIMIT` 个；且查询**没有 ORDER BY**，长期反复拉同一批。

**生产实证（40 分钟窗口）**：`distinct sub = 40 / 事件 = 149` —— 231 个 active 里
**只有那 40 个被反复拉**（careerguidance×4、ChatGPT×4、AskHR×4…），其余约 190 个几乎轮不到。
后果：① 自适应 AIMD 与 C4 分层**全部形同虚设**；② 请求量恒定 ~1,100/小时白烧限流窗口
（这也是 429 风暴与 C2 被挤死的直接来源）。

**修复**：到期 = `上次拉取 + 该 sub 的间隔 <= 现在`（时间戳是本地字符串 → 与 `now()::timestamp`
同口径比较，免时区换算；空/脏值一律视为到期以免脏数据把 sub 永久卡死）：

```sql
WHERE COALESCE(s.last_pull_at,'') = ''
   OR s.last_pull_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
   OR NULLIF(s.last_pull_at,'')::timestamp
      + (COALESCE(s.current_interval, 3600) || ' seconds')::interval <= now()::timestamp
LIMIT :batch
```

`LIMIT` 回归本意：只兜"一次到期过多"的突发，不再决定节奏。

### 4.3.2 分层频率（§3.4）

| 项 | 实现 |
|---|---|
| 层上限 | `TIER_INTERVAL = {hot: 1h, warm: 6h, tail: 24h}`，语义 = **新鲜度上限**：`interval = min(自适应间隔, 层上限)`（只收紧不放松）→ 保留"内容驱动提频"，又保证客户在等的 sub 最多 1h 陈旧 |
| 全池应用 | `apply_tier_intervals()`：8h 巡检调用一次，把**全池** active 按层重算（tick 每轮只碰到期的 40-60 个，等它自然轮到要几小时） |
| 预算守卫 | `compute_tier_intervals()`（**纯函数**）：若 Σ(3600/interval) > 预算，**hot 保底 1h**，缺口由 warm+tail **等比例拉长**；连 hot 都超则 hot 也等比拉长 —— 永不"为了 tail 挤掉 hot"。实测 500 hot@1h + 3,000 warm@6h + 24k tail@24h = 2,003 req/h → 守卫拉到 warm 6.9h / tail 27.7h，正好 1,800 |
| 观测 | `pull_budget_report()`：分层计数 / 预计请求速率 / **到期积压与 ETA**；`v3_scheduler` 每 8h 写一条 `pull_tiers` 事件（含 `⚠️OVER_BUDGET` 标记）；tick 每轮把层上限叠加到写回的自适应间隔上 |
| tick 侧 | 每轮拉取后把层上限叠加到新间隔上（`min(adaptive, tier_upper)`），保证 8h 之间也不会漂移出 1h |

### 4.3.3 两个实测踩坑（都已修 + 已进测试）

1. **分层键是小写，写库用原名 → 一行都改不到**。`_value_tiers()` 的 SQL 用 `lower()` 归一，
   返回小写键；直接拿它 `UPDATE ... WHERE sub=?` 时，混合大小写的 sub（如 `AskHR`）匹配不到
   （231 个 active 里只有 148 个是小写名）。
2. **同一 sub 的大小写变体是两行**（`sub_pull_state.sub` 大小写敏感主键 —— 生产实测 `ADHD` 与
   `adhd` 并存）。用小写键的 dict 去比对会**把变体塌陷**，只改到其中一个；现在按"小写键 → 变体列表"
   逐个更新，速率也按**实际行数**计（与 tick 的真实请求量同口径）。

### 4.3.4 上线实效（2026-09-12 01:27 部署并应用）

| 指标 | 上线前 | 上线后（实测） |
|---|---|---|
| tick 请求量 | 恒定 ~1,100/小时（LIMIT 决定） | **212.6/小时**（= Σ(3600/interval)，分层决定） |
| 池内分层 | 无（只有自适应残留值） | **hot 190 / warm 39 / tail 2**（231 个 active） |
| 到期积压 | 恒定 ≥ 231（全部"到期"） | **122 → 逐轮下降**（按 interval 判定） |
| 被拉的 sub | 40 分钟只有 40 个 distinct（反复同一批） | 逐轮铺开（见下） |
| 预算余量 | 无（C2 被挤到 46 sub/批就 429） | tick 只占 12%，余量给 C2/P1 |

### 4.3.5 验证

`tests/test_pull_tiers.py` **21/21 PASS**：层上限只收紧不放松（hot 10.5h→1h、tail 活跃 10min 不被放松）、
预算守卫（500 hot 全保底 + 总速率压回 1,800 + warm/tail 同一缩放系数 + 连 hot 都超时等比拉长）、
空输入安全、全池应用（`write=False` 不改库 / hot 收紧 / tail 保持 / **混合大小写被应用** /
**大小写变体逐行更新**）、观测报告字段、**到期判定走真实 `tick_once` 路径**
（5 分钟前拉过且间隔 1h → 不拉；2 小时前 → 拉）。

---

## 4.4 P1/P2 取货与无人值守接力（2026-09-12）

owner 定调：**C2 跑完后自动接上 P1，再自动接 P2**。

### 4.4.1 取货脚本（`scripts/shallow_pool_sweep.py`，默认 dry-run）

| 阶段 | 目标 | 实测计划（生产 dry-run） |
|---|---|---|
| **P1 浅池达标** | 每个 sub 帖数补到 `min(posts_90d, cap(subscribers))`：100k+ → 800 · 20k+ → 1,500 · 其余 → 3,000 | 待补 **2,608 sub / ≈11,813 请求**（≈8.4h @1,400 请求/小时；**会随 C2 体检推进而变大**） |
| **P2 深池** | 清单引用 / 近 7 天交付的 **hot** sub：`--cap-hot 3000` 帖 + `--comments` 评论通道（目标 3,000） | 待补 **135 hot sub / ≈6,687 请求**（帖 2,862 + 评 3,825；≈4.8h）—— 与 §3.3 的"30+30 请求/sub"口径一致 |

- 排序与 tick 的价值分层一致（hot > warm > tail，同层按 `posts_90d` 降序）；复用 provider 的
  `_roll` 多页滚动（帖/评双通道）；**缺口即游标**，反复调用自动续跑。
- 安全阀：默认 dry-run；`--apply` 时若 **C2 在跑 → 直接拒绝（exit 3，实测通过：只出计划不发请求）**；
  `--max-requests` 硬上限 + `--min-interval` 按页塑形 + 撞 429 停批（exit 3，重跑自动续）。
- P2 的 `--cap-hot` 会**忽略分档封顶**（部分 hot sub 的 `posts_90d` 还是 -1，因为 C2 尚未体检到它们；
  深池按业务价值给固定目标 3,000，不依赖体量是否已知）。
  > ⚠️ **2026-09-16 已作废**（owner："把 `--cap-hot` 也拿掉"）：该 flag **已从脚本删除**，
  > P2 与 P1 **同一套目标**（`min(posts_90d, 分档帽)`）；保留上限 = 同一套帽 → 不再"拉了又删"。
  > 另外 hot 档实测**已全部体检**（172/172 都有 `posts_90d`），原先"p90=-1 也不放过"的理由已消失；
  > 去掉后 P2 的帖目标面从 145 个 sub 降到 **13 个**（其余已达标）。见
  > `docs/post-comment-unified-pull-design-20260916.md` §2 第 3 条 / §6 P2-3。

### 4.4.2 接力看守（`_tools/pool_phase_supervisor.sh` + `scripts/start_pool_phase.sh`）

> **路径更正（2026-09-15）**：看守脚本的**权威副本是 `_tools/pool_phase_supervisor.sh`**
> （systemd 执行 `/opt/vibedollar/_pool_phase_supervisor.sh`，清单与 `deploy_python.py` 的
> `DEST_OVERRIDE` 都指向它）。`scripts/pool_phase_supervisor.sh` 早先是一份**陈旧的 197 行副本**，
> 2026-09-13 的事故就是"用仓库旧副本覆盖了线上五阶段真身"；现已与权威副本同步（仅多 5 行指向说明）。

```
阶段1  等 C2 跑完: 每 10 分钟查"fetched=0 剩余"+"回填进程是否在跑", 两者都收尾才放行
阶段2  C6: 500–5,000 区间枚举 (游标文件续跑, 跑到"✅ 枚举到末尾")
阶段3  C2': **重跑同一支 C2 脚本** —— 它的选择条件就是 `fetched=0`, 所以 C6 刚写入的行
       被自动接手 (得到 posts_90d + 最新 100 帖), 不需要新脚本
阶段4  P1: 反复 --apply --max-requests 1500 --min-interval 2.5 (≈1,400 请求/小时)
       每轮解析输出里的 `待补 sub=0` 作为"无缺口"判据; 撞 429 (exit 3) → 冷却 20 分钟
阶段5  P2: 同上, 参数 --tier hot --cap-hot 3000 --both
日志:  /opt/vibedollar/_pool_phase.log   (每轮计划 + 逐 sub 进度 + 冷却记录)
重启:  bash /opt/vibedollar/_start_pool_phase.sh   (幂等; 机器重启后需手动跑一次 —— 未做成 systemd)
```

- **幂等启动踩的坑（已修）**：`pgrep -f <脚本名>` 会匹配到**命令行里提到该名字的任何 shell**
  （实测：ssh 命令行自身被误判 → 看守实际没启动）。现在只认 `ps -o args=` 恰好等于
  `bash /opt/vibedollar/_pool_phase_supervisor.sh` 的进程。
- 预算：接力按 1,400 请求/小时塑形，tick 另占 ~212/h，合计 ~1,610/h，在实测可持续
  ~1,800–2,000/h 之内；撞 429 自动冷却，不会重演 09-11 的限流风暴。

### 4.4.3 启动状态（2026-09-12 11:02）

```
接力看守 pid 3157317 → 阶段1 (等 C2)   [阶段序列: C2 → C6 → C2' → P1 → P2]
C2 回填: 7,365/27,637 (剩余 20,272) · ~950 请求/小时 · 0 次 429
```

---

## 4.5 C6 决策与探针证据（2026-09-12）

**结论（owner 定调）**：C6 = **只做 500–5,000 订阅的区间枚举补全**；新收录行的全量拉取
**并入 C2**（重跑同一支脚本即可，选择条件就是 `fetched=0`）；**语料提及通道不做**。

### 4.5.1 为什么 C6 不在 C2 里（探针实测）

| 事实 | 数据 |
|---|---|
| 目录下限就是 5,000 订阅 | `sub_catalog` 27,637 行里 **500–5,000 区间 0 行**、<500 **0 行**（5k–20k 13,161 / 20k–100k 9,073 / 100k+ 5,403） |
| 目录构建口径 | `scripts/sub_catalog.py` 走 `/subreddits/search?min_subscribers=N` 游标枚举，默认 `--min 5000` —— 500–5k 区间从未被枚举 |
| C2 的动作 | 对**已有目录行**逐个体检（1 请求/sub）→ 不新增行 |

### 4.5.2 三条候选通道的实测取舍

| 通道 | 实测 | 取舍 |
|---|---|---|
| 区间枚举 `min=500&max=5000` | 每页稳定 **100 行、无 422**；推算全区间 400–2,800 页 ≈ **400–2,800 请求（0.3–2h）** | ✅ **采用**（C6 的唯一通道） |
| 关键词全文 `?q=<词>` | **HTTP 400 —— ArcticShift 不支持**（计划里"按 topic 词扫描"在数据源上做不到） | ❌ 不可用 |
| 名称前缀 `?subreddit_prefix=` | `prefix=saas` 返回 100 行里只 **9** 个落在 500–5k；带空格的词直接 400 | ❌ 产出极低 |
| 语料 `r/<name>` 提及 | 20 万帖 + 5 万评论 → 提到 481+52 个目录没有的 sub（如 `r/ai_agents` 64 次、`r/buildinpublic` 29 次） | ❌ **对覆盖是冗余的**：≥500 订阅的 sub 必在枚举超集内，提及通道只能多找 <500 订阅的（不值得收）；排序价值已由价值分层（清单引用/交付命中）承担 |

### 4.5.3 实现要点

- `scripts/sub_catalog.py` 新增 **`--cursor-file`**：独立游标文件、每页落盘、断点续跑。
  ⚠️ **500–5k 区间不能用 `--after-latest`** —— 该游标取自整表 `MAX(created_utc)`（≥5k 区间已扫到 2026-07），
  用它会让本次枚举**直接跳到最新、跳过整个区间**。
- 新增完成标记：末尾打印 `✅ 枚举到末尾`（API 返回空页）/ `⏸ 未到末尾, 续跑游标 N`（被限流打断），
  供看守进程判阶段完成。冒烟：2 页 dry-run = 199 行（≈100/页），游标正确落盘。

### 4.5.4 「清单可挑性」修复：标注扩到简介 + 匹配精度（2026-09-12）

**问题**：`topic_kw/topic_score` 原来只看 **sub 名**（`_topic_hit(name)`），27,637 行里只有 **225 行**
有标注 —— 长尾小 sub 的名字五花八门（实测 500–5k 区间前几页全是 `r/fr`、`r/zh`、`r/pt` 这类语言区），
只看名字**召回极低**，等于"补进目录也挑不出来"。相关性信号其实在 `public_description`（枚举时已入库，
**零额外请求**）。

**改动**（`scripts/sub_catalog.py`）：
1. `_topic_hit(name, desc)` 同时匹配**名 + 简介**；权重 **名字命中 2 分 / 仅简介命中 1 分**
   （`topic_score` 只用于 `catalog_list`/`--top` 排序，无阈值耦合 —— 已核）。
2. **匹配精度**（实测踩到的三类必须分开，规则见 `_KW_RE`/`_norm_ident` 注释）：

| 样例 | 老实现 | 终态 | 规则 |
|---|---|---|---|
| `musicproduction`（"pro**duct**ion"） | 误命中 `product` | **不命中** ✓ | ≥4 字符关键词需**至少一侧词边界** |
| `ReferralAffiliateCode` | 命中 `affiliate` | **命中** ✓ | 先做 **CamelCase 拆分**（referral affiliate code） |
| `SocialMediaLounge` | 命中 `socialmedia` | **命中** ✓ | 连写复合词靠**原名**；与拆名**取并集** |
| `system`（含 "sem"） | 未命中 | **不命中** ✓ | ≤3 字符关键词需**两侧**词边界 |
| `saasmarketing` | 命中 `saas` | 命中 **`saasmarketing`** ✓ | 词表里有该复合词 → 交替正则**长的优先** |

3. 新增 **`--reannotate [--dry-run] [--limit N]`**：本地重跑全表标注（**零 API 请求**、幂等、
   只 UPDATE 两列）。C6 阶段枚举到末尾后由接力自动调用一次。

**效果（生产实测）**：

| 指标 | 改前 | 改后 |
|---|---|---|
| 有标注行 | 225 | **1,061（4.7×）** |
| 命中词 top | — | product 397 · affiliate 210 · sales 73 · advertising 51 · marketing 49 · automation 29 · email 27 · growth 26 |
| 假阳性 | `musicproduction→product`、`hiphopproduction→product` 等 | 已清除（`musicproduction` 仅剩简介里的真实用词） |

匹配规则有 10 条单元用例（CamelCase/连写/词中间/短词/最长优先）全部通过；
`--top` 浏览实测已能按标注挑出长尾（MarketingHelp score=9、B2BSaaS 8、ecommerce_growth 6…）。

---

## 4.6 运维：接力改由 systemd 托管（2026-09-12）

**问题**：接力（C2→C6→C2'→P1→P2）原先是 nohup 进程 —— **机器重启就没了**，且挂了不会自己起。

**做法**：`deploy/pool-phase.service`（仓库）+ 已装到服务器 `/etc/systemd/system/pool-phase.service`

```ini
[Service]
Type=simple
WorkingDirectory=/opt/vibedollar
EnvironmentFile=-/opt/vibedollar/.env
Environment=VIBEDOLLAR_DB_MODE=postgres
# DSN 由 EnvironmentFile 提供（2026-09-15: 此处曾内嵌明文，已移除）
ExecStart=/bin/bash /opt/vibedollar/_pool_phase_supervisor.sh
User=ubuntu
Restart=always          # 挂了自动拉起
RestartSec=60
TimeoutStartSec=infinity  # 单阶段可能跑一天 (C2), 不设启动上限
[Install]
WantedBy=multi-user.target   # 开机自启 (已 enable)
```

**配套改动：C2 的所有权收敛到接力本身**
原先 C2 由独立的 nohup 看守（`_c2_supervisor2.sh`）驱动，重启同样会丢 —— 于是阶段1 从"傻等外部看守"
改成"**有人跑就等、没人跑就自己接手**"（`c2_alive()`）：

```
还有剩余 + 有回填进程/nohup 看守  → 等 (不抢同一份额度)
还有剩余 + 没有任何进程在跑        → 接力自己跑一轮 (断点=fetched/posts_90d)
剩余=0                            → 进阶段2 (C6)
```

`c2_alive()` 用 `ps -o args=` **精确比对**进程参数，避免 `pgrep -f` 匹配到"命令行里提到该名字的 shell"
（这个坑今天踩过两次：一次让看守没启动、一次是 pkill 把自己杀掉）。旧的 nohup C2 看守已停 —— 现在
**C2 也归 systemd 管**，不再有并跑风险（冷却间隙不会被误判成"没人跑"）。

**韧性实测（2026-09-12 11:39）**：

```
前:      MainPID=3168404  is-active=active
kill -9 3168404
+20s:    is-active=activating  MainPID=0        (RestartSec=60 等待中)
+90s:    is-active=active      MainPID=3169578  ✓ 已拉起
journald: Failed with result 'signal' → Scheduled restart job, restart counter is at 1 → Started
接力日志: 阶段1 → "C2 无进程在跑 (剩余 19707) → 接力接手本轮"  ← 自动续跑
C2 进度:  fetched 7,926 → 7,938 (剩余 19,699), 新回填子进程已在跑
```

**运维命令**

```bash
systemctl status pool-phase          # 状态 (enabled + active)
systemctl restart pool-phase         # 重启接力 (幂等, 断点续跑)
systemctl stop pool-phase            # 停 (阶段进度都落在库里, 随时可续)
journalctl -u pool-phase -f          # systemd 侧日志
tail -f /opt/vibedollar/_pool_phase.log   # 阶段/轮次/逐 sub 进度 (脚本自己写的)
```

**断点在哪（为什么重启不丢进度）**：C2 断点 = `sub_catalog.fetched/posts_90d`；C6 断点 =
`/opt/vibedollar/_sub_catalog_c6.cursor`（每页落盘）；P1/P2 断点 = 每个 sub 的缺口（`post_store` 现有条数 vs 目标）。

---

## 4.7 巡检接入：C2/接力纳入监控（2026-09-12）

**背景（owner 提问"巡检是否监控 C2"）**：原巡检**完全不看**这条链路。
链路是：运维机（43.160.194.26）上的 `ops/inspect.py` → SSH 业务机跑 `python3 /opt/vibedollar/ops/ops_check.py`
→ JSON → 渲染成"vibedollar 巡检报告" → QQ SMTP 邮件。它的检查项只有 服务(`mcp-server`/`v3-backend`/
`cloudflared`/`vibedollar-creem`) + `run_log` 心跳 + 数据 + v22 + LLM 成本 + 完整性 + 磁盘。
C2 的进度只写**文件日志** `_pool_phase.log`（不写 `run_log`）→ 心跳机制看不见；
进程级崩溃有 systemd 兜底（§4.6 已实测），但**"进程活着、进度停滞"没人会发现**。

**改动**

| # | 改动 | 位置 |
|---|---|---|
| 1 | `ops_check.py` 加 **`pool` 检查块**：C2 已体检/总数/剩余/完成率 + **近 1 小时完成数** + **停滞分钟数** + 接力日志新鲜度与最后两行 + 429 行数；并给出 `status`/`alert`（还有剩余且 >2h 无进展 → 🔴） | `scripts/ops/ops_check.py` |
| 2 | 服务清单加 **`pool-phase`**（接力看守） | 同上 |
| 3 | `inspect.py` 报告新增 **`## 语料接力 (C2→C6→C2'→P1→P2)`** 段 + 三条告警规则（pool 🔴/alert → 🔴；`pool-phase` 非 active → 🔴；1–2 小时零进展 → 🟡） | `scripts/ops/inspect.py` |
| 4 | C2 回填顺手维护 **`sub_catalog.updated_at`**（原先恒停在 09-09 → 停滞判据没有依据） | `pipeline/post_store.py::catalog_mark_fetched` |
| 5 | **接力自带停滞兜底告警**（不依赖运维机侧副本是否更新）：C2 还有剩余但 >2h 零进展 → 邮件告警，每 6 小时最多一次（`_pool_alert.stamp`），走既有 mailer | `scripts/pool_phase_supervisor.sh` |

**顺手修掉的两个真问题**

1. **`ops_check.py` 两份不同源**：巡检跑 `/opt/vibedollar/ops/ops_check.py`，而改动一直在仓库的
   `scripts/ops/ops_check.py`（差 19 行 = 我 C5 的完整性修复）→ 巡检那份**还在检查 C5 已删除的旧约束**
   `uq_lead_pool_sub_url`（必然判 False）。现已把仓库版**同步覆盖两份**（md5 一致：`9dece5cc…`），
   并确认 `integrity.unique.lead_pool = True` ✓。
2. **`inspect.py` 里有未定义变量 `ratio`**（只读不赋值 → 渲染到那行必 NameError；数据源在
   2026-09-09「词搜腿退役」时已被移除，是残留）→ 改成可选读取 `dt.word_failed_ratio`。

**实测（2026-09-12 11:51）**

```
ops_check.py (巡检路径那份):
  svc.pool-phase = active
  pool.status = ✅ | fetched 8,096/27,637 (29.3%) | 剩余 19,541
  pool.catalog_fetched_1h = 35 | pool.catalog_stale_min = 0
  integrity.unique.lead_pool = True

inspect.py 渲染 (本机跑真 JSON, 不发信):
  # vibedollar 巡检报告 2026-09-12 11:51  [🟡 警告]
  ## 服务状态
  - ✅ pool-phase: active
  ## 语料接力 (C2→C6→C2'→P1→P2)
  - C2 体检: 8097/27637 (29.3%) | 剩余 19540 | 近 1 小时 +36 | 上次 0 分钟前
  - 最近体检时间: 2026-09-12 11:51:25
  - 接力日志: 0 分钟前更新
      · [25/1000] ChrisleyKnowsBest: 帖 100 入库 … 速率 986/小时
  (全文 149 行, 渲染完成 —— 证明 ratio 修复生效)
```

> 注：`pool.status` 首次跑出过 🔴「停滞 4419 分钟」—— 那是**修复前**的存量数据（`updated_at` 三年未更新）
> 导致的假告警；C2 下一轮体检写入新 `updated_at` 后自动恢复 ✅（实测 `stale_min` 已归 0）。

**运维机侧已部署（2026-09-12，无需人工）**：owner 提供运维机密钥 `sg_key.pem` 后，已把它写进开发机
`~/.ssh/config` 的 `Host vibedollar-ops`（不再需要每次问），并**自己完成**运维机安装：
备份旧版 → 装仓库版 `inspect.py`（含"语料接力"段 + 归属检查 + `ratio` 悬空读取修复）
+ `deploy_to_ops.sh`（以后一条命令热更）→ 冒烟（真 SSH 抓 JSON 渲染、不发信）→
**13:05 定时巡检实测**：`reports/health-20260912-1305.md` 含
`- ✅ pool-phase: active` 与 `- C2 体检: 9222/27637 (33.4%) | 剩余 18415 | 近 1 小时 +916`，
且日志 **`[mail] sent ✅`**（邮件照发）。
注：运维机那份原本**比仓库旧**（还留着 C-2 前的 `words` 心跳判据与 `word_queue failed 占比` 计算块，
数据源已移除、恒静默），部署仓库版等于把它同步到 C-2 之后的状态。

---

## 4.8 运维脚本归属：业务机清理（2026-09-12）

**owner 定调**："业务机不该有运维脚本，唯一的运维脚本应该泡在运维机上，邮件当然应该照发。"

**证据（谁属于哪台机器）**：运维机根目录是 **`/opt/vibedollar-ops/`**（业务机是 `/opt/vibedollar/`）——
`scripts/ops/agent/AGENTS.md` 里明写 `执行: python3 /opt/vibedollar-ops/scripts/inspect.py`；
`backup.sh` 头注释"**运维机** 43.160.194.26 执行，SSH 到业务机拉取"；`rotate.sh`
"vibedollar 备份轮转（**运维机**）"、`BASE=/opt/vibedollar-ops/backup`。
即**这三个（含 agent/）本来就该只在运维机**，业务机上是漂移出来的副本。

**清理（含备份 `/opt/vibedollar/backup/ops_cleanup*_20260912_*.tar.gz`）**

| 删除 | 理由 |
|---|---|
| `ops/inspect.py` + `scripts/ops/inspect.py` + `scripts/inspect.py`（+各自 .bak） | 运维机工具（SSH + 渲染 + 发信）；**`scripts/inspect.py` 还遮蔽标准库 `inspect`**，此前害得 `python scripts/xxx.py` 必崩（§3.8 运行手册的坑）→ 一并根除 |
| `scripts/ops/agent/`（AGENTS.md/runner.mjs/stream-deepseek.mjs） | 运维 agent 规则 + LLM 报告渲染；路径指向 `/opt/vibedollar-ops/` |
| `scripts/ops/backup.sh`、`scripts/ops/rotate.sh` | 头注释即写明"运维机执行" |
| `health_check.py` / `health_check_pg.py` / `health_probe.py` / `send_health_report.py` / `empty_sub_probe.py` / `inspect_schema.py`（各两份） | 无任何引用（cron/systemd/脚本互引皆无）的僵尸 |
| `scripts/ops/ops_check.py`（重复副本） | 巡检 SSH 调用的确切路径是 `/opt/vibedollar/ops/ops_check.py`；两份并存正是 §4.7 那个"改错文件"事故的根源 |
| `ops/fetch_inbound.py`、`scripts/ops/mkt_check.py`（重复副本）+ 全部 `.bak_*`/`__pycache__` | 收敛到 cron 实际调用的那一份 |

**业务机最终 ops 足迹（就这 4 个）**

```
/opt/vibedollar/ops/         ops_check.py（巡检 SSH 采集端）· mkt_check.py（cron 每小时）· pg_backup.sh（cron 03:00）
/opt/vibedollar/scripts/ops/ fetch_inbound.py（cron 每 5 分钟）
（脚本类业务机任务 scripts/vps_collect.sh 照旧）
```

**防复发**

1. `scripts/ops/README.md`（新增）：归属表 + 部署规则（源=仓库 `scripts/ops/`；运维机整目录 →
   `/opt/vibedollar-ops/`；业务机**只**部署 `ops_check.py` 到 `/opt/vibedollar/ops/`）。
2. `ops_check.py` 新增 **`ops_hygiene` 自检**：列出业务机上多余（不在白名单）的运维文件
   （排除 `.bak_`/隐藏文件），`inspect.py` 报告里出现即 🟡；若是遮蔽 stdlib 的
   `scripts/inspect.py` 则 🔴。反向验证：造一个 `ops/health_check.py` → 自检立刻列出 ✅

**邮件不受影响（"照发"确认）**：巡检邮件由**运维机**的 `inspect.py` 发出（本次未动它的逻辑，
只增强了报告内容）；本机兜底告警（接力看守里的停滞邮件）走业务机既有 mailer，实测 `send_mail`
调用点 2 处仍在位。清理只删了业务机上**没人调用**的副本。

**清理后实测**

```
ops_hygiene.status = ✅ | misplaced = []
pool.status = ✅ | C2 8,840/27,637 | 近 1 小时 +779 (接力独立跑 C2 后的速率)
svc.pool-phase = active | integrity.lead_pool = True
```

---

## 4.9 三项收尾（2026-09-12）

owner 定调「做」后完成的三项（都上线并验证）：

### 4.9.1 C-4(a) 词反馈补偿：消费时校验最终态

**问题**：`consume_feedback` 消费 `scoring_feedback(irrelevant)` 时无条件给该词
`product_keywords.avg_score −3`。但人工可以在 app 端用 `override` 把候选翻成 `relevant`（打脸 agent）——
那笔 −3 仍会永久留着，而 **F2 对 `query_count≥3 且 avg_score≤-6` 的 auto 词会自动退役** →
一个"被反复误判又被反复纠正"的词会被**静默退役**（越用越坏）。
owner 2026-09-11 已定调：只做 (a)（消费端校验），不做 (b)（已消费后的补偿行）。

**实现**（`pipeline/word_optimizer.py::consume_feedback`）：取数 `LEFT JOIN lead_pool lp ON lp.id=f.lead_id`
（`COALESCE(lp.status,'')`）；循环里 **lead 已不是 `rejected` → 只标 consumed、不降权**，计入 `reverted`；
返回值新增 `reverted`。

**验证**：`tests/test_feedback_revert.py`（PG 集成）**6/6 PASS** —— rejected 的那条照常 −3、
已翻转的那条 `reverted=1` 且 avg_score 不变、两条都标 consumed、`penalized=1`、重跑幂等。
> 写这个测试时踩了一个数据坑：桥接链是 `scoring_feedback.sub_id → product_subs.id →
> product_subs.**product_id** → product_keywords.product_id`，第一次漏设 `product_id` 导致
> 消费端走"无产品实体 id 跳过"分支，三个断言全红 —— 已在测试里注释说明。

### 4.9.2 删掉重复的调度 cron

业务机 cron 里有 `*/30 * * * * … v3_scheduler --once`（2026-09-02 补的，当时 daemon 没跑），
而 `v3-backend.service` 的 daemon 一直在跑 → **同一份 pull/pipeline 被调度两遍**（多一份负载 +
同一 sub 在窗口内可能被两个进程各拉一次）。`--once` 只跑 `sub_pull.tick_once()`，与 daemon 的 60s
tick 重复。已删除（crontab 备份 `/tmp/crontab.bak_20260912_133145`），实测 `pull` 心跳照常（daemon 60s 一轮）。

### 4.9.3 供给口径：单订阅上限的显式标注

**问题**：`assessment.backlog_stock` 数的是 `lead_pool WHERE status IN ('new','sent')`，
而 C5 起单订阅存量被 cap 到 5,000 → 存量项天然有上限。只看存量会把"已到政策上限"误读成"采集不足"，
让 agent 去扩 sub 清单（扩了也不增存量）。

**实现**（`pipeline/assessment.py::gather_and_assess`）：新增 `backlog_stock_capped`（stock ≥ cap）、
`stock_cap`、`supply_per_day`（近 7 天日均新增，**不受 cap 影响**，主判据）；`shortfall` 时在
`gap_reason` 追加说明"存量封顶是政策，缺口主因看新增；扩清单不会提高存量上限"。

**实测**（真实订阅 371，quota 30,000/mo）：
```
status=shortfall | backlog_stock=5039 | backlog_stock_capped=True | stock_cap=5000
supply_per_day=724.1 | projected_items_month=18074 | gap=-11926
gap_reason=supply_ceiling（注: 候选存量已到单订阅上限 5000 条 —— 存量项封顶是政策,
           缺口主因看 近 7 天日均新增; 扩 sub 清单不会提高存量上限）
```

部署：`word_optimizer.py` + `assessment.py` → 业务机（备份 + 双端 md5 + py_compile）→
重启 `mcp-server` + `v3-backend`（无 traceback）。

---

## 4.10 收尾之二 + 两个运维盲区（2026-09-12）

owner「先做」的第 4/5/6 项，外加做第 6 项时**实测发现**的两处运维盲区（都已修并上线）。

### 4.10.1 item 4：C-3 收尾 —— 闸门只约束 agent

**问题**（§13.8 边界审查 C-3）：`PENDING_LOCK=50`「未评分闸门」原实现**两端同扣**
（`fetch_n = min(fetch_n, PENDING_LOCK - pending_n)`）。但 §13 的设计前提是
「web 端 pending **不过期**且**不计入闸门**」（`WEB_PENDING_CAP=100` 单独约束）。
同扣造成两个后果：

1. agent 手里压了 50 条未判时，**人在 app 里也领不到货** —— 而人正是来清这批积压的；
2. 返回值只说「暂无可领取的候选」，真实原因是 agent 闸门 —— **文案误导**，调用方以为池子空了。

**实现**（`vibedollar_v2/mcp_server.py::vibe_leads`）—— 只有一行是真正要改的：

```python
if src == "agent":                       # 与"web pending 不计入闸门"对称
    fetch_n = min(fetch_n, max(0, PENDING_LOCK - pending_n))
```

**勘误（改了才发现，实测证据）**：原以为还要补"说清为什么没有"的文案，于是在空结果分支
加了 `source_status="locked"` + 新文案。T13 跑出来的实际文案却是**更早那条**：

```
[PASS] T13.2 闸门文案说清原因 — 你有 50 条候选待评分，这是你已领取但未评分的 候选（含 id），
       请用这些 id 调用 vibe_submit_score 评分…全部处理完即可领取下一批
[PASS] T13.3 agent 闸门满时 source_status=locked — locked
```

原因：agent 的 `pending_n ≥ PENDING_LOCK` 在线 ~1324 的「找回通道」分支
（`elif pending_n >= PENDING_LOCK`）就**已经 return**了，而且那条分支**本来就**
返回 `source_status='locked'` + 完整解释（2026-08-20 修的"id 丢失 → 订阅死锁"）。
我新加的文案分支**永远不可达**（死代码）→ 已删除，并在原地留注释说明这里是普通空池
返回点、闸门的返回点在更上面，免得后来人读错。

**v1 判定**：web 端本就有三重约束（「有未判就回吐」+ 客户端「有未提交判定禁止再领」
+ 配额/钱包），放开闸门不会造成 web 端无限领取。

**验证**：`tests/test_pending_model.py` 新增 T13.1–T13.5（见 §4.10.2）；部署后双端 md5 一致
（删死分支前 `10ae92ca…`，勘误后重部署为 `a8706c71…`），复跑 `test_pending_model.py`
**64/64 PASS**，公网 `tools/list` 32 个工具正常（HTTP/2 200）。

### 4.10.2 item 5：验收测试一键化

`scripts/run_tests.sh`：把「真库真表」的集成验收测试收敛成一条命令。

- DSN 默认 `vibedollar_test`，可用 `VIBEDOLLAR_TEST_DSN` 覆盖；
- **库名不含 `test` 直接拒绝**（防误连生产，exit 2）；
- 连不上时打印建库命令（生产 schema `pg_dump --schema-only` 复制）；
- 依次跑 `tests/test_*.py`，逐个打印 PASS 汇总行，最后 `PASS/FAIL` 总账。

**理由**：这四支测试（pending 模型 / 拉取韧性 / 分层频率 / 词反馈回滚）此前每支都要人工设
DSN、手工核对，改一行代码的验证成本高 → 容易"改了不验"。现在 `bash scripts/run_tests.sh`
一次跑完（实测 4 支全绿，见 §4.10.5 实测）。

### 4.10.3 item 6：运维留存与清理 —— 顺带挖出两个盲区

#### 4.10.3.1 报告留存（原先只增不减）

`scripts/ops/rotate.sh`（运维机每日 03:15 由 `runner.mjs rotate` 调用）原来只管
`backup/data|logs/<日期>/`，**`reports/` 里的巡检报告只增不减**（实测已 516 个）。
新增：`REPORTS_KEEP=90`，从文件名 `health-YYYYMMDD-HHMM.md` 解析日期判龄，
**非标准命名（手工存档）不动**；每次打印「删除 N 个, 现存 M 个」。
> 诚实口径：516 个报告共 4.2 MB —— 这一项**不是磁盘问题**，是整洁问题（日增 ~24 个，
> 90 天约 2,200 个 ≈ 18 MB）。真正的磁盘问题见下一条。

#### 4.10.3.2 实测发现①：运维机备份有 7× 冗余（已修）

**发现**：做第 6 项时顺手盘了运维机磁盘 —— **74%（28G/40G），可用仅 11G**，其中
`backup/` 占 8.9G。逐层看下去发现根因：`scripts/ops/backup.sh` 的 PG dump 步骤是

```bash
rsync … "$BIZ:/opt/vibedollar/data/backups/" "$BASE/data/$DATE/pg/"   # ❌ 整个目录
```

业务机自己按 `pg_backup.sh` 做**7 天滚动**（业务机留 7 份 dump）；运维机每天把这**整套
7 份**又抄进当天快照目录 → 实测 `backup/data/20260912/pg/` 里有 7 份 dump（Sep 6–12，
1.8G），8 份快照互相重叠 7 倍：

```
20260905 717M | 20260906 875M | 20260907 695M | 20260908 820M
20260909 1.1G | 20260910 1.4G | 20260911 1.6G | 20260912 1.8G   (合计 8.9G)
union(去重后) = Sep 3…12 共 10 份 dump ≈ 2.2G  ← 真实需要的体积
```

日增 ~1.1G、可用 11G → **约 10 天撑爆运维机**。而巡检只看**业务机**磁盘（业务机 16%，
一直 ✅）→ 这个盲区无人可见（下一条）。

**修复**：只拉**最新一份** dump 进当天快照：

```bash
NEWDUMP=$(ssh $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/vibedollar_*.dump | head -1")
rsync … "$BIZ:$NEWDUMP" "$BASE/data/$DATE/pg/"
```

**覆盖度不降**：运维机自留 7 天快照（`rotate.sh KEEP=7`）= 与业务机**同样的 7 天窗口**；
体积降约 7 倍。**不需要人工删任何东西** —— 旧的重叠快照按 `KEEP=7` 自然滚出：
未来 7 天依次释放 717M/875M/695M/820M/1.1G/1.4G/1.6G（≈7.2G），而每天只新增 ~0.24G
→ 净回收约 5.5G，磁盘高峰就是**现在**，之后单调改善。

#### 4.10.3.3 实测发现②：巡检对"运维机自己"完全失明（已修）

`inspect.py` 的资源检查只读业务机 `d["res"]`（`disk_pct>85` 告警）。运维机自己磁盘满 =
**备份与巡检同时失效**，却没有任何告警。新增 `self_res()` + 报告段 `## 运维机自身`：

- 本地 `df -Pk /`：磁盘%/已用/可用；
- `du -sb backup/`：备份体积；快照份数；最新 dump 文件名/大小/年龄；
- 快照 `pg/` 内 dump 份数（`>1` 即「拉取未去重」的回归哨兵）；
- 告警：磁盘 `>92%` 或可用 `<3G` → 🔴；`>85%` → 🟡；最新 dump 超 `36h/72h` 未更新 →
  🟡/🔴；`pg/` 内含 >1 份 dump → 🟡。

**冒烟实测**（运维机真跑，`--quiet` 不发信）：

```
## 运维机自身: 磁盘 74% (剩 10.1G/39.3G) | 备份 8.8G/8 份快照 | 最新 dump
             vibedollar_20260912_0300.dump (229M, 10.7h 前)
异常汇总: … 🟡 备份快照内含 7 份 dump (应 1 份 — 拉取未去重)
```

> 条 🟡 是**有意保留**的：它如实反映「今天这份快照仍是旧的 7 份」，预计 09-13 03:15
> 去重后的第一份快照生成即自动消失（判据取最新快照目录）。

#### 4.10.3.4 清理

- 运维机：`dbg*.mjs` ×12、`scripts/inspect.py.bak_*` 6 → 2（留最新两个）；
  备份 tar `~/ops_junk_20260912_134112.tar.gz`（12K，可回滚）；
- 部署 `rotate.sh`（含报告留存）+ `backup.sh`（去重）+ `inspect.py`（自查）：
  备份 → install → 双端 md5（`inspect.py 3c54d02e…` / `backup.sh fc088e23…` /
  `rotate.sh dc467105…`）→ `py_compile` + `bash -n` → 真实跑一次 `backup.sh data`
  （输出 `✅ pg dump vibedollar_20260912_0300.dump` 单份）→ 渲染冒烟。

### 4.10.4 教训：Windows 工作副本是 CRLF，`scp` 到 Linux 直接 syntax error

仓库 `core.autocrlf=true`，14 支 `.sh` 里有 7 支工作副本是 CRLF（index 里都是 LF）。
本次直接把 `scripts/ops/rotate.sh` 传运维机做语法检查，得到：

```
/mnt/e/vibedollar/scripts/ops/rotate.sh: line 8: syntax error near unexpected token `$'do\r''
```

**规则（已写进 `scripts/ops/README.md`）**：往 Linux 传 shell 脚本，上传后**必须先**
`sed -i 's/\r$//' <file>` 再 `bash -n`，通过才 install；否则会装上一个"看起来成功、
一跑就炸"的脚本（`rotate.sh` 原来是靠手工 LF 才没炸）。

## 5. 风险与不做

### 5.0 部署链路与两个操作教训（2026-09-11 实测记录）

**权威源更正**：服务端跑的是 `/opt/vibedollar/vibedollar_v2/mcp_server.py`
（`systemd` ExecStart 实证），其 md5 与仓库 `vibedollar_v2/mcp_server.py` 一致。
仓库根目录的 `_srv_mcp.py`（104 KB vs 151 KB）**已过时且服务器上没有** ——
`docs/backend-data-service-architecture.md` §3 里"编辑源 = `_srv_mcp.py`"的说法作废，
**改服务端代码一律改 `vibedollar_v2/mcp_server.py`**。

**部署流程（本次实际执行）**：服务端 `cp` 备份 → `scp` 上传 → **双端 md5 校验** →
**先跑功能自检（此期间服务仍用旧代码，失败可原地回滚）** → `systemctl restart mcp-server`
→ `tools/list` 公网验证。CI 只部署 `site/`，**不部署服务端 Python**。

**教训 1：杀 psql 客户端 ≠ 取消查询。** 我一条临时容量查询没加 `statement_timeout`，
跑飞后 89% CPU 持续 **54 分钟**；我只 kill 了 psql 客户端进程，PG 后端仍在跑并持锁，
导致后续每个新进程 `post_store._conn()` 的 DDL（`ALTER TABLE post_store ADD COLUMN
IF NOT EXISTS pid`）全部排队等待（实测 5 个进程卡住，最长 12 分钟）。
**`pg_cancel_backend(pid)` 一执行，全部立即清空。**
规矩：① 临时 SQL 一律带 `SET statement_timeout='60s'`；② 取消查询用
`pg_cancel_backend` / `pg_terminate_backend`，不要只杀客户端。

**教训 2：临时查询要写对语义。** 多词检索必须把每个词的 `(name LIKE ? OR desc LIKE ?)`
用 **OR** 连起来再与基础过滤 `AND`；我第一版写成逐条 `AND`（=要求同时含所有词）→
返回 0 行，白排查了一轮。生产实现 `vibe_sub_search` 用的是正确的 OR 并集（实测 total=240）。

**教训 3（2026-09-11 C5 实测）：`DROP INDEX` 删不掉"约束形态"的唯一键，且报错会把事务置为 aborted。**
`lead_pool` 建表时的 `UNIQUE(sub_id, url)` 在 PG 里是**约束**（`pg_constraint`），
`DROP INDEX uq_lead_pool_sub_url` 直接报 `cannot drop index ... because constraint ... requires it`
（要先 `ALTER TABLE ... DROP CONSTRAINT`）。更坑的是：这句报错发生在 `_init_db()` 的迁移事务里，
被 `except Exception: pass` 吞掉后**事务已 aborted**，后续每条迁移语句都
`InFailedSqlTransaction` → `_init_db()` 抛错 → **mcp-server 进程活着但每个请求都失败**
（在测试库实测到，生产因为旧约束已被受控迁移先行删除而没触发）。
规矩：① 删约束形态的唯一键用 `ALTER TABLE ... DROP CONSTRAINT IF EXISTS` + `DROP INDEX IF EXISTS` 双写；
② `_init_db()` 里任何迁移的 `except` 分支**必须 `conn.rollback()`**，否则一条失败会连坐整套迁移。

**风险**
1. **体量外推有偏**：分桶均值来自我们已入池的 1,146 个 sub（约 4%），是**当前拉取策略的产出**，不是 Reddit 真实体量；`max_90d`（如 SideProject 20,903）说明长尾很陡。→ 缓解：**封顶即控制变量**；P0 体检后可用真实数据重算。
2. **排队时间被低估**：若 429 频繁，实际吞吐可能远低于 1,800 请求/小时 → 缓解：分阶段 + 断点续跑 + 观测驱动，不承诺固定完成时间。
3. **大 sub 噪音**：体量与相关性无关，涨池子会稀释信噪比 → 缓解：封顶 + 价值分层 + 评分回流（`avg_score` 降权）。
4. **lead_pool 无界增长**：3.9 KB/行，用户多了会爆 → C5 治理是**必做**，不是可选。

**不做**
1. **不提高 ArcticShift 并发**（在 422 率可观测前）—— 并发是限流风暴的唯一诱因，而串行已经够快（0.08–1.2 s/请求）。
2. **不为省盘做封顶**（封顶省 1.8 GB，收益在质量不在容量）。
3. **不把 `num_posts` 当体量用**（差 3 个数量级）；在 `posts_90d` 回填前，UI/agent 都要标注"体量未实测"。

---

## 6. 决策记录（2026-09-11）

| 项 | 结论 |
|---|---|
| 简介字段 | ✅ 数据在（92.6% 有文本）→ **加接口字段**，不放弃 |
| 封顶口径 | ⚠️ **实际落地为两档**：20k–100k ≤1,500 / 100k+ ≤800 / 其余 `small_cap`（提案里的「5k–20k 不封顶」**未实现**；`small_cap` 2026-09-16 起 = 300） |
| `posts_90d` 回填 | ✅ 做（C2，顺手在 P0 体检时回填） |
| 小 sub 目录扩展 | ✅ 做（C6，按 topic 词扫描 500–5,000 订阅） |
| lead_pool 治理 | ✅ 做（C5）：**按状态定正文策略**（`new` 不存正文、领取时按 id 从池取；`sent`/`delivered` 附着并永久保留；`rejected` 保留 90 天）+ 单订阅上限 5,000 + `new` 超 30 天清理 + url hash 索引。**实测收益 1,166 MB → 93 MB（−92%）**，比预估的 −73% 更好（含 `VACUUM FULL` 回收；见 §4.1） |
| 正文留存 | ✅ 确认**不能只存 id**：`post_store`/`comment_store` 是滚动池会清理，`delivered_log` 无 body 列 → 交付物正文只有 `lead_pool` 一份，`delivered` 必须留副本 |
| 取货并发 | 保持 1 在途；以 422 率作为是否提到 2 在途的判据 |
| 稳态分层频率 | hot 1h / warm 6h / tail 24h（按清单引用与交付命中的业务价值分层） |
| **计费口径**（§13 配套） | ✅ **首领即计费**：同一账号首次领取计费，另一端再领免费 |
| **web-pending 过期** | ✅ **不过期**：随时可被 agent 领走、人也能回头判；agent-pending 仍 7 天过期 |
