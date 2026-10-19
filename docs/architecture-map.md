# vibedollar 架构地图

> 生成于 2026-10-19，基于：gitnexus 图谱（22k 节点，但动态导入断链）+ 代码实读 + 线上数据库实测。
> **图谱只用于定位符号；调用关系以代码为准** —— vibedollar 大量使用函数内 `from ... import`，
> gitnexus 解析不出（实测 `scheduler_loop` 396 行只解析出 8 个静态调用，`sub_pull.tick_once` 完全缺失）。

---

## 一、分层

| 层 | 位置 | 职责 |
|---|---|---|
| **接口层** | `vibedollar_v2/mcp_server.py`（133 个函数，497 KB） | MCP 工具 `vibe_*`：订阅、领线索、查榜、加词表、知识库 |
| **编排层** | `vibedollar_v2/v3_scheduler.py`（396 行的 `scheduler_loop`） | 10 条腿 + 3 个守护线程，全部按间隔触发 |
| **管道层** | `vibedollar_v2/pipeline/*`（507 个函数） | 取货、评论、匹配、打分、入池、交付、热度、风控 |
| **数据层** | PostgreSQL（业务机本地） | 见 §四 |
| **运维层** | `scripts/`（161 个 py） | 池接力、体检、部署、巡检、备份 |

---

## 二、调度器：10 条腿 + 3 个独立线程

### 2.1 主循环（`scheduler_loop`，`v3_scheduler.py:969-1365`）

| 序 | 腿 | 间隔 | 入口 | 作用域 |
|---|--:|---|---|---|
| 1 | sub 拉取 | 60s | `sub_pull.tick_once()` | **284 个 active sub**（不是全量） |
| 1.5 | 新词表插队 | 60s | 词表比 `last_run` 新 | 订阅面 |
| 1.6 | 新帖即时匹配（新鲜层） | 60s | 刚发的帖立刻匹配入池 | 订阅面（产出极低，实测 265/137k） |
| 1.7a | 未判定超时释放 | 10min | `lead_release.release_stale_standalone()` | 全库兜底，24h 未判定回池 |
| 1.7b | 帖子热度刷新 | 30min | `heat_refresh.tick_once()` | 活跃 sub × 90 天 × **每 sub 前 100 名** |
| 1.8 | 全量评论轮转 | 5min | `_comment_sweep_worker`（**独立线程**） | **全部 42,377 个有帖的 sub**，约 7.4 天一遍 |
| 2 | ~~词搜~~ | — | **已退役**（2026-09-09） | — |
| 3 | 管线：候选/打分/入池 | 30min（自适应） | `run_pipelines` | 订阅面 |
| 4 | 每日维护 | 24h | 回滚/换血/优化/承诺 | 全库 |
| 5 | 双轨储备名单巡检 | 8h | 储备层健康 | 全库 |

### 2.2 独立守护线程（不阻塞主循环）

| 线程 | 间隔 | 职责 |
|---|---|---|
| `heartbeat` | 60s | 写 `run_log` 的 `tick` 事件（存活信号，与工作量解耦） |
| `comment_sweep` | 300s | 全量评论轮转（2026-10-19 新增；**一天前它还跑在主循环里，把循环拖慢 2 倍**） |
| `bulk_pull` | — | 批量取货 worker |

### 2.3 关键设计约定（踩过才懂）

- **主循环变慢会连带打慢所有短周期腿**（60s 的腿实际变成 200s）。判断影响要看"每小时实际完成的工作量"，**不是看循环轮次**。
- 所有腿共享 `_ARCTIC_LOCK`（semaphore 1）——**新增请求量等于挤压所有腿**，不是"只占 21%"。

---

## 三、取货：两条完全不同的路

### 3.1 全量语料（`pool-phase.service` 六阶段接力）

`scripts/pool_phase_supervisor.sh`：**C2 → C6 → C2' → P1 → P2**

| 阶段 | 干什么 |
|---|---|
| C2 | 目录量体：37,026 个 sub 的 90 天帖量 |
| C6 | 分带枚举（8 带轮流，单带 60s 片，防饿死） |
| C2' | 体检 / 规则回填 |
| P1 | `--tier hot` 预取 |
| **P2** | **`--tier all --both` —— 唯一的全目录扫描：37,026 sub / 320,407 请求 / 约 9.5 天一遍**，被切成每循环 24 轮（≈1 天）以便 C2 继续量体 |

### 3.2 订阅面增量（tick 腿）

- 名单：`sub_monitor WHERE status='active'` → **284 个**
- 每个 sub 有自己的 `current_interval` 和 `last_pull_at`（自适应：命中率高则提频）
- **水位**：`sub_pull_state.last_max_utc` = 上次拉到的**最新** `created_utc`
- **必须配 `order="asc"`**：配 `desc` 时上游返回窗口内最新 N 条，水位跳到最新，**中间永久丢失**
  （实测 r/sideproject 12h 窗口覆盖率 39%，其中连续 6 小时为零）

---

## 四、数据层关键表

| 表 | 规模 | 说明 |
|---|--:|---|
| `post_store` | 2.28 M | 帖。**`score` 是首次抓取快照，永不更新**（`INSERT OR IGNORE`） |
| `comment_store` | 1,927 万行 | 评论。存量 78% 的 `created_utc` 为 0（V1 老数据） |
| `sub_catalog` | 169,485 | 全目录 |
| `sub_monitor` | 291 | 取货名单（active 284） |
| `sub_pull_state` | 291 | 帖水位 + 间隔 + 三态 |
| `comment_pull_state` | **42,377** | 评论水位（内容时间）+ 轮转键（`last_pull_at`） |
| `product_subs` / `product_sub_list` | 284 active | 用户订阅面 |
| `vibe_leads` | — | 线索池（`delivered_log` 计月配额） |
| `run_log` | — | 全部腿的埋点 |

---

## 五、主数据流

```
                    ┌─ P2 全目录轮转（37k sub / 9.5 天）──┐
ArcticShift ────────┤                                      ├──→ post_store / comment_store
                    └─ tick 腿（284 active / 60s）──────────┘         │
                                                                       │
                          ┌────────────────────────────────────────────┘
                          ↓
              管线（30min）：候选 → 打分 → 入池 → vibe_leads
                          │
                          ├─→ MCP `vibe_leads`（用户领线索）
                          ├─→ `vibe_sub_top_posts`（热帖榜，读 post_store.score）
                          └─→ 月度配额 delivered_log
```

**热帖榜真相**：`score` 是 6–24 小时时的半成品快照；ArcticShift **无法按分数排序**
（`sort` 只接受 `asc|desc`，`sort_type` 只接受 `default|created_utc`），所以热榜只能
"本地排名 → 按 id 回捞"自己造。`heat_refresh` 按**榜上名次**挑候选，不按时间。

---

## 六、已知陷阱清单（全部真实踩过）

| # | 陷阱 | 后果 |
|--:|---|---|
| 1 | 把 `sub_monitor` 的 284 当成全量语料 | 误判"覆盖率不足"、误判预算余量 |
| 2 | 帖/评论取货用 `desc` + 水位 | 成片永久漏帖（39% 覆盖） |
| 3 | 评论水位用 `fetched_at`（我方时钟）当 `after` | 与上游 `created_utc` 量纲错位，只覆盖 6h |
| 4 | 主循环里跑 25 个 sub 的同步任务 | 循环从 31 轮/h 掉到 18 轮/h |
| 5 | 手工 scp 部署 | CRLF 上线，触发 §13 漂移门禁 |
| 6 | `v3_scheduler.py` 工作区是 CRLF | Python 字符串补丁按 `\n` 静默匹配失败 |
| 7 | `check_systemd_scripts.py --check` 在 Windows 跑 | 把 69 条全报"缺失"（它查的是本机路径） |
| 8 | 删函数后没查调用点 | `_comment_last_fetch` 悬空引用，静默失败 8 次 |
| 9 | `gitnexus analyze` 用 `timeout` 包 | 写图中断 → dirty 标记 → 索引永久 stale，只能清库重建 |
| 10 | 用 grep 代替图谱 | 命中 `_tools/_stage/` 的**过期副本**（sub_pull.py 64KB vs 真身 87KB） |

---

## 七、待确认

- `pipeline/`（51 个 tracked py，最后改动 9-22）是否为上一代实现、可否下线
- `vibedollar_v2/pipeline/sub_pull.py` 里也有一个 `scheduler_loop` —— 与 `v3_scheduler.py` 的关系
- 84 条 `pipeline_blocked`（`gate=no_keywords`）是哪个订阅缺词表
