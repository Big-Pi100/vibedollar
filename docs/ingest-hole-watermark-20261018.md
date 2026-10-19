# 取货漏帖调查：水位跳跃造成成片永久空洞（2026-10-18 23:20）

**一句话**：`post_store` 里存在**成片的永久空洞**，不是零散丢帖。r/sideproject 在 67–72 小时前
有整整 6 小时、约 300 条帖**一条都没入库**。根因是**单页 100 条 + 水位跳到最新**这个组合：
任何一次取货延后，恢复时只拿最新 100 条，中间全部永久丢失。

**而这不影响 48 小时延迟方案的价值，但它必须排在延迟之前修。**

---

## 一、证据链（三步，可复现）

### 1.1 上游 vs 库里，12 小时窗口对比

| sub | 拉取间隔 | 上游 12h | 库里 12h | 覆盖率 |
|---|--:|--:|--:|--:|
| sideproject | 5 min | 539 | 209 | **39%** |
| pchelp | 25 min | 146 | 119 | 82% |
| pcmasterrace | 15 min | 190 | 58 | **31%** |

间隔只有 5–25 分钟，一次正常只产 2–3 条 —— **远低于单页 100 条上限**。所以漏帖不是
"频率不够"，是别的原因。

### 1.2 按 post_id 逐条比对（r/sideproject，12 小时窗口）

```
上游原始行            538
其中 removed/deleted   19   (3.5%，我们本来就该跳过的)
库里已有              209
缺失                  329
缺失中未被删且有作者   310   ← 真正漏掉的
```

**漏掉 310 / 519 条可入库帖 = 60%。**

### 1.3 按小时拆开看 —— 这就是决定性证据

```
hour_offset   上游   库里   覆盖
      72h       39      3     8%
      71h       66      2     3%
      70h       54      0     0%   ← 完全空洞
      69h       56      0     0%   ← 完全空洞
      68h       48      0     0%   ← 完全空洞
      67h       47      2     4%
      66h       43     38    88%   ← 突然恢复
      65h       36     36   100%
      64h       27     27   100%
      63h       34     34   100%
```

**成片 6 小时全空，然后一刀切回 100%**。这不是"零散漏"，是"整段跳过"。

---

## 二、根因：单页接口 + 水位跳最新

### 2.1 水位是什么（代码事实）

`sub_pull_state.last_max_utc`（INTEGER），语义 = **上次拉到的帖里最新的 `created_utc`**：

```python
# post_store.pull_sub
max_utc = 0
for p in posts:
    if int(p["created_utc"]) > max_utc: max_utc = int(p["created_utc"])

# sub_pull.tick_once
c2.execute("UPDATE sub_pull_state SET last_max_utc=? WHERE sub=?", (res["max_utc"], sub))
after_ts = int(last_max_utc) if last_max_utc else None
res = post_store.pull_sub(sub, provider, days=_days, after=after_ts)
```

它是 **`after` 下界**，含义是"我只要比这个新的"。**单向推进、不可回头。**

### 2.2 漏帖是怎么发生的

tick 腿走的是**单页**接口：

```python
url = f".../posts/search?subreddit={q}&limit={min(limit*2,100)}&after={after}&sort=desc"
```

`sort=desc` = 取窗口内**最新**的 100 条。于是：

1. 某次取货延后（429 / 调度延迟 / 服务重启 / sub 被顺延），水位停在 T0
2. 累积到恢复时，窗口 `[T0, now]` 里已有约 300 条
3. 一次只返回**最新 100 条**
4. 水位跳到"最新那条"
5. **中间 200 多条因为 `after` 已越过它们，永久丢失**

**注意事项**：这**不是**"`before` 加了 48 小时"能修的问题。给窗口加 `before=now-48h`
只会让"最新"变成 `now-48h`，漏掉的仍然是窗口里更老的那一段 —— **空洞照旧，甚至更大**
（因为窗口更容易累积）。

### 2.3 对照：P2 深池用的是不会漏的接口

`vibedollar_v2/pipeline/providers/arctic_shift_provider.py:265 _roll()`

> 逐页 limit=100 sort=desc，**每页取本页最老 created_utc - 1 作下页 before**；到窗口边界/拉空/cap 停。

它是**游标往回翻**，天然不会跳过任何区间。**P2 深池一直用这个，只有 tick 那条腿用了会漏的单页版。**
这是两条腿实现不一致造成的，不是设计必然。

---

## 三、影响面

### 3.1 已确证
- r/sideproject：12 小时窗口漏 60%，成因是 6 小时全空

### 3.2 全站估算（纯数据库查询，144 小时窗口）

活跃 215 个 sub 中，产量够看（中位 ≥5 条/小时）的只有 **14 个**。这 14 个的 2,016 个小时格里：

| 指标 | 值 |
|---|--:|
| 明显偏低的格子（有帖但 < 中位 20%） | 46 |
| 完全为 0 的格子（高产 sub 内） | 见下表 |
| 估算丢失帖数 | **约 12,118 条 / 6 天** |

受损最重的 10 个 sub：

| sub | 中位/小时 | 144h 中为 0 的小时 | 估算漏帖 |
|---|--:|--:|--:|
| sideproject | 39 | 14 | 1,195 |
| pchelp | 6 | **62** | 364 |
| skincareaddiction | 6 | 51 | 347 |
| depression | 6 | 48 | 331 |
| adhd | 6 | 49 | 313 |
| buildapc | 6 | 33 | 267 |
| legaladvice | 5 | 38 | 264 |
| techsupport | 6 | 22 | 258 |
| chatgpt | 6 | 26 | 248 |
| careerguidance | 6 | 25 | 237 |

> ⚠️ **诚实标注**：表中"为 0 的小时"只证明**库里那小时没有帖**，不等于全部是漏的——
> 也可能是该 sub 自然低产（小社区本来就有整小时无人发帖）。**只有 sideproject 做过上游比对**。
> 要确认其余 sub，需要逐个做同样的上游对比。

### 3.3 这个问题的层级

语料库是**所有功能的根基**——线索匹配、打分入池、热帖榜、热度刷新全部依赖它。
漏掉的帖不会被匹配、不会成为候选、不会出现在榜上。**这比"热度排序不准"严重一个量级。**

可能也是巡检里 🟡「post_store 连续 6 天净减」的部分成因（取货少量、清理按保留期足量删）。
这一点需要单独验证，不能直接归因。

---

## 四、修复方案（按顺序，不可颠倒）

### 第 1 步：把 tick 腿换成不会漏的取货（这是根基）

三种做法，从轻到重：

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| **1a** | tick 腿改用 `_roll(cap=...)` | 代码已有，P2 长期在用，逐页往回不漏 | 单个 sub 一次可能多几次请求（但当前上游只用了 17% 预算，扛得住） |
| **1b** | 保留单页，但**拉满时不让水位跳过去**：若返回条数 == limit，水位只推进到"本页最老那条 - 1" | 改动最小 | 需要循环重拉直到不满，等价于自己做分页 |
| **1c** | 水位从"一个点"改成"已覆盖区间 `[lo, hi]`" | 最彻底，任何缺口都能重放 | 要加列/迁数据，`upsert` 幂等本来就支持重放 |

**推荐 1a**：现成的、验证过的实现，改动局限在 `sub_pull.tick_once` 的调用处。

### 第 2 步：验证空洞是否闭合

修完跑一次同样的三步比对（上游 vs 库里，按小时）。**当 sideproject 的 12 小时覆盖率从 39% 回到 95%+，才算修好。**

### 第 3 步：再做 48 小时延迟

理由：延迟会把窗口上界固定往后移，**在漏帖没修之前做，只会让空洞更大**。
修好之后，延迟只是"窗口右边界平移"，不再有累积风险。

---

## 五、对热度刷新（A 方案）的影响

这不改变 A 的结论，但要重新排优先级：

- A 解决的是"**已入库的帖**里，谁的分数值得重读"——**在漏帖面前是次要问题**
- 你提的"延迟取货替代刷新"依然成立（48h 定型，实测 p90 涨幅 = 1.00），但它依赖
  **取货本身不能漏**
- 我今晚加的 `heat_ok_at` / 横扫 / cap 分档，如果最终走"延迟取货 + 退役刷新"，全部是过渡件

**建议顺序**：先修取货完整性（1a）→ 验证闭合 → 再决定 48h 延迟 → 最后清理刷新腿。

---

## 六、复现命令

```bash
# 三步比对都在业务机上跑（只读，不写库）
ssh vibedollar 'cd /opt/vibedollar && set -a && . ./.env && set +a && \
  PYTHONPATH=/opt/vibedollar venv/bin/python /tmp/<脚本>.py'
```

关键点：用 `provider._roll("posts", sub, days=1, cap=6000, after=A, before=B)` 拿上游全量
（它逐页往回，不漏），再用 `post_id` 逐条查库里有没有 —— **不要只比总数**，总数会被
removed/deleted 混淆。

---

## 七、修复已实施（2026-10-18 23:40，未部署）

### 7.1 改法：`sort=asc` —— 让水位只推进到"已连续覆盖的上界"

**方案取舍**：报告 §四 列的 1a（换 `_roll`）/ 1b（拉满不跳水位）/ 1c（水位改区间）里，
实际选了**更小的一刀**：保持单页接口，只把排序从 `desc` 换成 `asc`。

| | `desc`（原） | `asc`（现在） |
|---|---|---|
| 取什么 | 窗口内**最新** limit 条 | 窗口内**最老** limit 条 |
| 水位推进到 | "本批**最新**那条" | "本批**最新**那条"（= 已连续覆盖的上界） |
| 窗口 >limit 时 | **中间永久丢失** | 剩多少下轮接着拉，**不漏** |

关键洞察：**同一个 `max_utc` 写法，在 asc 下语义正确，在 desc 下就是丢数据的元凶**。
水位字段不用改、表结构不用改、区间水位也不用上 —— 只改排序方向。

**实测确认**：`sort=asc` 返回窗口内最老的帖（sideproject 72h 前那小时，asc 给出
1792077903/982/985，desc 给出 1792081466/376/329）。上游只接受 `asc|desc`，不认 `score`。

### 7.2 三个文件的改动

| 文件 | 改动 |
|---|---|
| `providers/arctic_shift_provider.py` | `fetch_subreddit_posts(..., order="desc")`；URL 用 `sort={_order}` |
| `pipeline/post_store.py` | `pull_sub(..., order="desc")` 透传（默认不变，回填腿不受影响） |
| `pipeline/sub_pull.py` | tick 腿调用改 `order="asc", limit=100`，并写明为什么不是优化而是必须 |

**顺带修掉的浪费**：原来 URL 取 100 条、循环 `>= limit`（50）就 break → **每次只入库 50 条**，
一半额度白扔。asc 模式下每页都是"连续覆盖的一段"，吃满 100 更划算。

### 7.3 回归测试：`tests/test_pull_leak.py`（新）

用假 provider 模拟"窗口里积了 300 条、每轮只能吃 100 条"：

| 用例 | 断言 |
|---|---|
| `test_desc_loses_the_middle` | **desc 5 轮只覆盖 100 条** —— 把 bug 钉死，防以后悄悄改回 desc |
| `test_asc_covers_everything` | asc 4 轮（净 99/轮）覆盖全部 300 条，id 集合完全相等 |
| `test_asc_watermark_never_jumps` | 每轮水位只前进 99 个间隔，不跳跃 |
| `test_url_carries_sort_asc` | URL 真的带 `sort=asc`；不传 order 仍是 desc |
| `test_pull_sub_passthrough` | `pull_sub` 把 order 透给 provider |

> `>=` 语义下每轮边界那条会重取一次（净推进 99 条/轮）。这是**刻意**的：
> 宁可重取一条，也不能用 `wm+1` 跳过同秒发布的多条帖。

### 7.4 已知边界（诚实记账）

- **不补历史空洞**：改动只防未来。已存在的 67-72h 空洞要靠 P2 的 90 天轮转覆盖。
- **冷启动变慢**：新 sub（水位=0）走 asc 会从窗口最老端开始追，看到最新帖晚几轮。
  取舍是"正确性优先"；深度回填本来就归 P2 的 roll 腿，不靠这里。
- **评论腿有同类但更严重的问题**：`fetch_subreddit_comments` 也是 `desc + after`，但它的
  水位用的是 `comment_store.MAX(fetched_at)`（**入库时刻**，不是内容时间）—— 光换 asc
  救不了，得把水位改成内容时间才有意义。**本次未动**，需单独评估。

### 7.5 验证结果

```
py_compile（3 改文件 + 1 测试）      → OK
tests/test_pull_leak.py             → ALL OK（9 项）
tests/test_top_posts.py             → ALL OK
tests/test_doc_contract_guards.py   → ALL PASS
tests/test_g1_g8_guards.py          → 全部通过
其他 fetch_subreddit_posts 调用方    → 7 处均不传 order → 默认 desc，语义不变
```

**未部署**。部署后需要验证：sideproject 12 小时窗口覆盖率从 39% 回到 95%+
（用 §一 的三步比对重跑）。

---

## 八、评论腿同类修复（2026-10-18 23:55）

### 8.1 评论腿的问题比帖腿更深一层

| | 帖腿 | 评论腿 |
|---|---|---|
| 排序 | `desc`（取最新） | `desc`（取最新） |
| 水位来源 | `sub_pull_state.last_max_utc`（**内容时间** created_utc） | `comment_store.MAX(fetched_at)`（**我们的入库时刻**） |
| 水位用途 | 当 `after` 过滤 —— 同量纲 ✓ | 当 `after` 过滤，**上游按 created_utc 过滤 ✗ 量纲错位** |
| 兜底 | 无 | 减 6 小时 overlap 硬凑（`COMMENT_FETCH_OVERLAP_S`） |

所以评论腿有**两个**错叠在一起：`desc + 水位前进` = 中间成片丢（与帖腿同一个 bug），
外加 `after` 用的是我方时钟、上游按内容时间过滤 —— 实际覆盖只剩"上次入库前 6 小时"。

### 8.2 为什么不直接聚合 `comment_store.created_utc` 当水位

`tests/test_comment_ts_fallback.py` 的 G7 原本**专门锁定**旧设计，理由写在代码里：
**存量评论里 78% 的 `created_utc` 为 0**（V1 时代的老数据），聚合出来是 0 = 没有水位。

这个理由成立，所以新设计**不从历史引导**：

| | 旧 | 新 |
|---|---|---|
| 水位存哪 | `comment_store.MAX(fetched_at)`（每次聚合） | **新表 `comment_pull_state.last_max_utc`** |
| 水位涵义 | 我们的入库时刻 | **内容时间 created_utc（已连续覆盖的上界）** |
| 谁推进 | 自动（入库即有 fetched_at） | **拉取成功后由本批 `max_utc` 推进**（`_save_comment_state`，单调取 max） |
| 首轮 | 冷启动拉 30/90 天 | 引导起点 `now - 6h`（等价旧覆盖窗，**不回填历史**） |

好处：`created_utc` 全 0 的存量**完全不参与**水位计算，不触发"水位=0 → 永远冷启动"。
另外 comment_store 只有 `(lower(sub), fetched_at)` 索引，**没有 `(sub, created_utc)`** ——
逐 sub 聚合会全扫 1900 万行，这也是不能靠历史引导的第二个理由。

### 8.3 改动清单

| 文件 | 改动 |
|---|---|
| `sub_pull.py` | 新表 `comment_pull_state`；`_comment_last_fetch` → `_comment_state` / `_save_comment_state`；`comment_after_and_skip(last_pull_at, last_max_utc, now, ...)` **重写**；`_comment_tick_one` 改 `order="asc"` + 成功后回写水位；`COMMENT_PAGE` 50→100 |
| `post_store.py` | `pull_comments_sub(..., order="desc")` 透传 |
| `arctic_shift_provider.py` | `fetch_subreddit_comments(..., order="desc")`，URL 用 `sort={order}` |
| `tests/test_comment_tick.py` | C1–C7 按新语义重写（18/18 PASS） |
| `tests/test_comment_ts_fallback.py` | G7 从"锁定 fetched_at 水位"改成"锁定新设计 + 三条理由" |

### 8.4 测试

```
tests/test_pull_leak.py        ALL OK（14 项，新增 4 组评论用例）
  test_comment_desc_loses_the_middle   desc 4 轮只覆盖 100/300 —— 钉死 bug
  test_comment_asc_covers_everything   asc 4 轮覆盖全部 300，id 集合相等
  test_comment_pull_passthrough        order 透传 / 默认仍 desc
  test_comment_url_carries_sort_asc    URL 真带 sort=asc
tests/test_comment_tick.py     18/18 PASS（C1–C7 按新语义重写）
tests/test_comment_ts_fallback.py  23/24（唯一红的 G1 是**改动前就红**的 metrics.py:65，
                                   已在干净树上复现确认，非本次引入）
```

### 8.5 仍是已知边界的

- **不补历史空洞**：只防未来。存量缺口靠 P2 的 roll 轮转覆盖。
- **引导起点 `now-6h`**：首次接管时不回填更早的评论（与旧行为等价，不是退步）。
- **`test_app_advice_chips` / `test_comment_url_absolute`(G4) / `test_c6_locked_band` 的红**
  同样是改动前就有的（干净树对比确认），本次未触碰。

---

## 九、部署（2026-10-18 23:41 CST 已上线）

**走 `scripts/deploy_python.py`**（不手工 scp），一次装 3 个文件：

```
vibedollar_v2/pipeline/sub_pull.py
vibedollar_v2/pipeline/post_store.py
vibedollar_v2/pipeline/providers/arctic_shift_provider.py
```

| 检查 | 结果 |
|---|---|
| 双端 md5 | 3 文件线上 = 仓库（`87643c3ecf61` / `aaed14c408e7` / `1557501e52cd`） |
| 漂移 | **0 / 不可执行 0 / 缺失 0** |
| 停机 | **对外 ≈0** —— 保活实例顶住，主 unit 重启 0.2s（mcp-server PID → 1525045 / v3-backend → 1525042） |
| 清单 | 这 3 个文件只在**反向期望集**（比对存在性、不比 md5），故清单内容未变、无需单独提交 |
| 备份 | `backup/deploy_20261018_234123/` |

**上线后验证（部署 + 4 分钟）**：

```
新表                      comment_pull_state 已建
评论水位                 7 个 sub 已写入（4 → 7，持续增长）
部署后 ok=0 的事件        **零**（无异常、无 429）
帖腿                     22:42–23:45 连续 pulled=2/3/0，节奏正常
```

**待观察项（需要数小时）**：

1. `comment_pull_state` 应逐步涨到 ~284 个活跃 sub（受 `COMMENT_MIN_INTERVAL_S=30min` 节流）
2. 重跑 §一 的三步比对：**r/sideproject 12 小时覆盖率从 39% → 95%+**
3. 观察 `post_store` / `comment_store` 的逐小时入库是否还出现成片 0（§三 的洞）

---

## 十、全量评论轮转腿（2026-10-18 00:10，owner: "修复要全量 sub 覆盖"）

### 10.1 为什么必须加这条腿

修完 asc 之后我又犯了一次同样的错：**只盯着 284 个 active sub**。实测覆盖率：

| 面 | 7 天内有入库的 sub | 总 sub | 覆盖 |
|---|--:|--:|--:|
| 帖 | 15,686 | 41,837 | 37% |
| 评论 | **738** | 55,709 | **1.3%** |

评论面 98.7% 的 sub 一周没动。原因是增量名单只有两个来源：
`comment_anchor_subs()`（订阅面 ∪ 池内 active）≈ 284。其余 3.7 万 sub 的评论只在
**低于分档帽（300/800/1500）**时被 P2 补一次，补满即停 —— 那是"填充"，不是"保鲜"。

### 10.2 设计

| 维度 | 做法 |
|---|---|
| 名单 | **我们已有帖的 sub**（`post_store` distinct sub，≈4.2 万），SEED 进 `comment_pull_state` |
| 轮转键 | `last_pull_at ASC`（空串 = 从未拉过，排最前），靠排序天然错开 |
| 拉取 | 复用 tick 腿同一套：`comment_after_and_skip` + `order="asc"` + `_save_comment_state` |
| 引导 | 从未拉过 → `after = now - 6h`（与 tick 腿一致，不回填历史） |
| 预算 | `COMMENT_SWEEP_PER_RUN = 25` / `COMMENT_SWEEP_INTERVAL = 300s` = **300 请求/小时**（≈现有负载 1,400/h 的 +21%）；41,837 个一轮 ≈ **5.8 天** |
| 让路 | 近 10 分钟撞过 429 → 整轮跳过；撞 429 立即收尾、不写状态 |
| 开关 | `COMMENT_SWEEP_ENABLED=False` 或 `COMMENT_SWEEP_PER_RUN=0` 即整腿关闭 |

**一个必须处理的开销**：seed 要在 228 万行的 `post_store` 上做一次
`SELECT DISTINCT lower(sub)` —— 生产实测 **11.7 秒**。所以：

1. 成功灌入后行数涨到 ~4.2 万，`COMMENT_SWEEP_SEED_MIN=1000` 会挡住后续调用
2. **失败也别每轮重试** —— 加了进程内 `_SEED_TRIED` 一次性标记（否则每 5 分钟卡 12 秒）

### 10.3 与 tick 评论腿的分工（两条腿，不是一条）

| | tick 评论腿 | 全量轮转腿（新） |
|---|---|---|
| 作用域 | ~284 active | ~41,837（我们已有帖的 sub） |
| 节奏 | 30 分钟 ~ 1 小时 | 5.8 天一轮 |
| 目的 | 订阅面新鲜度 | 语料面覆盖率 |
| 水位 | `comment_pull_state.last_max_utc` | 同左（共用，靠 `last_pull_at` 错开） |

### 10.4 测试：`tests/test_comment_sweep.py`（新，sqlite 桩，无网络）

```
S1-S3 seed:  灌入 5 个有帖 sub / 幂等 / 空 sub 不收
P1-P4 pick:  从未拉过最优先 / 其次最久 / limit 生效 / limit=0 即关
T1-T8 tick:  拉 3 个 / 全部 order=asc / bootstrap=now-6h / 写 last_pull_at /
             水位被本批 max_utc 推进 / 第二轮按轮转换人 / 429 让路 / 关闭开关
→ ALL OK（16 项）
```

回归：`test_pull_leak` ALL OK、`test_comment_tick` 18/18、`test_top_posts` ALL OK、
`test_doc_contract_guards` ALL PASS、`test_g1_g8_guards` 全通过。
`test_comment_ts_fallback` 仍是 23/24（唯一红的 G1 是改动前就有的）。

---

## 十一、全量评论轮转腿上线（2026-10-19 00:05 CST）

**部署**：`scripts/deploy_python.py` 装 2 文件（`sub_pull.py` / `v3_scheduler.py`）。

| 检查 | 结果 |
|---|---|
| 双端 md5 | `792bf7301615` / `eb6921e1e68b`，与仓库一致 |
| 漂移 | **0 / 0 / 0** |
| 停机 | **对外 ≈0**（mcp-server 1533528 / v3-backend 1533526） |
| 备份 | `backup/deploy_20261019_000520/` |
| 服务 | mcp-server / v3-backend / pool-phase 全 active |

**名单灌入（seed 在生产 PG 上真跑通）**：

```
roster_rows = 42,376     (seed 42,326 + 原有 50)
首轮 comment_sweep 00:07:50:
  picked=25 swept=25 new=221 errs=0 seeded=42326 rl=0 t=69.6s
```

- seed 自己跑在了调度器第一轮里（`_SEED_TRIED` 保证只付一次），耗时含在那 69.6s 里
- 25 个 sub、221 条新评论、**零错误、零 429**
- 评论入库速率：近 10 分钟 **449 条 / 15 个 sub**（改造前 24h 才 299 个 sub）

**一个要盯的指标**：首轮 69.6s（含 12s seed），后续约 **55s/轮**，即占用调度循环
**约 18%**（`_ARCTIC_LOCK` 串行，25 sub × 2.3s）。目前三腿合计锁占用 ~36%，仍有余量；
若发现取货腿被拖慢，把 `COMMENT_SWEEP_PER_RUN` 降到 15、`INTERVAL` 到 180s（同样 300/h，
但单轮只占 35s）即可。

**部署后错误核对**：`ok=0` 只有 `pipeline_blocked` 36 条，原因是
`gate=no_keywords,no_sub_list`（某订阅没有词表/清单）—— **存量问题**：
17:00 那个小时也是 36 条，与本次改动无关。

**下一步要看（≥24 小时）**：

| 指标 | 现在 | 目标 |
|---|---|---|
| `comment_pull_state` 有 `last_pull_at` 的行 | 55 | 逐步涨到 42,376（5.8 天） |
| 7 天内评论有入库的 sub | 738 | **≥ 40,000** |
| 首轮 25 sub 的 `new` 均值 | 221/25 ≈ 8.8 条/sub | 观察是否随轮次下降（说明补水完成） |

---

## 十二、上线 11 小时后的复核（2026-10-19 11:40）

### 12.1 漏帖修复：**确认生效**

修复后窗口（now-10h ~ now-8h，即 10-19 01:40–03:40）的上游逐条比对：

| sub | 修复前覆盖 | **修复后覆盖** |
|---|--:|--:|
| sideproject | **39%**（209/539） | **100%**（119/119） |
| pcmasterrace | **31%**（58/190） | **100%**（32/32） |
| pchelp | 82%（119/146） | **100%**（32/32） |

`asc` + 水位只推进到"已连续覆盖的上界"这个改法成立，成片空洞止住了。

### 12.2 覆盖率扩张

| 指标 | 改造前 | 现在（+11h） |
|---|--:|--:|
| 评论 7 天有入库的 sub | 738 | **1,765** |
| 帖 7 天有入库的 sub | 15,686 | **18,371** |
| `comment_pull_state` 已轮转 | — | **2,732 / 42,377** |
| 其中真有水位（读到过） | — | 685 |

轮转速率为 **约 238 sub/小时**（实测 8–9 轮/小时 × 25），比设计的 5.8 天慢一些 ——
按此速度全量一轮约 **7.4 天**（每轮实际耗时 130–150s，不是设计时估的 80s）。

### 12.3 今天发现并修掉的两个问题（都是我昨晚引入的）

**① `_comment_last_fetch` 悬空引用（我漏改的调用点）**

昨晚把水位函数换成 `_comment_state` 时删掉了 `_comment_last_fetch`，但
`refresh_stale_comments:752` 还在调它 → 该腿 11 小时里**静默失败 8 次**
（`name '_comment_last_fetch' is not defined`），锚点深刷从未真正执行。

修：新增 `_comment_last_pull_map` 读 `comment_pull_state.last_pull_at`（我们的拉取时刻，
与"陈旧"判据同义），不再扫 `comment_store` 的 1900 万行。
回归测试加了两条：`refresh_stale_comments(dry_run=True)` 必须能跑到取水位（直接抓 NameError）
+ 静态护栏（源码里不许再有该函数的**调用**）。

**② 轮转腿曾经阻塞主循环 → 已线程化**

同步跑在主循环里时，一轮 25 个 sub 要 50–139s，循环从 31 轮/小时掉到 18–20 轮/小时。
已挪到独立守护线程 `_comment_sweep_worker`（照心跳线程的先例）。

### 12.4 ⚠️ 同时纠正我自己的一个误判

我在修复提交里写"帖腿拉取节奏被连带打慢 **42%**"——**这个说法不准确**，那是拿**轮次**在比：

| | 昨晚基线 | 现在 |
|---|--:|--:|
| 主循环轮次/小时 | 31 | 18–20 |
| **每小时实际拉到的 sub 数** | 309 | **304–318** |
| 284 active 中 ≤1h 拉过 | 240 | **238** |
| ≤6h / ≤24h | 275 / 284 | **276 / 284** |

轮次少了，但**每轮拉的 sub 变多（10 → 17）**，净吞吐与订阅面新鲜度都没变。
真正的代价是**其他 60s 节奏的腿（如 fresh_post）跟着变慢**，而那条腿的产出本就接近 0
（新鲜层候选 265/137,064），影响可忽略。

### 12.5 仍要盯的

| 项 | 现状 | 期望 |
|---|---|---|
| 评论 7 天覆盖 | 1,765 | 7.4 天后 ≈ 42,000 |
| `comment_pull_state` 已轮转 | 2,732 | 稳步涨到 42,377 |
| `comment_refresh` 错误 | 部署后 **0** | 保持 0（该腿每 ~1.5h 跑一次，需再观察几轮） |
| 每轮 130–150s | 占用锁 ~20% | 若帖腿吞吐下降，把 PER_RUN 降到 10–15 |
| `pipeline_blocked` 84 条 | 存量 `gate=no_keywords` | 与本次无关（17:00 那小时也是 36 条） |
