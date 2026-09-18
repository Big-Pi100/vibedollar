# vibedollar 端到端产品流程实测报告

- 日期: 2026-09-18 (UTC) / 2026-09-19 (业务机本地 CST)
- 执行方式: **真实线上 MCP 端点** `https://mcp.vibedollar.net/mcp`(initialize + `Accept: text/event-stream` + `mcp-session-id` + `tools/call`)
- 账号: owner 自己的 **customer** 账号 `690861018@qq.com`(tier=pro,key `vibedollar_198db56…822d`)
  - 未使用营销账号(is_marketing=1)、未新建临时 key(按 owner 中途更正口径)
- 业务机: `ssh vibedollar`,DSN 取 `/opt/vibedollar/.env: VIBEDOLLAR_PG_DSN`
- 计费基线: credit_usd **0**,credit_cny **1.36**,billing_currency 空(结算币种回落钱包 -> CNY)

## 0. 走的哪条路

**全程走真实 MCP 端点,未降级。** 没有走业务机直调 handler。

协议细节(可复现):
- `initialize` 正常返回 `serverInfo: vibedollar-v2 / 3.4.6`,响应头带 `mcp-session-id`。
- **`tools/call` 必须携带该 session id**,否则 `HTTP 400 {"code":-32600,"message":"Bad Request: Missing Session ID"}`。
  - 首次用裸 curl 调 tools/call 时踩到(15:56:28,6 次全 400),换成"每次 initialize -> 带 session -> tools/call"后全部正常。
- 端点经 Cloudflare 代理(`server: cloudflare`),HTTP/2。

---

## 1. 时间线(UTC,原始)

| 时间 | 动作 | 结果 |
|---|---|---|
| 15:52:57 | MCP initialize | HTTP 200, serverInfo v3.4.6 |
| 15:54:00 | **基线**:credit / usage_log / delivered_log / lead_pool | cny 1.36 / **usage_log 0 行** / 450 行(mtd 75)/ new 9609 |
| 15:54:09 | `vibe_sub_health(371)` | **2.84s** |
| 15:54:12 | `vibe_list_subs` | **0.43s** |
| 15:54:36 | `vibe_leads(371, limit=10, source=agent)` | **1.37s** -> 10 条 |
| 15:55:08 | `vibe_submit_score`(relevant+irrelevant) | **0.60s** |
| 15:55:20 | 重复评分(不带 override) | 正确拒绝 |
| 15:55:24 / 15:55:27 | override 双向 | 正确 |
| 15:55:28 | 再次 `vibe_leads` | **0.45s** -> 再 10 条 |
| 15:55:42 | `vibe_outreach_advice(3478)` | **1.29s** |
| 15:55:55 | 交稿(draft 参数)+ 第二个 sub 的建议 | pass |
| **15:56:13** | **`vibe_subscribe` 冷启动**(sub **397**) | **1.79s** |
| 15:57:29 | `vibe_keyword_add_batch`(10 词) | **0.48s** |
| 15:57:40 | `vibe_leads(peek=true)` 只读 | 计费 0 |
| 15:57:44 | 并发领取 x2 | 无重叠 |
| 15:58:18 | `vibe_submit_score` + `outcome=contacted` | marked=1 |
| 15:58:30 | `vibe_outreach_sent` | 正确拒绝(缺 reddit_username) |
| 15:58:38 | `vibe_sub_safety(smallbusiness)` | ok |
| 15:59:08 | 22 次连发 tools/call | 22x200,**无 429** |
| 15:59:30 | 冷启动 sub 的 `vibe_leads` | `waiting`(误导文案,见 P1) |
| 16:06:26 | **30min 管线轮次真的跑了**(last_run_at 更新) | **仍 0 候选** |
| 16:07:48 | `vibe_sub_list_update(397)` 补 sub 清单 | 7 个 in_pool |

---

## 2. 逐步骤原始证据

### 2.1 订阅(冷启动新建)

冷启动请求(15:56:13):
```json
{"product":"PulseBoard is a customer feedback and roadmap tool for small SaaS teams. It collects feature requests, groups duplicate ideas, and shows which requests matter most. Target users are product managers at seed stage B2B SaaS companies who need to prioritize customer requests without a dedicated research team.","track_type":"outreach"}
```
响应(节选): `{"ok":true,"subscription_id":397,...,"message":"订阅创建成功, 后台持续搜索 Reddit。首条候选通常 30 分钟~数小时内积累（冷门领域可能更久…）"}`
- 耗时 **1.79s**,无 429,DB: `product_subs.id=397, status=active, product_id=254`
- 服务端日志: `[v3-immediate] sub=397 pooled=0` / `[desc-fetch] sub=397 PulseBoard is a cust: skip/no-tagline`

### 2.2 采集等待 / 冷启动 0 候选的提示

- 15:59:30 `vibe_leads(397)` -> `{"ok":true,"data":{"posts":[],"count":0,"source_status":"waiting","stats":{"new":0,...},"message":"暂无候选线索, 后台正在搜索中, 请稍后查看"},"cost_usd":0.0}`
- 15:58:00 `vibe_sub_health(397)` -> `gap=true, gap_reason="stock_low"`,assessment `status=shortfall, supply_per_day=0, gap_reason="no_data"`
- **产品从未告诉用户"你没有词表 / 没有 sub 清单,所以永远不会出候选"** -> 见 P1。

### 2.3 领取 `vibe_leads`

请求(15:54:36): `{"tool":"vibe_leads","arguments":{"subscription_id":371,"limit":10,"source":"agent"}}`
- 耗时 1.37s,响应 39775 bytes,count=10
- `source_detail`: `候选 10 条 (首领即计费: 本次计费 10 条); 评分/重复查看/导出不计费`
- **字段齐全度**(10 条逐条核对):

| 字段 | 结果 |
|---|---|
| id / url / title / subreddit / score / reason / kw / kw_type / found_at / post_id / intent / heat_score / heat_comments | 全部存在 |
| body | **全部非空**(90~2234 字符) |
| is_comment | 8 条 true / 2 条 false |
| comment_id | 评论线索**有值**(paguk5n/pagx7y6/pah08eq/pagyck5/pah0tee/pagzzd7/pagx3yr/pah3xjz),非评论恒为 空串 |

- **计费**: `billing={claimed_batch:10, billable_items:10, takeover_items:0, free_items:10, currency:"cny", charge:0.0, claimed_this_month:10, claimed_quota:30000, over_price_per_1k:18.0, daily_used:10, daily_cap:3000, wallet:1.36}`
- DB 断言(领取前 -> 后):

| 项 | 前 | 后 | 差额 |
|---|---|---|---|
| credit_cny | 1.36 | 1.36 | **0** |
| credit_usd | 0 | 0 | 0 |
| usage_log 行数 | 0 | 1 | +1(`id=1230, tool=vibe_leads, leads_used=10, cost_usd=0`) |
| lead_pool status='sent' | 0 | 10 | +10 |
| delivered_log | 450 | 450 | 0 |

- **重复领取**:15:55:28 再领 -> 又是 10 条**新** id;usage_log `id=1231, leads_used=10`。
  (批次闸门 `PENDING_LOCK=50`,未评分 pending 只有 9 -> 不锁,属设计;见 §6)
- **并发领取**(15:57:44,sub 366 两条 limit=3 并行):
  `c1 ids=[4203674,4203675,4203838]` / `c2 ids=[4203594,4203433,4203434]` -> **OVERLAP = 空,无双领**;各写一行 usage_log(leads_used=3)。
- **peek 只读**(15:57:40,sub 371):`source_status=pending, pending_count=5, pending_by={"agent":5}, cost_usd=null`,`message=服务端有 5 条已领取未判定 (只读清单, 未计费)`;usage_log 合计 **前后不变(Δ=0)** —— 只读承诺成立。

### 2.4 判定回传 `vibe_submit_score`

请求(15:55:08):
```json
{"scores":[{"id":4230057,"verdict":"relevant","score":75,"reason":"e2e test: comment lead on r/smallbusiness, matched kw market research"},
           {"id":4230053,"verdict":"irrelevant","score":10,"reason":"e2e test: self-promo planner app post, no buyer intent"}]}
```
响应: `{"ok":true,"passed":1,"rejected":1,"overridden":0,"marked":0,"errors":[],"quota_used":76,"items":[{"id":4230057,"verdict":"relevant","delivered_id":3478},{"id":4230053,"verdict":"irrelevant","delivered_id":null}]}`

- lead_pool:4230057 -> `delivered`;4230053 -> `rejected`。
- **delivered_log 落行 + comment_id(今天刚修的点)**:

```
id   | url                                                            | comment_id | post_id  | body_len | sub_id | ts
3478 | /r/smallbusiness/comments/1wj9i89/getting_started_knowing_no…  | paguk5n    | 1wj9i89  | 1386     | 371    | 2026-09-18 23:55:08
```
-> **评论交付 comment_id 正确落值(paguk5n),body 快照非空(1386)。修复有效。**

- **override**(§13):
  - 15:55:24 `override=true` rejected->relevant:`{"passed":1,"overridden":1,"quota_used":77,"items":[{"id":4230053,"delivered_id":3479}]}`;DB `4230053=delivered`,delivered_log 451 行。
  - 15:55:27 `override=true` relevant->irrelevant:`{"rejected":1,"overridden":1,"quota_used":76}`;DB `4230053=rejected`,delivered_log 451 行且 `the_one=0`(**该行被删,交付账回正**)。
  - 评论交付行 3478 全程未被误删。
- 重复评分(15:55:20,不带 override):`errors:[{"id":4230057,"err":"该候选已评分处理过 (不可重复评分; 人工覆盖请带 override)"}]` —— 正确。
- **`outcome` 顺手标记**(15:58:18):`{"passed":1,"marked":1,"items":[{"id":4230055,"delivered_id":3480}]}`;DB `delivered_log.id=3480 -> outcome=contacted, marked_at=2026-09-18 23:58:18, comment_id=pah3xjz, body 808` —— 正确。

### 2.5 触达建议 `vibe_outreach_advice`

**按真实调用方传参**:`lead_id` = `vibe_delivered` 返回的 **delivered_id**(3478),不是 lead_pool.id。

```json
{"lead_id":3478,"include_body":true}
```
耗时 1.29s / 20132 bytes。返回:
- `sub="smallbusiness"`,verdict=`careful` / 谨慎回
- `reasons=[{"code":"c_rate_care","rate":25},{"code":"rule_no_selfpromo"}]` -> 任务书里渲染成 `- 判定理由(code): …`,**无 None、无 null、无花括号残留**
- `blockers=[]`,`unknowns=[{"code":"l2_unchecked"},{"code":"l4_missing"}]`
- `rules.available=true, source=rules_api, fetched_at=2026-09-14 20:49:30, url=…/about/rules/`,bans 含 no_selfpromo 原文
- `drafts` **6 条**,词数 13 / 14 / 16 …

**任务书(`draft_prompt`,3485 字符)关键段落核对**:

```
【线索】
- sub: r/smallbusiness          <- 显示为 r/<name>,正确
- 标题: **Friendly Reminder** …
- 正文/评论摘录: …
8 条硬约束(≤18 词/先帮到人/不带链接/不推销/不点击诱饵/不承诺代做/不全大写/贴题)
12 句范例(按"帖下评论"/"评论下回复评论"分组)
```
- **`sub` 显示为 `r/smallbusiness` 正确**;`reason` 以稳定 code 渲染(设计如此);**无 `None`**。
- **「话题范围」行**:r/smallbusiness 的任务书里**没有**——因为该 sub `rules.scope=null`(归档里没有 scope 类版规)。换 `buildinpublic`(id 3456)复测:`scope={"text":"All posts should be related to \"building in public,\""}` -> 任务书里**出现** `- 话题范围: All posts should be related to "building in public,"`。
  -> **判定:不是 bug,是数据条件。**(上一轮"sub 显示 r/? / 理由 None"类问题本轮**未复现**。)
- **交稿**(15:55:55,`include_body=false`,draft 为一条 15 词英文回复):
  `draft_check={"pass":true,"checks":[length 15 词(限≤18),no_link,no_pitch,no_clickbait,no_shouting,emoji 0,value_first,no_service_offers]}`,`draft_saved=true`,`outreach_draft=…`,`draft_source=agent`;`body_source=omitted`(include_body=false 时不查不回传,与文档一致)。

### 2.6 订阅健康 / 评估

`vibe_sub_health(371)`(15:54:09):
```
stock=5217 pooled_today=823 gap=false gap_reason="ok" delivered_month=6
assessment={status:"shortfall", basis:"rolling", supply_per_day:745.3, daily_need:2500.0,
            projected_items_month:14160, commitment_remaining:30000, gap:-15840,
            gap_reason:"supply_ceiling（注: 候选存量已到单订阅上限 5000 条 …）",
            claimed_month:0, window_days:7, scored_in_window:30}
```
- **承诺 vs 投影**:projected_items_month `14160` vs commitment_remaining `30000` -> gap `-15840`,归因码 `supply_ceiling`。
- `claimed_month` 是**账号级**(代码注释 `assessment.py:12 - claimed_month = 账号本月已领取 (usage_log.leads_used)`);实测 371 与 397 都返回 26 = 账号总额 -> **不是 bug**,但在**单订阅**健康响应里命名易误读。
- ⚠️ **同一响应内自相矛盾**:顶层 `gap=false / gap_reason="ok"` 与 `assessment.status="shortfall" / gap=-15840` 并存(见 P6)。

### 2.7 余额 / 用量

一次完整流程(15:54:36 ~ 15:58:18)共领取 **26 条**(10+10+3+3),费用:

| 项 | 值 |
|---|---|
| charge | **0.00**(26 远小于 pro 含额度 30000) |
| credit_cny / credit_usd | 1.36 / 0 -> **不变** |
| usage_log | 4 行,`leads_used` 合计 **26** |
| 评分回传 | 不计费(usage_log 不新增)—— 与 `billing.py` 头注释一致 |

`vibe_balance`(15:56:27)最终:`quota={scope:"3000/mo",used:76,limit:3000}` + `claim_quota={month_used:20,month_limit:30000,…}`
-> **同一响应里两个"本月用量"口径不同**(见 P5/P9)。

---

## 3. 端到端耗时

- **稳态(已有订阅)**:`vibe_leads`(15:54:36)-> `vibe_submit_score`(15:55:08)-> `vibe_outreach_advice`(15:55:42)= **从领取到触达建议 66 秒**,全部网络调用都在 **0.43~2.84s** 区间。
- **冷启动**:见 §4(最终数字见 4.3)。

---

## 4. 冷启动:从建订阅到第一条候选

**结论:只调 `vibe_subscribe` 的客户,永远不会拿到候选,而且所有面向用户的文案都在说"正在搜索"。**

### 4.1 实测

| 时刻 | 事件 | 候选数 |
|---|---|---|
| 15:56:13 | `vibe_subscribe` 建 sub 397(product_id 254) | — |
| 15:56:15 | `run_log: pipeline_sub sub397 kws=0 matched=0 scored=0 pooled=0 trigger=subscribe` | **0** |
| 15:57:00 | `product_keywords WHERE product_id=254` -> **0 行**;对照 `232`(sub371)-> 24 行 | **0** |
| 16:06:26 | **30min 管线轮次真的跑了**(`product_subs.last_run_at` 更新为 2026-09-19 00:06:26) | **0** |
| 16:06:27 | `run_log: pipeline_sub sub397 kws=0 matched=0 scored=0 pooled=0` | **0** |
| 15:57:29 | 补 10 个词(`vibe_keyword_add_batch`) | 0(仍缺 sub 清单) |
| 16:07:48 | 补 sub 清单 7 个(`vibe_sub_list_update`,全 in_pool) | 等下一轮 |
| **16:28:09** | **管线轮次跑完**(last_run_at=2026-09-19 00:28:09, total_leads=923) | **923** |
| **16:28:59** | 轮询观测到候选 | **923**(comment 472 / tail 451) |
| 16:29:08 | `vibe_leads(397, limit=5)` 冷启动首次领取 | 5 条,计费 +5 |

### 4.2 代码根因(两道闸门,都是"静默跳过")

`vibedollar_v2/pipeline/product_match.py`:

```python
# L262-277  sub 清单空 -> 直接跳过本轮
subs = [... SELECT sub FROM product_sub_list WHERE sub_id=? ...]
if not subs:
    return {"ok": True, "sub_id": sub_id, "matched": 0, "scored": 0, "pooled": 0,
            "note": "sub 清单空 — v2.2 sub 锚点: 先用 vibe_sub_catalog 看候选, "
                    "vibe_sub_list_update 定清单后自动开始匹配 …"}

# L288-296  词表空 -> 直接跳过本轮
if not kws and not comment_kws:
    return {..., "pooled": 0,
            "note": "词表空 — 等消费方编排器补词 (vibe_keyword_add source=auto) 后自动开始匹配"}
```

两道闸门的 `note` **只出现在函数返回值里,从不写入 `run_log`**(写入的是固定串 `kws=.. matched=.. scored=.. pooled=..`)。
证据:`run_log.id=629365`(原因=无词表)与 `629471`(原因=无 sub 清单)**两行 detail 完全一样**(`kws=0 matched=0 scored=0 pooled=0`),运维无法从 run_log 区分真因。

### 4.3 第一条候选的实际延迟

- **仅 `vibe_subscribe`(客户按文档/MCP 文案操作的路径)**:观察 **>10 分钟 0 候选**,且按代码是**永久 0**(无词表 + 无 sub 清单两道闸门)。
- **补全词表 + sub 清单后**(真实编排器 agent 的路径):受 30 分钟管线周期约束(`PIPELINE_INTERVAL_BASE=1800s`,负载高时可自适应延长到 2h)。
  - 关键:补 sub 清单**不会**触发"新词表即时匹配"(`run_fresh_kw_subs` 的 HAVING 只比较 `MAX(pk.created_at) > ps.last_run_at`,sub 清单变更不参与),所以必须等下一个 30min 轮次。
  - **实测结果**:
    - 建订阅 **15:56:13Z** -> 第一条候选 **16:28:59Z** = **32 分 46 秒**(而且这 32 分钟里还包含我们人工补词表/清单的两步)。
    - "配置齐全(词表+清单)之后" -> 第一条候选:16:07:48Z -> 16:28:09Z = **20 分 21 秒**。
    - 观测到相邻两次管线轮次的间隔是 **21 分 43 秒**(16:06:26 -> 16:28:09),不是严格 30 分钟(调度按负载/循环计时,非墙钟对齐),所以"补配置后的等待"实际落在 **~20 分钟**量级。
    - 冷启动首次领取(__16:29:08Z__)结果:`count=5, source_status=ok, billing={claimed_batch:5, billable_items:5, takeover_items:0, free_items:5, charge:0.0, claimed_this_month:31, wallet:1.36}`;`usage_log` +1 行 `leads_used=5`;`credit_cny 1.36 不变`。
      交付样本:tail 4 条(ProductManagement/SideProject/SaaS,正文 1160~3316 字符,URL 绝对)+ comment 1 条(microsaas, `comment_id=p7j9aar` / `p93wmjz`,正文 549/400, **URL 相对路径** —— P3 在冷启动链路同样复现)。
    - 结论:**"30 分钟~数小时"对"已配置好的订阅"大致成立(实测 ~20 分钟);但对"只调了 vibe_subscribe 的客户"永远不会到达。**

---

## 5. 问题清单(现象 / 复现 / 证据 / 影响 / 建议)

### P1(严重)冷启动静默空转 + 主动误导的文案

- **现象**:新订阅在集齐"词表 + sub 清单"之前,**永远不会**产生候选;但 `vibe_subscribe` / `vibe_leads` / `vibe_sub_health` 三个面向用户的入口全都说"正在搜索中"。
- **复现**:见 §4.1(建 sub 397 -> 观察到 16:06:26 轮次仍 pooled=0)。
- **证据**:`run_log` 629365/629471;`product_match.py:271-277, 288-296`;`vibe_leads` 返回 `source_status="waiting", message="暂无候选线索, 后台正在搜索中, 请稍后查看"`;`vibe_subscribe` 返回 `首条候选通常 30 分钟~数小时内积累`;`vibe_sub_health` 只说 `gap_reason="stock_low"` / `assessment.gap_reason="no_data"`。
- **影响**:新客户(尤其是按 MCP 文档直接 `vibe_subscribe` 的 agent)会一直等一个**永远不会到来**的结果,静默流失。这是本次实测发现的最严重问题。
- **建议**:
  1. `vibe_sub_health` 增加 `setup_state`: `kw_count` / `sub_list_count`,并在为 0 时返回 `gap_reason="no_keywords"` / `no_sub_list` 与对应指引;
  2. `vibe_leads`(0 候选时)与 `vibe_subscribe` 的文案改为条件化:词表/清单为空时直说缺哪一步(以及调用哪个工具);
  3. `run_log` 的 pipeline_sub detail 带上 `note`,让运维能区分两类空转。

### P2(严重)AutoModerator 样板评论被当成线索交付

- **现象**:一次领取 10 条里有 **5 条正文完全相同**,是 r/smallbusiness 的 AutoModerator 置顶样板("**Please do not conduct market research on our community.**"),而命中的关键词正是 `market research`。
- **复现**:`vibe_leads(371, limit=10)` -> 看 `id=4230057/4230058/4230059/4230060/4230061`。
- **证据**:5 行 `md5(body)=14d051284d57e0aaa730060e912f23f5`、长度均 1386;有界抽样(3000 条评论线索 join comment_store)作者分布:**AutoModerator=241(8.0%)**,第二名仅 18。
- **影响**:约 8% 的评论线索是机器人样板,客户白花评分精力,严重损害"线索质量"感知(而这条恰好是社区在警告不要做市场调研)。
- **建议**:评论匹配加作者黑名单(AutoModerator 类 bot)或 body 指纹去重;`kw_type='comment'` 入库时过滤 bot 作者的评论。

### P3(中)评论线索的 URL 是相对路径,导出里又没有 comment_id

- **现象**:评论线索 `url` = `/r/smallbusiness/comments/1wj9i89/…/paguk5n/`(**没有 `https://www.reddit.com` 前缀**),客户复制打不开。
- **证据**:`lead_pool` 按 kw_type 统计(该账号):comment 相对路径 **7430** 条,而 tail/competitor/entity 全是绝对路径;`delivered_log` 里 14 条评论交付行同样相对;`comment_store.url` 源头就是相对(`/r/SaaS/comments/…`)。
- **影响**:交付物不可点击;而 `vibe_export_leads` 的返回**不含 `comment_id`**,客户连手工拼 URL 都做不到。
- **建议**:入库时补全成绝对 URL(或在 MCP 出口层拼接);导出增加 `comment_id` / permalink。

### P4(中)同名 `id` 字段是两套 id 空间

- **现象**:`vibe_export_leads` 返回的 `id` 是 **lead_pool.id**,`vibe_delivered` 返回的 `id` 是 **delivered_log.id**,而 `vibe_outreach_advice` 要的是后者。
- **复现**:把 export 的 `id=4230057` 传给 `vibe_outreach_advice` -> `{"ok":false,"error":"lead not found for this account"}`;传 `3478` -> 正常返回。
- **影响**:宿主 agent 很容易混用(文档 `vibe_submit_score` 也专门警告过 id 空间问题),轻则报错重则张冠李戴。
- **建议**:export 增补显式 `delivered_id`(relevant 行)字段;或把 export 的 `id` 改名 `lead_pool_id`。

### P5(中)billing 里 `free_items` 与 `billable_items` 语义冲突

- **现象**:一次 10 条全额在额度内的领取,响应同时给出 `free_items:10` 与 `billable_items:10`,而 `charge:0`。
- **证据**:`mcp_server.py:1818-1835` 中 `billable_items=n_bill`(本次首领计数),而 `free_items=_split["free_items"]` 来自 `billing.split_charge`(该函数里 `billable_items = n - free`,此处为 0,**被丢弃未回传**)。同名两义。
- **影响**:客户端若按 `billable_items` 展示"本次计费条数"会与 `charge=0` 直接打架,易引发计费争议。
- **建议**:响应里把 `billable_items` 改名为 `quota_charged_items`,并补 `money_charged_items`。

### P6(中)`vibe_sub_health` 同一响应内 gap 自相矛盾

- **现象**:顶层 `gap=false, gap_reason="ok"` 与 `assessment.status="shortfall", gap=-15840` 同时返回。
- **证据**:15:54:09 `vibe_sub_health(371)` 原始响应(§2.6 全文)。
- **影响**:前端/agent 若读顶层 `gap` 会认为"没缺口",读 assessment 会认为"缺 15840 条",同一工具两种结论。
- **建议**:统一为单一结论字段。

### P7(中)`usage_log` 在计费切换日(2026-09-10)大面积缺记

- **现象**:本账号在 09-10 有 **265** 条 `first_claimed_at`、09-11 有 **1** 条,但 `usage_log` 在 09-18 之前**一行都没有**。
- **证据**(SQL 见 §7):09-10 全站 `first_claimed` **3186** 条(6 个 key),当日 `usage_log` 只记了 **163** 条 leads(2 个 key:comp_01 160 + 944cfb 3);09-11 全站 2217 条 vs usage_log **2217** 条,**逐 key 对平**。
- **影响**:09-10 当天的领取基本没有计入计费轴(按 `billing.py` 口径,计费单位 = `usage_log.leads_used`)。09-11 起已正常。
- **建议**:确认 09-10 新计费上线时间点;若属"上线前不受新口径约束"则在文档写明,若不是需一次性补账核对。

### P8(低)限流不返回 HTTP 429

- **现象**:22 次连发 `tools/call`(6.9s 内)全部 HTTP 200,无 429。
- **证据**:`_RATE_LIMIT_READ={"pro":480}`,`vibe_balance` 走 read 桶 -> 22 次远未触顶;限流实现是 `raise ValueError`(`mcp_server.py:661-689`),超限会变成**工具层错误**而非 HTTP 429。
- **影响**:客户端按 HTTP 状态码做退避会失效;本轮**未触顶**,故未能验证超限时的实际表现。
- **建议**:文档写明限流分桶与阈值;超限统一成可识别的错误码。

### P9(低)若干口径/观测瑕疵

- `vibe_leads` 的 `score_note` 说"候选含系统预评分(参考)",但实测 sub371 的 **5197 条 new 候选 score 全为 0、intent 全 `unknown`**,而 `reason` 自己写着"候选（未预评分）"。文案与数据不符。
- `vibe_sub_health` 完全不暴露"词表数 / sub 清单数",冷启动排障无从下手(同 P1)。
- 评论线索的 `title` 是**评论正文截断到 120 字符**(实测 = `**Friendly Reminder** r/smallbusiness is…`),不含父帖标题;客户在列表里看不到帖子主题。
- `vibe_leads` 候选排序是 `ORDER BY score DESC`,但 score 全 0 -> 实际顺序近乎随机。

---

## 6. 与文档口径的不一致

| 文档/文案 | 实际 | 性质 |
|---|---|---|
| `docs/core/03-product-billing.md:21` 标准闭环:`vibe_subscribe -> 后台采集匹配、候选自动积累 -> vibe_leads -> 评分 -> submit_score` | 真实闭环还**必须**有 `vibe_keyword_add` + `vibe_sub_list_update` 两步,否则永久 0 候选 | **文档缺步骤(重要)** |
| `vibe_subscribe` 返回:"首条候选通常 30 分钟~数小时内积累" | 未配置词表/清单时**永不产生**;配置后受 30min~2h 管线周期约束 | 误导 |
| `vibe_leads` 冷启动:"后台正在搜索中, 请稍后查看" | 同上 | 误导 |
| `vibe_sub_health` `gap=false/gap_reason="ok"` | 与 `assessment.status="shortfall"` 冲突 | 字段矛盾 |
| `billing.py` 头注释:计费单位=当月首次领取条目(`usage_log.leads_used`) | `vibe_balance` 同时返回 `quota.used`(按 delivered 计的旧口径 76)与 `claim_quota.month_used`(新口径 20) | 双口径并存,易误读 |
| 类注释 `mcp_server.py:1474-1475`:"存在未处理的 sent -> 锁下一批" | 实际阈值 `PENDING_LOCK=50`,未满可继续领(下方 1481-1484 已写对) | 注释陈旧 |
| `vibe_outreach_advice` 文档:"进任务书时是单独一行「- 话题范围: …」" | **成立**;`scope=null` 的 sub(smallbusiness)不显示——按数据条件,非缺陷 | 已核对,无问题 |
| 任务书 `sub` 应显示 `r/<name>`;理由码应正确渲染、无 `None` | **实测全部成立** | 已核对,无问题 |
| 「评论交付 `comment_id` 是否落值」(今天刚修) | **成立**:`delivered_log.id=3478 -> comment_id=paguk5n` | 修复已验证 |

---

## 7. 附录:关键 SQL 与原始输出

```sql
-- 基线 / 差额断言
SELECT credit_usd, credit_cny FROM api_keys WHERE api_key=:k;
SELECT count(*), coalesce(sum(leads_used),0) FROM usage_log WHERE api_key=:k;
SELECT count(*) FROM delivered_log WHERE api_key=:k;
SELECT status, count(*) FROM lead_pool WHERE api_key=:k GROUP BY 1;

-- comment_id 落值(今天修的点)
SELECT id, url, comment_id, post_id, length(body) FROM delivered_log
 WHERE api_key=:k AND ts >= '2026-09-18' ORDER BY id DESC LIMIT 5;
--  -> 3478 | .../paguk5n/ | paguk5n | 1wj9i89 | 1386

-- AutoModerator 占比(有界抽样,避免重扫)
SET statement_timeout='25s';
SELECT c.author, count(*) FROM
  (SELECT comment_id FROM lead_pool WHERE api_key=:k AND kw_type='comment'
     AND comment_id<>'' LIMIT 3000) p
  JOIN comment_store c ON c.comment_id=p.comment_id GROUP BY 1 ORDER BY 2 DESC LIMIT 8;
--  -> AutoModerator | 241

-- 冷启动两道闸门
SELECT count(*) FROM product_keywords WHERE product_id=254;   -- 0
SELECT count(*) FROM product_sub_list  WHERE sub_id=397;      -- 0(后补 7)
SELECT event,product,detail,ts FROM run_log WHERE product='sub397' ORDER BY id;
--  -> pipeline_sub | sub397 | kws=0 matched=0 scored=0 pooled=0 trigger=subscribe
--  -> pipeline_sub | sub397 | kws=0 matched=0 scored=0 pooled=0

-- 计费切换日缺记
SELECT left(first_claimed_at,10) d, count(DISTINCT api_key) keys, count(*)
  FROM lead_pool WHERE first_claimed_at>='2026-09-10' GROUP BY 1 ORDER BY 1;
SELECT left(ts,10) d, count(DISTINCT api_key) keys, sum(leads_used)
  FROM usage_log GROUP BY 1 ORDER BY 1;
```

原始响应体已落盘于业务机 `/tmp`:claim1.json / claim2.json / score1.json / oa.json / oa2.json / oa3.json / h371.json / h397.json / sub_new.json / sl.json / peek2.json / c1.json / c2.json 等(临时文件,复盘用完可删)。

---

## 8. 未做 / 没验到的

- **未触发限流**:22 连发未达 pro read 桶(480/60s),因此**超限时的真实表现(错误码/文案)未验证**。
- **未走通 `vibe_outreach_sent` 的成功路径**:本账号 `reddit_username` 为空,工具按设计返回 `{"ok":false,"error":"reddit_username not set"}`;要验成功路径需先填 L4 资料(未擅自填)。
- 冷启动"第一条候选"已量到:**32 分 46 秒**(建订阅->候选,含人工补配置);补齐配置后 **20 分 21 秒**(§4.3)。仅 `vibe_subscribe` 不补配置时按代码永久 0。
- 未测 `vibe_score_discuss` / `vibe_rejected` / `vibe_recover_lead` / `vibe_sd_update` / `vibe_supply_status` / `vibe_kw_history` 等其余工具。
- **未做任何写库/批量 UPDATE/commit/push,未动其他账号数据**;领取与评分只发生在 owner 自己的账号上。
