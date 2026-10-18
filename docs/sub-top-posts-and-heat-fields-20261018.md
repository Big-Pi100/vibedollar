# sub 热帖榜 + 帖赞数口径（2026-10-18）

> 触发：客户实测反馈两个能力边界 —— ①「vibedollar 不提供帖子的 upvote 数」
> ②「拉不到某个 sub 的热帖榜」。
> 决策：**A（补文档口径）+ C（新增 `vibe_sub_top_posts`）**；B（赞数刷新）暂不做。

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
热帖榜场景正好是老帖 → 现有数据够用，这也是先做 C 不做 B 的依据。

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

## 三、明确没做（等真实需求再排）

**B：赞数刷新** —— 定期重拉候选 post_id 的 score 回写，限 7 天内 / 每帖最多刷 N 次。
没做的理由：写放大需设计预算，而"老帖定型"已覆盖热榜场景；只有客户抱怨
"这个赞数不对/新帖偏低"时才值得做。

## 四、部署状态

**仅本地完成并验证，未部署。** 上线需：备份 → scp `mcp_server.py` / `post_store.py` →
重启 mcp-server → `tools/list` 核对 57 + 抽一个真 sub 调 `vibe_sub_top_posts`。
