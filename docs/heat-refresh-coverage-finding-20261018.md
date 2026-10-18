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

## 五、这次核查用到的命令（可复现）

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
