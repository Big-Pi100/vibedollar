# sub 热帖榜 + 帖赞数口径（2026-10-18）

> 触发：客户实测反馈两个能力边界 —— ①「vibedollar 不提供帖子的 upvote 数」
> ②「拉不到某个 sub 的热帖榜」。
> 决策：先做 **A（补文档口径）+ C（新增 `vibe_sub_top_posts`）**；同日追加 **B（赞数刷新）**。

## 一、事实核对（先查代码，不凭印象）

| 客户说法 | 代码事实 | 判定 |
|---|---|---|
| 不提供帖 upvote | `vibe_leads` 每行**已有** `heat_score` / `heat_comments`（`mcp_server.py` 响应组装处），来源 `post_store.score` ← ArcticShift `score` | 有字段，**但对外不可见** |
| 返回的是系统相关度分 | `score` = 系统 0-100 预评分（`null` = 未预评分），与帖赞数**同名不同义** | 正确 |
| 真实分数只在评论级 | `comment_store` 的 `score` 是真赞数（`vibe_top_commenters` 就靠它） | 正确 |
| 拉不到热帖榜 | 只有 `vibe_warmup_threads`：按**评论数**排、且**被养号订阅门控**（cancelled → 空列表） | 正确 |

**客户为什么会得出这个结论**（三个叠加原因）：

1. **文档零命中** —— `heat_score` 在 `SKILL.md` / `mcp-guide` 里一次都没出现过（只在历史 docs 里）。
2. **字段名被占** —— 响应里 `score` 是系统相关度，`heat_score` 才是赞数，并排时极易读成"两个系统分"。
3. **值会冻结** —— `upsert_posts` 用 `INSERT OR IGNORE`（PG 归一为 `ON CONFLICT DO NOTHING`），
   全仓**没有任何一处 `UPDATE post_store.score`**。一条帖首次抓到 2 赞，涨到 500 赞库里仍是 2。

第 3 点不等于数据不可用：**老帖抓到时赞数基本定型**，偏差大的只有"刚发出来还在涨"的新帖。
热帖榜场景正好是老帖 → C 可以先上；**新帖偏差**由 B（第三节）补。

## 二、改了什么

### 1. `vibedollar_v2/pipeline/post_store.py` — `top_posts()`

只读查询层，PG/SQLite 双分支（现网恒 PG）：

- 参数：`sub, window_days=90（0=不限时间）, limit=20（上限 100）, sort=score|comments|new`
- 排序：`score DESC, comments_count DESC, created_utc DESC`（comments/new 同理换主键）
- 返回：`items[]`（`post_id/title/author/url/score/comments/created_utc/age_h/seen_at`）
  + `corpus_posts`（该 sub 在库里的总帖数 = 榜的"底"多厚）+ `undated_posts`（无时间戳老行）
- `note` **随结果**声明"赞数 = 首次抓取快照，非实时、非系统相关度" —— 口径不靠文档单点承担

### 2. `vibedollar_v2/mcp_server.py` — 新工具 `vibe_sub_top_posts`

- 纯读（`_require_auth_read`），**不依赖养号订阅** —— 这正是与 `vibe_warmup_threads` 的区别
- 空结果给 `hint`（加清单取货 / 调大 window_days），不装作"这个 sub 没热帖"
- 表头工具计数 56 → 57 + 流水记账（守卫 1i 直接数 decorator）

### 3. `vibe_leads` 响应补 `heat_note`

一句话讲清：`heat_score/heat_comments` = Reddit 赞数/评论数（首次抓取快照），
`score` = 系统相关度；看整榜用 `vibe_sub_top_posts`。docstring 同步。

### 4. 文档

| 文件 | 改动 |
|---|---|
| `docs/mcp-service-guide.md` | 计数说明改为"本页列 31 个核心/常用，在役以 `tools/list` 为准（编写时 57）"；新增工具行 |
| `publish/vibedollar-skill/SKILL.md`（EN） | `vibe_leads` 行补 `heat_score` 口径；新增 `vibe_sub_top_posts` 行 |
| `publish/vibedollar-skill/SKILL.zh-CN.md` | 同上（双语不得漂移） |

### 5. 测试

- 新增 `tests/test_top_posts.py`：sqlite 桩下验证排序 ×3 / 时间窗 / 上限夹取 / sub 归一化 /
  非法参数报错 / 行字段契约 / 口径文案 —— **不需要 PG**，`ALL OK`。
- `tests/test_doc_contract_guards.py` 的 `1bc.c` 原来写死 `"工具面 (56 个"`，加任何工具都会变红。
  改成**从 decorator 实算**再比对表头（该文件的既定哲学："手写计数必然漂"），
  记账意图保留，计数正确性仍由 `1i.a` 兜底。全量 `ALL PASS`。

## 三、B：赞数刷新（同日追加）

A/C 上线后"老帖定型"覆盖了热榜，但**新帖**仍是错的：一条帖 2 小时前发、抓到时 2 赞，
现在 500 赞，库里永远 2。B 就是补这一段。

### 3.1 数据侧

`post_store` 增两列（`init_tables` 里存在性判断 + 条件 ALTER，**部署时不需要手工 DDL**）：

| 列 | 含义 |
|---|---|
| `heat_refreshed_at` | 上次回写时刻（0 = 从未刷新） |
| `heat_refresh_n` | 已刷新次数（达到上限后永久退出） |

### 3.2 刷新腿（`vibedollar_v2/pipeline/heat_refresh.py`）

| 约束 | 值 | 理由 |
|---|---|---|
| 时间窗 | 最近 **14 天** | 老帖赞数已定型，刷了是浪费 |
| 每帖次数 | 最多 **4 次** | 之后永久退出，防无限写 |
| 同帖间隔 | ≥ **30 分钟** | 防抖 |
| 单轮批量 | **100 条**（2 次请求） | 1200 请求/天上限 |
| 作用域 | 活跃订阅的 sub 清单 | 只刷用户真会看到的语料 |
| 让路 | 近 10 分钟撞过 429 → 整轮跳过 | 可选增益，不挤占取货腿 |

**选择顺序**：`heat_refresh_n ASC, heat_refreshed_at ASC, created_utc DESC` ——
谁被刷得最少谁先，天然轮转。（只按时间排会让新帖永远霸占预算，老帖一次也刷不到。）

**缺失处理**：`/posts/ids` 查不到的 id **也计一次刷新**（只推次数/时刻，不改 score），
否则这些行会被每轮重复选中，白吃预算。

**写放大**：每轮最多 100 行 UPDATE，只改 `score` / `comments_count` 两列，
不碰 `title` / `body` / FTS（正文与索引完全不受影响）。

### 3.3 调度

`v3_scheduler.py` 新增 `HEAT_REFRESH_INTERVAL = 1800`，在释放腿之后执行，
`run_log` 记 `heat_refresh` 事件：`cand / fetched / missing / removed / scope / t`。

### 3.4 读面（口径必须能解释数据多旧）

`vibe_sub_top_posts` 每行新增 **`heat_age_h`**：
`null` = 从未刷新（首次快照），`0.5` = 半小时前回写过。
`vibe_leads.heat_note`、SKILL 中英、mcp-guide 同步改为"近期帖有限次刷新"，不再说"永不刷新"。

### 3.5 没做的

- **删除/移除帖标记**：provider 已返回 `_meta.removal_type`，统计里也有 `removed` 计数，
  但 `post_store` 没有状态列 → 暂不落库（要做得先定"被删帖是否该从榜单消失"）。
- **评论赞数刷新**：`comment_store.score` 同样只写一次；先看帖子这条腿的真实收益再决定。

## 四、验证

```
python -m py_compile（5 个改动文件）        → OK
tests/test_top_posts.py                     → ALL OK（11 组：排序/窗口/上限/归一化/
                                               轮转/回写/缺失/端到端/老库补列/provider 映射）
tests/test_doc_contract_guards.py           → ALL PASS
tests/test_g1_g8_guards.py                  → 全部通过
```

**未做真实库验证**：本地无 PG，`heat_candidates` / `apply_heat_refresh` 用 sqlite 桩验证语义；
PG 侧的 `%s` 占位符与 `COALESCE` / `LIMIT` 与仓内既有查询同款。上线后看 `run_log`
的 `heat_refresh` 事件即可确认真实生效（第一次跑后 `cand>0`、`updated=cand`）。

## 五、部署状态

**仅本地完成并验证，未部署。** 上线需：备份 → scp 4 个文件
（`mcp_server.py` / `pipeline/post_store.py` / `pipeline/heat_refresh.py` /
`pipeline/providers/arctic_shift_provider.py` / `v3_scheduler.py`）→ 重启 mcp-server 与 v3-backend
→ `tools/list` 核对 57 → 抽一个真 sub 调 `vibe_sub_top_posts` → 看 `run_log` 里 `heat_refresh`。

