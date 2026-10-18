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

## 五、部署（2026-10-18 18:10 CST 已上线）

**目标**：业务机 43.160.214.151（`vibedollar`），服务 `mcp-server` + `v3-backend`。

**部署前核对（防服务器漂移）**：把服务器上 4 个现存文件 scp 回来，与 git 基线
`c986711^` 逐字节 diff —— **全部 IDENTICAL**（服务器无手工热修），可整文件覆盖。

**执行**：
1. 备份 → `/opt/vibedollar/backup/deploy-20261018-1810/`（4 文件，保留原 mtime）
2. scp 5 个文件（含新文件 `pipeline/heat_refresh.py`）+ `tests/test_top_posts.py`
3. 服务器 `venv/bin/python -m py_compile` 全部改动文件 → OK
4. 服务器跑 `tests/test_top_posts.py` → `ALL OK`
5. `systemctl restart mcp-server` → active（PID 1416181）
6. `systemctl restart v3-backend` → active（PID 1416319）

**上线验证（全部通过）**：

| 检查 | 结果 |
|---|---|
| MCP 握手 `tools/list` | **57 个工具**，含 `vibe_sub_top_posts` |
| 新列自动建 | `post_store.heat_refreshed_at` (bigint) / `heat_refresh_n` (integer) 已存在 |
| 热度刷新首次运行 | `run_log` 事件 `heat_refresh`：`cand=100 fetched=100 missing=0 removed=0 scope=215 t=14.5s` |
| 回写落库 | `SELECT COUNT(*) WHERE heat_refresh_n=1` = **100** |
| 热榜读面 | `top_posts('SaaS', 14d)` → corpus 18,680，返回 3 条（score 37/31/11，`heat_age_h` 字段正常） |
| 服务健康 | 两服务 active；mcp-server 启动后**零 traceback** |

**已知现象（非缺陷）**：
- 刚上线时热榜前列的 `heat_age_h` 可能是 `null` —— 100 条/轮按轮转覆盖，215 个活跃 sub 的
  14 天语料要几轮才刷完；之后持续轮转。
- ArcticShift 当前 422（"Timeout. Maybe slow down a bit"）频发，取货腿本就在重试；
  刷新腿单轮 2 个请求、14.5s，未加剧故障。撞 **429** 会自动整轮让路（422 不触发让路，
  因为它是瞬时超时，重试即可）。

**回滚**：`cp -a /opt/vibedollar/backup/deploy-20261018-1810/vibedollar_v2/... ` 覆盖回去，
`rm` 掉 `pipeline/heat_refresh.py`，重启两服务。两列可留（对旧代码无影响）。

## 六、榜带正文 + 单条正文工具 + 读多少由调用方决定（2026-10-18 晚，未部署）

**由来**：外部使用者反馈文档 `docs/api-request-post-body.md` —— ①热榜拿不到帖子正文，
要靠 `vibe_sub_corpus` 全量扫（贵且慢）②想按 id 读某一条，没有工具 ③`author` 字段被污染
（部分行是 `someuser Score: 12` 这种拼接串）④热榜的赞数口径要能解释多旧 ⑤`window_days<90`
时榜上最高赞偏低，容易被误读成"这个社区没流量"。

**owner 定调（口径，优先于客户文档）**：

> 热榜应该让用户自己选择读前多少，而不是固定，我们只对热度做排序然后返回，用户自己决定取多少。

→ 原来 `limit` 硬上限 100 是**错误口径**：服务端不替调用方决定"读多少"。改成 `limit` 上限
`TOP_POSTS_MAX_LIMIT = 1000`（**纯安全阀**，防单次回执爆量），并补 `offset` 翻页 +
`total_in_window` / `has_more` 让调用方知道"一共多少条、还能翻几页"。回执回显
`requested_limit` / `limit_applied` / `limit_clamped`，夹断时调用方看得见。

### 6.1 读面：`top_posts()` 加 `offset` / `include_body`

```
top_posts(sub, window_days=90, limit=20, sort="score", offset=0,
          include_body=False, body_max_chars=4000)
```

- `include_body=True` 时 SELECT 追加 `body`，逐行 `it.update(shape_body(body, url, mb))`
- 回执新增 `total_in_window`（窗口内总条数）/ `has_more` / `offset` / `requested_limit` /
  `limit_applied` / `limit_clamped` / `include_body`
- 不请求正文时不读 `body` 列（`body` 可到几十 KB，榜默认不带）

### 6.2 正文清洗：`clean_author()` / `strip_html()` / `shape_body()`

| 函数 | 作用 |
|---|---|
| `clean_author(a)` | 砍掉 `\s+(Score|Comments)\s*:...` 尾巴后取第一个 token —— 治 `user Score: 12` 这类拼接污染（读面清洗，**DB 侧历史脏行不回写**） |
| `strip_html(t)` | 先去 `script/style` 整块 → `<br>` 转 `\n` → 块级闭合转 `\n\n` → 去其余标签 → `html.unescape`（治 `&amp;` / `&gt;`） |
| `shape_body(raw, url, max_chars)` | 返回 `{body, body_len, body_truncated, body_status}`；`body_status ∈ ok/removed/deleted/link_only/missing`，`body` 用 **`None` 而非 `""`** —— "没有内容"和"空字符串"必须能区分 |

`TOP_POSTS_BODY_MAX = 20000` 是 `body_max_chars` 的硬顶；下限用 `max(1, ...)` 不设地板
（早先写成 `max(200, ...)` 会把 `max_chars=10` 静默抬到 200，截断永不发生 —— 已改，见 §七）。

### 6.3 新工具 `vibe_post_body(post_id, sub="", max_chars=8000)`

- 按 `post_id` 精确取；扛 `t3_` 前缀、扛含 `/comments/<id>/` 的 URL（正则抽 id）
- `sub` 传了就做作用域校验（防止跨 sub 串读）
- **为什么不用 `vibe_sub_corpus`**：它的游标是 `(created_utc, post_id)` 的**开区间**
  （`created_utc < ? OR (created_utc = ? AND post_id < ?)`），语义是"从这页之后继续翻"，
  无法定位到单条 —— 拿时间戳算游标去撞目标帖只能靠运气撞上（已在 `mcp_server.py:6688` 与
  `post_store.py:1489` 的注释里写死这条理由，避免后人"复用"错）

### 6.4 文档同步

`SKILL.md` / `SKILL.zh-CN.md` / `docs/mcp-service-guide.md` 三处同步：`limit` 口径改为
"读多少由你决定，上限 1000"、补 `offset` / `include_body` / `body_max_chars`、正文契约
（`body=null` + `body_status` 五态 + `body_len`/`body_truncated`）、`window_days<90` 提醒、
以及新行 `vibe_post_body`。表头与 mcp-guide 计数 57 → **58**。

## 七、验证（本轮）

```
python -m py_compile post_store.py / mcp_server.py / tests/test_top_posts.py   → COMPILE_OK
tests/test_top_posts.py     → ALL OK（14 组；新增 include_body 状态机 ×5 /
                                offset+total_in_window+has_more / limit 1000 不夹断 /
                                post_body / author 清洗）
tests/test_doc_contract_guards.py → ALL PASS（1i 从 decorator 实算工具数比对表头）
mcp.list_tools()            → registered = 58
                              new = ['vibe_post_body', 'vibe_sub_top_posts']
```

**踩坑记录**：`shape_body` 最初写 `mb = max(200, min(...))`，导致 `body_truncated` 断言连挂
两次（`max_chars=10` 被抬到 200）；`top_posts` 里同样一处。两处统一改为 `max(1, min(...))`。
**教训**：安全下限和自由上限不能写在同一个 `max/min` 嵌套里 —— 下限会静默吃掉调用方的入参。

**未部署**：本轮代码已本地验证通过，等 owner 的"部署"指令。

**仍未处理（客户文档 §5.2）**：`heat_age_h` 非空覆盖率低 —— **已调查并已修**（见 §八）。
调查结论与客户推断相反，但暴露了更根本的问题；报告在
`docs/heat-refresh-coverage-finding-20261018.md`：

- **不是**"首次抓取被标成刷新"：`heat_refreshed_at` 只有 `apply_heat_refresh` 会写，
  入库路径不碰；4 轮日志全是 `fetched=100 missing=0`，是真读。
- **真根因**：14 天窗口 255,279 帖，入库 ~25,017/天，刷新能力 4,800/天（100×48）——
  **只有入库速度的 19%，结构上追不上**。
- **口径偏**：冷启动时选择键全体并列，实际每轮选中"全局最新 100 条"（实测 400 条帖龄
  全在 0–2 小时、覆盖 77/215 个 sub），与 `sort=score` 的榜头几乎不重叠 → 榜头 `heat_age_h`
  恒为 `null`。
- **文案现在是错的**：四处"up to 4 times within 14 days"对 99.8% 的帖不成立。
- owner 已批 **D + A，C 作为可选参数，B 不单独做** → 见 §八。

## 八、晚间三改：A（按可见度挑）+ C（按需刷新）+ D（文案）+ 缺陷修复

**owner 定调**：**D + A，C 作为可选参数，B 不单独做**（B = 单纯提高预算，只是打平入库量）。

### 8.1 A —— `heat_candidates()` 改按"榜上名次"挑

| | 旧 | 新 |
|---|---|---|
| 池 | 活跃 sub × 14 天 | 活跃 sub × **90 天**（= 榜的默认窗口） |
| 名次 | 无 | 每个 sub 内按 `score DESC, comments DESC, created_utc DESC` 算 `rn`，**只取 `rn <= top_k(100)`** |
| 排序 | `n ASC, refreshed_at ASC, created_utc DESC` | `n ASC, **rn ASC**, created_utc DESC` |
| 次数上限 | 一律 4 | 帖龄 ≤ `recent_days(14)` → 4；**更老 → `old_cap(1)`** |

`rn` 排在时间之前 = **按名次横扫**：先刷完所有 sub 的 #1（215 条 ≈ 2 轮），再刷 #2 ……
**每个社区的头名帖第一小时内就被修正**。老帖只刷 1 次，因为老帖赞数已定型，但首次快照
是"幼年值"—— **一次读数就能永久修正**，而错得最离谱的恰好是榜首。

自校正：每轮按**当前** score 重算 `rn`，刷过一批后真实高分帖会浮进 `top_k`，下轮就被刷到。

实现要点：排名在**整个池内**算（不预先按刷新状态过滤），否则被刷过的帖退出候选后名次整体
前移、横扫顺序会乱。每个排序键都用 `COALESCE` 包住 —— **PG 的 `DESC` 默认 `NULLS FIRST`，
SQLite 把 NULL 当最小值**，语义相反，不兜底两边排不出一致结果。

**实测代价**（生产 1.18M 行 / 327k 行在池内）：**0.8 秒/轮**。

### 8.2 缺陷修复 —— `missing` 不再冒充"刷新读数"

新增列 `heat_ok_at`（上次**成功读数**时刻）：

| 列 | 含义 | 谁写 |
|---|---|---|
| `heat_refreshed_at` | 上次**尝试**（兼作同帖防抖） | 命中 + 缺失都写 |
| `heat_refresh_n` | 已**尝试**次数（cap 判定，防无限重试） | 命中 + 缺失都写 |
| `heat_ok_at` | 上次**真的读到**（`heat_age_h` **只认它**） | **只有命中写** |

`apply_heat_refresh()` 返回值 `int` → `dict{ok, miss, updated}`。读面新增 `heat_attempts`，
三种状态可辨：从没试过 / 试过但查不到 / 真的读到过。

### 8.3 C —— `vibe_sub_top_posts(refresh=True, refresh_max=50)`

当场重读**这次要返回的前 N 条**（N ≤ 50 = 1 个上游请求），回写后重排返回，回执多一个
`refresh{requested, candidates, refreshed_n, missing, skipped, elapsed_s}`。
近 10 分钟撞过 429 → `skipped=rate_limited` 让路，不阻塞。
刻意做小：不做无限量，那会把调度腿的活搬进请求线程、把 429 和调用方一起拖死。

### 8.4 D —— 四处文案改成实话

删掉 "recent posts are refreshed (up to 4 times within 14 days)"，换成"首次抓取快照 +
有限后台预算**按榜上名次**重读（榜头比榜尾准）+ `heat_age_h` 只认真读到的 + 要现在准就
`refresh=true`"。改动落在：`SKILL.md` / `SKILL.zh-CN.md`（各 2 处）、`docs/mcp-service-guide.md`、
`mcp_server.py` 的 `heat_note` 与两处 docstring、`post_store.py` 两处 docstring。
`publish/build_workbuddy_skill.py` 已重跑，三个分发包同步，`up to 4 times` 在 `publish/` 下零命中。

### 8.5 验证

```
py_compile 4 文件（post_store / heat_refresh / mcp_server / v3_scheduler）  → OK
tests/test_top_posts.py  → ALL OK（19 组；新增 5 组见报告 §5.5）
tests/test_doc_contract_guards.py → ALL PASS
mcp.list_tools() → 58；vibe_sub_top_posts 参数 9 个（含 refresh / refresh_max）
真实 PG 执行生成的 SQL（psql -f）→ 正常返回 5 行 post_id
```

**未部署**：等 owner 的"部署"指令。

### 8.6 部署后要验证的三件事

1. `run_log` 的 `heat_refresh` 新增 `ok=`，应满足 `ok + missing = fetched`
2. 头一两轮后 `SELECT count(*) FROM post_store WHERE heat_ok_at > 0` 应 ≥ 200
   （≈ 215 个 sub 的 #1）—— "每个社区的头名帖都修好了"的直接证据
3. `top_posts('indiehackers', 90)` 榜首赞数应从 51 涨到合理量级



## 九、A+C+D 部署（2026-10-18 21:21 CST 已上线）

**这次走 `scripts/deploy_python.py`，不再手工 scp。** 起因：下午那次（§五）手工 scp 把
Windows 工作区的 CRLF 带上了线（`mcp_server.py` 8,332 行 / `v3_scheduler.py` 1,356 行），
且新文件 `heat_refresh.py` 没登记进 `systemd-scripts.json` → 巡检 §13 报 2 个 🔴 漂移、
§15 报 1 个 🟡 反向漂移。而该脚本的 docstring 头三条注意事项正好就是「忘部署 / 带 CRLF /
忘刷清单」——工具一直在，我没用。

**部署内容**：`mcp_server.py` / `v3_scheduler.py` / `pipeline/post_store.py` /
`pipeline/heat_refresh.py` + 两个 SKILL 文档（`publish/vibedollar-skill/SKILL{,.zh-CN}.md`）。

**脚本自证（全部通过）**：

| 检查 | 结果 |
|---|---|
| LF 归一 | `mcp_server.py` 8,478 行 CRLF → 已归一并上传（v3_scheduler 1,358 行同） |
| 双端 md5 | 4 文件线上 = 仓库（`f9d945df…` / `9c2e9576…` / `adfc9f1e…` / `481a9359…`） |
| 清单刷新 | 自动生成并同步；`heat_refresh.py` 已进 `expect.files`（314 条） |
| 停机时长 | **对外 ≈0** —— 保活实例 `mcp-keepsv-1792329744` 在同端口顶上，主 unit 重启 0.2s |
| 漂移（业务机口径） | **漂移 0 / 不可执行 0 / 缺失 0** |
| 服务 | mcp-server active（PID 1478685）/ v3-backend active（PID 1478683） |

> ⚠️ 口径坑：`check_systemd_scripts.py --check` 用 `os.path.exists()` 查**本机**
> `/opt/vibedollar`，**只能在业务机上跑**。在 Windows 上跑会把 69 条全报「缺失」
> （我第一次就踩了，线上文件其实完好）。正确姿势：`ssh vibedollar 'cd /opt/vibedollar
> && venv/bin/python scripts/check_systemd_scripts.py --check'`。

**功能验证（上线后实测）**：

```
tools/list            → 58；vibe_sub_top_posts 参数 9 个（含 refresh / refresh_max）
vibe_post_body        → 存在
post_store 列         → heat_ok_at:bigint / heat_refresh_n:integer / heat_refreshed_at:bigint
run_log heat_refresh  → 21:23:06  cand=100 fetched=100 missing=0 **ok=100** removed=6 scope=215 t=4.4s
                        （21:15 那轮还是旧格式，无 ok= → 确认代码已切换）
heat_ok_at > 0        → 100 行（新列首轮已回写）
```

**A 的核心效果（这是本次改造的目的）**：

| | 旧口径（部署前 400 条） | 新口径（首轮 100 条） |
|---|---|---|
| 覆盖 sub 数 | 77 / 215 | **100 / 100 条 = 每个 sub 恰好 1 条** |
| 分数分布 | 378 / 400 是 **score=1** | **avg 672.9，max 27,293**（r/todayilearned） |
| 帖龄 | **全部 0–2 小时** | **avg 3.7 天** |

即：预算从「最新的 100 条」转到了「每个社区的榜首」。抽样：`todayilearned 27,293` /
`ADHD 3,846` / `LosAngeles 3,172` / `povertyfinance 3,148`。

**遗留（预期内，非缺陷）**：`indiehackers` 榜首（score 51）尚未被读到
（`heat_refresh_n=0`）—— 横扫是每轮 100 个 sub 各取 #1，215 个 sub 要 2–3 轮才覆盖一遍，
下一轮（约 21:53）就会轮到。这也是「部署后必看」的第 2 项指标（`heat_ok_at>0` 应陆续涨到 ≥200）。

**顺带修的本地环境问题**：`~/.ssh/config` 里有两个同名 `Host vibedollar`，第二段
（2026-09-19 加的）只写了 `ProxyJump vibedollar-ops` —— ssh 按参数取首个命中值，
`HostName` 用第一段的直连 IP、`ProxyJump` 却从第二段生效，于是主别名被强制绕运维机；
运维机 jitter 时 `ssh vibedollar` 整条挂掉，`deploy_python.py` 与巡检全部卡死
（本次部署第一次跑就因此超时）。已把第二段改成独立别名 `vibedollar-jump`，主别名保持直连；
原文件备份 `~/.ssh/config.bak-20261018`。

**回滚**：`backup/deploy_20261018_212136/`（4 文件）与 `backup/deploy_20261018_212518/`
（2 个 SKILL）内是旧版；`cp -a` 覆盖回 `/opt/vibedollar/...` 后重启 mcp-server / v3-backend。
`heat_ok_at` 列可留（对旧代码无影响）。
