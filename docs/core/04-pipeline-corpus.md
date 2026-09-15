> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 `docs/archive/`。
> 阶段名与常量**逐条对过线上看守脚本**（`_tools/pool_phase_supervisor.sh`）；标注：【实测】=读过码 / 查过库。

# 04 · 语料接力（C2 → C6 → C2' → P1 → P2）

## 1. 它是什么

一支**无人值守看守**（systemd `pool-phase.service` ← `_tools/pool_phase_supervisor.sh`，
日志 `/opt/vibedollar/_pool_phase.log`），把"把语料仓库养到可用"的 5 件事**按顺序自动接力**。
定调人：owner，2026-09-12。核心动机是**后面的阶段不能被前面无限期饿死**。

## 2. 五个阶段

| 阶段 | 干什么 | 关键点 |
|---|---|---|
| **1 · C2** | 体量回填（P0）：给目录里的 sub 补 `posts_90d` + 最新 100 帖 | 原逻辑「**全表** `fetched=0` 计数为 0 才进下一阶段」→ **已修正，见 §3** |
| **2 · C6** | 小 sub 区间补全：枚举 500–5,000 订阅的 sub 入目录（长尾） | **分带轮转**（§4）；有 **4h 硬预算** |
| **3 · C2'** | 新行体检 | **重跑同一支 C2 脚本** —— 它的选择条件本身就是 `fetched=0`，所以 C6 刚写入的行**自动被接手**，无需新脚本 |
| **4 · P1** | 浅池达标（分档封顶） | `shallow_pool_sweep` 在 C2 在跑时 **REFUSE（退出码 3）** |
| **5 · P2** | 深池（hot：3,000 帖 + 3,000 评论） | 同上 |

## 3. ★ 门控口径（本会话最重要的更正）

⚠️ **旧口径（错）**：阶段 1「轮询到**全表** `fetched=0` 为 0 才进下一阶段」，C2' 同样按全表判完成。
**后果**：我们自己的 sub 只有**几百个**，而目录里有**几万个**新增 sub 永远补不完 → **P1/P2 被无限期饿死**。

✅ **现口径**：门控 = **"在用 sub"**，不是全表。

```sh
plan_left()     { ... WHERE COALESCE(fetched,0)=0 AND ${C2_ACTIONABLE} AND ${IN_USE_SQL}; }   # 门控用这个
plan_left_all() { ... WHERE COALESCE(fetched,0)=0 AND ${C2_ACTIONABLE}; }                        # 只用于日志对照
```

- `C2_ACTIONABLE="over18 = 0 AND (num_posts >= 50 OR num_posts < 0)"` —— 叠加"**C2 可处理**"口径，
  与 `backfill_sub_catalog` 的 `USABLE` **同口径**。
- **为什么必须加**：不加的话，3 行不可处理的 sub（实测 3 行）会让阶段 1 **永远等不到 0**，
  白耗 **8 小时**预算，P1/P2 照样被拖住。
- ⚠️ **读日志的坑**：日志同时打印「在用待补」和「全表待补」两个数。
  **看到「全表 52.2% 未完成」不等于阶段 1 卡住** —— 那只是日志对照项。
  **判活只看"在用待补"。** 本会话曾把 C6 的尾部日志当成 C2 状态读错一次。

> **⚠️ 口径边界（2026-09-15，owner 定调）**：本节里"P1/P2 会被饿死"是**语料接力内部**的
> 阶段先后问题（数据供应），**不是**面客的交付问题。服务端已收缩为**仅数据供应** ——
> agent 端与 APP 端直接关联、自己取用，**"某个订阅有没有被喂到"不再是服务端的失败模式**。
> 因此巡检里那条**逐订阅"饿死订阅 N 个"判据已于 2026-09-15 删除**
> （`opt.starv` + `inspect.py` 的渲染行；该判据历史上反复误报营销订阅）。
> **不要再加回来**；数据**供应**侧健康看 `ops_check` 的 §14b（`catalog_c6` 分带推进）与 `data` 段。

## 4. C6 分带轮转（本会话新增）

**问题**：C6 原来一口气从最小 sub 往上扫，**单带占住接力**，后面阶段被饿死。

**做法**：把 sub 按订阅数切成 **8 个带**，状态落表 `sub_catalog_band_state`（见 `docs/core/02` §3.3）：

- **每翻一页写一次** `cursor`（所以"有没有在动"看 `last_progress_at`）；
- 整带走完写 `last_pass_done_at` / `passes`；
- **切带依据 = "最久没动"**（`bands_stale_n()` 按 `last_progress_at` 排序）；
- 相关开关：`scripts/sub_catalog.py --band auto|<name>`、`--band-list`。

**实测效果（本会话）**：跑了 5 个带（`50-100` `100-500` `5k-10k` `10k-50k`），
`sub_catalog` **95,217 → 97,707**；`bands_stale_24h` **6 → 4 → 3**。

## 5. 硬预算：谁都不能独占接力

| 阶段 | 预算 | 变量 |
|---|---|---|
| 1 · C2 | **8 小时**（48 轮 × 600s） | `WAIT_C2_MAX_ROUNDS`（默认 48） |
| 2 · C6 | **4 小时** | `C6_MAX_SECONDS`（默认 14400） |

- C6 打到预算会写**预算戳** `/opt/vibedollar/_sub_catalog_c6.budget_hit` → 下次从**别的带**开始。
- 阶段 1 到点即继续（不等满），把"在用待补"数量记进日志再往下走。
- C2 仍在跑时，P1/P2 带 `--allow-concurrent`（**owner 已定"不加跨进程令牌桶"**，靠各自 429 退避）。

## 6. 速率、退避、自愈

- **总速率**：C2/C2' 与取货脚本按 `--min-interval` 塑形，约 **1,200–1,400 请求/小时**；tick 另占约 **212/h**。
- **撞 429**：C2 由**自身看守退避**；取货脚本**退出码 3** → 本看守**冷却 20 分钟**重试。
- `rc=3` **有两种含义**（429 / C2 REFUSE）—— 脚本里刻意合并处理。
- **自带兜底告警**：C2 还有剩余、但 **>2 小时零进展** → 发邮件（"语料接力停滞"）。
  排查入口写在告警正文：`tail -50 /opt/vibedollar/_pool_phase.log`。

## 7. 上游数据源（ArcticShift）

- 无 key；**并发 2 就 429**。**只做拉取**，搜索/匹配全在 PG 内。
- 【已知缺口】`vibedollar_v2/pipeline/providers/arctic_shift_provider.py` 的 `_get()`
  **不记录上游响应正文** → 上游报错时只能看到状态码，排查困难（`scripts/sub_catalog.py` 已修，provider 未修）。

## 8. ★ 坑：422 不是"深翻页硬上限"

**旧结论（错）**：接口有深翻页硬上限。
**实测**：`422 {"data":null,"error":"Timeout. Maybe slow down a bit"}` = **上游超时**，不是页数上限。

- 触发误判的两个原因：①日志里 URL 被 `url[:90]` 截断，**恰好截在 `&limit=100` 之前**，
  看起来像"翻到某页就被拒"；②**没记录响应正文**，只有状态码。
- **顺带更正**：`posts/search@@ 的 `limit=100` **是 200 OK**，page size **不需要改**；
  C2 的"bucket"是**本地 DB 选择器**，**不是** API 参数（`scripts/backfill_sub_catalog.py` 无需改 page size）。
- 修复：`sub_catalog.py` 改为**记录上游响应正文 + 不再截断 URL**。

## 9. 判活速查

| 想看什么 | 看哪里 |
|---|---|
| 接力到哪一阶段 | `_pool_phase.log` 最后一条「阶段N」 |
| C2 是否卡住 | **"在用待补"** 数 + 2 小时停滞告警（**别看全表**） |
| C6 是否在动 | `sub_catalog_band_state.last_progress_at`（**不看** `_sub_catalog_c6.cursor` 的 mtime） |
| C6 打到预算没 | `/opt/vibedollar/_sub_catalog_c6.budget_hit` 是否存在 |
| 目录长没长 | `SELECT count(1) FROM sub_catalog` |
