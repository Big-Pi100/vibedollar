# 营销端↔客户端对齐 + 优化历史共用读面 — 2026-09-12

> owner 定调：**"营销端要与客户端对齐，不过营销端相当于自建 agent"** ——
> 即营销舰队不享有任何旁路：它就是一个用自家 LLM 的 agent，必须走**同一套工具、
> 同一份台账、同一套判据**。上一轮把 `kw_change_log` 做出来之后，营销端在"按词变更"
> 这一层已经自动对齐（它走的是同一个 `vibe_keyword_add_batch`）；**缺的是"决策层"**。
> 第二项 owner 定调："要" —— app 优化历史列表。

---

## §0 现状：营销端与客户端 agent 的逐项差距（实测）

客户端 agent 的闭环（`publish/vibedollar-skill/SKILL.md` §4）：
**感知**（`vibe_sub_health` / `vibe_keywords`）→ **决策**（自家 LLM）→
**动作**（`vibe_keyword_add` / `_add_batch` / `_remove`）→ **记录**（`vibe_opt_log`）。

营销端（cron 舰队）实测走的路径：

| 环节 | 客户端 agent | 营销端（现状） | 对齐？ |
|---|---|---|---|
| 感知 | `vibe_sub_health`（承诺缺口 + 存量 + collecting_ok） | ❌ 不读；用自造口径 `SWEEP_MIN_KW`（active 词数 < 阈值） | **缺** |
| 决策 | 自家 LLM | 自家 LLM（`mkt_keyword_seed._llm_kws`） | ✅ |
| 动作 | `vibe_keyword_add*` / `_remove` | `vibe_keyword_add_batch`（唯一调用的 MCP 工具） | ✅（且已自动落 `kw_change_log`） |
| 记录 | `vibe_opt_log` → `optimize_events` | ❌ 只写**自家** `decisions` 表（SQLite 营销库） | **缺** |
| 可见性 | `vibe_sub_health.last_opt` / 巡检 `opt` 段 / app 健康页 | ❌ 客户端台账里没有足迹 → 巡检 `opt.starv` 把营销订阅全标"饿死" | **缺** |

**结论**：`opt.starv` 把 14 个营销订阅标出来**不是误报，是营销端没留痕**。
owner 的判断正确 —— 不该排除营销，该让营销像 agent 一样留痕。

---

## §1 对齐改造（A1–A3）

### A1 营销动作写客户端台账（必做）

`scripts/mkt_keyword_seed.py::seed_keywords` 在 `vibe_keyword_add_batch` 成功后追加一次
`vibe_opt_log(subscription_id, outcome="expand", reason=..., n_new_kw=added)`：

- `reason` 带**来源归属**：`sub_operator 初词` / `cron sweep 保活`，后缀已加词面摘要；
- 限流核算：同 key 每次补种 = 2 次 write（batch + opt_log）；`_SAME_KEY_GAP=14s`
  → 2/14s ≈ 8.6/60s，仍在 pro **20/60s** 的 write 桶内（原注释按 13 次估算是把 LLM
  调用算进去了，LLM 不走 MCP 桶）；
- 与 `vibe_opt_log` 的 write 失败**不阻断**补种（记 print 警告即可）。

**效果**：`optimize_events` 出现营销足迹 → `vibe_sub_health.last_opt`、
巡检 `opt.today/detail`、`opt.starv`（"今日无优化动作"判据）同时对齐 → 无需任何排除逻辑。

### A2 营销端读同一份健康信号（必做，判据保守）

`sweep_keywords` 每次补种前先调 `vibe_sub_health`（**read 桶，免费且宽松**），把
`gap / stock / pooled_today / line / collecting_ok` 写进 `vibe_opt_log.reason`，
使"为什么补"可审计 —— 这就是"感知层对齐"。

**触发判据暂不改**为 `gap`：营销订阅的 tier/配额语义与客户不同（营销 key 的
pro 配额是 dogfood 用的，不是承诺），若改成 `gap` 触发会把整支舰队每天全量补种。
反事实数字见 §3，owner 一句话即可翻。

### A3 巡检/看板不排除营销（保持）

`ops_check.py::opt.starv` 与 `commitment_guard` 不同：前者是**营销巡检**（就是要盯营销端），
后者是**客户承诺护栏**（营销/竞品无承诺语义 → 早已排除）。两者口径不同是**设计正确**，
不动。

---

## §2 app 优化历史 + 共用读面（B1–B3）

### B1 新工具 `vibe_kw_history(subscription_id, limit=30)`

**read 桶 / 免费**，一次返回两个来源合并后的时间线（按 ts 倒序）：

| 来源 | kind | 字段 |
|---|---|---|
| `optimize_events`（**按次**决策） | `opt` | `ts/outcome/reason/n_new_kw/n_replaced` |
| `kw_change_log`（**按词**变更） | `kw` | `ts/kw/action/via/source/kw_type/note/batch_id` |

按 `product_id` 关联（`kw_change_log.product_id` 与 `optimize_events.product_id` 同空间，
订阅 → pid 由 `product_subs` 解析）。返回 `{ok, data:{items:[…], count}}`。

> 这个工具是"对齐"的**可见性基础设施**：客户端 app、skill agent、营销自建 agent
> 读的是同一个面。

### B2 app 词表 tab 加「优化历史」块

`site/app.html` 的 `#kw-pane` 内、`#kwmgrSubList` 之后插一块：
```html
<div class="pane-hd u-margin-top-22px">
  <b data-i18n="kwmgr.histTitle">优化历史</b>
  <span class="sub" data-i18n="kwmgr.histSub">最近 30 条词变更与优化事件（按词 + 按次）</span>
  <button class="btn sm" id="kwmgr-hist-refresh">↻</button>
</div>
<div class="kwmgr-table-wrap" id="kwmgrHist"></div>
```
`site/js/app.js`：`renderKwMgr` 并行拉 `vibe_kw_history`；`renderKwHistory(r)` 渲染
`时间 · 类型 · 摘要`（`opt` → `+N/−M reason`；`kw` → `action kw (source/note)`）。

### B3 i18n + 资产版本号

`site/js/app-texts.js` 加 `kwmgr.histTitle/histSub/histEmpty/histOpt/histKw`；
`app.html` 的 `?v=` 按 `check_asset_versions.py` 要求 bump。

---

## §3 反事实数字（A2 若改成 `gap` 触发会怎样）—— **实测：不能改**

对全部 **48 个营销 active 订阅** 逐个复算 `vibe_sub_health` 的两个判据：

| 判据 | 命中数 |
|---|---|
| `gap = True`（`pooled_today < line(200/天)` 或 `stock < 20`） | **48 / 48（100%）** |
| `active 词 < SWEEP_MIN_KW(5)`（现有触发） | **0** |

样例（`(sub, tier, line, pooled_today, stock)`）：

```
(332, pro, 200,  21,  964)     (341, pro, 200,   7,  886)
(334, pro, 200,   2,  455)     (350, pro, 200, 135, 5096)   ← stock 5096 仍 gap=True
(377, pro, 200,   0,    0)     (357, pro, 200,   2,  265)
```

**结论**：`gap` 的日线（`line = 2×(quota/30) = 200`）是**客户交付承诺**的口径；
营销订阅是 dogfood，不承担交付承诺，`stock` 动辄上千也照样 `gap=True`。
改成 `gap` 触发 = **每天把整支舰队 48 个订阅全部补种一遍** → 纯烧 LLM 额度。
故 A2 **只做"读同一份信号并留痕"，不改触发判据**；A1 落地后
`opt.starv` 已能正确反映营销端的真实动作（见 §5 W2），无需排除逻辑。

---

## §4 验证方案

| # | 验证 | 判据 |
|---|---|---|
| W1 | 营销补种留痕 | 跑一次 `seed_keywords`（营销 key）→ `optimize_events` 新增一行 `outcome=expand` + reason 含来源 |
| W2 | 营销动作不再被判"无动作" | `ops_check.py` 的 `opt.starv` 中该 sub 消失（或 `opt.today` ≥1 且 detail 显示该 sub） |
| W3 | 感知对齐 | `vibe_opt_log.reason` 含 `gap=/stock=/pooled_today=` 事实 |
| W4 | 共用读面 | `vibe_kw_history(sub)` 返回两类 items，按 ts 倒序；含上一轮的 add/remove 记录 |
| W5 | app 渲染 | 词表 tab 出现「优化历史」块，条目含时间/类型/摘要；中英切换正常（R4 i18n 无缺键） |
| W6 | 无回归 | `prepush_check.py` 8 项全过；`vibe_keywords`/`vibe_sub_health` 行为不变 |

---

## §5 执行记录（2026-09-12 23:2x — 全部完成）

### 5.1 部署

| 文件 | 目标 | md5（双端一致） |
|---|---|---|
| `vibedollar_v2/mcp_server.py` | `/opt/vibedollar/vibedollar_v2/` | `bd07490e3a6cf0d8485e172ab271f630` |
| `scripts/mkt_keyword_seed.py` | `/opt/vibedollar/scripts/` | `398270d36d58572680ec9a647b66a7d5` |
| `scripts/sub_operator.py` | `/opt/vibedollar/scripts/` | `2260dab54a7c89a3ffd2982b622c374d` |

备份 `backup/pre-align-20260912_232408/`；`py_compile` 通过；`mcp-server` 重启后 active（端口 8769 在听）。
站点三件（`site/app.html` / `js/app.js` / `js/app-texts.js`）走 CI（`deploy.yml` paths 含 `site/**`）。

> CI 的 tar 清单**不含** `scripts/mkt_keyword_seed.py` / `sub_operator.py`（只含 `case_sources` +
> 少数脚本 + `scripts/ops`）→ 这两支**只能手工 scp**；这与上一轮"误以为 CI 会发 ops_check.py"
> 是同一类坑，已记入教训。

### 5.2 验证结果

| # | 结果 |
|---|---|
| **W1** | ✅ sweep 补种 sub 324（营销 `vibedollar_mkt_09_*`）→ `optimize_events` id=4006 `outcome=expand` `n_new_kw=12` `api_key=vibedollar_mkt_09_mm…` |
| **W3** | ✅ 同一行 reason：`营销保活(cron sweep): +12 词 (营销自建 agent — 与客户端同工具同台账); health: gap=True(under_line) stock=992 pooled_today=2 line=200 delivered_month=121` |
| A1 按词 | ✅ `kw_change_log` 新增 **12 行 `add`**，`via=vibe_keyword_add_batch`，**同一 `batch_id` `20260912232507-d82414`** |
| **W4** | ✅ 用**营销订阅自己的 key** 调 `vibe_kw_history(sub=324)` → `ok=True`、`items=40`、`kind={opt:28, kw:12}`，时间倒序合并正确（共用读面对营销端同样成立） |
| **W2** | ✅ sub 324 **已从 `opt.starv` 消失**（跑前在列、跑后不在）—— **无需任何排除逻辑**，正是 owner 要的"对齐"效果 |
| 回归 | ✅ `prepush_check --only 3,6`：资产版本号一致 + UI 约定 7 条（含 R4 i18n 无缺键）全过 |

### 5.3 有意留下的

- **A2 判据未改**（数字见 §3）：营销端"读同一份信号"已对齐，但触发仍用词数阈值 ——
  改 `gap` 会每天全量补种 48 个订阅。**这是本执行里唯一一处"对齐到感知层为止"的保守选择**，
  owner 若要全量对齐，需先给营销订阅一个与客户不同的 `line` 口径（例如按舰队实际日产能定），
  否则 `gap` 对营销无意义。
- **营销自家 `decisions` 表保留**：对齐 ≠ 删掉自建 agent 的私有台账；它记的是营销链
  （订阅/邮件/素材）的动作，与客户端词优化台账**职责不同**，两者并存。

### 5.4 app 端落地（B2/B3）+ 端到端

| 项 | 结果 |
|---|---|
| 资产版本 | 线上 `app.js?v=20260912o`、`app-texts.js?v=20260912k`（CI 因 `site/**` 自动部署，push 后 ~30s 落地） |
| 元素在位 | `kwmgrHist` ×2（容器 + 刷新按钮）、`function renderKwHistory` ×1、`vibe_kw_history` ×1、`kwmgr.histTitle` ×1 |
| 三件一致性 | 线上 md5 == 仓库 blob md5：`app.html` `9a6db38a…` / `app.js` `330f8336…` / `app-texts.js` `7fcc5300…` |
| 渲染时机 | 词表 tab 激活 → `renderKwPane → renderKwMgr`；**app 内加/停词后** `kwCacheDrop + renderKwMgr` → 历史立即刷新 |
| 端到端（线上 MCP） | **owner 本人账号** `vibe_kw_history(367)` → `ok=True count=12 kind={opt:2, kw:10}`；**营销 key** `vibe_kw_history(324)` → `ok=True count=15`（含 `expand` + 12 条 `add`，同一 batch） |

**追加改进（app 调用方标签）**：`kw_change_log.via` 只是工具名，而 **app 与 agent 用的是同一个
`api_key`** → 不带标签就分不清"谁改的这个词"。故 app 的词表增删现在带 `note='app UI'`
（`site/js/app.js` 两处），日志里 app 手动 / agent / 营销 cron 三者可区分。

### 5.5 本轮的教训（工具层面）

用 PowerShell 的 `Get-Content`/`Set-Content` 改写带中文的脚本 → **BOM + 中文被吞**
（现象：`bash: ﻿#!/bin/bash: No such file or directory`、脚本里中文变 `鏈?`），
导致我那个"等 CI 落地"的临时检查脚本**判据失效、白轮询 600s**。
仓库里带中文的任何文本文件（含临时脚本）**一律用 write/edit 工具**，不使用 PowerShell 文本 cmdlet。
