# sub 清单补 rules / submit_text 方案（2026-09-14）

> **owner（问题一）**：*"全量的 sub 清单中好像没有 rules，你看看拉取 sub 清单的时候有没有返回 rules"*
> **结论**：**接口返了，是我们拉清单时没取**（不是接口限制）。→ §1–§12（补数方案）
>
> **owner（问题二）**：*"触达的分析和建议里边好像没有分析 sub 的 rules"*
> **结论**：**成立，且是两件事** —— 规则既没进判定/任务书/界面，现有数据里还混着"简介冒充规则"。
> → **§13（消费侧：规则信号分析设计）**
>
> 全文**只出方案，未改任何代码**（owner 2026-09-14："先不动代码，只出一份补数方案给我看" /
> "先只补设计文档，代码先不动"）。

---

## 0. 一句话

`/api/subreddits/search` 在**全量枚举形态**下就返回 `submit_text`（实测 `limit=100` 时**非空 69/100**）
和 `description`（**非空 98/100**），字段**没有被裁剪**；但 `scripts/sub_catalog.py` 的字段映射只取了
9 个字段、`sub_catalog` 表也没有对应列 —— 所以 70,561 行目录里 rules 一个都没有。

## 1. 证据（线上实测原始返回字段，非推断）

| 探测 | 结果 |
|---|---|
| **A 全量枚举形态** `?min_subscribers=50000&limit=100&sort_type=created_utc&sort=asc` | `submit_text` 非空 **69/100**；`description` 非空 **98/100** |
| 同上 `limit=200` | `submit_text` 非空 **134/200**（≈67%，与 100 档一致） |
| 同上 `limit=50 / 20 / 5` | 35/50、12/20、3/5 —— **非空率稳定在 ~66–70%** |
| 游标翻页 `after=<末行 created_utc>` | 正常（第 2 页 50 行，`submit_text` 非空 34） |
| **C 单 sub 形态** `?subreddit=3dprinting&limit=1`（P1 `sub_safety` 用的） | 拿到 **924 字真规则**：`#RULES * Posts must be 3D Printing Related …` |
| **D 同一 sub 两种形态对比**（reddit.com） | **返回字段集合完全一致** → 枚举形态**没有**把 rules 类字段裁掉 |
| `limit=100` + `min_subscribers=10000` 曾返回 422 | 复测 `min=1000&limit=100` 正常 → **偶发**，非参数限制（枚举器已有 3 次退避） |

**库里现状**：

| 表 | 行数 | 有 rules 类数据 | 说明 |
|---|---|---|---|
| `sub_catalog` | **70,561** | **0** | 有简介 61,418（87%）、订阅数>0 70,373；**表里没有 rules/submit_text 列** |
| `sub_safety` | 184 | `rules_text` 131 / `sr_submit_text` 69 | P1 只为**抽样锚点**逐个拉的 |
| （锚点总数） | 234 | — | `sub_pull_state` 行数 |

## 2. 为什么清单里没有（代码事实）

| 位置 | 现状 |
|---|---|
| `scripts/sub_catalog.py:272-292` | 只映射 `display_name / subscribers / active_users / num_posts / public_description / created_utc / over18 / topic_kw / topic_score` —— **`submit_text` 根本没读** |
| `vibedollar_v2/pipeline/post_store.py:225-239` | `sub_catalog` DDL **没有** rules/submit_text/description 列 |
| 结论 | 是**我们的取数选择**，不是接口不给 |

## 3. 顺带白拿的字段（同一响应，零额外请求）

| 字段 | 非空率（枚举形态实测） | 价值 | 现状 |
|---|---|---|---|
| `submit_text` | **~69%** | 版主自写的**发帖须知**（常常直接就是规则列） | 只有 131 个锚点有 |
| `description` | **~98%** | 侧栏全文（常含规则/资源清单，实测最长 5,290 字） | 完全没有 |
| `restrict_commenting` / `link_flair_enabled` | 字段恒在 | P1 的**两个门槛**（能不能说上话） | 只有抽样过的 sub 有 |
| `submit_text_html` / `lang` / `wiki_enabled` / `subreddit_type` / `advertiser_category` | — | 备用（本次不建议入库） | — |

## 4. 补了能做什么

1. **触达前看规则**：现在只有抽样过的 184 个 sub 有规则文本；补完全量后任意 sub 都能看（尤其 `vibe_club_list` / 订阅匹配出来的新 sub）。
2. **门槛全量化**：`link_flair_enabled`（实测 67/100 的 sub 发帖需选 flair）不必等抽样，目录里就有；`restrict_commenting` 同理。
3. **按规则文本检索**（可选后续）：例如"哪些 sub 明确禁止自我推广 / 要求 ≥10% 非自宣内容"—— 这是**产品级筛选维度**，现在完全没有。

## 5. 三条路线与成本（含一个反直觉结论）

| 路线 | 请求数 | 时间（interval） | 覆盖 | 写入量 |
|---|---|---|---|---|
| **A 全量重扫**（`--scan --after 0`，含所有已入库 sub） | **706**（= 目录 70,561 ÷ 100/页） | **~50–60 min**（4s/页） | **70,561 行** | ~48k 行填上 `submit_text`、~69k 行填上 `description` |
| **B 定向补**（锚点 ∪ 线索 ∪ 评论库 = **1,159** 个 sub，1 请求/个） | **1,159** | ~30–77 min（1.5–4s/个） | 1,159 行 | 小 |
| **B′ 极简定向**（只 `delivered_log` 触达过的 **96** 个 sub） | **96** | **~2–3 min** | 96 行 | 极小 |

> **反直觉（重要）**：**A 的请求数比 B 更少**（706 < 1,159）—— 因为枚举一次拿 100 行且字段全给。
> 也就是说"全量补"**不是更贵**，而是**更便宜且覆盖 60 倍**。B 的价值只在于"**几分钟内先拿到产品最需要的那一小撮**"。

**推荐次序：B′（96 个，2–3 分钟，立刻可用） → A（706 个，夜间跑一次，把目录资产补齐）。**

#### 5.1 ⚠️ 实测更正（2026-09-14 20:33）：A 走不通，接口有**深翻页上限**

第一次按 A 全量重扫（`--after 0`，单游标走 `created_utc`）**在第 ~75 页就返回空**（约 7,500 行，
游标才到 2009-08；`r/fashionreps`/`r/ClaudeAI` 等仍是空的 → 抽检如实暴露）。即
**同一条查询（`min_subscribers=50`）深度翻页有硬上限**，`after` 单游标无法走完 7 万行。

**正确做法 = 按订阅数分带枚举**（每带各自从 `created_utc` 走一遍，互不触顶）：
`50–100 / 100–500 / 500–5k / 5k–10k / 10k–50k / 50k–100k / 100k–1M / 1M+`。
这也解释了目录当初是怎么建起来的（C6 接力用的是 **500–5,000 区间**枚举 + 独立游标
`_sub_catalog_c6.cursor`，而不是一条 `after` 走到底）。

**影响**：① 已落库的 ~7,500 行（`submit_text` 1,980 条）是**真实有效的**，不用回退；
② 剩余行要按分带重跑；③ 分析器已改成增量（`rules_fetched_at > rules_analyzed_at` 会重分析），
分带落文本后**无需额外操作**即可自动覆盖。

**⚠️⚠️ 机制再更正（2026-09-15 17:3x，业务机实测）——上面这条"接口有深翻页硬上限"的`**归因是错的**`：**

- 上游返回的**不是"空结果"**，而是 HTTP **422**，报文为
  `{"data":null,"error":"Timeout. Maybe slow down a bit"}` —— 即**上游查询超时，伪装成 422**。
  `sub_catalog.py` 的 `_get()` 把它当"临时错误"退避重试 3 次（20/40/60s），**重试耗尽后 `break` 停批** ——
  于是**看起来像**"翻到硬上限就返回空"。两者现象一致，归因完全不同。
- 真正的触发条件是 **"深游标 + 大页"**，而不是"页数深"。同参数只改一处，业务机直连实测：

  | 请求 | 结果 |
  |---|---|
  | `after=1512266899&limit=100`（当时默认 `page_limit=100`） | **422 Timeout** |
  | 同一游标但 `limit=20` | **200 ✓** |
  | 不带 `after`（浅游标） | 200 ✓ |

- **因此 §5.2 修复设计表第 2/3 条（分带轮转）不是唯一解法，也不是第一解法**：
  分带解决的是"**该扫哪一带**"——那是 §5.2 的**另一个洞**（`--after-latest` 结构上补不了老 sub，那条**仍然成立**）；
  它**不解决"某一带的某一页永远超时"**。正确次序：**先修页大小/降级重试 → 用当前游标原地重测 → 再判断分带是否必需**。
- 两个"帮凶"（都曾把我带偏）：
  ① 停批日志里那条 URL 被 `url[:90]` **截断**，恰好停在 `&limit=100`，看着像"少了 sort_type/sort 参数"——实际发送的是完整 URL；
  ② `"页 N: 限流/空 — sleep 重试"` 的措辞把**超时**和**空结果**混为一谈。
  → 修复时**必须把 422 的上游报文打进日志**，让"超时"和"真的没有更多"可分。

#### 5.2 ⚠️ 机制级发现：「新 sub 入清单」有洞（owner 2026-09-14 追问后实测）

owner 问：*"之前的 sub 清单不是全量吗？为什么按分带跑又有新增？"* —— **是机制漏的，不是多扫**。

**判据（线上实测，2026-09-14 19:18）**：

| 判据 | 数值 |
|---|---|
| 分带扫描新增行数（`listed_at = 2026-09-14`） | **24,689** |
| 其中 `created_utc >` 老 `MAX(created_utc)`（增量本该覆盖） | **0** |
| 其中 `created_utc <=` 老 `MAX`（增量**永远**扫不到） | **24,689 = 100%** |
| 老 `MAX(created_utc)` | `1784726405` = **2026-07-22** |
| 新增行订阅数带分布 | 带1(50–100) **22,922** / 带2(100–500) **1,767** |
| 分带游标 | `_sub_catalog_c6.cursor = 1512266899`(**2017-12-03**)；50–100 带 = `1501554086`(**2017-08-01**) |

**结论：清单的两条腿都断了**

1. **增量腿（月度 cron `--after-latest`）结构上补不了**：它 = `SELECT MAX(created_utc)` 起扫，
   **只认"比现有最新 sub 更新"的**；而门槛 09-13 从 5000 降到 50 后冒出的那批（24,689 行
   **全部**属于此类）是"**早就存在、只是此前不达标**"，其 `created_utc` 远早于老 MAX
   → **增量 cron 一辈子也扫不到**。
2. **全量腿（C6 分带枚举）没走完**：游标卡在 2017-12（50–100 带卡在 2017-08）→
   低订阅带**从来就是空白**；而且**游标卡死没有任何地方会告警**（这才是根因）。

**修复设计（owner 2026-09-14 同意）**

| # | 事项 | 做法 |
|---|---|---|
| 1 | **两条腿分工写清** | 增量 = 只捕"新建 sub"；**补覆盖必须由分带轮转负责**。文档 + 月度 cron 注释都要写明 **`--after-latest` ≠ 补覆盖** |<br>**✅ 2026-09-15 已实施**：月度 cron 的注释里已写明（业务机 crontab，带备份）；本文件 §5.2 与 `docs/handoff-20260915-rev2-delta.md` 亦已写明。一句话：**增量腿只捕"新建"，补覆盖只能靠分带轮转**，两者不可互替。
| 2 | **分带状态表** | `sub_catalog_band_state(band, cursor, last_full_pass_at, done_at, requests_used)`；带清单 `50-100 / 100-500 / 500-5k / 5k-10k / 10k-50k / 50k-100k / 100k-1M / 1M+` |<br>**✅ 2026-09-15 已实施**（提交 `52e90af`）：实际列 = `band / min_subs / max_subs / cursor / processed_total / last_progress_at / last_pass_done_at / last_pass_rows / passes / updated_at` —— 比原设计多 `min_subs/max_subs`（驱动扫描区间）与 `last_progress_at`（**告警判据**），并按 owner 提醒**不用布尔 done**。
| 3 | **接力按带轮转** | 每带独立游标；**走完一轮即写 `done_at`**，接力按带轮转推进（如每周一个带），保证"门槛放宽/历史遗漏"有机制兜住 |<br>**✅ 2026-09-15 已实施**：策略定死 = 接力 C6 每次认领 **1 带**，顺序 = `last_progress_at` 最旧优先（NULL 视为最旧 → **没碰过的带先跑**）；**撞 422/没走完不算完成**（cursor 已持久化，下轮续跑，不饿死其它带）；接力退出条件 = 各带 `last_progress_at` 都在 6h 内。

> **（2026-09-15 更正）第 2/3 条"仍要做"，但它们不是 C6 走不完的原因。** 见 §5.1 末尾实测：
> C6 卡在 2017-12 是"**深游标 + 大页 → 上游超时（伪装 422）→ 重试耗尽停批**"造成的，与"带"无关。
> 两者是**互补**关系，不是二选一：
> - **页大小/降级重试修复 = 让每一带真能走完**（先做，且必须先把 422 报文打进日志）；
> - **分带轮转 = 保证每一带都会被轮到**（补 `--after-latest` 结构上覆盖不到的老 sub）。
> 只做分带、不修页大小 → 只是**从"卡在一个游标"变成"卡在每一带各自的深游标"**。

> **（2026-09-15 设计提醒，避免第 2/3 条变成"又一个没人看的表"）**
> 1. **建表容易，轮转策略难**：动手前必须先定死 —— **一天/一周推几带、谁推、撞 422 时这一带算不算"没走完"**。
>    否则状态表只是**记录**，不会自动推进任何东西。
> 2. **`done_at` 的语义要写死，而且别用布尔**：是"游标走到该带末端"还是"该带本轮无新增"？
>    实测吞吐受上游限制（深游标小页也只有 **+4 行 / 5 分钟**），**"走完"很可能长期达不到**
>    → 布尔 `done` 会永远 `NULL`，然后被巡检当成故障。建议记
>    **"本轮处理数 + 上次推进时间"**（推进即更新），而不是"是否完成"。
| 4 | **可观测** | 巡检加一条：某带 `done_at` 超 N 天未更新 → 🟡（这次卡死 2017-12 无人发现，就是缺这条）<br>**✅ 2026-09-15 已实施「游标停滞」版**（`ops_check.py` 第 14 段，提交 `418c2d7`）：有 `sub_catalog --scan` 在跑但游标 3h 未推进 → 🟡；无进程且 7 天未推进 → 🟡。**按带版**（`done_at` 逐带）待第 2 条建表后再补 —— 但"冻结无人知"这个最贵的洞已经堵上。 |
| 5 | **配套代码修复（已上线）** | `catalog_register_used` 的源集/守卫改为与唯一索引**逐字同一套归一化**（`lower(btrim(regexp_replace(..,'^/?r/','','i')))`）—— 否则源里 `r/SaaS` 会绕过 `NOT EXISTS`、再撞 `uq_sub_catalog_norm`，**整条 INSERT 失败**（提交 `40cdcc2`） |

**顺带完成的卫生项**：`sub_catalog` 归一化重复行合并（**33 组 → 删 33 行**，其中 18 组把
`fetched`/`posts_90d`/规则文本搬迁给保留行；备份 `backup/sub_catalog_dups_20260914_191853.csv`
66 行 / md5 `7a9bb371ed8ca150c2ecaa327082067b`），并建唯一索引
`uq_sub_catalog_norm` 堵死复发；去重后剩余重复组 = **0**，总行数 95,250 → **95,217**。

> 本节结论同时应回写进 `docs/sub-catalog-capacity-pull-plan-20260911.md`（C6 机制归属那份文档）。

#### 5.3 ⚠️ 增量更新纪律（owner 2026-09-14 定："以后 sub 清单的增量更新记得要全字段更新，不要把 rules 漏了"）

**背景**：`sub_catalog` 的字段来自**两个不同的端点**，任何"只跑一个"的增量都会漏字段：

| 字段组 | 来源 | 单次成本 |
|---|---|---|
| `display_name`/`subscribers`/`active_users`/`num_posts`/`public_description`/`description`/`submit_text`/`restrict_commenting`/`link_flair_enabled` | `/api/subreddits/search`（枚举，`scripts/sub_catalog.py --scan`） | 100 行/请求 |
| **`rules_json`（规则数组原文）** | **`/api/subreddits/rules?subreddits=a,b,c`**（`scripts/fetch_sub_rules.py`） | **500+ 个 sub/请求**（1000 个会 414，按 URL 长度切批） |

**纪律（写进代码注释 + 本文档，今后不得违反）**：**任何增量更新目录的动作都必须同时跑两件事** ——
1. `python scripts/sub_catalog.py --scan --min 50 --after-latest`（枚举 + 文本/门槛字段）
2. `python scripts/fetch_sub_rules.py --scope all`（补 `rules_json`）

**为什么必须显式写**：2026-09-14 我第一版只跑枚举，结果 r/SaaS 这种 `submit_text` 为空的 sub
**规则全空**（owner 贴出它真实有 11 条规则才发现）；覆盖率天花板被卡在 submit_text 的 ~64%，
而 rules 端点是**权威结构化来源**（8,505 条规则 / 3 个请求拿到 1,008 个 sub）。

**可续跑判据（天然幂等）**：
- `rules_json IS NULL` → 从未拉过（新 sub 的正常状态）
- `rules_fetched_at < ` 本次枚举时间 → 已过期（枚举刷新了文本但 rules 还是旧的）

**同步要求**：分带轮转补覆盖（§5.2）同样必须带 rules；`catalog_upsert` 的 `ON CONFLICT`
**不得触碰** `rules_json`（已确认不在更新列表里 —— 这是对的，规则文本的新值覆盖策略由
`fetch_sub_rules` 单独管）。

> **归档 ≠ 实时**（实测）：Arctic 的 subreddit 元数据"只不常更新"，r/SaaS 归档里是 **7 条**、
> 而 owner 当前页面看到的是 **11 条**。所以 `rules_json` 必须带 `fetched_at`，消费侧一律标注
> "**归档快照 + 规则页链接**"，让人点开确认最新（与"原文与链接一起给"的纪律一致）。

## 6. 关键坑：月度 cron 是 `--after-latest`（不会回填存量）

现役 cron（业务机 `crontab`，第 19-20 行）：

```
10 4 1 * * cd /opt/vibedollar && timeout 5400 ./venv/bin/python scripts/sub_catalog.py \
  --scan --min 50 --after-latest >> /opt/vibedollar/logs/subcatalog.log 2>&1
```

`--after-latest` 是**从最新游标往后增量**（只拉"新建的 sub"），所以：

- ❌ **只加字段 + 等下次月度枚举 = 存量 70,561 行永远没有 rules**（upsert 根本不会碰到它们）。
- ✅ 必须**显式全量重扫一次**（`--after 0` 或新增 `--refresh-fields` 模式），之后月度增量自然维护"新增 sub"。
- 现役 cron 的 `timeout 5400`（90 min）**装得下**全量重扫（~60 min）；游标文件 `/opt/vibedollar/_sub_catalog_c6.cursor`（现为 `1512266899` = 2017-12-03）供中断续跑。

## 7. 列设计（建议，待批）

```sql
ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS submit_text  TEXT DEFAULT '';
ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS description   TEXT DEFAULT '';
ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS restrict_commenting  BOOLEAN;   -- NULL = 未知
ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS link_flair_enabled   BOOLEAN;   -- NULL = 未知
ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS rules_fetched_at     TIMESTAMPTZ;
```

| 列 | 截断 | 为什么 |
|---|---|---|
| `submit_text` | ≤ 4,000 字 | 版主自写发帖须知；P1 的 `rules_text` 也用 4,000 |
| `description` | ≤ 4,000 字 | 侧栏全文（实测最长 5,290）；**与 `submit_text` 分列存, 不合并** |
| `restrict_commenting` / `link_flair_enabled` | — | **未知写 NULL，不写 0**（0 会变成"无要求"的假事实） |
| `rules_fetched_at` | — | 取数时间（将来要做 TTL/审计时才有依据） |

**宁缺勿猜（写进实现约束）**：空就是空 —— **不拿 `description` 冒充规则**。
P1 在 `sub_safety.rules_text` 里用 `[public_description]` 前缀标明出处；目录侧**改成两列分开存**，比前缀更强
（消费方自己决定要不要退化使用）。

## 8. 改动点清单（仅列出，本次未改）

| # | 位置 | 改动 |
|---|---|---|
| 1 | `vibedollar_v2/pipeline/post_store.py`（`_pg_ensure_schema` 的 `sub_catalog` DDL + `catalog_upsert`） | 加 5 列（幂等 ADD COLUMN）；`catalog_upsert` 的列清单 + `ON CONFLICT ... DO UPDATE` 更新列表补上 |
| 2 | `scripts/sub_catalog.py:272-292` | 映射 `submit_text` / `description` / `restrict_commenting` / `link_flair_enabled`（各自截断） |
| 3 | `scripts/sub_catalog.py` CLI | 新增 `--refresh-fields`（= 全量重扫填新列，游标从 0 起、页级幂等可续） |
| 4 | `scripts/backfill_sub_catalog.py`（可选） | 若走 B′ 定向补，复用它的单 sub 拉取路径（已有 `subreddits/search?subreddit=`） |
| 5 | 消费侧（**另开工单**） | `vibe_sub_safety` 已暴露 `rules_text`；目录侧若要"按规则检索"需 FTS 索引（`sub_catalog` 目前无 FTS） |

## 9. 资源预算（实测）

```
业务机磁盘   79G 总 / 16G 已用 / 61G 可用 (21%)
sub_catalog  23 MB 总 (heap 18MB) / 70,561 行; public_description avg 120 字, max 500
新增两列估算 ~100–200 MB  → 61G 可用完全无压力
请求预算     B′ 96 / A 706 / B 1,159  (零凭据 endpoint, 无 LLM 成本)
```

## 10. 验收口径（可验证，不靠"看起来好了"）

- **行数不变**：`sub_catalog` 70,561 → 70,561（只 UPDATE，不新增）
- **`submit_text<>''` 占比落在 66–70%**（实测抽样 69/100、134/200）—— 显著低于此说明解析漏字段
- **`description<>''` 占比 ≈ 98%**
- **抽检两个已知 sub（防"看起来有数据"）**：`3Dprinting` 应有 ~924 字真规则；`ClaudeAI` 应**仍为空**（不许编）
- **幂等**：再跑一遍，各项计数不跳变
- **存量列不受影响**：`public_description<>''` 仍 = **61,418**
- **预检/后检**：`df -h /`、`pg_total_relation_size('sub_catalog')`

## 11. 风险与回滚

| 风险 | 处置 |
|---|---|
| 全量重扫写 70k 行 | 逐页小事务 + 页级幂等 upsert + 游标落盘（中断可续）；对读路径无锁影响（与首次枚举同形，已跑过） |
| 限流 429 | 沿用枚举器已有的 3 次退避（20/40/60s）；本次探测未触发；若触发则拉长 interval |
| 写错字段 | 只 **ADD COLUMN**（不重写既有数据）→ 回滚 = `DROP COLUMN` 或保留不用 |
| 把简介当规则 | 明确禁止（§7 分列 + §10 抽检） |

**不做**：不抓 Reddit 官方 `about/rules.json`（本机 IP 403，P1 已实证）；不用 `description` 冒充规则；空就是空，不编造。

## 12. 待 owner 决策

1. **是否按 §7 加列**（5 列，纯 ADD COLUMN）？
2. **走哪条次序**：推荐 **B′（96 个, 2–3 分钟）→ A（706 个, 夜间 ~60 分钟）**；也可只做 A。
3. **A 怎么触发**：手工跑一次，还是一次性 cron（避免占用月度增量的 `--after-latest` 语义）？
4. **是否要"按规则文本检索"**（需给 `sub_catalog` 加 FTS，属独立工单）？

---

## 13. 消费侧设计：触达建议里的"规则分析"（2026-09-14 owner 追问后补）

> **owner**：*"触达的分析和建议里边好像没有分析 sub 的 rules"* —— **成立，而且是两件事**：
> ① 规则**既没进判定、也没进草稿任务书、界面上也不显示**；② 现有 `rules_text` 里还混着
> **"简介冒充规则"**。本节只出设计，**未改代码**（owner："先只补设计文档，代码先不动"）。

### 13.1 现状（线上实测，`delivered_id=3459`）

| 检查点 | 实测 |
|---|---|
| `layers.L1_sub.rules_text` | **有**（r/SaaS 79 字；fashionreps **1,005 字**、pcmasterrace 988、3dprinting 924），`rules_url` 也有 |
| 判定 `reasons / blockers / unknowns` | **无一条来自规则**（只有 `c_rate_care` + `l2_unchecked`/`l4_missing`） |
| `draft_prompt` 含规则 | **False**（"规则/rules" 与 `rules_text` 片段都不出现） |
| 代码事实 | `outreach_advice.py` 中 `rules` 关键字**出现 0 次**；`build_verdict` 只看 `comment_removal_rate / restrict_commenting / link_flair_enabled / confidence` |

**具体损失举例**：`r/fashionreps` 规则明写 *"Your account MUST be over 30 days…"* ——
我们 L4 明明收着用户的账号年龄，却**从不做这个交叉**；`r/3dprinting` 有 *"Use the Stickied
Purchase Advice Thread"*；`r/askhr` 有 *"No Spam, No Links in posts"*。

### 13.2 数据质量：`rules_text` 131 条的出处拆解

| 类型 | 条数 | 说明 |
|---|---|---|
| 真 `submit_text`（发帖须知） | **69** | 可用（avg 347 字，max 1,005，min 30；**24/69 含 URL**，常指向 wiki/规则页） |
| 简介兜底 + `[public_description]` 前缀 | **43** | 标了出处，合规 |
| 简介兜底 + **无任何标记** | **19** | ⚠️ **会被当规则读** |

`r/SaaS` 属这 19 条：现场复拉 `submit_text` = **空**，而库存 `rules_text` 与
`sub_catalog.public_description` **逐字相同**（79 字），无前缀 → 消费方无法分辨。

### 13.3 覆盖缺口（"分析"必须配"补数"）

| 口径 | 有规则 |
|---|---|
| `lead_pool` 去重 sub 1,155 | **131（11%）** |
| **交付过的 sub 96** | **49（51%）** |
| 目录 `sub_catalog` 70,561 | **0**（无列，见 §1–§2） |

→ 规则分析要见效，必须联动 §5 的 **B′（先补交付过的 96 个）**。

### 13.4 信号设计（在真实语料上量的命中率，不是拍脑袋列词）

只在**69 条真 `submit_text`** 上统计（兜底行不参与设计）：

| code（建议） | 正则要点 | 真规则命中 | 动作 | 实测样例 |
|---|---|---|---|---|
| `rule_no_selfpromo` | `self[\s-]?promo` / `no promotion` / `advertis` / `spam` / `solicit` | **17/69（25%）** | `reasons` | `r/askhr`: *"No Spam, No Links in posts"* |
| `rule_flair_required` | `flair` | **12/69（17%）** | 与现有 `flair_required` 合并 | `r/instructionaldesign`: *"remember to flair your post"* |
| `rule_no_links` | `no links?` / `link posts?` / `external links?` / `referral` / `affiliate` | 6/69 | `reasons`（与 L3 `no_link` 互证） | `r/askhr` |
| `rule_no_selling` | `no selling` / `no buying` / `marketplace` / `giveaway` | 4/69 | `reasons` | `r/sales`（要求标注所售产品/目标市场） |
| `rule_acct_age` | `account (must be\|needs to be\|older)` / `\d+ days? old` / `karma` / `account age` | **3/69** | **× L4 → 可升级 blocker** | `r/weddingplanning`: *"new accounts or users with negative karma are held for mod approval"* |
| `rule_min_ratio` | `\b10\s?%` / `ten percent` / `9:1` / `self-promotion ratio` | 1/69 | `reasons` | `r/3dprinting`: *"Less than 10% Self Promotion"* |
| `rule_no_dm` | `no dms?` / `do not dm` / `direct message` / `private message` | 1/69 | `reasons` | `r/techsupport`: *"keep communication public"* |
| `rule_sticky_thread` | `stick(y\|ied)` / `megathread` / `daily thread` / `pinned` | 2/69 | `unknowns`→提示 | `r/skiing`: *"Make sure there isn't a megathread for your topic"* |
| `rule_nsfw_18` | `\b18\+` / `nsfw` / `over 18` | 3/69 | `reasons` | `r/pcmasterrace` |
| `rule_points_to_wiki` | `wiki` / `/about/rules` / `guidelines` | **39/69（57%）** | **只给链接**（文本本身不是规则，是"去看规则"的指引） | `r/flutterdev`: *"see the submission rules in the sidebar"* |
| `english_only` | — | **0/69** | **不做**（无命中，别加噪声） | — |

**组合覆盖**（决定了"信号能替代多少人工"）：

```
门槛类(账号/flair/比例/链接) ≥1 → 19/69 = 28%
软性(自宣/私信/售卖)      ≥1 → 18/69 = 26%
置顶帖/日常帖             ≥1 →  2/69 =  3%
```

#### 13.4.1 精度复测（2026-09-14 实现后实测，**取代**上表的探索值）

上表是**探索期**用一把更松的正则量的；`sub_rules.py` 落地后按同一语料（69 条真规则）复测，
两处数字变**更小但更准**，逐条查清了差异来源：

| 信号 | 探索值 | **实现后** | 差异来源（逐条核对） |
|---|---|---|---|
| `no_selfpromo` | 17 | **17** ✅ | — |
| `flair_required` | 12 | **12** ✅ | — |
| `points_to_wiki` | 39 | **39** ✅ | — |
| `no_links` | 6 | **6** ✅ | — |
| `no_dm` / `megathread` / `nsfw_18` / `selfpromo_ratio_pct` | 1 / 2 / 3 / 1 | **1 / 2 / 3 / 1** ✅ | — |
| `no_selling` | 4 | **1** | 丢掉的 3 条：`r/sales` *"include the product you **sell**"* = **要求披露**（不是禁令）；`r/freelancers` *"No advertising. This includes **selling** your services"* 与 `r/socialmedia` *"SPAM/Advertising/**Selling** Accounts = BAN"* 都已被 **`no_selfpromo`** 命中（不重复计） |
| `min_account_age_days` / `min_karma` | 3（一把混合正则） | **1 + 1** | 原正则把裸词 `karma` 也算命中：`r/weddingplanning` *"users with negative **karma** are held for mod approval"* = **审核策略，不是门槛**（正是单测钉住的误判）；`r/entrepreneur` *"require **10 comment karma**"* 被正确拆成 `min_karma=10`。真年龄门槛 = `r/fashionreps` *"account MUST be over **30** days"* |

**教训（已写进单测）**：探索期的"命中率"不能当实现基线 —— 它的正则更松，会把
"要求披露 / 审核策略 / 已被别的信号覆盖"都算进来。上面这张表才是**可复现的**验收口径：
`sub_rules --stats` 在线上随时能重跑出同一组数。

> **设计铁律（由上面的数字推出来）**：关键词**覆盖不了多数规则** —— 大量规则是"话题范围 / 格式 /
> 发帖模板"（如 *"Posts must be 3D Printing Related"*），信号命不中。所以：
> **信号只是提示，规则原文 + 规则页链接必须一起给**，判断权在人（agent 与人）。
> 绝不能因为"没有信号命中"就说"这个社区没限制"。

另：兜底行（简介）的信号命中率仅 **0–4/62** —— 反向证明**它不是规则**，不能参与判定。

### 13.5 进判定（`outreach_advice.build_verdict`）

- 新增 `reasons` code：`rule_no_selfpromo` / `rule_no_links` / `rule_no_selling` / `rule_min_ratio`
  / `rule_no_dm` / `rule_nsfw_18` —— 形态 `{"code": "...", "hits": ["<原文片段 ≤120 字>"]}`（**带证据**）。
- **交叉升级**：`rule_acct_age` × L4 实填值 → 若用户账号年龄 < 规则要求 → **blocker**（`acct_age_block`）；
  未填 L4 → `unknowns`（`rule_acct_age_unverifiable`），**不猜**。
- `rule_points_to_wiki` **不产生 reason**，只进 `layers.L1_sub.rules_url` 与卡片链接（避免把
  "请去看规则"误报成"限制"）。
- 沿用仓库 R14：服务端只回 **code + 参数/片段**，中文/英文由前端 `app-texts.js` 的 `out.r.*` 渲染。
  → 每个新 code 必须在 `app-texts.js` 配 zh+en，并由测试钉住（与现有 17 个 code 同一套契约）。

### 13.6 进草稿任务书（`outreach_advice.draft_prompt`）

在【线索】之后、【硬约束】之前插入一段（**仅在有命中时输出**）：

```
【该社区规则要点 —— 关键词命中, 请自行核对原文】
- 禁止自我推广/广告 (原文: "No Spam, No Links in posts")   ← 命中片段, 非改写
- 发帖需选 flair
- 规则原文/规则页: https://www.reddit.com/r/<sub>/about/rules/   （须自行点开确认）
```

硬约束增加**动态第 8 条**（现有 7 条之上）：

```
8. **不要触碰该社区明令禁止的事** —— 上面命中的禁令(如禁自宣/禁链接/禁私信)一律不要出现;
   若命中"账号年龄/karma 门槛", 先确认自己账号够格再回。
```

（L3 自检**不必改**：`no_pitch` 已覆盖"禁自宣"、`no_link` 已覆盖"禁链接"；本条的增量是
**让 agent 知道为什么**，以及让使用者看到社区特有的约束。）

### 13.7 进卡片（`site/js/app.js` 的建议区）

- 显示一行「社区规则」摘要：命中项（i18n 后的短句）+ **出处标签**：
  `必读须知(版主自写)` / `简介(非规则)` / `无公开规则`；
- 右侧给 `rules_url` 链接（**人来点**）；
- 无规则数据时显示 `未知 —— 发前请自行看规则页`（**不写"无限制"**）。

### 13.8 数据出处修复（19 条无标记兜底）

两种处置（推荐前者）：

| 方案 | 动作 |
|---|---|
| **A（推荐）** | 给 `sub_safety` 加一列 `rules_source TEXT`（`submit_text` / `public_description` / `none`），回填历史 131 条；**同时**把 19 条无前缀的兜底行补上 `[public_description]` 前缀（或直接把 `rules_text` 置空并把原文留在 `sr_submit_text`=空 + `rules_source=public_description`） |
| B | 只补前缀，不加列（出处仍只能靠字符串前缀判断，脆弱） |

> 与 §7 的"两列分开存"一致：**出处要显式成字段，不要靠前缀猜**。

### 13.9 与补数联动（§5）

1. **B′（96 个交付过的 sub，~96 请求，2–3 分钟）** → 规则覆盖率 49/96 → 接近 100%；
2. 再做规则信号分析（本文 §13.5–§13.7）；
3. **A（706 请求，夜间）** → 目录侧也有 `submit_text`，可将规则命中推广到"发现新 sub"场景。

### 13.10 验收口径（可证伪）

- **命中率复现**：在 69 条真规则上，`rule_no_selfpromo` = **17**、`rule_flair_required` = **12**、
  `rule_acct_age` = **3**、`rule_points_to_wiki` = **39**（±0；若差异大说明正则被改坏了）；
- **3 个已知 sub 的期望输出**：
  `r/3dprinting` → 命中 `rule_min_ratio` + `rule_no_selling`(memes/交易) 且给 `rules_url`；
  `r/fashionreps` → 命中 `rule_acct_age`（30 天）；
  `r/SaaS` → **`rules_source=public_description`、`rules_text` 不得作为"规则要点"输出**；
- **空就是空**：无规则数据的 sub，`reasons` 里**不得出现任何 `rule_*`**，卡片显示"未知"；
- **不编造**：命中片段必须是 `rules_text` 的**原文子串**（测试断言子串包含关系）；
- **R14**：新 code 在 `app-texts.js` zh/en 齐备（缺键即测试红）。

### 13.11 诚实边界（必须写进工具文案）

1. 这是**版主自写的发帖须知/简介**，**不是** Reddit 官方 rules 数组（本机 IP 403，P1 已实证）；
2. 关键词命中**只覆盖少数规则**（实测门槛 28% / 软性 26%）—— **没命中 ≠ 没限制**；
3. 规则会变、抓取有时间差（`rules_fetched_at` 要显示）；
4. 最终判断权在人：**发前请点开规则页**（与 §6 红线一致：不代发、逐条人工确认）。

### 13.12 待 owner 决策

1. 是否按 §13.4 的 code 清单实现（其中 `english_only` 实测 0 命中 → **建议不做**）？
2. `rule_acct_age` × L4 升级为 blocker —— 是否采用（涉及"能不能回"的硬结论）？
3. §13.8 出处修复走 A（加 `rules_source` 列）还是 B（只补前缀）？
4. 卡片上规则区的位置与文案（一行摘要 + 链接，还是折叠）？

