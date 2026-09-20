> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 `docs/archive/`。
> 表清单由**代码 DDL 枚举**得出（非抄旧文档）；标注同上：**【实测】**=读过码/查过库，**⚠️ 已被推翻**=旧结论作废。

# 02 · 数据模型

## 1. 定位：自建仓库 + 库内搜索

**架构定位（owner 定调）**：「外部只拉水，自建库蓄水 + 搜索」。ArcticShift 只负责**拉取**（并发 2 就 429），
**搜索/匹配/打分全部由 PostgreSQL 承担**（in-PG FTS），服务端**零 LLM**。

**服务根基 = `post_store` + `comment_store`**（owner 2026-09-13 原话：
「我们所有服务根基是 post_store 和 comment_store 的数据健康，务必确保这一点」）。`post_store` 占全库约 **82%**。

👉 **任何"省空间/清历史"的动作，先问：会不会动这两张表？**

## 2. 表清单（按域，来源：代码内 `CREATE TABLE` 实测枚举）

| 域 | 表 |
|---|---|
| **语料（根基）** | `post_store` `comment_store` `comment_fetch_log` |
| **sub 注册表** | `sub_catalog` `sub_catalog_band_state` `sub_safety` `sub_monitor` `sub_feedback` `sub_reserve` `user_sub_ban` + 退役留痕 `sub_discovery_log`（B3 发现腿 2026-09-21 已删模块，表留作历史，无代码消费者）|
| **拉取状态** | `sub_pull_state` `sub_pull_request` `pd_cursor` `source_circuit` `source_health` |
| **产品/匹配** | `products` `product_keywords` `product_sub_list` `product_subs` `lead_pool` `scored_posts` |
| **交付/计费** | `delivered_log` `mcp_usage` `credit_logs` `api_keys` `notification_log` |
| **账号/注册** | `verification_codes` `feedback_trust` `scoring_feedback` |
| **词库治理** | `kw_backup` `kw_change_log` `optimize_events` `run_log` |
| **支付/订阅** | `subscriptions`（Creem 侧）· 钱包/额度字段在主库 |
| **营销库（独立）** | `emails` `outreach_log` `outreach_queue` `bounce_suppress` `stop_contact` `inbound_mail` `articles` `crawl_daily` `metrics` `industries` `industry_keywords` `product_industries` `pipeline_leads` `startup_pipeline` `materials` `objection_kb` `decisions` `distributions` `social_accounts` `creation_params` `email_verifications` |

> ⚠️ **营销库那一组不在主库主链路上**，与 `post_store`/`comment_store` **不同域**，别混着做容量规划。

## 3. 核心表要点

### 3.1 `post_store` / `comment_store`（根基）

- `post_store`：帖子正文/作者/时间/sub/score/FTS 向量；`comment_store`：评论。
- 【实测】`comment_store` 有 `matched_at` 列（`post_store.py:334-335`，默认 `''`）。
- **正文会被清理**：交付物正文**不能**只依赖 `lead_pool.body` —— 见 §5。

### 3.2 `sub_catalog`（sub 注册表）

- 【实测】97,707 行（本会话实测；会话开始时 95,217）；`rules_json` 100%、`structured` 100%。
- **`display_name` 归一化（DQ3, 2026-09-19）**：catalog 名以 **`lead_pool.subreddit`**
  为真源（同归一化键投票），且**不应带 `r/` 前缀**。实测漂移 77 行已由
  `scripts/fix_sub_catalog_case.py` 归一（残留 0）。绝大多数查询已用归一化表达式
  （`lower(btrim(regexp_replace(display_name,'^/?r/','','i')))`），但仍有**精确匹配**
  路径（`sub_rules.py` / `post_store.py` 的 `WHERE display_name=?`）会静默丢行 ——
  所以写侧新值也要过同一归一化。（⚠️ `lead_pool.subreddit` 自身仍有 `r/xxx` 污染写法。）
- **全库门槛**（实测值）：`min_account_age_days 201` / `min_karma 324` /
  `selfpromo_ratio_pct 108` / `scope 498`；
  `min_comment_karma` 与 `negative_karma_moderated` = **0**（细则维度确定性抽不到；
  2026-09-19 复核：这三项在 **158,676 行里 0 行有值**，连同 `min_link_karma` 一起）。
  → 消费侧纪律（DQ1）：**不把它们当数值门槛宣传**，但要在响应里显式标「不可得」
  （`rules.gates_unavailable`），否则留白会被读成"没有要求"。清单单源：
  `outreach_advice.GATES_UNAVAILABLE`。
- 精提取：1,142 个"产品实际用到的 sub"由 LLM 精提取，其余为确定性口径。
- **`rules_json.structured` 的形状**（合并产物；消费者读这个）：
  `bans[] / topic_bans[] / process[] / scope{text} / gates{} / gates_stated[] / notes[] / by{} / disagreements[] / unmapped[] / proposed[] / merged_at`。
  - ⚠️ **`gates.*` 严格 int|null**；「归档说有门槛但**没给数值**」的键走 **`gates_stated[]`**
    （2026-09-15 P4-③ 从 `gates` 移出 —— 原先写字面量字符串 `"stated"`，实测 **60 个 sub**；
    混字符串会让每个消费方都得特判）。**纪律不变**：「有门槛无数字」!= 「没有门槛」→ 消费侧必须显示**未知**。
  - ⚠️ **`bans[]` 同一 code 只留一条**（2026-09-15 P4-①）：按键 `code` 收敛，
    **applies_to 更具体者优先**（`post`/`comment` > `both` > `unknown`），
    同具体度再按 policy 取最严。旧键 `(code, applies_to)` **太细** → 同一 code 会留下互相矛盾的两条
    （实测 225 个 sub 有同 code 多 applies_to，其中 **49 个策略真矛盾**；r/SaaS 的 `no_selfpromo`
    就是 `both:banned` + `post:conditional`，验收要求得出 **conditional**）。
- **`sub_rule_llm`**（LLM 精提取结果表，**非** rules_json）：8,490 行。2026-09-15 起有
  `prompt_version` / `run_id` 两列；**此前产出的行留空 = 版本未知**（不做虚假追溯）。
  提取脚本 = `scripts/llm_review_sub_rules.py`；合并脚本 = `scripts/merge_sub_rules.py`
  （两者原先都在 `_tools/` 下**未入 git**，2026-09-15 提升为 tracked）。

### 3.3 `sub_catalog_band_state`（分带轮转状态）【本会话新增】

列：`band, min_subs, max_subs, cursor, processed_total, last_progress_at, last_pass_done_at, last_pass_rows, passes, updated_at`；**8 个带**已 seed。

- **每翻一页写一次** `cursor`；整带走完写 `last_pass_done_at`。
- **切带依据是"本遍还没喂过"**（按 `last_progress_at` 最旧优先认领）；2026-09-19 起**调度与判级解耦** —— 判级 = "连续 N 遍零页推进"（列 `no_progress_passes`），不再是同一条 6h 窗（那会让判级每循环必亮一次假 🟡）。
- ⚠️ 这里取代了旧的 `_sub_catalog_c6.cursor` 时间戳语义 —— **别再按老文件的 mtime 判活**（本会话踩过，见 06/08）。

### 3.4 `lead_pool`（候选池）

- 候选条目：1 帖 = 1 条；1 评论 = 1 条（**评论作者同样算潜在客户**）。
- ⚠️ **`lead_pool.sub_id` 是 `product_subs.id`（订阅 id），不是 `sub_catalog.id`**
  （2026-09-15 实测判定：sub_id=4 在 `product_subs` 里是 "meal prep app for bodybuilders"=**产品**，
  在 `sub_catalog` 里是 "AIAgentsInAction"=**subreddit**）。取值域 **4–375 / 206 个不同值**，
  而 `sub_catalog.id` 到 **12.7 万** —— 两者数量级根本不同，别按名字想当然。
  同理 `delivered_log.sub_id` 也是订阅 id。**"按订阅"聚合候选/交付时用这个口径。**
- `body` 是**临时副本**，会随语料清理消失 → 不可作为唯一正文来源。
- 领取闸门 `PENDING_LOCK=50`：**只数 `claimed_by='agent'` 的 `sent` 行**，web-pending 不计入
  （web 侧由 `WEB_PENDING_CAP=100` 单独约束）。
- 未评分超 **7 天**的候选**自动过期释放**。

### 3.5 `delivered_log`（交付台账）

- 为补"正文随语料消失"，**新增 `body` / `post_id` 两列**；详情取正文改为**多源回退**：
  `snapshot → lead_pool → post_store`。
- ✅ **两处历史缺口已回填（2026-09-15，脚本 `scripts/repair_delivered_log_gaps.py`，已实测幂等：复跑可回填数 = 0）**：
  - `sub_id = 0`：原 **417 行（全部 2026-08 —— 列加入前的老行，非现行 bug）**
    → 已按 (api_key, url_hash) 从 `lead_pool` 回填 **154 行**，**余 263 行**（其 lead_pool 行已清理，不可恢复）。
  - `body` 空：原 **465 行（460 在 2026-08 / 5 在 2026-09）** → 已按多源回退回填 **61 行**，
    **余 404 行不可恢复** —— `post_store` 已按分档过期，这是**语料保质期的设计后果，不是 bug**。
  - **真因已修**：交付快照原先只取 `lead_pool.body`，而 `status='new'` 的候选按 C5 设计**不存正文**
    （领取时才附着）→ `lead[6]` 为空时快照**永久留空**（2026-09 实测 5 行如此，而 `post_store` 里其实有正文）。
    现改为**多源回退**（交付分支调 `metrics.delivered_body`：lead_pool → post_store → comment_store）。
- `outcome`：**历史存量 862 行仍为空**（已交付的不追溯）；但**采集侧已修** ——
  `outcome` 现可随 `vibe_submit_score` 一并提交，见 §3.6 与 `docs/core/03`。

### 3.6 `api_keys` / `mcp_usage` / `usage_log`

- 计费落在 `usage_log.leads_used`（`tool='vibe_leads'`），**首次领取**时记账。
- ⚠️ **已被推翻（2026-09-15 查库 + 读码）**：「`usage_log` 双写 → 成本虚高」是 **SQLite 时代的缺陷，不是现行状态**。
  **本节是全库唯一权威口径**；`03` §4.1 / `06` / `07` 一律引用这里，**不要再各写一套**（各写一套正是这次四处打架的成因）。
  - **现存指纹**：全库 **890 行**；「同账号同秒、一行 `leads_used=0` + 一行 `>0`」的旧双写指纹只有 **2 组**，
    都在 **2026-08-15/16**（工具是旧名 `vibe_reddit`），两组 `cost` 合计 **0.0**
    → **金额并未虚增，重复的是行**（与旧文档「`SUM(cost_usd)` 虚增 2 倍」的说法也不符）。
  - **2026-09 起为 0**：该月 **560 行全部是 `vibe_leads` 且 `leads_used>0`**；
    `leads_used=0` 的行共 **158 行，全部落在 2026-08**。
  - **读码**：现行生产代码只有 **1 处** `INSERT INTO usage_log`（`mcp_server.py:1772`，每次领取一批写一行）；
    `split_charge()` 在 `pipeline/billing.py` 是**纯函数、不写库**；
    旧的 `_charge()` / `_log_usage()` **只存在于** `docs/archive/sqlite-legacy-20260906/fix_usage_log_dupes.py`。
  - **结论：无需再修。** 若要彻底干净，只需一次性清掉 08 月那 2 组残留行（金额为 0，无对账影响）。

## 4. 三种"水位线"（别混）

| 水位 | 位置 | 语义 |
|---|---|---|
| **按 sub 的拉取水位** | `sub_pull_state.last_max_utc` | 每个 sub 各自推进。**2026-09-16 更正**：原先此处记为 `sub_pull.py::_advance_watermark(sub)` —— 该函数**全仓无调用者**（死代码，已加注不删）。生产实际是：写侧 `tick_once` 用**拉取返回**的 `max_utc` 写 `last_max_utc`，读侧同函数取它作增量下界 `after_ts` |
| **评论匹配水位（按产品×订阅）** | `pd_cursor` 的 `comment_since:<product_id>:<sub_id>` | **2026-09-15 起**：只取 `comment_store.fetched_at >= 该水位` 的评论 |
| ~~全局评论匹配水位~~ | ~~`comment_store.matched_at`~~ | **已废弃为闸门**（2026-09-15）：现仅作**观测**（首次被任一产品命中的时刻） |
| **游标类** | `pd_cursor` `sub_pull_state` `sub_catalog_band_state.cursor` | 分页/断点续跑 |

### ✅ 已修（2026-09-15，owner 决策）：全局闸门 → **按 (产品×订阅) 的 `fetched_at` 水位**

**原缺陷**：闸门是 `comment_store.matched_at` 的**全局**标记 —— 评论被**任一**产品匹配掉，其他产品就再也看不到它（**先到先得**）。
代码注释自己写着这个取舍：「水位置位（**无论本订阅是否重复**，已匹配即标记 → 防全局白跑）」（`product_match.py` 旧 502-505）。

**现机制**：水位键 `comment_since:<product_id>:<sub_id>` 存 `pd_cursor`（现成 KV 表，**未新增表/未改 schema**）；
FTS 条件从 `matched_at=''` 换成 `fetched_at >= 水位`；每轮用**本轮开始时刻**推进（at-least-once，`INSERT OR IGNORE` 兜重）。

**三个关键的实测依据（都是踩过才知道的）**：

1. **键必须带 `sub_id`** —— `run_product_pipeline` 是**按订阅**跑的，而评论词是**按产品**取的；
   只按 `product_id` 存水位，会让**同一产品的两个订阅互相饿死**（与原缺陷同一类错误，只是上移一层）。测试 T7 专门证这一点。
2. **必须用 `fetched_at` 而不是 `created_utc`** —— 实测 `created_utc` **78% 为空/0**
   （119,479/153,847），拿它做水位会**静默跳过绝大多数评论**；`fetched_at` 零空值、定长 19 字符、随插入单调递增。
   （`post_store.py` 的清理注释也写着"评论无 created_utc 列"——那句已过时，但结论一致。）
3. **一次性增量比预判小一个数量级**（这里连错两次，数字以实测为准）：

   | 阶段 | 数字 | 说明 |
   |---|---|---|
   | 我最初的担心 | "翻数倍到 2–3 万" | 纯属臆测，**错** |
   | 我的 SQL 投影 | +482（2,955 → 3,437） | 用**原始词表**算，**高估** |
   | **上线后实测** | **+41（2,955 → 2,996）** | `sub371` 1,710 → **1,751**，与该对的投影**完全一致** |

   投影高估的两个原因（都已查实）：
   - 我直接读 `product_keywords`（**raw 89 个**评论词），而真实代码走 `word_pool.get_product_kws`
     → 只取 `status IN ('active','monitor')` 且 **LIMIT 15** = **生效 51 个**；
   - `pid=206` 的 raw 10 个评论词**全部不生效**（eff=0）→ 我投影给它的 **+192 永远不可能发生**。

   **水位覆盖**：上线后写入 **54 个** `comment_since:*` 键。另有 10 个 (产品×订阅) 对没有键 ——
   已查实是它们的 `product_sub_list` 为空（agent 尚未定搜索面），`run_product_pipeline` 按设计提前返回、
   **根本不进评论匹配**，属良性。

**原缺陷的实测规模**（保留作背景）：已消费 **570** 条 + 正在被抢 **1,769** 条；损失**集中在个别产品** ——
`pid=206` 的评论候选恒 **0**，而它自己的词其实命中 **192** 条。

**回归测试**：`tests/test_comment_watermark.py`（9/9 PASS），核心是 T2「**两个不同产品各拿到同一条评论**」
（旧代码此处必为 0）与 T7「同产品的另一订阅也拿到」。

**⚠️ 实测校正（2026-09-15，用真实 FTS 复算，别再用旧口径）**：
网上流传的「**148,475 / 152,307 条评论没被匹配 → 供给被水位卡住**」是**错误归因**。
`comment_store` 共 **152,613** 行、已匹配 **3,832** 行；剩下 148,781 行里**绝大多数压根不匹配任何关键词**
（`only_new` 对它们完全敞开，它们不是"被卡住的供给"，是**无关语料**）。

真实水位损失（`cs.tsv @@ websearch_to_tsquery('english', pk.kw)` 复算）：

| 口径 | 评论数 |
|---|---|
| 未匹配、但**确实**能被某产品评论词命中的 | **19,742** |
| 其中被 **≥2 个产品**命中的（正在被抢） | **1,769**（约 9%） |
| 已匹配、且仍被某产品词命中的 | 3,832 |
| 其中被 **≥2 个产品**命中的（**已发生的损失上限**） | **570** |

**结论**：水位是**真实**的跨产品争用（先到先得），但绝对量是 **570（已消费）+ 1,769（正在被抢）** 量级，
**不是**十几万。评论通道整体也小（`kw_type='comment'` 仅 **2,853** 条候选，集中在 3 个 sub；
29 个产品 / 89 个评论词）。
**未修**：改成"按产品的水位"是**管线语义变更**（会显著抬高候选量 → 影响供给与计费口径），
需 owner 决策，不该顺手改。

## 5. 保留与清理

- 【实测】`cleanup_expired` **已分批**：`CLEANUP_BATCH = 20000`（`post_store.py:443`），
  先 `_expired_ids` 取 ID 再按批删，每批一个短事务（毫秒级），删除条件用 `NOT EXISTS` 反连接。
  ⚠️ **旧文档写「建议改分批」= 已过时**，此项已完成。
- 交付正文快照落 `delivered_log.body` —— **语料是有保质期的原料，不能当客户资产的唯一副本**。
- 【保留模型（2026-09-16 owner 决策；**已实现** —— 语义从"保底/下限"改为"上限"；
  **上限 = 该 sub 的取货帽**，方案 A）】
  | 层 | 窗口 | 上限 | 说明 |
  |---|---|---|---|
  | 非 deep·**帖** | **30 天** | **按订户分档**：`<20k` **300** / `20k–100k` **1500** / `≥100k` **800** | 30 天 = `NEW_RETENTION_DAYS`（候选寿命）→ 未领候选领取时正文必然可得；上限与 `shallow_pool_sweep._target()` **同源** = 取货帽 |
  | 非 deep·**评** | 30 天 | **与帖同一套分档帽**（300/1500/800） | owner 2026-09-16 晚定调"不许两套机制"：评论目标 (`_comment_target`) 与保留上限 (`cleanup_comments`) 都走同一个 `_band_cap()`。**目标侧量纲已就位**（P1-2, 2026-09-17）：`_comment_target() = min(comments_90d, _band_cap())` —— 与帖 `_target()` **同一算法**，量纲未知（C2 未量体）才回退纯帽，量纲 = 0 的 sub 不再产生评论请求 |
  | deep（帖/评） | 90 天 | 30000 | 深储备该厚（实测 90 天量最大 25,766 → 实际不裁）。⚠️ **deep 绝不能被"统一到 300"扫到**：实测 deep 90 天量 45/46 个 sub > 300 → 压 300 会砍 92%，且 roll 只取最新 N 条 → 缺口永不闭合、每天白拉 |

  **两条硬约束**：①**保留上限 ≥ 拉取帽**（否则拉进来下一轮就被删，白烧上游额度）——
  方案 A 把它做成**恒等式**（保留上限直接取该 sub 的取货帽，两处数值同源，测试 T0e 网格交叉断言）；
  ②**保留窗口 ≥ 候选寿命 30 天**（否则未领候选领取时取不到正文 —— C5 设计里
  未领候选**不存正文**，正文在 `vibe_leads` 领取时才从语料附着）。
  旧口径 `max(7d 窗口, 最新 3000)` 的"7 天"从未生效（实测非 deep 的 7 天帖量**中位数仅 5 条**，
  仅 3 个 sub ≥3000）→ 保留规则事实上只删 1,214 行 / 6.31M。设计口径与实测见
  `docs/post-comment-unified-pull-design-20260916.md` §0.2。
  **实现（2026-09-16）**：`post_store.py` 新增 `_keep_rank_sql()`（帖/评同构）+ 纯函数
  `keep_cap_for_subscribers()` + `_sub_cap_sql()`，语义由 `窗 AND NOT EXISTS(最新 N)`（保底）
  改成**两条腿并集** = `[超窗] ∪ [排名>N]`，每条腿各自 `AND <交付保护>`（交付帖两条腿都不进）。

- **2026-09-18 评论时间基准（owner 已定，已上线）**：`comment_store.created_utc` 有相当比例是 0 → **读路径统一兜底**为
  `COALESCE(NULLIF(created_utc,0), epoch(fetched_at))`（唯一表达式 `post_store.comment_ts_expr`，唯一读腿 `shallow_pool_sweep.plan().oldest_utc`）；
  **写入侧被动回填**在 `upsert_comments` 的已存在行分支（`UPDATE ... WHERE comment_id=? AND COALESCE(created_utc,0)=0`，只填 0、幂等、零额外请求）。
  **水位/保留窗刻意不兜底**：评论水位＝`MAX(fetched_at)`（我们上次何时到达），`cleanup_comments` 保留窗建在 `fetched_at` 上。
  实测：`created_utc=0` 从 6.6% 自然降到 ~2.99%（29,225 行）；计划侧 266 个 sub 的「最老时间」被救回（227 个从「未知」变已知）→ 省掉每轮 40 页白翻。

- **2026-09-18 修正（评论侧的交付保护此前形同虚设）**：评论用的保护列 `delivered_log.comment_id`
  在**交付侧接错了线** —— 旧代码只在「正文为空」的分支里去取 comment_id，而 C5 在**领取时**已把评论正文写进
  `lead_pool.body` → 该分支永不进入 → 生产全表 `comment_id = ''`（868 行交付里 14 行是评论交付，全部落空）。
  后果：清理侧的反连接 `NOT EXISTS(... d.comment_id = cm.comment_id)` 从未命中过任何评论 —— **真实交付的评论照样被删**。
  已修（无条件由 lead 行取 comment_id；`metrics.delivered_body` 对评论候选先查 comment_store，避免父帖正文串味），
  live 端到端复跑 **23/23 PASS**（tests/test_comment_delivery_live.py：真实领取→交付→真实清理；控制组被删、被交付组豁免）。
  历史 14 行已**按 url 关联回填** comment_id（快照表 `delivered_log_cid_backfill_20260918` 保留 14 行旧值，可回滚）→ 现受保护评论行 = 14。
  接线守卫：tests/test_comment_delivery_wiring.py（10/10）。
  上限不再写死：腿② `LEFT JOIN (sub_catalog 分档 CASE)` → 帖按订户分档、查不到的 sub 兜到 300；
  **帖与评论共用**同一套分档帽。常量 `SHALLOW_WINDOW_DAYS 7→30`、`SHALLOW_KEEP_TOP=300` /
  `SUB_CAP_20K=1500` / `SUB_CAP_100K=800` / `DEEP_KEEP_TOP=30000`（评论**不再有独立帽**）。
  实测留存：帖 6.31M → **4,165,171 行**（−34%，其中"上限按档位"比"一律 300"多留 1,611,553 行
  ≈ 2.25 GB）；评论 30 天内 404,306 → **113,142 行**（若沿用"评论平铺 3000"则是 370,830 行）。
  取货侧同样受益：全目录 sweep 的评论请求 **1,045,541 页 → 237,261 页**
  （总 ETA 从 ~33 天 → **207.5 h ≈ 8.6 天** @1400 请求/小时）。
  ⚠️ **为什么是"两条腿"而不是一个字面 `OR`**：实测（生产库 EXPLAIN，2026-09-16）
  `WHERE (created_utc < ? OR NOT EXISTS(...))` **拿不到 anti-join** —— 退化成逐外层行一次的
  `SubPlan`（`WindowAgg` 逐行重算），代价 **8.76e12**（非 deep 腿）/ **5.8e9**（deep 腿），
  即 09-13 那次 4.5h DELETE 的同一类事故；拆腿后回到 `Hash Anti Join`：**2.16e6 / 2.99e5**
  （超窗腿 7.16e5，走索引/纯过滤）—— 相差 ~4×10⁶ 倍。
  加了"按档位"的 JOIN 之后仍是 `Hash Anti Join`（`Hash Left Join` 在反连接的**内侧**，
  分档 Filter 只求值一次）：**2.22e6**，与常量版同量级 ✓
  **可观测（2026-09-17 起）**：这套规则有四个巡检判据 —— 死元组比例（帖+评，🟡>30%/🔴>60%）、
  水位÷政策天花板（🟡>40%/🔴>70%）、清理删除量趋势（单日>50万 / 连续 3 日>10万 / 连续 3 日零删除）、
  抽样"超窗未清"（>2000 行）；口径在 `scripts/ops/store_alerts.py`（纯函数，`tests/test_store_alerts.py`
  24 断言守着），采集在 `ops_check §14`，渲染在 `inspect.py`。
  ⚠️ 该窗口常量另一个消费者**自动继承** 30 天：tick 冷启动窗（`sub_pull.py:883`）。
  （原还有 sub 发现窗 `sub_discovery.py:213` —— 该模块 2026-09-21 已删）；probe 已于 2026-09-11 下线且用字面量 7 → 不受影响。
  逆测：`tests/test_retention_ceiling.py`（真 PG 集成，25 断言全过；同一套断言灌进旧代码得 16/25）。
  首轮一次性删 **2,144,478 行**（≈3.0 GB；实测口径：`post_store` 6,488,492 → 4,344,014 行）
  —— ✅ **已实现 + 已部署（2026-09-17）**：首轮手工清理实测删 **帖 2,147,106 / 评 291,164 行（199.5s，共 2,438,270）**，
  之后由 `run_daily` 每日执行（当日 12:17 实测 帖 74,371 / 评 10,459；收尾普通 VACUUM 把死元组从 79,212 收到 0）。
- 【删完回收（2026-09-17 owner "1、加"）】日清理每天删 7–8 万行，留下的死元组 **autovacuum 不会及时收**:
  它的触发线是 `50 + 0.2×活元组` ≈ **88 万**（4.4M 行的表）→ 要攒到 ~1.2 GB 才回收。
  现在 `run_daily` 在清理后调 `post_store.vacuum_corpus()` → **普通 `VACUUM (ANALYZE)`** 两张语料表，
  实测 **post_store 死元组 79,212 → 0（49.4s）** / comment_store 217 → 167（2.2s，余量是清理期间的新流量）。
  ⚠️ **绝不 `VACUUM FULL`**（锁全表重写；house 铁律）—— 普通 VACUUM 只拿 SHARE UPDATE EXCLUSIVE，
  不挡读写，要的只是"空间可复用"（所以 DB 文件大小不变，但不再继续涨）。
  ⚠️ 两个实现坑（都踩过）：① 表名要拼进 SQL → 只能来自白名单常量 `VACUUM_TABLES`；
  ② `db_conn()` 返回的是 `PgConn` **包装类**，它**不转发 `autocommit`** → 必须改底层 `._conn.autocommit`，
  否则报 `VACUUM cannot run inside a transaction block`。守卫：`tests/test_vacuum_reclaim.py`（6 断言）。
- 【保留策略现状】`source_health`（采集源健康遥测，**零消费者** —— 唯一读者 `health_report`
  2026-09-09 已废弃）：2026-09-15 起有保留窗，**2026-09-17 owner 确认 30 → 7 天**（分批 2 万/批）。
  实测 1,000,796 行 → **81,651 行**（删 919,143 行 / 21s），体积 99 MB → 待 autovacuum 回收。
  ⚠️ **`scored_posts`（去重账本，约 33 万行）仍无 TTL** —— 它是**刻意**不设（去重必须记住历史），
  不是遗漏：动它要评估"重复投递"风险。

## 6. ★ DDL 不变量（09-13 停摆 4.5h 的根因，**最重要的一节**）

**PG 语义**：`CREATE INDEX IF NOT EXISTS` / `ALTER … IF NOT EXISTS` **先拿表锁、再判断对象是否存在**
—— 对象**已存在也照样排队等锁**。`CREATE INDEX` → `ShareLock`；`ALTER TABLE` → `AccessExclusiveLock`。

**事故链（2026-09-13）**：`post_store.init_tables` 里两条**无条件** `CREATE INDEX IF NOT EXISTS`
在**每次 `_conn()`（即每请求）**都执行；当日 06:43 一条 `cleanup_expired` 的大 DELETE 持有
`RowExclusiveLock` **4.5 小时** → 每次连接都去排队拿 ShareLock → 锁等待链堆到 **9 个 backend** →
客户侧 `vibe_leads` 类请求**挂死 28 分钟**、`ops_check` **挂死 23 分钟**。

**铁律**：
1. **绝不在热路径写裸 `CREATE INDEX IF NOT EXISTS` / `ALTER … IF NOT EXISTS`**。
2. 一律走守卫：`_pg_column_exists` / `_pg_index_exists` **先查** +
   `_pg_try_ddl(lock_timeout='3s')` **后改**。
3. ⚠️ **"R32（2026-08-26）已修 post_store 的 DDL 问题"是半对**——只修了 `ALTER`，
   **漏了那两条 `CREATE INDEX IF NOT EXISTS`**，正是 09-13 事故的直接原因。
4. 长事务（如大 DELETE）会让**任何** DDL 迁移拿不到锁 → 清理也要分批。

## 7. 未处理的风险清单（读码/查库得出，非文档转述）

| # | 风险 | 影响 |
|---|---|---|
| 1 | ~~`usage_log` 双写~~ | **已推翻**（SQLite 时代结论）：现行单点写入，2026-09 零重复、零虚增 —— 见 §3.6 |
| 2 | ~~`delivered_log.sub_id = 0`~~ | **已部分回填**：417 → **263**（154 行从 lead_pool 找回；余 263 行源行已清理）—— 2026-09-15 |
| 3 | ~~465 行交付正文丢失~~ | **已部分回填**：465 → **404**（61 行多源找回；余 404 行 post_store 已按设计过期）。**交付侧真因已修** —— 2026-09-15 |
| 4 | `delivered_log.outcome` 空 862/868 | **北极星指标未采集** |
| 5 | `matched_at` 全局水位（先到先得） | 跨产品争用真实但量级小：**570** 条已损失 + **1,769** 条正在被抢（§4 实测校正；旧口径「14.8 万」是**错误归因**）。改动=管线语义变更，**待 owner 决策** |
| 6 | ~~`source_health` / `scored_posts` 无保留~~ | **已部分解决**：`source_health` 2026-09-15 加保留窗、**2026-09-17 收到 7 天**（实测 100 万行 → 8.2 万行）；`scored_posts` **刻意不设 TTL**（去重账本，删了会重复投递） |
| 7 | ~~国内支付机（111.230.197.4）无系统级巡检~~ | **已解决（2026-09-15）**：探针 `scripts/ops/domestic_check.py` 跑在国内机本机；**运维机既有每小时链**拉取并渲染进报告 + 并入异常汇总（随邮件发出）。认证用运维机本地专用密钥，未搬个人 key —— 详见 `docs/core/06-ops-runbook.md` |

## 评论时间口径（2026-09-18 定稿，实测结案）

**结论：`comment_store.created_utc = 0` 是上游缺陷的固有存量，不是我们的缺口；读路径兜底是唯一正确语义。**

1. **存量与走势**：零行 **28,936 / 1,442,219 = 2.01%**（同日 6.6% → 2.81% → 2.01%，比例随总量增长持续走低）；零行集中在 `roverpetsitting`(2,869) / `productivity`(1,986) / `petsitting`(1,777) / `saas`(1,736) / `opendogtraining`(1,055) / `smallbusiness`(955) 等 317 个 sub。
2. **决定性实验（靶向重拉，走真实代码路径）**：对 `opendogtraining` 调 `post_store.pull_comments_sub`（其内部 `upsert_comments` —— 被动回填写在该分支）→ `fetched=98, new=4`，**`zero` 1,055 → 1,055（delta 0）**。若这些时间只是"我们写库时丢了"，重遇到即应补上；实测补不上 → **上游 arctic-shift 对这些评论不返回 `created_utc`**。
3. **读路径兜底（已生效，唯一真源）**：`post_store.comment_ts_expr = COALESCE(NULLIF(created_utc,0), epoch(fetched_at))`；唯一功能读腿 `scripts/shallow_pool_sweep.plan().oldest_utc`。**水位与保留窗刻意不兜底**：评论水位用 `MAX(fetched_at)`（语义 = 我们上次何时到达）、`cleanup_comments` 保留窗建在 `fetched_at` 上。守卫 `tests/test_comment_ts_fallback.py`（含可判伪名单 G1/G6）。
4. **口径（免再追）**：这类行 **不追、不补、不再人工采样**；原先的「48h 回填判据」**作废**（它隐含"这些行会被很快重访"，实际只有 P2 深轮转会重访，而**重访也不会让上游长出该字段**）。**P2 轮转的价值在评论覆盖广度，与"补时间"是两件事，分开看。**

**同批已定稿的相邻口径**（详见 `docs/sub-rules-schema-v1-20260914.md` §2.11）：`submit_text` 上游本来没有 → 不补；`analyzed_at` 非空 ≠ 已分析（判据看 `analyzed_raw_hash`）；`content_form` 缺键一律视为空。
