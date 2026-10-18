# 热度刷新覆盖率调查（2026-10-18 20:10 CST）

**触发**：外部使用者反馈 `heat_age_h` 非空率仅 5.5%（4 个社区各取 100 条 `sort=new`，合计 22/400），
并推断"**看起来是首次抓取被标成了刷新**，不是真的二次读数"。

**结论先给**：
1. **他的推断不成立** —— 是真实的二次读数（每轮 `missing=0 fetched=100`）。
2. **但他撞到的是个更大的问题**：刷新吞吐只有入库吞吐的 **19%**，积压只会变大；
   而且选帖按"最新"挑，与用户实际看的"按赞数排的榜头"几乎不重叠。
3. 因此 SKILL 里 "recent posts are refreshed (up to 4 times within 14 days)" 这句承诺
   **在当前数据规模下不成立**，必须改口径或改设计。**未改动任何代码，等 owner 定。**

---

## 一、先排除"首次抓取被标成刷新"

**代码侧**：`heat_refreshed_at` / `heat_refresh_n` 在全仓只有 `apply_heat_refresh()`
（`post_store.py:1411`、`post_store.py:1415`）会写，入库路径（`upsert_posts`，
`INSERT OR IGNORE`）**完全不碰这两列**。所以"入库即标刷新"在代码上不可能发生。

**数据侧**：连续 4 轮刷新的日志（`run_log`，事件 `heat_refresh`）：

```
2026-10-18 18:12:11  cand=100 fetched=100 missing=0 removed=0 scope=215 t=14.5s
2026-10-18 18:42:54  cand=100 fetched=100 missing=0 removed=0 scope=215 t=13.7s
2026-10-18 19:13:27  cand=100 fetched=100 missing=0 removed=0 scope=215 t=15.8s
2026-10-18 19:44:12  cand=100 fetched=100 missing=0 removed=0 scope=215 t=14.6s
```

`fetched=100 / missing=0` = **每条候选都从 ArcticShift 真拿到了读数**（走 `/posts/ids`）。
所以那 22 条的 `score=1` 是 Reddit 当时真的只有 1 赞（帖龄 0.3–0.9 小时），不是"没读"。

**被刷新帖的分数分布**（`heat_refresh_n>0` 共 400 条）：

| score | 条数 |
|--:|--:|
| 1 | 378 |
| 0 | 21 |
| 2 | 1 |

清一色低分新帖 —— 与"选中的是最新的 400 条"完全吻合（见下一节）。

> 附带说明：即使将来真的出现 `missing`，`apply_heat_refresh` 目前也会**照推
> `heat_refreshed_at`**（只推计数、不改 score），那时 `heat_age_h` 就会名不副实。
> 本轮 `missing=0` 所以还没暴露；这是个潜在坑，见第四节选项里的一并修法。

---

## 二、真正的根因：吞吐不匹配 + 选帖口径偏

### 2.1 吞吐（生产库实测）

| 指标 | 数值 | 来源 |
|---|--:|---|
| 14 天窗口内帖数 | **255,279** | `created_utc >= now-14d` |
| 全库帖数 | 1,183,456 | — |
| 近 24 小时入库的帖 | **25,017** | `created_utc >= now-24h` |
| 已刷新的帖 | **400** | `heat_refresh_n > 0`（4 轮 × 100） |
| 刷新能力 | **4,800/天** | 100 条/轮 × 48 轮/天 |
| 覆盖率（14 天窗口） | **0.16%** | 400 / 255,279 |

**关键比值**：入库 25,017/天 vs 刷新 4,800/天 → **刷新能力只有入库速度的 19%**。
这不是"轮转还没轮到"，是**结构上追不上** —— 分母每天还在涨 2.5 万。

> 即使把预算拉到 500/轮（24,000/天），也只是刚好打平入库量，且要 ArcticShift
> 扛住 10 请求/轮 —— 而它当前 422（"Timeout. Maybe slow down a bit"）频发。

### 2.2 选帖口径（为什么用户看到的榜头永远是 `null`）

`heat_candidates()` 的选择顺序：

```sql
ORDER BY COALESCE(heat_refresh_n, 0) ASC,
         COALESCE(heat_refreshed_at, 0) ASC,
         created_utc DESC
```

冷启动时全体并列在 `(0, 0)`，于是**每一轮实际选中"全局最新的 100 条"**。
生产数据证实：被刷新的 400 条帖龄全部落在 **0–2 小时**，只覆盖 **77 个 sub**（活跃 sub 215 个）。

而用户看的是 `sort=score` 的榜 —— 榜首是**历史上攒够赞的老帖**，它们：
- 永远排在"最新 100 条"之后才轮到（按 `created_utc DESC` 走完 25 万条才轮到老的）；
- 就算轮到了，`heat_refresh_n < 4` 的限制也会让它们被反复选中而不是推进。

**净效果**：`sort=score` 的榜，`heat_age_h` 基本恒为 `null`；只有 `sort=new` 且
恰好撞上最近 400 条的，才有值。用户用 `sort=new` 采样、命中 5.5%，就是这个原因。

### 2.3 文档承诺 vs 现实

`SKILL.md` / `SKILL.zh-CN.md` / `mcp-service-guide.md` / `vibe_leads` 的 `heat_note`
现在都写："recent posts are refreshed (up to 4 times within 14 days)"。

按 4,800/天 的预算，"14 天内被刷 4 次"对 **99.8% 的帖不成立**。这句话现在是错的。

---

## 三、影响范围

| 面 | 影响 | 严重度 |
|---|---|---|
| `vibe_sub_top_posts(sort=score)` | `heat_age_h` 恒 null，赞数是首次快照（对老帖基本定型，实际影响小） | 🟠 中（口径误导 > 数据错误） |
| `vibe_sub_top_posts(sort=new)` | 只有最近 400 条有 `heat_age_h`，其余 null | 🟠 中 |
| `vibe_leads` 的 `heat_score` | 新入库帖的赞数对"刚发的帖"偏低（首次抓取时还没攒到） | 🟡 低（本就有口径说明） |
| 对外文档 | 四处在说过头的话 | 🔴 高（性质同"虚假宣传"，虽无害但会被抓） |
| 磁盘/CPU | 无影响（14 秒/轮） | ✅ — |

**数据本身没有被写错** —— 错的是"我们会持续刷新"这个承诺。这个区分很重要。

---

## 四、四个选项（求批准，不擅自改）

### A. 改选帖口径 → 按"可见度"挑，而不是按"时间"挑

排序改成"**能上榜的分优先**"：先在每个活跃 sub 内按 `score` 取头部（例如 top 200），
再在其中按 `heat_refresh_n / heat_refreshed_at` 轮转。

- **预算不变**（100/轮），但花的钱从"没人看的最新帖"转到"用户真的会看到的榜头"
- 对 `sort=score` 的榜，覆盖率从 ~0% 提升到"榜头基本都刷过"
- 代价：SQL 加窗口函数（`ROW_NUMBER() OVER (PARTITION BY sub ORDER BY score DESC)`），
  255 万行上要配合 `created_utc` 过滤，需实测执行计划；可能要预先物化"每 sub 的 score 头部"

### B. 提预算

`BATCH` 100 → 500（10 请求/轮 ≈ 1.5 分钟）。

- 覆盖 24,000/天，勉强等于入库速度，**只是打平不追赶**
- 风险：ArcticShift 当前 422 频发，且撞 429 要整轮让路 → 实际可能达不到
- 不解决"选错帖"的问题，只是把错的做多

### C. 按需刷新（最贴合"用户看哪就刷哪"）

`vibe_sub_top_posts(refresh=True)` —— 调用方要准数时才刷这次榜的前 N（N ≤ 50，1 个请求）。

- 精确、可控、与 owner 定调一致（"用户自己决定"延伸到"要不要实时"）
- 代价：调用延迟 +5~15 秒；频繁调用可能触发 429（需按调用方限流）

### D. 只改口径（最省，但必须做）

把四处的 "up to 4 times within 14 days" 改成实话，例如：

> 赞数/评论数取自 Reddit 档案的**首次抓取快照**；服务端会用**有限的后台预算**
> 刷新一部分新入库的帖（`heat_age_h` 非 null 的才是刷新值，null = 首次快照）。
> 请当**历史热度**看，不是实时榜单。

- 零代码、零成本、立刻消除虚假承诺
- 不改善数据新鲜度

### 我的建议

**D 先做（无论如何都要做，文案现在是错的）**，然后 **A**（把预算花在看得见的地方），
**C 作为可选参数**给"我就要现在这个数"的调用方。**B 不单独做**（打平入库量没有意义，
还加剧上游限流）。

### 附带要一并修的（与上面哪个选项无关，独立缺陷）

1. **`missing` 不该算作刷新**：现在 `apply_heat_refresh` 对"档案里查不到"的 id 也推
   `heat_refreshed_at`，会让 `heat_age_h` 声称一次不存在的读数。应新增 `heat_ok_n`
   （成功读数次数）或让 `heat_age_h` 只认成功读数的时刻。
2. **`max_n=1` 说明"同一帖 4 次"从未发生** —— 4 次/14 天在设计上没错，但按现预算
   连第 2 次都轮不到。文案里"up to 4 times"必须和实际预算挂钩，不能写设计上限。

---

## 五、决策与实施（2026-10-18 20:40，owner 已批：D + A，C 作为可选参数，B 不单独做）

owner 定：**D + A，C 作为可选参数，B 不单独做**。以下按此实施（**未部署**）。

### 5.1 A —— 选帖口径换成"按可见度"

`post_store.heat_candidates()` 的池与排序全换了：

| | 旧 | 新 |
|---|---|---|
| 池 | 活跃 sub × 14 天 | 活跃 sub × **90 天**（= 榜的默认窗口） |
| 名次 | 无 | 每个 sub 内按 `score DESC, comments DESC, created_utc DESC` 算 `rn`，**只取 `rn <= 100`** |
| 排序 | `n ASC, refreshed_at ASC, created_utc DESC` | `n ASC, **rn ASC**, created_utc DESC` |
| 次数上限 | 一律 4 | 帖龄 ≤14 天 → 4；**更老 → 1** |

`rn` 排在时间之前的效果是**按名次横扫**：先刷完所有 sub 的 #1（215 条 ≈ 2 轮），
再刷所有 #2 …… **每个社区的头名帖在第一小时内就被修正**，而那正是用户第一眼看的数字。

老帖只刷 1 次是第二个要点：老帖赞数已定型，刷 4 次纯浪费；但它们的首次快照是"幼年值"，
**一次读数就能永久修正**。本节的诊断数据（`indiehackers` 90 天最高赞 51、
`NoStupidQuestions` 全库最高 2）说明这类误差就压在榜首上。

自校正：每轮都按**当前** score 重算 `rn`，所以刷过一批后真实的高分帖会浮进 `top_k`，
下一轮就被刷到 —— 不需要预先知道"哪些帖的分数是错的"。

**实测代价**（生产 1.18M 行 / 327k 行在池内）：**0.8 秒/轮**，30 分钟一次的调度腿可承受。

### 5.2 缺陷修复 —— `missing` 不再冒充"刷新读数"

新增列 `heat_ok_at`（**上次成功读数**时刻），与"尝试"彻底分开：

| 列 | 含义 |
|---|---|
| `heat_refreshed_at` | 上次**尝试**（兼作同帖防抖） |
| `heat_refresh_n` | 已**尝试**次数（cap 判定用它，防止无限重试） |
| `heat_ok_at` | 上次**真的读到**（读面 `heat_age_h` **只认它**） |

`apply_heat_refresh()` 返回值也从 `int` 改成 `dict{ok, miss, updated}`，让调用方分得清
"读到几条"和"试了几条"。

读面新增 `heat_attempts`，于是三种状态可辨：

- `heat_age_h=null` + `heat_attempts=0` → 从没试过
- `heat_age_h=null` + `heat_attempts>0` → 试过，档案里查不到这条帖
- `heat_age_h=0.5` → 半小时前真的读到过

这一条直接消掉了客户 §5.2 误判的土壤 —— 他看到的"刚刷过但 score=1"里，
"刚刷过"这一半以后再也不会假。

### 5.3 C —— `vibe_sub_top_posts(refresh=true)`

给"我就要现在这个数"的调用方：当场重读**这次要返回的前 `refresh_max` 条**（默认 50、
硬上限 50 = **1 个上游请求**），回写后重排返回。回执多一个 `refresh` 块
（`requested` / `candidates` / `refreshed_n` / `missing` / `skipped` / `elapsed_s`）。

刻意做小，不做无限量 —— 那是把调度腿的活搬进请求线程，会把 429 和被拖死的调用方一起引来。
近 10 分钟撞过 429 时直接让路（`skipped=rate_limited`），不阻塞、返回库里既有读数。

### 5.4 D —— 四处文案改成实话

`SKILL.md` / `SKILL.zh-CN.md`（各 2 处：`vibe_leads` + `vibe_sub_top_posts`）/
`docs/mcp-service-guide.md` / `mcp_server.py` 的 `heat_note` 与两处 docstring：

> 删掉 "recent posts are refreshed (up to 4 times within 14 days)"。
> 换成：**首次抓取快照 + 有限后台预算按榜上名次重读（榜头比榜尾准）+ `heat_age_h` 只认真读到的
> + 要现在准就 `refresh=true`**。

`publish/build_workbuddy_skill.py` 重跑，三个分发包（skill / expert / connector）同步，
`up to 4 times` 在 `publish/` 下已零命中。

### 5.5 验证

```
python -m py_compile 4 文件（post_store / heat_refresh / mcp_server / v3_scheduler） → OK
tests/test_top_posts.py            → ALL OK（19 组）
   新增 test_heat_visibility_first      按名次挑, 不按时间挑 （3 项）
   新增 test_heat_old_cap               老帖 1 次 / 近期帖 4 次 （2 项）
   新增 test_heat_age_only_counts_real_reads  heat_age_h 只认真读数 （3 项）
   新增 test_refresh_on_demand_helper   C 的端到端 + 429 让路 （4 项）
   新增 test_pg_placeholder_consistency PG 分支 %s 与参数个数对齐 （3 项）
tests/test_doc_contract_guards.py  → ALL PASS
mcp.list_tools()                   → 58，vibe_sub_top_posts 参数 9 个（含 refresh / refresh_max）
真实 PG 执行生成的 SQL（3 个 sub，psql -f）→ 正常返回 5 行 post_id
```

`test_pg_placeholder_consistency` 是这轮加的硬防线：本地一律跑 sqlite（`?`），
`is_pg()=True` 的那条分支平时**一行都没执行过** —— 这类错只会在部署后炸。

### 5.6 部署后要看的三件事

1. `run_log` 的 `heat_refresh`：新增 `ok=` 字段，应满足 `ok + missing = fetched`
2. 头一两轮跑完，`SELECT count(*) FROM post_store WHERE heat_ok_at > 0` 应 ≥ 200
   （≈ 215 个 sub 的 #1）—— 这是"每个社区的头名帖都修好了"的直接证据
3. `top_posts('indiehackers', 90)` 的榜首赞数应从 51 涨到合理量级

### 5.7 仍然没有解决的问题（诚实记账）

- **B 没做**：刷新能力仍是 4,800/天，面对 25k/天的入库量追不上。A 让这笔钱花在
  看得见的地方，但没有改变"总量追不上"这个事实。
- **老帖只刷一次**意味着：一条老帖若第一次读数失败（`missing`），它不会再重试，
  `heat_age_h` 永久为 null。这是刻意的取舍（防无限重试），代价是漏掉极少数。
- **`top_k` 是静态 100**：一个只有 30 条帖的小社区仍按 100 算（等于全刷），
  一个 3 万条的大社区只看前 100。若以后发现小社区刷得太勤、大社区不够，再改成按体量自适应。

## 六、这次核查用到的命令（可复现）


```bash
# 直连业务机（走 ProxyJump 的 alias 当前不通，见附注）
ssh -o ProxyJump=none -i ~/.ssh/vibedollar_ed25519 ubuntu@43.160.214.151

cd /opt/vibedollar && set -a && . ./.env && set +a && psql "$VIBEDOLLAR_PG_DSN" -Atc "
SELECT COUNT(*) FROM post_store WHERE created_utc >= extract(epoch from now())::bigint - 14*86400"
# → 255279  (14 天窗口)

SELECT COUNT(*) FROM post_store WHERE created_utc >= extract(epoch from now())::bigint - 86400
# → 25017   (每日入库)

SELECT COUNT(*) FROM post_store WHERE COALESCE(heat_refresh_n,0) > 0
# → 400     (累计刷新)

SELECT MIN/MAX 帖龄, COUNT(DISTINCT sub) FROM post_store WHERE COALESCE(heat_refresh_n,0)>0
# → 帖龄 0..2 小时, 77 个 sub

SELECT score, COUNT(*) ... WHERE COALESCE(heat_refresh_n,0)>0 GROUP BY score
# → score=1: 378, score=0: 21, score=2: 1

SELECT * FROM run_log WHERE event='heat_refresh' ORDER BY id DESC LIMIT 6
# → 4 轮全部 cand=100 fetched=100 missing=0
```

## 附注：运维 SSH 通道异常（一并报告，非本次改动引起）

本机 `~/.ssh/config` 里 `vibedollar` 被第二个同名 `Host` 块加了 `ProxyJump vibedollar-ops`，
而运维机 `43.160.194.26:22` 当前 **Connection reset**，导致 `ssh vibedollar` 失败
（`Connection timed out during banner exchange`）。绕过方式：`-o ProxyJump=none` 直连。
两个同名 `Host vibedollar` 块本身是配置隐患（ssh 按参数取首个命中值，行为依赖书写顺序），
建议合并成一个块、把 ProxyJump 改成可选的独立别名（如 `vibedollar-jump`）。

## 七、A 上线后重测（2026-10-18 21:55 CST，两轮真实数据）

**先纠正我自己两处判断错误**（都在本文前几节，已作废）：

1. **§二把「284 个 active sub」当成全量取货** —— 那是 `sub_monitor` 里自适应调度腿的到期队列；
   全量取货是 `pool-phase.service`（C2→C6→C2'→P1→P2 接力），24h 内实际有 5,307 个 sub 有帖入库。
   连带「余量 4.8 倍」也作废：那个 309/h 只是 tick 腿，接力腿自己塑形在 ≈1,200–1,400 请求/小时。
2. **"提高刷新预算会拖慢取货"这个前提是错的**（见 7.4）—— 我拿 tick 腿当分母了。

### 7.1 横扫实测（A 是否按设计工作）

| 轮次 | 时间 | 结果 | top1 覆盖 | top-20 覆盖 | top-100 覆盖 |
|---|---|---|---|---|---|
| 第 1 轮 | 21:23:06 | `cand=100 ok=100 t=4.4s` | 98 / 212 | 100 | 100 |
| 第 2 轮 | 21:53:42 | `cand=100 ok=100 t=4.1s` | **194 / 212 (92%)** | 198 | 199 |

已读行的名次分布：**rn=1 → 194 条，rn=2 → 4 条**。即每轮给每个 sub 取一条 #1，
**不重复刷同一批**；那 4 条 rn=2 是某些 sub 的 #1 因 cap/防抖被跳过时的顺延。
按此节奏 **第 3 轮（22:23）就能覆盖全部 212 个 sub 的榜首 ≈ 1.5 小时**。

### 7.2 候选池与周转（决定「扫完一遍要多久」的真实参数）

| 指标 | 实测 |
|---|--:|
| 活跃 sub | 215（其中 212 个在 90 天内有帖） |
| top-100 候选池 | **20,184 条** |
| ├ 老帖（>14 天，cap=1） | 7,004 条 |
| └ 近期帖（≤14 天，cap=4） | 13,180 条 |
| top-20 槽位 | 4,232 条 |
| **每天新进 top-100 的帖** | **3,059 条（15%/天）** |
| **每天新进 top-20 的帖** | **421 条（10%/天）** |
| 单轮耗时 | 4.1–4.4s（旧口径 3.6–15.8s，没变慢） |
| missing / ok | 200/200，**零缺失** |

### 7.3 扫完一遍要多久（静态 + 周转）

| 榜深 | 槽位 | 静态轮数 | 静态时间 | 含周转的每天需求 | 结论 |
|---|--:|--:|--:|--:|---|
| top-1 | 212 | 3 | **1.5 小时** | ~220 | ✅ 富余 |
| top-5 | 1,060 | 11 | **5.5 小时** | ~1,100 | ✅ 富余 |
| **top-20** | 4,232 | 42 | 21 小时 | **~4,653 /天** | ✅ **每天一遍够用** |
| top-100 | 20,184 | 202 | 4.2 天 | ~23,243 /天 | ⚠️ 约 **4.8 天一遍**，追不满 |

**这是本次改造最重要的结论**：`vibe_sub_top_posts` 默认 `limit=20`，正好落在
「每天能刷一遍」的档位 —— 用户实际看到的那 20 条，数字相对可信。

**cap=4 的真相**：老帖 7,004 条一次性刷完约 1.5 天；稳态后每天 4,800 次里约 3,059 次被
新入池帖的首刷吃掉，只剩 1,741 次做跟踪 → 13,180 条近期帖一轮跟踪要 7.6 天 →
**14 天内每条实际只能拿到 2–3 次，达不到 cap=4**。文案里已经不承诺 4 次，与实测一致。

### 7.4 ⚠️ 纠正：提高预算的真实成本极低

之前的顾虑「提预算会加剧上游限流」建立在错误基数上（把 tick 腿 309/h 当成全站）。
真实成本（`/posts/ids` 每 50 个 id 一次请求）：

| 目标 | 刷新条数/天 | 请求/天 | **请求/小时** | 占取货腿（~1,400/h） |
|---|--:|--:|--:|--:|
| 现状 BATCH=100 | 4,800 | 96 | **4** | 0.3% |
| BATCH=500 | 24,000 | 480 | **20** | 1.4% |

**即 top-100 做到每天一遍只需 +19 请求/小时 —— 相对 1,400/h 的取货负载是 1.4%。**
所以「B 会严重拖慢取货」不成立；真正的限制是我自己写死的 `BATCH=100` 常量，
不是上游配额。若要提，代价是每轮耗时从 ~4s 涨到 ~20s（30 分钟一次，占 1.2% 壁钟）。

### 7.5 新发现：榜头 6% 的帖已被删

两轮日志都是 `removed=6`：100 条榜头帖里 6 条在 Reddit 档案里标了 removal_type。
意味着榜单会显示僵尸帖（点进去是 [removed]）。目前读面**没有暴露这个信号** ——
`body_status` 只在 `include_body=true` 时才给出。可作为后续改进点（不影响本次结论）。
