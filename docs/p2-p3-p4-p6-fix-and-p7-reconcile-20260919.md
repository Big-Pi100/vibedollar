# P2 / P3 / P4 / P6 修复 + P7 计费对账 (2026-09-19)

- 证据来源: docs/e2e-product-flow-report-20260918.md (P1-P9)
- 业务机: \`ssh vibedollar\`, DSN 取自 /opt/vibedollar/.env
- 线上 MCP: https://mcp.vibedollar.net/mcp (真实端点验收, 见 §6)
- 纪律: 未做 git add/commit/push; 未动 delivered_log 与计费历史; 存量用**标记**不删行;
  新增 API 花费 **$0** (本轮零 LLM, 零外部付费请求)

---

## 1. P2 评论候选: bot/样板不入池 + 仅按完全相同正文去重

### 1.1 口径 (owner 已拍板)

1. \`author == AutoModerator\` → **不入池**;
2. 正文命中 **bot 签名指纹** (常量表) → **不入池**;
3. **完全相同正文** (归一化**仅去首尾空白**) 只保留最早一条。

判定唯一实现: \`vibedollar_v2/pipeline/comment_guard.py\`
(\`BOT_AUTHORS\` / \`BOT_BODY_SIGNATURES\` 是唯一扩展点)。

指纹表 (3 条, 全部来自实测回包):

- \`i am a bot, and this action was performed automatically\`
- \`contact the moderators of this subreddit\`
- \`automoderator has recorded your post\`

**刻意不用启发式** (如作者名含 bot): 实测候选作者里有 \`Codrobotai\` /
\`InvisibleBlueRobot\` 这类**真人**, 模式匹配会误杀 (守卫测试 A6/A7 逆测钉住)。

### 1.2 去重范围 = **同一订阅 (sub_id)** —— 为什么不按全库

评论水位本身就是 per-(product_id, sub_id) (2026-09-15 owner 决策, 见
\`tests/test_comment_watermark.py\` T2/T7): 同一产品的**两个订阅**、以及不同产品,
**本来就该各自拿到同一条评论** (各自独立成池、独立计费)。按全库去重会让先入池的
产品把评论"吃掉", 后来的客户永远拿不到 —— 那正是 09-15 刚修掉的错误 (只是从水位
挪到了去重上)。而 P2 实测到的重复 (一次领取 10 条里 5 条正文相同) 全部发生在
**同一次领取、同一个订阅**里 → 按订阅去重正好覆盖症状, 又不跨池饿死别人。
(第一版实现按全库去重, 被既有的 T2/T7 守卫当场逮住 → 已改正。)

### 1.3 修前存量清单 (2026-09-19 00:5x, 生产 lead_pool, kw_type='comment')

| 类 | 条数 |
|---|---|
| 评论候选总数 | 7,967 |
| ① bot 作者 (AutoModerator) | **652** |
| ② bot 签名指纹 (非①) | 0 |
| ③ 完全相同正文重复 (同一 sub_id 内, 非最早一条) | **572** |
| **三类并集** | **710** |
| 并集中 status=new / sent / delivered / rejected | 705 / 4 / 1 / 0 |
| 并集中**已计费** (first_claimed_at 非空) | **5** (4 sent + 1 delivered) |
| 涉及 sub | **14** |

Top sub: smallbusiness 515 / RoverPetSitting 135 / sweatystartup 22 / SaaS 7 /
SideProject 7 / Entrepreneur 6 / microsaas 5 / webdev 4 …
全部属于**一个** api_key (owner 客户账号 690861018@qq.com)。

> 注: 571 条 ② 为空是因为该 sub 的 bot 样板作者就是 AutoModerator (被 ① 先命中);
> ③ 的 572 条里有 514 条是同一个 AutoModerator 样板正文 (被 ① 更高优先级命中),
> 所以按优先级落库后 = 652 (bot_author) + 58 (dup_body) = **710**。

### 1.4 处理方式: 标记, 不删行

新增列 \`lead_pool.nondeliverable_reason\` (值域见 comment_guard):

| 标记 | 条数 | 含义 |
|---|---|---|
| \`nondeliverable_bot_author\` | 652 | 机器人作者 (AutoModerator) |
| \`nondeliverable_dup_body\` | 58 | 完全相同正文 (非最早一条) |
| (空) | 7,257 | 可交付 |

- **不改** delivered_log、**不改**计费历史、**不删行** (已交付那 1 条 status 仍是
  \`delivered\`, 交付史保持可对账);
- 可回滚备份表: \`lead_pool_backfill_20260919\` (7,926 行, 含改前 url/url_hash/reason);
- 读侧排除 (\`mcp_server.NONDELIVERABLE_FILTER\`): 领取候选选择 / peek 清单 /
  未评分闸门计数 / 库存统计的 new 桶 / sub_health 的 stock / export 的 status='new'。
  \`vibe_submit_score\` 等**写侧不带**该谓词 (已领走的条目仍要能评分交付)。

### 1.5 修后

| 指标 | 修前 | 修后 |
|---|---|---|
| 巡检: 评论候选 bot/样板占比 | **8.72%** (652/7,476) | **0.00%** (0/6,786) |
| 可交付评论候选 | — | 7,257 (lead_pool) / 6,786 (join comment_store 口径) |
| 同一 sub_id 内残留重复 (可交付) | 572 | **0** |
| 可领 new (可交付) | — | 7,193 |
| 标记已计费行 | — | 5 (历史, 不回滚) |

计费: 不入池 ⇒ 不被领取 ⇒ 不产生 \`first_claimed_at\` (计费点) ⇒ 零计费;
存量标记行同样领不出来 (守卫测试 C2/C3 断言 first_claimed_at 保持空、本批计费
条数只数可交付行)。

### 1.6 巡检指标 (新增)

\`scripts/ops/ops_check.py\`: \`comment_lead_bot_level(bot_n, total_n)\` (>5% → 🟡)
+ \`comment_lead_bot_predicate()\` —— **谓词从 comment_guard 常量表生成**, 不手写
第二份指纹 (写侧拦截与读侧指标必须同源)。实测修前 8.72% → 🟡; 稳态应趋近 0,
回升即说明"新写入又在放 bot 进池"。同时 \`vibe_sub_health.lead_quality\` 暴露本
订阅的标记分布 (客户/运维可见"被挡住多少、为什么")。

---

## 2. P3 评论链接: 单一真源归一为绝对路径 + 导出补 comment_id

### 2.1 选哪一处做单一真源 (owner 要求"选一处")

**选读取侧**: \`post_store.abs_reddit_url()\` (唯一定义) 由 \`_norm_urls()\` 在
**唯一漏斗** \`post_store.fts_match_comments()\` 的**两个返回分支**上调用
(comment_store → 候选/交付)。理由 (逐条可查):

1. 写入侧只能修**新行** —— 存量 \`comment_store.url\` 实测
   **1,442,910 / 1,442,910 = 100% 相对**; 全表 UPDATE 要重写 ~877 MB heap
   (comment_store 总 1,220 MB), 收益只是把同一 URL 换个写法;
2. 更关键: 修了写入侧**也修不了新候选** —— 评论候选水位是 per-(product_id, sub_id),
   新订阅/新产品的 since="" 会把**老评论**整批重新匹配, 相对 URL 会源源不断流进
   lead_pool。读取侧归一**一次覆盖全部历史 + 新增**。

归一函数幂等 (已是绝对的**不重复拼接**), 守卫测试 E2/E7 逆测钉住。

### 2.2 存量归一 (只动未交付的候选行)

| status | 修前相对 / 绝对 | 处理后 |
|---|---|---|
| new | 7,898 / 0 | **全部绝对** |
| sent | 17 / 0 | **全部绝对** |
| rejected | 36 / 0 | **全部绝对** |
| delivered | 16 / 0 | **保持相对 (未动)** |

- 回填 7,925 行 (\`url\` = \`https://www.reddit.com\` + 原 path, \`url_hash\` 同步重算);
- delivered 16 行**刻意不动**: 它们与 \`delivered_log.url_hash\` 关联, 单边改 url_hash
  会**打断 delivered_log ↔ lead_pool 的关联** (交付详情/导出/词级统计全走这条关联),
  而纪律禁止改 delivered_log。这 16 行是历史交付, 由 §2.3 的 comment_id 兜底。

### 2.3 导出补 comment_id

\`vibe_export_leads\` 每条新增 \`comment_id\` (**评论线索必有值**, 帖线索恒空串) 与
\`is_comment\`; 另加 \`body_hash\` (P2 正文指纹, 客户侧可自查重复)。
实测 (线上 MCP, sub 371, status=new, 40 条): 评论 38 条, \`comment_id\` 非空 38/38,
url 全绝对。

**已知残留**: 16 条**已交付**的历史评论行在 delivered_log 里仍是相对路径
(上表)。它们现在可由导出的 comment_id 直接重建链接; 若 owner 要求连历史交付物
也可点击, 需要动 delivered_log (本轮按纪律未做)。

---

## 3. P4 两套 id 空间同名

| 字段 | 含义 | 谁用 |
|---|---|---|
| \`lead_id\` | \`lead_pool.id\` (候选本体) | vibe_submit_score / vibe_recover_lead |
| \`delivered_id\` | \`delivered_log.id\` (交付行) | vibe_outreach_advice / vibe_mark_leads / vibe_delivered |
| \`id\` | [deprecated] = lead_id 的兼容别名 | 老调用方 |

- \`vibe_export_leads\` **两个都回传** + \`id_note\` 写清各自归属
  (delivered_id 对未交付/营销账号为 null);
- \`vibe_outreach_advice\` **显式以 delivered_id 定位**: 参数改名为
  \`delivered_id\` (旧名 \`lead_id\` 保留为兼容别名, 语义仍是 delivered_id);
  两个都传且不同 → 显式报错 (不猜);
- 报错**不再是** "lead not found": 命中候选 id 时报
  \`id=4230057 是候选 id (lead_pool.id)…该候选已交付, 对应的 delivered_id=3478 —— 请改传 3478\`,
  并附 \`id_kind_expected="delivered_id"\` 与英文 hint (实测原文见 §6.4);
- 回执也同时给 \`delivered_id\` 与 \`lead_id\` (旧版把 delivered_id 叫 lead_id, 正是混淆之源)。

---

## 4. P6 sub_health 两个作用域显式命名

顶层 gap 与 assessment 回答的是**两个不同问题**, 强行合一反而丢信号 → 走 owner 给的
第二条路 (显式命名 + 写清区别):

| 字段 | 作用域 | 回答的问题 | 变化节奏 |
|---|---|---|---|
| \`pool_gap\` / \`pool_gap_reason\` / \`pool_gap_missing\` / \`pool_gap_detail\` | **pool** (\`gap_scope="pool"\`) | 当前候选池够不够支撑**今天**的交付 (与 vibe_leads 能不能出货同源) | 小时级 |
| \`commitment_assessment\` (\`scope="commitment"\`) | **commitment** | 按当前供给速率, **本月承诺**还能不能交满 | 天级 |

- 两者**可以合法地不一致** (例: 池里今天够领 = pool_gap false, 但按速率本月交不满
  = commitment shortfall) —— 前提是名字与 \`scope_notes\` 说清楚;
- 顶层新增 \`scope_notes\`: 一段话说清两者边界与"这不是矛盾";
- 兼容别名 (不改老消费方): \`gap\` / \`gap_reason\` / \`gap_missing\` /
  \`gap_detail\` = pool_gap* 的别名; \`assessment\` = commitment_assessment 的别名;
- 守卫测试 **逆测**: 顶层任何 gap-ish 键都必须是 pool 口径白名单里的 (出现第三个
  没写作用域的结论即红) —— 这条把"同一响应互相打脸"变成可判伪断言。

---

## 5. P7 计费切换日 (2026-09-10) usage_log 缺记 —— 只写文档 + 只读对账, 不改历史

### 5.1 事实 (只读对账, 原始结果)

全站按日: \`lead_pool.first_claimed_at\` (计费事件) vs \`usage_log.leads_used\` (计费账):

| 日 | claimed (keys) | usage_log (keys) | 差 |
|---|---|---|---|
| 2026-09-08 | 1,807 (8) | 0 (0) | -1,807 |
| 2026-09-09 | 3,889 (7) | 0 (0) | -3,889 |
| **2026-09-10** | **3,186 (6)** | **163 (2)** | **-3,023** |
| 2026-09-11 | 2,217 (6) | 2,217 (6) | **0** |
| 2026-09-12 | 1,710 (6) | 1,710 (6) | 0 |
| 2026-09-13 | 1,700 (6) | 1,700 (6) | 0 |
| 2026-09-14 | 1,454 (6) | 1,454 (6) | 0 |
| 2026-09-15 | 937 (5) | 937 (5) | 0 |
| 2026-09-16 | 401 (1) | 401 (1) | 0 |
| 2026-09-17 | 181 (1) | 181 (1) | 0 |
| 2026-09-18 | 170 (2) | 170 (2) | 0 |
| 2026-09-19 | 15 (1) | 15 (1) | 0 |

受影响 key (2026-09-10, 逐 key):

| api_key (截断) | claimed | logged | missing | kind | tier | wallet |
|---|---|---|---|---|---|---|
| \`vibedollar_comp_01_…\` | 2,641 | 160 | **2,481** | internal/marketing | pro | 0 |
| \`vibedollar_198db56…822d\` (**owner 客户**) | 265 | 0 | **265** | customer | pro | ¥1.36 |
| \`vibedollar_mkt_01…\` | 80 | 0 | 80 | internal/marketing | pro | 0 |
| \`vibedollar_mkt_02…\` | 80 | 0 | 80 | internal/marketing | pro | 0 |
| \`vibedollar_mkt_03…\` | 80 | 0 | 80 | internal/marketing | pro | 0 |
| \`vibedollar_mkt_04…\` | 40 | 0 | 40 | internal/marketing | pro | 0 |

**原因 (代码事实)**: 计费点 2026-09-10 从"交付时"搬到"首次领取时"
(docs/billing-spec-20260910.md), 而 \`usage_log\` 的写入在切换当天尚未覆盖
所有领取入口 —— 09-10 只有 2 个 key 的事件进了 \`usage_log\`;
09-11 起**逐 key 完全对平** (上表 diff 全 0), 09-08/09-09 的差额属"切换前不受
新口径约束"。

### 5.2 金额影响 = **零** (证据, 非推断)

1. **即便全额补记也不产生费用**: 9 月累计用量 + 09-10 缺失量, 每个 key 都远低于
   其档位月含额度 (pro = 30,000 条):

   | key | 9 月已记 | + 09-10 缺失 | 合计 | 含额度 | 结论 |
   |---|---|---|---|---|---|
   | comp_01 | 7,546 | 2,481 | 10,187 | 30,000 | 不产生超量费 |
   | owner 客户 | 41 | 265 | 306 | 30,000 | 不产生超量费 |
   | mkt_01/02/03 | 357/356/377 | 80 | ≤457 | 30,000 | 不产生超量费 |
   | mkt_04 | 235 | 40 | 275 | 30,000 | 不产生超量费 |

2. **这些 key 从未有过钱包扣费**: \`credit_logs\` 里 6 个 key 共 2 行, 负值 (扣费)
   合计 **USD 0 / CNY 0**;
3. **钱包现值未受影响**: owner 客户 \`credit_usd 0 / credit_cny 1.36\`;
   其余 5 个内部/营销 key 钱包恒 0 (营销不写 delivered_log、不参与北极星口径);
4. 计费公式只读 \`usage_log.leads_used\` (pipeline/billing.py), 而钱包余额**从未**
   因 09-10 的领取变动过 —— 所以"缺记"没有造成任何实际扣费或欠费。

### 5.3 为什么**不做**历史补记

1. **补记 = 篡改计费轴**: \`usage_log\` 是"计费事件账", 但它同时是**配额与当日上限**
   的计数器 (\`claimed_this_month\` / \`daily_used\` 都按 \`ts LIKE 月/日%\` 求和)。
   补 09-10 的 2,481 + 265 + 320 条会把它们**计到今天/本月的用量里**, 反而**制造**
   超量与扣费 (owner 客户 9 月就会从 41 变成 306, 仍不扣费, 但内部 key comp_01 会
   从 7,546 跳到 10,187 —— 一个纯虚增的数字), 且当日上限 (3,000/日) 的语义会被
   历史数据污染;
2. **金额影响为零** (§5.2) ⇒ 补记没有收益, 只有风险;
3. 09-11 起已逐 key 对平 ⇒ 不存在持续性缺记, 不需要"补偿性口径";
4. 因此: **只记录事实 + 只读对账**, 不写历史 (owner 口径: 不改历史数据)。

### 5.4 可复现的只读对账 SQL

\`\`\`sql
-- ① 每日总量对账 (计费事件 vs 计费账)
WITH cl AS (SELECT left(first_claimed_at,10) AS d, count(*) AS c, count(DISTINCT api_key) AS k
            FROM lead_pool WHERE first_claimed_at >= '2026-09-08' GROUP BY 1),
     lg AS (SELECT left(ts,10) AS d, COALESCE(SUM(leads_used),0) AS l, count(DISTINCT api_key) AS k
            FROM usage_log WHERE ts >= '2026-09-08' GROUP BY 1)
SELECT COALESCE(cl.d,lg.d) AS d, COALESCE(cl.c,0) AS claimed, COALESCE(lg.l,0) AS logged,
       COALESCE(cl.c,0) - COALESCE(lg.l,0) AS diff
FROM cl FULL OUTER JOIN lg ON cl.d = lg.d ORDER BY 1;

-- ② 受影响 key (09-10) + 身份/钱包
WITH cl AS (SELECT api_key, count(*) AS claimed FROM lead_pool
            WHERE left(first_claimed_at,10)='2026-09-10' GROUP BY 1),
     lg AS (SELECT api_key, COALESCE(SUM(leads_used),0) AS logged FROM usage_log
            WHERE left(ts,10)='2026-09-10' GROUP BY 1)
SELECT cl.api_key, cl.claimed, COALESCE(lg.logged,0) AS logged,
       cl.claimed - COALESCE(lg.logged,0) AS missing,
       a.account_kind, a.is_marketing, a.tier, a.credit_usd, a.credit_cny
FROM cl LEFT JOIN lg ON lg.api_key = cl.api_key
LEFT JOIN api_keys a ON a.api_key = cl.api_key ORDER BY missing DESC;

-- ③ 金额影响为零: 即便全额补记也不超含额度
WITH l AS (SELECT api_key, count(*) AS claimed_0910 FROM lead_pool
           WHERE left(first_claimed_at,10)='2026-09-10' GROUP BY 1),
     m AS (SELECT api_key, COALESCE(SUM(leads_used),0) AS logged_month FROM usage_log
           WHERE ts LIKE '2026-09%' GROUP BY 1)
SELECT l.api_key, l.claimed_0910, COALESCE(m.logged_month,0) AS logged_month,
       CASE a.tier WHEN 'pro' THEN 30000 WHEN 'starter' THEN 5000 WHEN 'free' THEN 1000 ELSE 0 END AS quota,
       COALESCE(m.logged_month,0) + l.claimed_0910 AS month_if_backfilled
FROM l LEFT JOIN m ON m.api_key = l.api_key LEFT JOIN api_keys a ON a.api_key = l.api_key;

-- ④ 这些 key 是否发生过钱包扣费 (应恒 0)
SELECT COALESCE(SUM(CASE WHEN COALESCE(amount_usd,0) < 0 THEN amount_usd ELSE 0 END),0) AS usd_negative,
       COALESCE(SUM(CASE WHEN COALESCE(amount_cny,0) < 0 THEN amount_cny ELSE 0 END),0) AS cny_negative
FROM credit_logs WHERE api_key IN (
  SELECT DISTINCT api_key FROM lead_pool WHERE left(first_claimed_at,10)='2026-09-10');
\`\`\`

---

## 6. 真实 MCP 验收 (线上端点, owner 客户账号 690861018@qq.com / tier=pro)

协议: initialize → 带 mcp-session-id → tools/call; 原始响应落盘 (r1..r8)。

### 6.1 只读: \`vibe_export_leads(subscription_id=371, status="new", limit=40)\`

\`\`\`json
{"ok": true, "data": {"total": 4645, "rows": 40,
  "id_note": "lead_id = lead_pool.id …; delivered_id = delivered_log.id …",
  "leads": [{"lead_id": 4231814, "delivered_id": null, "is_comment": true,
             "comment_id": "pahombe", "url": "https://www.reddit.com/r/roastmystartup/…"}, …]}}
\`\`\`
- 40 条里评论 38 / 帖 2; **comment_id 非空 38/38**; **body_hash 唯一 38/38**;
  url 全部以 https://www.reddit.com 开头。

### 6.2 领取: \`vibe_leads(subscription_id=371, limit=10, source="agent")\`

\`\`\`json
{"ok": true, "data": {"count": 10, "source_status": "ok",
 "billing": {"claimed_batch": 10, "billable_items": 10, "takeover_items": 0,
             "free_items": 10, "currency": "cny", "charge": 0.0, "charge_usd": 0.0,
             "claimed_this_month": 41, "claimed_quota": 30000,
             "daily_used": 15, "daily_cap": 3000, "wallet": 1.36}}}
\`\`\`
10 条: 9 条评论 + 1 条帖; **评论 url 全绝对**、**comment_id 全有**、**正文互不相同**、
**无 AutoModerator / 无重复样板**; \`charge = 0.0\` (额度内免费)。

### 6.3 领取条数与计费 (本轮)

| 项 | 前 | 后 | 差 |
|---|---|---|---|
| \`usage_log\` (owner) | 5 行 / 31 条 | 6 行 / 41 条 | **+1 行 / +10 条** (本轮领取 10) |
| \`usage_log.cost_usd\` | — | — | **0** |
| \`credit_cny\` | 1.36 | **1.36** | **0** |
| \`credit_usd\` | 0 | 0 | 0 |
| \`delivered_log\` (owner) | 452 | 452 | **0** (只领取未评分, 不写交付) |

**结论: 本轮领取 10 条, 计费 0 (额度内), 钱包未变。**

### 6.4 P4 原始返回

成功路径 (delivered_id):
\`\`\`json
{"ok": true, "delivered_id": 3478, "lead_id": 4230057, "sub": "smallbusiness",
 "verdict": "careful",
 "id_note": "delivered_id = delivered_log.id (本工具定位键); lead_id = lead_pool.id …"}
\`\`\`
错误路径 (传候选 id) —— 说清该传哪个, 并直接给出正确的 id:
\`\`\`json
{"ok": false, "id_kind_expected": "delivered_id",
 "error": "id=4230057 是**候选 id** (lead_pool.id), 本工具要的是**交付 id** (delivered_log.id)。该候选已交付, 对应的 delivered_id=3478 —— 请改传 3478。",
 "hint": "pass delivered_id (a delivered_log id): use 3478 instead of 4230057 …"}
\`\`\`

### 6.5 P6 原始返回 (节选)

\`\`\`json
{"pool_gap": true, "pool_gap_reason": "under_line", "gap_scope": "pool",
 "gap": true, "gap_reason": "under_line",
 "commitment_assessment": {"status": "shortfall", "gap": -16519, "scope": "commitment",
                           "scope_label_zh": "对本月承诺交付量的评估 …"},
 "assessment": "<同一对象>",
 "scope_notes": "pool_gap: 候选池是否够支撑今天的交付 … commitment_assessment: 对本月承诺交付量的评估 … 两者可以同时一个 true 一个 false, 这是两个不同问题, 不是矛盾。",
 "lead_quality": {"comment_candidates": 4854, "flagged": 568,
                  "by_reason": {"nondeliverable_bot_author": 519, "nondeliverable_dup_body": 49}}}
\`\`\`

---

## 7. 守卫测试与部署自证

新增 4 支守卫 (全部真库集成 + 逆测):

| 文件 | 覆盖 | 结果 |
|---|---|---|
| \`tests/test_comment_quality_filter.py\` | P2: 纯判定/入库拦截/跨轮去重/读侧不计费/巡检阈值 | **30/30** |
| \`tests/test_comment_url_absolute.py\` | P3: 静态守卫(单一定义+单出口)/幂等/PG 集成 | **15/15** |
| \`tests/test_lead_id_spaces.py\` | P4: 两种 id 各传一次 + 报错文案 | **18/18** |
| \`tests/test_sub_health_scopes.py\` | P6: 短交/正常两场景 + 逆测 | **14/14** |

既有守卫: 全量 42 支在仓库布局下跑, 与本次改动相关的全部通过
(\`test_comment_watermark\` 9/9 — 正是它逮住了去重范围错误; \`test_comment_ts_fallback\`
24/24; \`test_cold_start_config\` 41/41; \`test_pending_model\` 88/88;
\`test_comment_tick\` 18/18; \`test_comment_protection\` 7/7 等)。
少数与本次无关的失败是**业务机布局/缺模块**所致 (缺 \`_tools/\`、根级
\`internal_api.py\`/\`mailer.py\`、\`mailproxy\`), 以及在**生产库**上写临时行而**按设计
拒绝执行**的 \`test_comment_delivery_live\` / \`test_phase2_commitment\`。

\`python scripts/prepush_check.py\` → **11/11**。

部署: \`python scripts/deploy_python.py\` (LF 归一 + 清单刷新 + 重启 + 双端 md5 自证),
6 个文件**双端 md5 逐字节一致**, \`check_systemd_scripts.py --check\` 漂移 0/缺失 0。

---

## 8. 本轮顺带修掉的两处 schema 不可复现 (守卫测试暴露)

1. \`delivered_log.sub_id\` **只存在于生产库** (建表 DDL 与任何迁移都没写它) →
   **新建库**上 \`vibe_sub_health\` (月/累计交付) 与 \`vibe_export_leads\`
   (\`dl.sub_id=lp.sub_id\` 关联) 直接 \`UndefinedColumn\` 崩。已补幂等迁移
   (生产已有该列 → no-op)。
2. \`lead_pool.body_hash\` / \`nondeliverable_reason\` 两个新列 + body_hash 回填 +
   部分索引 \`idx_lead_pool_comment_bodyhash\` 都进了 \`_init_db\` 的迁移路径
   (老库补列 → 新库可复现)。

---

## 9. 已知残留 / 未做

1. **16 条已交付的历史评论行** url 仍是相对 (delivered_log 未动, 见 §2.2);
   现在可由导出的 comment_id 重建链接。
2. 5 条已计费的存量标记行 (4 sent + 1 delivered) **不回滚计费** (owner 口径:
   不改计费历史); 它们对客户不再可见、不再占用未评分闸门。
3. 471 条评论候选的 \`comment_id\` 在 comment_store 里查不到 (语料已滚出窗口) →
   没有 body_hash, 不参与去重 (只多不漏)。
4. \`test_geo_site.py\` 在验收过程中把 \`site/cases|channels|tools\` 等**未入库的生成物**
   重新生成了一遍 (输入是同一份 \`data/geo.db\` + 生成器; \`site/index.html\` 与
   \`site/robots.txt\` 事后比对与仓库 blob **逐字节一致**, 484 个案例页全部
   大于 2 KB 且有正文)。CI (deploy.yml L50) 每次部署都会重新生成站点, 下次部署即刷新。
5. 业务机上存在**仓库里没有**的 provider 文件 (kevsosmooth/prowlo/anysearch) ——
   \`deploy_python.py --check-only\` 只比"仓库有而线上无", **不查反向**; 本次未处理
   (不在任务范围), 仅记录。
