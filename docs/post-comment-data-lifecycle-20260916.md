# 帖/评论数据生命周期：入池 → 搜索 → 领取 → 评分（2026-09-16）

> **目的**：把"帖与评论怎么流转"和"数据在哪一步被**拉取/保存/备份/清理**"对齐成一张图。
> **本文只梳理与记录，不改任何代码。** 所有数字为 2026-09-16 实测。
>
> 一句话总纲：**语料（post_store/comment_store）是唯一"从外部拉进来的"数据；
> 其余所有表都是它派生出来的** —— 所以"可重拉"只适用于语料层，别的一旦丢了就是真丢。

---

## 0. 一页矩阵

| 阶段 | 触发者 | 帖/评论承担什么 | 写入 | 读出 |
|---|---|---|---|---|
| **0 拉取**（前置） | v3-backend 调度 + 接力看守 | 原始语料 | `post_store` / `comment_store` | 上游 ArcticShift |
| **① 入池** | 词驱动 / 帖驱动匹配 | 语料 → 候选 | `lead_pool(status='new')` + `scored_posts` + `pd_cursor` | 语料 + `product_keywords` |
| **② 搜索** | 消费方（agent/app）经 MCP | 候选被检索/展示 | 词表/供需/订阅配置（`product_keywords` / `product_subs.sd_json` / `product_sub_list`）+ 活跃信号 | `lead_pool` / `sub_catalog` / 词表 |
| **③ 领取** | `vibe_leads` | 候选 → 已领 + **计费** | `lead_pool(status='sent')` + **`usage_log`** + `credit_logs` + 钱包 | `lead_pool` |
| **④ 评分** | `vibe_submit_score` | 判定 → 交付/拒绝 + 反馈 | `lead_pool(delivered/rejected)` + **`delivered_log`** + `scoring_feedback` | `lead_pool` + 语料（取正文） |

关键点：**服务端零 LLM**（2026-09-05 P3 定稿）—— 供需、词表、扩词、评分全部由消费方自己的 LLM 驱动，
服务端只做"采集 + FTS 匹配 + SQL 状态迁移"。

---

## 1. 阶段 0：语料怎么进来（拉取 + 保存）

已知四条腿（详见 `docs/core/04`；本次不重复其参数）：

| 腿 | 干什么 |
|---|---|
| tick 增量（`sub_pull`） | 按 tier 间隔（hot ≤1h / warm ≤6h / tail ≤24h）保活增量 |
| P1 浅池（接力阶段4） | `--tier hot`，帽 = `min(posts_90d, 分档帽 300/800/1500)` |
| P2 深池（阶段5） | `--tier hot --both`（帖与 P1 **同一套分档帽**；评论同帽；deep 评论走 depth 40 页）。~~`--cap-hot 3000`~~ 2026-09-16 已删 |
| **评论 tick 增量（P1-1，2026-09-17 新增）** | 与帖**同轮接续**：窗口按 tier（deep 90 / 非 deep 30 天），水位 = 该 sub MAX(fetched_at)，同 sub ≥30 分钟一次、单轮 ≤12 个 |
| 评论锚点刷新（tick 内） | 锚点 = 清单 ∪ 池，窗口 7 天，帽 **300**（P2-1 计划退役，先观察 1–2 周） |

**保存规则**：
- 帖正文截断 **40,000** 字符（Reddit selftext 官方上限）；upsert 幂等（`post_id` / `comment_id` 主键）；
- `sub` 字段的**大小写不由我们决定**（取上游回包的 `subreddit`，实测线上 52% 行 `sub <> lower(sub)`）；
- **候选（`status='new'`）不存正文**（2026-09-11 C5 定调：占 94% 行数 / 302 MB 且可从池重建）
  → 实测 `new` 86,412 行里 **带正文的 0 行** ✓，正文在**领取时**才从语料附着一次。

### 1.1 术语澄清：C2「体检」= **体量试拉**，不是健康检查（2026-09-16 owner 追问）

`sub_catalog.posts_90d` 是 P1 分档帽、缺口计算、cap 300 计划的**唯一量纲依据**，
而它来自「C2 体检」。代码里这一步只做三件事（`scripts/backfill_sub_catalog.py`）：

1. 对每个 `fetched=0 / posts_90d<0` 的目录行**发 1 次请求**
   （`fetch_subreddit_posts(sub, limit=100, days=90)`，取最近 100 帖；顺手入库由 `--posts-cap` 控制）；
2. 估算 90 天帖量（见下表）；
3. **只写 5 个字段**（2026-09-17 P0-3 起）：`fetched=1`、`posts_90d=<估值>`、`updated_at=now`
   **+ `posts_7d` / `comments_7d` / `comments_90d`（评论量纲，同一次请求零成本得出）**。

**它不检查任何健康指标** —— 不判 sub 是否活着 / 被封 / 违规 / 内容质量 / 上游是否正常。
订阅数与总帖数 `subscribers` / `num_posts` 是 **C6 枚举**（`subreddits/search`）写的，
`topic_kw` / `topic_score` 是 `--reannotate` 本地标注写的 —— **都不是体检写的**。

**它估的到底是什么**（`estimate_90d`）：

| 情况 | 取值 |
|---|---|
| 返回**不足 100 条** | 窗口内已取全 → **用真实条数**（准确） |
| 返回**满 100 条** | 用这 100 条的**时间跨度线性外推**：`est = n × 90 / span_days`（`span_days` 下限 0.5 天） |
| 兜底 | `max(est, n)` —— 取值**永远不低于"窗口内实际看到的条数"** |

⚠️ **外推上限 = 100 × 90 / 0.5 = 18,000**。实测 `posts_90d` 的**最大值就是 18,000**，
且 top 值（`dating` / `NoStupidQuestions` / `tipofmytongue` / `BreakUps` …）
**全是 18,000** —— 那不是"90 天 1.8 万帖"，那是**公式的天花板**：100 帖挤在 ≤12 小时内 → 外推 180 倍。
**爆发型 sub 会被成倍高估**，而这正是 P1 `待补 sub=0` 结构上不可达的根因。

**覆盖现状**（实测）：141,250 行 = 体检过 **49,771**（其中 `posts_90d>0` **34,974**、量出 0 的 14,797）
+ **未体检 91,479**（`posts_90d = -1`）。

> 结论：文档里凡是写「体检」的地方，读作**"量体 / 体量试拉"**；它产出的是**上偏的估算值**，不是测量值。

---

## 2. 阶段 ① 入池：语料 → 候选

**两个入口**（都写 `lead_pool`）：
- `product_match.py`（**词驱动**）：帖 `:392` / 评论 `:514` —— 按订阅词表在 FTS 上匹配；
- `post_driven_match.py`（**帖驱动回填**）：`:117` —— 补词驱动漏掉的候选（Plan C：打分主路径优先）。

**写入特征**：`status='new'`、`score=0`、`body=''`、评论候选写 `comment_id`；
唯一键 **`(sub_id, url_hash)`**（`url_hash` = 32 位 md5，替掉原先的 url 全文索引）。

**两个配套表**：
- `scored_posts`（373,504 行 / 58 MB）= **去重账本**：同一帖不重复评分；
- `pd_cursor`（57 行）= **水位**：评论匹配 `comment_since:<product_id>:<sub_id>`、帖驱动 `last_pid`。

**清理规则**（`word_optimizer` 每日跑，常量在 `:322-340`）：
| 规则 | 值 |
|---|---|
| `new` 超 **30 天**未领 → 删（每轮 ≤ 20,000） | `NEW_RETENTION_DAYS=30` / `STALE_NEW_PER_RUN=20000` |
| 单订阅 `new` 上限 **5,000**（超出按 score DESC 留头部，每轮 ≤5,000） | `SUB_CAND_CAP=5000` / `CAND_CAP_PER_RUN=5000` |

---

## 3. 阶段 ② 搜索：消费方检索

服务端对外 **37 个 `@mcp.tool`**，按用途分四组：

- **目录面**：`vibe_sub_search`（全量目录按名/简介检索+分页）、`vibe_sub_catalog`；
- **订阅面**：`vibe_subscribe` / `vibe_list_subs` / `vibe_subs` / `vibe_unsubscribe` /
  `vibe_sub_health` / `vibe_supply_status` / `vibe_sub_list_update`；
- **词表面**：`vibe_keywords` / `vibe_keyword_add(_batch)` / `vibe_keyword_remove` /
  `vibe_kw_history` / `vibe_opt_log` / `vibe_sd_update`；
- **触达助手**：`vibe_sub_safety` / `vibe_outreach_advice` / `vibe_outreach_sent` / `vibe_outreach_profile`；
- **账务面**：`vibe_register` / `vibe_verify` / `vibe_balance` / `vibe_recover_key` / `vibe_recover_verify` /
  `vibe_set_currency` / `vibe_set_notify`。

**这一阶段不碰候选**（不写 `lead_pool`），但**不是纯读**：
- 词表类 → 写 `product_keywords`（`vibe_keyword_add(_batch)` / `vibe_keyword_remove`）；
- 供需类 → 写 `product_subs.sd_json`（`vibe_sd_update`）；
- 订阅类 → 写 `product_subs` / `product_sub_list`（`vibe_subscribe` / `vibe_unsubscribe`）；
- 账务类 → 写 `api_keys` / `credit_logs`。

这些是**消费方驱动的配置写入**，构成下一轮匹配的输入。
真正的"搜索"（语料 → 候选）发生在阶段 ① 的 FTS 匹配（服务端内），
消费方在阶段 ② 看到的是**已匹配好的候选**。

---

## 4. 阶段 ③ 领取：首领即计费

**入口**：`vibe_leads(subscription_id, limit=20, source='agent'|'web', peek=False)`

- **可领谓词**：`status='new'` **或**（`sent` 且 `claimed_by='web'` → agent 可**领回**）；
- **写 `lead_pool`**：`status='sent'`、`sent_at`、`claimed_by`，
  并**附着正文**（`UPDATE lead_pool SET body=?` —— 按 `post_id`/`comment_id` 从语料取一次，此后永久保留）；
- **计费**（**首领即计费**：只在 `first_claimed_at` 为空时）：
  `INSERT INTO usage_log (api_key, tool='vibe_leads', cost_usd, ts, leads_used)`（全库唯一的 `usage_log` 写入点）
  + 超额写 `credit_logs` + 扣 `api_keys.credit_cny/credit_usd`；
- **取不到正文的候选**：从未计费 → **直接 DELETE**（否则会被唯一键 `(sub_id,url_hash)` 永久作废）；
  已计费 → `status='closed'`；
- **peek=True** 纯只读（app「待评分」找回，不领新货/不计费/不改归属）。

**其它出口**：`vibe_mark_leads`（结果标记）、`vibe_delivered` / `vibe_get_delivered`（交付列表）、
`vibe_rejected(_body)`（拒绝列表）、`vibe_recover_lead`（找回）、`vibe_export_leads`（导出）。

**清理规则**：
| 规则 | 值 | 备注 |
|---|---|---|
| `sent` 超 **7 天**未评 → `expired` | `SENT_EXPIRE_DAYS=7` | **web 端领走的人工待判不过期**（owner 定调） |
| `rejected` 保留 **90 天** | `REJECTED_RETENTION_DAYS=90` | 实测 22,059 行 / 49 MB，是 `lead_pool` 里最大的一块 |
| `expired` / `closed` 保留 **90 天** | `TERMINAL_RETENTION_DAYS=90` | 2026-09-13 补的出口（原先无任何出口） |

---

## 5. 阶段 ④ 评分：回传 + 反馈闭环

**入口**：`vibe_submit_score(scores[], override=False)` —— **服务端不评分**，只受理消费方 LLM 的判定。

- `relevant` → `lead_pool.status='delivered'` + **写 `delivered_log`**（交付快照正文）
  —— 正文多源回退：`lead_pool.body` → `post_store` → `comment_store`（2026-09-15 修）；
  **计费点不在这里**（已移到领取），评分是纯反馈信号；
- `irrelevant` → `status='rejected'` + `scoring_feedback`；
  每日聚合为**词级 `avg_score` 降权信号**（`vibe_keywords` 可读）——
  **服务端不自动降权**，词是否退役由 agent 决定（`vibe_keyword_remove`）；
- `override=True`：app 端人工终裁。relevant→irrelevant 会**删掉 `delivered_log` 该行**
  （交付账/月额度是数 `delivered_log` 的，删了自动回正）；
- `outcome`（valid/invalid/contacted，2026-09-15 新增）：可并入本次调用顺手标记，等价于对 `delivered_id` 调一次 `vibe_mark_leads`。

---

## 6. 四动作总表（每张表：谁写 / 从哪来 / 保留 / 备份分层）

| 表 | 谁写 | 来源 | 清理规则 | 备份分层 |
|---|---|---|---|---|
| `post_store` | 采集 | **上游（可重拉）** | 非 deep **30d + 上限 = 该 sub 的取货帽**（`<20k` 300 / `20k–100k` 1500 / `≥100k` 800）/ deep **90d + 上限 30000**（**上限语义**，**已实现** 2026-09-16，方案 A）；有交付保护 | 语料层 |
| `comment_store` | 采集 | **上游（可重拉）** | **30d + 上限 = 与帖同一套分档帽**（300/1500/800；按 `fetched_at`；**已实现**；**仍无交付保护** ← 待补 `comment_id` 列后对齐） | 语料层 |
| `lead_pool` | 匹配 / 领取 / 评分 | 从语料**派生** | new 30d；sent 7d→expired（web 不过期）；rejected/expired/closed 90d；单订阅 new ≤5000 | 不可再生 |
| `scored_posts` | 匹配 | 派生（去重账本） | **刻意无 TTL** | 不可再生 |
| `pd_cursor` | 匹配 | 水位 | 无 | 不可再生 |
| `delivered_log` | 评分 | **交付快照（不可再生）** | 无（改判时删行） | 不可再生 |
| `usage_log` | 领取 | **计费原始记录** | 无 | 不可再生 |
| `scoring_feedback` | 评分 | 反馈信号 | 无 | 不可再生 |
| `credit_logs` / `api_keys` / `product_subs` / `product_sub_list` | 业务 | 不可再生 | 无 | 不可再生 |
| `product_keywords` / `sub_feedback` | 消费方 + 反馈聚合 | 词表/信号 | 无 | 不可再生 |
| `sub_catalog` | C6 枚举 / C2 量体（旧称"体检"，**不是健康检查**，见 §1.1） | 上游目录（**但 `rules_json` 不可再生**） | 无 | 不可再生 |
| `sub_monitor` / `sub_pull_state` / `sub_reserve` | 调度 | 状态 | retire 时删 `sub_pull_state` | 不可再生 |
| `source_health` | 采集健康 | 派生 | **7 天**（2026-09-17 owner 确认；分批 2 万×60） | 不可再生 |
| `run_log` | 各处 | 派生 | 明细 **7 天** / 汇总 **30 天** | 不可再生 |

> 语料层与不可再生层的**体积比 ≈ 92% : 8%**，备份分层方案见
> `docs/full-catalog-comment-pull-cap300-20260916.md` §7。

---

## 7. 现状规模（实测 2026-09-16）

**语料**：`post_store` 6,440,188 行 / 8,606 MB · `comment_store` 364,740 行 / 354 MB

**`lead_pool` 状态机**（112,047 行 / 181 MB）：

| status | 行数 | 体积 | 含义 |
|---|---|---|---|
| `new` | 86,412 | 36 MB | 已匹配未领（**0 行带正文** ✓） |
| `rejected` | 22,059 | 49 MB | 判为不相关（留 90 天） |
| `delivered` | 3,150 | 6.6 MB | 判为相关（= 交付） |
| `expired` | 226 | 545 kB | 领了 7 天没判 |
| `sent` | 200 | 572 kB | 已领未判 |
| （`claimed_by`） | agent 6,138 / web 8 / 空 105,901 | | |

**其它阶段表**：`scored_posts` 373,504 / 58 MB · `scoring_feedback` 25,268 / 27 MB ·
`delivered_log` **868** / 2.3 MB · `usage_log` **963** / 160 kB（vibe_leads 633 + 旧工具 330）·
`source_health` 997,929 / 99 MB · `run_log` 123,681 / 55 MB · `sub_catalog` 141,250 / 226 MB ·
`pd_cursor` 57 · `credit_logs` 7

---

## 8. 本次梳理发现的缺口（**只记录，不修**）

1. **`delivered_log` 有 404/868 行没有正文**（46%）—— 交付快照不全（与 2026-09-15 那次修复同源，仍有残留）；
2. **`delivered_log.outcome` 862/868 为空**（99.3%）—— 结果标记几乎没人回传，
   词级 valid/invalid/contacted 面板基本是零。**这正是 2026-09-15 把 `outcome` 并入
   `vibe_submit_score` 的动机，但实测仍未改善**（说明问题在消费方是否回传，不在接口形态）；
3. `lead_pool` 里 `rejected` 22,059 行 / 49 MB 是最大一块（留 90 天）——
   它同时是**词降权信号的原料**，不该缩短，但值得知道它占了 27% 的体积；
4. ~~`source_health` 997,929 行 / 99 MB（30 天保留已在跑，可评估收到 7 天）~~
   → ✅ **2026-09-17 已收到 7 天**：实测 1,000,796 → **81,651 行**（删 919,143 行 / 21s），
   每日 dump 里少背 ~99 MB；
5. 评论语料**只增不减**（拉 300 / 存 3000 的不对称，见 cap300 文档 §4.4）；
6. ~~语料层目前**每日全备**（计划改双周，见 cap300 文档 §7）~~ → ✅ **2026-09-17 已落地**
   （元数据每日 7 份 + 语料每周 2 份，见 cap300 文档 §7）；
7. **`posts_90d` 分不出"真值"与"外推值"**：`estimate_90d` 返回的 `truncated` 标志
   只用在 stdout 打印（`backfill_sub_catalog.py:220`），**没有落库** →
   目录里无法区分"窗口内取全（准确）"与"单页截断 + 外推（上偏）"。
   而 **cap 300 的计划、P1 的缺口、分档帽全建立在这个数上**（见 §1.1）；
8. **80 行 `subscribers = 0` 却有正 `posts_90d`** —— 枚举与体检两个来源拼在同一行，
   从未交叉校验；
9. ~~**评论没有供给量纲**~~ ✅ **已修（P0-3 + P1-2，2026-09-17）**：目录里原有 `posts_90d`、
   **没有 `comments_90d`**，而 `--comment-cap` 是**平铺目标** → 实测 **50.7%** 的已入库 sub 的
   90 天评论量达不到 300（中位数 289；`comment_store` 现有 448 个 sub 里 265 个 < 300、中位数仅 38）
   → 对这批 sub，评论帽**每个 pass 白跑 1 页、入库 0 条**。修法（零额外请求：体检那 1 次请求里
   每帖都带 `num_comments`）见 cap300 文档 **§3.1**。
   **现状**：P0-3 已把四个量纲写进目录（`posts_7d/90d`、`comments_7d/90d`），P1-2 已把评论目标
   改成 `min(comments_90d, 分档帽)` —— **剩下的只是量纲铺满**（C2 一轮 ≈ 12 万 sub / 4–5 天）。

---

## 9. 复现命令（全部只读）

```bash
cd /opt/vibedollar && set -a && . ./.env && set +a
export VIBEDOLLAR_DB_MODE=postgres

# 状态机分布
sudo -u postgres psql -d vibedollar -tAc "
  SELECT status, count(*) FROM lead_pool GROUP BY 1 ORDER BY 2 DESC"

# 各阶段表规模
sudo -u postgres psql -d vibedollar -tAc "
  SELECT relname, n_live_tup, pg_size_pretty(pg_total_relation_size(relid))
  FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC LIMIT 20"

# 交付快照缺口 / 结果标记缺口
sudo -u postgres psql -d vibedollar -tAc "
  SELECT count(*) FILTER (WHERE COALESCE(body,'')='') AS 缺正文,
         count(*) FILTER (WHERE COALESCE(outcome,'')='') AS 缺结果标记,
         count(*) FROM delivered_log"
```
