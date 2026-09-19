# 清理删除量持续放大 — (a) scope 脏值清理 + (b) 根因调查（2026-09-19）

> 本轮**只调查、不再做任何修复**。所有数字都是 2026-09-19 16:2x–16:5x 在生产库
> （业务机 vibedollar / PG vibedollar）与运维机巡检报告上实测的；每条结论都带 SQL 或日志出处。
> 唯一做的写操作是 owner 已批的 (a)：--scope-review + merge_sub_rules --scope。
>
> **2026-09-19 更新（本轮之后）**：§b.7 建议 1「C2 入库按该 sub 的保留窗裁剪」**已实施**
> —— 代码 `scripts/backfill_sub_catalog.filter_by_retention` + 单一真源
> `post_store.retention_window_days` + 守卫 `tests/test_write_retention_window.py`；
> 口径与实测见 `docs/core/04-pipeline-corpus.md` §3.2。**请求参数一个都没改**（不省请求）。
> 建议 2（非在用只量体量不入库）**仍未做** —— 那是产品决策。

---

## 0. 一页结论

| 问题 | 答案 | 关键数字 |
|---|---|---|
| (a) 22 行脏值是"漏复核"吗 | **不是**，是**大小写漂移的假阳性** | 22/22 在 sub_scope_llm 里都有同文本 keep 行，只是 sub 存的是小写；join 改成 lower()=lower() 后 **dirty=0** |
| (a) 花了多少 | **$0.0074**（谷时 $0.0037，74 次调用） | 报价 <$0.01，实付一致 |
| (b) 被删的行是"拉进来就注定被删"还是"正常过期" | **压倒性是"拉进来就注定被删"** | 下一次清理队列里 **88.6% 的行入库 <24h**；窗口腿占删除量 **91%**，其中 **96.9% 是 24h 内写进来的** |
| 谁在写 | **C2 体量回填腿（backfill_sub_catalog，阶段1）** | 09-19 该腿在跑；入库帖 40,509 条/1000 请求 ≈ **13 万行/小时**，与巡检"帖 +129,907/h"逐字吻合 |
| 为什么写入侧不裁剪 | C2 默认 **--days=90 + --posts-cap=100，入库不做窗口过滤** | 非 deep 的保留窗只有 **30 天** → 30–90 天的帖子一进来就注定被删 |
| 为什么天天放大 | C2 吞吐在 09-17 被 A1/A2/A3 提速 2.4×（2.5s→0.5s），且它在补的 sub **98.8% 不在用** | 今日新行 858,850 条中 **848,617 条（98.8%）属于不在 product_sub_list 的 sub** |
| "按帽裁剪"这条建议 | **判伪**（对 C2 无效） | C2 每 sub 只入库 ≤100 帖 < 最小帽 300；实测 339 个超帽 sub 里 **0 个 deep**，超额几乎正好 **+100/个**，全库超额只有 **22,886 行（0.42%）** |
| 可省多少 | 窗口感知入库 → **每天少写 ~22.4 万行、少删 ~22.4 万行（占当日删除 26%）** | 见 §5 |

---

## (a) scope 脏值 22 行 —— 已清零

### a.1 报价（执行前已报）

- 待复核候选实测 **74 条**（不是 22）：其中 **22 条**正是巡检报的"脏值"，另 **52 条**是新 sub 的 scope 候选
  （复核表里没有，但 catalog 里也**没落** scope，所以不计入脏值）。
- 计价常量（scripts/llm_review_sub_rules.py:188）：in_miss 0.30 / in_hit 0.006 / out 1.20 USD per Mtok（峰时）。
  按 docs/sub-rules-schema-v1-20260914.md §2.6 实测 15,110 次 = $1.46 → **$0.0000966/次**；
  **74 次 ≈ $0.0072（谷时 ≈$0.0036）**。报价 < $0.01 ✅。

### a.2 执行与花费（实测）

~~~
venv/bin/python -u scripts/llm_review_sub_rules.py --scope-review --all --workers 6
=== 任务A: scope 复核 (20260918-scope1) ===
本次判定 74 条: keep 70 / drop 4 / verdict 越界(等同未复核) 0
  越界率 0.00% | drop 率 5.4% (已知实测基线 11%)
花费: 调用 74 次 (失败 0) | 输入 token 37507 (缓存命中 20608) | 输出 token 1834 | 估算花费 $0.0074 (谷时 $0.0037)
耗时 9s (8.4 条/s, workers=6)

venv/bin/python -u -m scripts.merge_sub_rules --scope
结构化合并: 选中 158676 行 (--scope)
scope 复核结果载入 15356 行 / 14996 个 sub (keep 才落, 其余不落)
合并 sub = 158676 (写入 74, 跳过无变化 158602)
  scope.text 落库(复核判 keep) 13237 | scope 复核判 drop 不落 1494 | scope 未复核(或 verdict 越界)不落 0
~~~

**花费 $0.0074（峰时）/ $0.0037（谷时）**，与报价一致。

> 注意顺序：复核**单独跑完**时 dirty 只从 22 → 19（因为 19 个 sub 的候选文本已经变了，
> 复核写的是**新候选**的 keep 行）。真正清零靠紧接着的 merge --scope：
> 它按**新旧值比较**把这 22 行的 scope.text 重写成"当前候选"，于是落库值 == 复核表里那条 keep。

### a.3 巡检前后原文

**前**（/opt/vibedollar-ops/reports/health-20260919-1605.md，第 34 行 + 第 212 行）：

~~~
- scope 复核 (fail-closed): 已落 13189 行 | 复核表 15282 行 (keep 13650 / drop 1632) | 脏值残留 22

212:- 🟡 [规则腿] scope 脏值残留 22 行 (落了 scope.text 但复核表里没有 keep 判定) — 跑 llm_review_sub_rules.py --scope-review 后 merge_sub_rules --scope 清理
213:- 🟡 [根基] 最近一次清理删了 900,877 行 ...
~~~

**后**（运维机手动重跑同一条巡检 node agent/runner.mjs inspect → reports/health-20260919-1636.md，第 34 行）：

~~~
- scope 复核 (fail-closed): 已落 13237 行 | 复核表 15356 行 (keep 13720 / drop 1636) | 脏值残留 0
~~~

🟡 告警行**已消失**（1636 号报告里"脏值"只出现在第 34 行这一条统计上）。

### a.4 为什么会有这 22 行（根因，**不是漏复核**）

巡检判据（scripts/ops/ops_check.py:2569-2575）与 merge 闸门（scripts/merge_sub_rules.py:643-646、:659）
**都是精确大小写匹配**：s.sub = c.display_name / scope_by_sub.get(nm)。

逐行核验 22 条：

~~~sql
-- 全部 22 行：keep_ci = true，any_exact_case = false
SELECT d.dn,
  EXISTS(SELECT 1 FROM sub_scope_llm s WHERE lower(s.sub)=lower(d.dn) AND s.scope_text=d.txt AND s.verdict='keep') AS keep_ci,
  EXISTS(SELECT 1 FROM sub_scope_llm s WHERE s.sub=d.dn) AS any_exact_case
FROM dirty d ORDER BY 2,1;
-- 结果：22/22 keep_ci=t / any_exact_case=f

-- 反事实：把 join 改成大小写无关 → dirty = 0
SELECT count(1) FROM sub_catalog c WHERE c.rules_json->'structured'->'scope'->>'text' IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM sub_scope_llm s WHERE lower(s.sub)=lower(c.display_name)
  AND s.scope_text=c.rules_json->'structured'->'scope'->>'text' AND s.verdict='keep');
-- 0
~~~

成因链：复核腿 **2026-09-18 16:52** 枚举时，sub_catalog.display_name 里这些 sub 还是小写
（audioai / experienceddevs / fortnite …），复核行就按小写落了 sub；
之后 display_name 被改成真实大小写（DQ3 归一，scripts/fix_sub_catalog_case.py，2026-09-19 14:59 入库），
但该脚本只改 sub_catalog + product_sub_list，**不传播到 sub_scope_llm / sub_rule_llm**。

⚠️ **连带风险（必须记一笔）**：merge 的闸门同款大小写敏感，所以 **在补跑复核之前** 跑
merge_sub_rules.py --scope，这 22 行会被算成"未复核" → scope_text=None → 新旧值比较判定"有变化"
→ **已落的 scope 被清空**。本次按"先 review 后 merge"执行，没有踩到。
只要 DQ 改名脚本以后还跑，这个坑就会再出现；根治要么让改名脚本同步两张复核表，
要么把巡检/merge 的 key 改成 lower()（本轮不动，仅记录）。
---

## (b) 为什么每天删这么多 —— 结论：**主要是"过量取货"，不是"正常过期"**

### b.1 保留规则与清理实现（照抄，不重新推导）

- 帖：非 deep = **30 天窗** + 分档帽 **300 / 1500(≥20k) / 800(≥100k)**；deep = **90 天 + 30000**。
  评论：**同一套帽**，清理钟建在 fetched_at 上（post_store.py:811 cleanup_expired / :1518 cleanup_comments）。
- 清理腿 = **两条腿的并集**：① 超窗（纯过滤）② 排名 > 帽（_keep_rank_sql 的 NOT EXISTS 反连接）。
  先物化待删 id 到 TEMP 表，再 **每批 2 万行** 短事务删除，**单轮时间预算 CLEANUP_BUDGET_S=1200（20 分钟）**。
- 每日 12:1x 由 run_daily 跑，数字写进 run_log.detail(cleanup_post= / cleanup_comment=)。

### b.2 删除量本身（run_log + journal，一一对上）

~~~sql
SELECT ts, detail FROM run_log WHERE event='daily' AND ts>='2026-09-16' ORDER BY ts DESC;
~~~

| 日期 | cleanup_post | cleanup_comment | 队列=实删？ |
|---|---|---|---|
| 09-16 12:17 | 5,019 | 0 | journalctl: 待删集物化 5,019 行 |
| 09-17 12:19 | 74,371 | 10,459 | 待删集物化 74,371 行 |
| 09-18 12:21 | 364,383 | 9,353 | 待删集物化 364,383 行 |
| 09-19 12:26 | **864,118** | 36,759 | 待删集物化 864,118 行；进度 800,000 行(40 批/137s) |

**关键：queued == deleted 每天都成立**（journal 里"待删集物化 N 行"与 daily 的 cleanup_post=N 完全一致，
09-19 只用了 137 秒删完 80 万行，远未触及 20 分钟预算）。
⇒ **清理端不是瓶颈、没有被预算截断**；放大的原因是**每天"够格被删"的行数在涨**。

配套：post_store 今日"锯齿"（巡检报告）— 12:31 清理后 4,920,999 → 16:36 5,468,041（**+13 万行/小时**）。

### b.3 步骤1：按 sub 对比"现存行数 vs 该 sub 的帽"

⚠️ **口径修正（我第一版踩了，写在这里）**：帽必须**先判 deep**（deep 帽是 30000），
否则 sideproject / saas / webdev / indiehackers 这些 **deep 档**的大 sub 会被误判成"超帽 10–35 倍"。

~~~sql
WITH res AS (SELECT lower(sub) s FROM sub_reserve WHERE tier='deep'),
subn AS (SELECT lower(sub) s, count(*) n FROM post_store GROUP BY 1),
cap AS (SELECT lower(btrim(regexp_replace(display_name,'^/?r/','','i'))) s, COALESCE(subscribers,0) subs,
   CASE WHEN COALESCE(subscribers,0)>=100000 THEN 800
        WHEN COALESCE(subscribers,0)>=20000 THEN 1500 ELSE 300 END bcap FROM sub_catalog),
j AS (SELECT subn.s, subn.n, COALESCE(c.subs,0) subs,
        (subn.s IN (SELECT s FROM res)) isdeep, COALESCE(c.bcap,300) bcap
      FROM subn LEFT JOIN cap c ON c.s=subn.s),
k AS (SELECT s, n, subs, isdeep, CASE WHEN isdeep THEN 30000 ELSE bcap END cap FROM j)
SELECT count(*) subs, count(*) FILTER (WHERE n>cap) over_subs, sum(n) rows,
       sum(GREATEST(n-cap,0)) excess,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY n::numeric/cap) FILTER (WHERE n>cap)::numeric,2) p50,
       round(percentile_cont(0.9) WITHIN GROUP (ORDER BY n::numeric/cap) FILTER (WHERE n>cap)::numeric,2) p90,
       round(max(n::numeric/cap),1) maxr FROM k;
~~~

**实测（2026-09-19 16:5x）**

| 指标 | 值 |
|---|---|
| 有行的 sub | 55,336 |
| 超帽 sub | **339**（0.61%），其中 deep **0** 个 |
| 全库行数 | 5,473,991 |
| 超额行数（Σ max(n−cap,0)） | **22,886 行 = 0.42%** |
| 倍数分布（仅超帽子集） | **P50 1.22 / P90 1.33 / max 1.33** |

**Top 20 超帽 sub（按绝对超额）**

| sub | 行数 | 帽 | 订阅数 | deep | 超额 | 倍数 |
|---|---|---|---|---|---|---|
| advice | 931 | 800 | 1,272,285 | f | 131 | 1.16 |
| makenewfriendshere | 906 | 800 | 857,637 | f | 106 | 1.13 |
| justpoetry | 400 | 300 | 14,366 | f | 100 | 1.33 |
| bedbugs | 1,600 | 1,500 | 55,927 | f | 100 | 1.07 |
| learningenglish | 400 | 300 | 12,666 | f | 100 | 1.33 |
| ozbargain | 400 | 300 | 13,181 | f | 100 | 1.33 |
| draftepl | 400 | 300 | 12,846 | f | 100 | 1.33 |
| casio | 900 | 800 | 109,003 | f | 100 | 1.13 |
| guwahati | 400 | 300 | 8,819 | f | 100 | 1.33 |
| photographyadvice | 400 | 300 | 7,605 | f | 100 | 1.33 |
| catsbeingcats | 900 | 800 | 319,423 | f | 100 | 1.13 |
| bpoinph | 1,600 | 1,500 | 84,783 | f | 100 | 1.07 |
| musicthemetime | 400 | 300 | 12,843 | f | 100 | 1.33 |
| clashofclansaccounts | 400 | 300 | 12,985 | f | 100 | 1.33 |
| emploi | 400 | 300 | 6,032 | f | 100 | 1.33 |
| pocketfrogs | 400 | 300 | 11,946 | f | 100 | 1.33 |
| tabletopartists | 400 | 300 | 7,102 | f | 100 | 1.33 |
| affordablewatches | 400 | 300 | 7,848 | f | 100 | 1.33 |
| royalroad | 400 | 300 | 14,074 | f | 100 | 1.33 |
| cfmmadden | 400 | 300 | 12,132 | f | 100 | 1.33 |

> **形态极干净：几乎每个都是 n = 帽 + 100** —— 正好是 C2 --posts-cap 100 注入到一个
> **已经在帽上**的 sub 上。这本身就是 b.4 的腿归属证据。

**按"带"分组（订阅数区间）**

| 带 | sub 数 | 超帽 | 行数 | 超额 | max 倍数 |
|---|---|---|---|---|---|
| A ≥100k（帽 800） | 5,299 | 98 | 1,861,204 | 5,150 | 1.16 |
| B 20k–100k（帽 1500） | 8,639 | 16 | 1,658,556 | 1,207 | 1.07 |
| C <20k（帽 300） | 41,369 | 225 | 1,777,136 | 17,328 | 1.33 |
| D deep（帽 30000） | 46 | 0 | 187,302 | 0 | 0.93 |

**结论 1**：**帽根本不是问题**。全库总帽 ≈ 29,641,400 行 vs 实存 5.47M（18%），
超帽只有 2.3 万行（0.42%），最离谱的 sub 也只有帽的 1.33 倍。
"抓取深度按 sub 的帽裁剪（≤cap×1.2）"这条假设 **判伪**。

### b.4 步骤2：这些行是哪条腿写的

**当前接力阶段 = 阶段1 C2 体量回填**（巡检 16:05：当前阶段: 阶段1 C2 体量回填 (已 173 分钟)）
⇒ 这一时段**只有 C2 在发帖请求**；P1 的 hot 档只有 24 个 sub，P2 的"入库"几乎全是重复 upsert。

**C2 自己的日志**（/opt/vibedollar/_pool_phase.log）：

~~~
[C2] 本批预算: 请求 <= 1000, 间隔 >= 0.5s (<= 7200 请求/小时), 窗口 90 天, 每 sub 入库 <= 100 帖, 入池=否
[C2] 本批: 请求 1000 / 完成 1000 / 入库帖 40509 / 回填体量 1000 / 失败 0 / 用时 18.3 分钟 (3284 请求/小时) / 在用 0 个
~~~

⇒ **~13.0 万行/小时**，与巡检 入库量: 帖 +129907 (129907/h) 逐字吻合。

**各腿写入量 → 次日被删量**

| 日 | C2 入库帖（日志聚合） | 全库新行（fetched_at 实测） | 次日 cleanup_post |
|---|---|---|---|
| 09-17 | 124,951 | 118,949 | 364,383 |
| 09-18 | 640,472 | 378,486 | **864,118** |
| 09-19（截到 16:45） | 807,894 | 858,850 | ? |

~~~sql
SELECT left(fetched_at,10) d, count(*) FROM post_store GROUP BY 1 ORDER BY 1 DESC LIMIT 8;
-- 09-19: 836,181 | 09-18: 378,486 | 09-17: 118,949 | 09-16: 133,788 | 09-15: 1,467,270 ...
~~~
（upsert_posts 是 INSERT OR IGNORE，fetched_at **只在首次插入时写**，所以这个按日聚合就是"真新行"。）

**"在用"归属（最刺眼的一条）**

~~~sql
WITH b AS (SELECT (lower(sub) IN (SELECT lower(sub) FROM product_sub_list)) in_use
           FROM post_store WHERE fetched_at >= '2026-09-19')
SELECT in_use, count(*) FROM b GROUP BY 1;
~~~

| 是否在 product_sub_list | 今日新行 | 其中已超保留窗（注定被删） |
|---|---|---|
| **否（不在用）** | **848,617（98.8%）** | 223,875 |
| 是（在用） | 10,233（1.2%） | 2 |

product_sub_list 只有 **1,038** 个 sub，而 sub_catalog 有 158,676 个。
C2 日志的 在用 0 个 (门控口径) 与这条对上：**今天写进来的 98.8% 是没人订阅的 sub 的语料。**

### b.5 步骤3：写入侧到底有没有按帽/窗裁剪（代码证据）

| 腿 | 窗口 | 入库裁剪 | 出处 |
|---|---|---|---|
| **C2 体量回填** | --days 默认 **post_store.POST_WINDOW_DAYS = 90**（对所有 sub 一视同仁） | --posts-cap 默认 **100**；upsert_posts(posts) 把回包**整页原样入库**，**不按 created_utc 过滤** | scripts/backfill_sub_catalog.py:225-228, 290, 307, 319-320 |
| tick 增量 | **按 tier**：deep 90 / 非 deep 30 | — | vibedollar_v2/pipeline/sub_pull.py:959-961 |
| P1/P2 取货 | --days 默认 90，eff_days_for_dim() 只抬不压 ⇒ **非 deep 也是 90** | 目标 = min(量纲, 帽)，够 target 即停 | scripts/shallow_pool_sweep.py:146-152, 527 |

**"是不是抓取深度固定、帽按 sub 分档 → 小 sub 被按大盘深度拉？"** —— **不是帽的问题，是窗口的问题**：

- C2 每 sub 只入库 **≤100 帖**，而**最小帽是 300** ⇒ **帽对 C2 永远不生效**（100 < 300）。
  实测 Top-20 也印证：超额几乎都是"+100"（帽已经满了，C2 又塞 100 进来）。
- 真正的错配是 **窗口**：C2 用 **90 天窗** 抓所有人，而非 deep 的保留窗是 **30 天**。
  一个 90 天只有 60 帖的 sub，C2 会把 90 天全抓进来（60 帖），其中 **30–90 天的部分必然在次日清理被删**。
- 09-17 的 A1/A2/A3 把 C2 从 ~1,400 请求/h 提到 **3,284 请求/h（2.4×）**，
  写入量随之上台阶 → 删除量同步放大（表见 b.4）。**删除量的"持续放大"是 C2 吞吐放大的直接后果。**

### b.6 步骤4：存活时长分布（决定性表）

方法：清理是"全量重算 + 全部删光"，所以 **当前"够格被删"的行集 == 下一次清理的删除集**。
把它按 fetched_at 分桶，就是"进入库 → 被删"的存活时长分布。

~~~sql
-- 待删集 = 窗口腿 ∪ 帽腿（帽腿只在超帽 sub 上算，等价且便宜）
WITH res AS (SELECT lower(sub) s FROM sub_reserve WHERE tier='deep'), ...
win AS (SELECT post_id FROM post_store p WHERE
   (lower(p.sub) IN (SELECT s FROM res) AND p.created_utc < EPOCH(now)-90d)
OR (lower(p.sub) NOT IN (SELECT s FROM res) AND p.created_utc < EPOCH(now)-30d)),
capleg AS (... row_number() OVER (PARTITION BY lower(sub) ORDER BY created_utc DESC) > 该 sub 帽 ...),
q AS (SELECT post_id FROM win UNION SELECT post_id FROM capleg)
SELECT 存活桶, count(*) FROM q JOIN post_store USING(post_id) GROUP BY 1;
~~~

**实测（2026-09-19 16:45，即上次清理后 4.3 小时）**

| 指标 | 行数 |
|---|---|
| 窗口腿 | **230,911** |
| 帽腿 | 22,888 |
| **待删集（并集）** | **252,632** |

| 入库→将被删的存活时长 | 行数 | 占比 | 其中窗口腿 | 其中帽腿 |
|---|---|---|---|---|
| **< 24 小时** | **223,818** | **88.6%** | 223,689 | 1,285 |
| 1–3 天 | 1,423 | 0.6% | 522 | 906 |
| 3–30 天 | 27,842 | 11.0% | 7,151 | 20,697 |
| > 30 天 | 0 | 0% | 0 | 0 |

**读数**：

1. **88.6% 的行活不过一天** —— 它们是 C2 今天才写进来、但 created_utc 已经**在保留窗外**的帖子，
   次日 12:1x 必然被删。这就是"**拉进来就是为了被删**"的直接证据。
2. 窗口腿（占删除量 **91%**）里 **96.9%（223,689 / 230,911）是 24h 内写进来的**；
   只有 7,151 行是"曾经合规、坐等 30 天到期"的正常滚动。
3. 帽腿只占 **9%**，且其中 20,697 行活了 3–30 天（被新行挤出帽外）—— 这部分才算"正常置换"。
4. **完全没有 >30 天的存量**：库里能存在的东西都在窗内（见下面年龄直方图的 30 天断崖）。

**年龄直方图（非 deep，按 created_utc，24 小时粒度）**

~~~sql
SELECT floor((EPOCH(now)-created_utc)/86400)::int age_days, count(*) FROM post_store
WHERE lower(sub) NOT IN (SELECT lower(sub) FROM sub_reserve WHERE tier='deep')
  AND (EPOCH(now)-created_utc)/86400 < 36 GROUP BY 1 ORDER BY 1;
~~~

| age(天) | 0 | 1 | 2 | … | 27 | 28 | 29 | **30** | 31 | 32 | 33 | 34 | 35 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 行数 | 60,565 | 109,519 | 148,098 | … | 85,586 | 85,285 | 83,481 | **16,224** | 7,493 | 7,393 | 6,729 | 6,122 | 6,106 |

**30 天断崖**：第 29 天还有 8.3 万行，第 30 天只剩 1.6 万 —— 30 天窗被严格执行，
库里不存在 30 天以上的存量；30 天以后那点尾数全是 C2 刚注进来的"天生的死行"。
第 29 天桶的 8.3 万行/天，可当作**自然滚动**的量级（≈ 每天跨过 30 天线的行数）。

### b.7 步骤5：结论与建议（含"判伪"与估算）

**结论**：删除量放大 **≈ 7 成以上是"过量取货"（写入侧不按窗裁剪），不是正常过期**。

- 可归因于"正常滚动"的部分：**自然到期 ≈ 8.3 万行/天**（30 天断崖处的日通量）
  - 帽置换 ≈ 2.3 万行/天（当前帽超额） ⇒ **合计 ~10.6 万行/天**。
- 实际删除量 86.4 万行/天（09-19） ⇒ **约 75 万行/天（≈88%）是"拉进来就注定被删"**。

**建议（按收益/风险排序，本轮不实施）**

1. **【首选·改删除量】C2 入库按该 sub 的保留窗裁剪**（窗口感知入库）
   ✅ **已实施（2026-09-19）**：`backfill_sub_catalog.filter_by_retention`（过滤在
   `upsert_posts` 之前）+ 窗口单一真源 `post_store.retention_window_days`（清理腿/写入过滤
   共用，静态守卫断言）；量纲仍吃未过滤全样本。验收见 `docs/core/04-pipeline-corpus.md` §3.2。
   - 做法：请求仍然 limit=100, days=90（体量 posts_90d 需要 90 天样本，**请求数不变**），
     但 upsert_posts() 前按 created_utc >= now − (deep ? 90d : 30d) 过滤。
   - 收益（实测）：**每天少写 ~22.4 万行、少删 ~22.4 万行**（= 当日 864,118 的 **26%**），
     少 ~**300 MB/天** 的写入+删除+备份 churn（8,606 MB / 6.44M 行 = 1.34 KB/行）。
   - **不省请求**（必须诚实：这一次请求本来就是用来量 posts_90d 的，省不掉）。
   - 风险：低（只丢"反正会被删"的行；量纲计算用的是回包，不受入库过滤影响）。

2. **【次选·改写入量】不在用的 sub 只量体量、不入库（或只入最新 N 条）**
   - 依据：今日新行 **98.8% 属于不在 product_sub_list 的 sub**（848,617 / 858,850；清单只有 1,038 个）。
   - 做法：C2 已有 --posts-cap 0 = 只量体量不入库 的开关，但**给它加 sub 级判据**
     （register-in-pool / in_use / tier=tail 时 posts_cap=0）。
   - 收益：**写入量可降 ~85 万行/天（≈99%）**；对删除量的直接贡献是上面那 22.4 万行/天
     （其余行本来不违规，只是把库越堆越大）。
   - 风险/权衡：**这是产品决策**——全目录语料是"新订阅即时可服务"的根基，砍了会让新订阅冷启动变慢。
     建议按 tail 档（订阅数最小、最不可能被订阅的那批）先试。

3. **【不需要做】把抓取深度按帽裁剪（≤cap×1.2）** —— **判伪**：
   C2 每 sub ≤100 帖 < 最小帽 300，帽对该腿从不生效；超帽总量只占全库 0.42%。
4. **【不需要做】调大帽** —— 帽总容量 2,964 万 vs 实存 547 万（18% 占用），
   调大帽只会让删除量变少、库变大，**治不了"过量取货"**。
5. **【建议顺带修】C2 的 在用 0 个**：日志显示当前这一批 1,000 个 sub 里没有任何在用 sub。
   如果产品口径是"先服务在用 sub"，那 C2 的取货顺序应该优先 in_use，
   现在的 --bucket all a→b→c→d 是按订阅数桶轮转，会把大量尾部 sub 排在前头。

**估算汇总**

| 方案 | 少写(行/天) | 少删(行/天) | 少请求 | 工程量 |
|---|---|---|---|---|
| 1 窗口感知入库 | ~224,000（26%） | **~224,000（26%）** | 0 | 小（一个过滤 + 一列 tier 判断） |
| 2 非在用只量体量 | ~850,000（99%） | ~224,000（同 1 的天生死行） | 0 | 中（sub 级 posts_cap 策略） |
| 1+2 | ~850,000 | ~224,000 | 0 | — |
| 帽裁剪 / 调大帽 | — | — | — | **判伪，不做** |

---

## 附：本轮用到的关键 SQL（可复现）

~~~sql
-- ① 巡检脏值判定（原样）
SELECT count(1) FROM sub_catalog c
WHERE c.rules_json->'structured'->'scope'->>'text' IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM sub_scope_llm s WHERE s.sub=c.display_name
  AND s.scope_text=c.rules_json->'structured'->'scope'->>'text' AND s.verdict='keep');

-- ② 超帽（先判 deep！） 见 b.3
-- ③ 待删集 + 存活分布 见 b.6
-- ④ 今日新行的在用/超窗拆分 见 b.4
~~~

**证据出处**：run_log(event='daily') · journalctl -u v3-backend | grep '待删集物化' ·
/opt/vibedollar/_pool_phase.log([C2] 本批:) · 运维机 reports/health-20260919-1605.md 与 -1636.md ·
scripts/backfill_sub_catalog.py · vibedollar_v2/pipeline/post_store.py · scripts/shallow_pool_sweep.py。

**本轮没有做任何修复**：没有改保留规则、没有删数据、没有手工 UPDATE、没有 git 提交。

