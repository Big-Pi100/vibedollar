# sub 清单补 rules / submit_text 方案（2026-09-14）

> **owner**：*"全量的 sub 清单中好像没有 rules，你看看拉取 sub 清单的时候有没有返回 rules"*
> **结论**：**接口返了，是我们拉清单时没取**（不是接口限制）。
> 本文**只出方案，未改任何代码**（owner 2026-09-14："先不动代码，只出一份补数方案给我看"）。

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
