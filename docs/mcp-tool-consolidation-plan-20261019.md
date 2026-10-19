# MCP 工具面精简方案（58 → 20，含下线养号）

> 状态：**§4.6 养号下线已完整执行（七步，见 4.6.6）**；§三 的「58 → 20 工具合并」**进行中**（账户域已完成）。基线：`vibedollar_v2/mcp_server.py`（8,478 行，58 个 `@mcp.tool`）。
> 目标：让 agent 能一次选对工具，让用户看得懂我们提供什么。

---

## 一、为什么要改（三个可量化的原因）

### ① 16 个工具都要先传 `subscription_id`

```
vibe_keywords / vibe_keyword_add / vibe_keyword_add_batch / vibe_keyword_remove
vibe_subs / vibe_sub_health / vibe_kw_history / vibe_opt_log / vibe_sd_update
vibe_supply_status / vibe_pool_purge / vibe_sub_list_update / vibe_pair_exclude
vibe_leads / vibe_rejected / vibe_export_leads
```

**大多数用户只有一个订阅**，却必须先 `vibe_list_subs` 查 id、再把它带进每一个后续调用。
agent 每步都要记住这个 id，多轮对话里一旦丢失就得重查。

### ② 五组成对工具（列表 + 详情）

| 成对 | 条数 |
|---|--:|
| `vibe_leads` + `vibe_rejected` + `vibe_export_leads` | 3 |
| `vibe_delivered` + `vibe_get_delivered` | 2 |
| `vibe_keyword_add` + `vibe_keyword_add_batch` | 2 |
| `vibe_warmup_log` + `vibe_warmup_logged` + `vibe_warmup_status` + `vibe_warmup_threads` | 4 |
| `vibe_outreach_sent` + `vibe_outreach_declare` + `vibe_outreach_confirm_link` | 3 |

它们的差异只有「要不要正文 / 传一条还是多条 / 是记录还是查」，**全是参数能表达的**。

### ③ 5 个内部诊断工具混在用户面

`vibe_perf`（服务性能打点）、`vibe_opt_log`（内部优化事件落点）、
`vibe_supply_status`（语料供给快照）、`vibe_pool_purge`（清库存）、`vibe_sub_health`。

这些是**我们自己的运维口径**——用户拿去做不了任何动作，却占着 agent 的选择空间。

---

## 二、现状全清单（58 个，按域分组）

### 账户与配置（9）

| 工具 | 作用 |
|---|---|
| `vibe_register` | 注册：发 6 位邮箱验证码（无鉴权） |
| `vibe_verify` | 用验证码完成注册，发放 API key（Free 档） |
| `vibe_recover_key` | 找回 key 第 1 步：发验证码 |
| `vibe_recover_verify` | 找回 key 第 2 步：把 key 邮件发出 |
| `vibe_balance` | 查余额/配额 |
| `vibe_set_currency` | 设置结算币种（usd/cny） |
| `vibe_set_notify` | 邮件通知开关（候选积压提醒） |
| `vibe_set_lang` | 配置 agent 端默认语言 |
| `vibe_mark_leads` | 标记线索结果（北极星「有效线索率」数据源） |

### 订阅（6）

| 工具 | 作用 |
|---|---|
| `vibe_subscribe` | 订阅一个产品监控，后台持续积累线索 |
| `vibe_list_subs` | 列出全部订阅及线索积累状态 |
| `vibe_unsubscribe` | 取消订阅（已积累线索保留） |
| `vibe_subs` | 某订阅的 sub 命中统计 |
| `vibe_sub_health` | 订阅健康 |
| `vibe_sub_catalog` / `vibe_sub_search` | 候选 sub 查询 / 完整目录检索 |

### 线索（9）

| 工具 | 作用 |
|---|---|
| `vibe_leads` | 领取订阅线索（**计费入口**：首次领取） |
| `vibe_submit_score` | 回传评分（relevant 才进交付） |
| `vibe_score_discuss` | 查看/回应评分分歧 |
| `vibe_delivered` | 已交付线索列表 |
| `vibe_get_delivered` | 单条交付详情 |
| `vibe_rejected` | 回收列表（引擎判不相关） |
| `vibe_rejected_body` | 回收候选详情正文 |
| `vibe_export_leads` | 导出客户数据 |
| `vibe_recover_lead` | 恢复被误滤的候选 |

### 词表（5）

| 工具 | 作用 |
|---|---|
| `vibe_keywords` | 订阅词表 + 命中统计 + 来源标记 |
| `vibe_keyword_add` | 加词（区分用户手动 / 编排器自动） |
| `vibe_keyword_add_batch` | 批量加词 |
| `vibe_keyword_remove` | 移除词（status→removed） |
| `vibe_kw_history` | 词与优化的变更历史 |

### 内容探索（8）

| 工具 | 作用 |
|---|---|
| `vibe_sub_top_posts` | 某社区热帖榜（按赞/评论/时间） |
| `vibe_sub_corpus` | 逐贴全量扫某 sub 的本地语料 |
| `vibe_post_body` | 按 post_id 取单帖正文 |
| `vibe_top_commenters` | 社区头部评论者 |
| `vibe_commenter_profile` | 某人在哪些社区活跃 + 库内战绩 |
| `vibe_sub_safety` | 某 sub 的安全参考数据 |
| `vibe_account_ramp` | 账号养号体检 + 路线建议 |
| `vibe_sub_search` | sub 目录检索 |

### 养号（6）

> ⚠️ **这 6 个已于 2026-10-19 整组下线**（决策与执行见 §4.6、§4.6.6）。此处保留作为**改造前**的现状记录，
> 不代表当前工具面。`vibe_account_ramp`（上文内容探索域）同批下线。

| 工具 | 作用 |
|---|---|
| `vibe_warmup_subs` | 养号社区清单 |
| `vibe_warmup_prompt` | 养号评论任务书 + 交稿 |
| `vibe_warmup_log` | 记一次养号动作 |
| `vibe_warmup_logged` | 已发养号评论清单（= 监控名单） |
| `vibe_warmup_status` | 暂停/恢复养号订阅 |
| `vibe_warmup_threads` | 养号帖列表 + 已存草稿 |

### 外联（5）

| 工具 | 作用 |
|---|---|
| `vibe_outreach_advice` | 这条线索能不能回 + 草稿 |
| `vibe_outreach_sent` | 「我已发送」即时确认 |
| `vibe_outreach_declare` | 声明已发（进「待确认」） |
| `vibe_outreach_confirm_link` | 贴回复链接确认触达 |
| `vibe_outreach_profile` | 填/更新 Reddit 账号信息 |

### 聚合与内部（6）

| 工具 | 作用 |
|---|---|
| `vibe_app_bootstrap` | 首屏聚合读 |
| `vibe_bundle` | 一次往返跑 N 个只读工具 |
| `vibe_delivery` | 交付物（JSON 唯一真源） |
| `vibe_perf` | 服务性能打点 |
| `vibe_opt_log` | 记前端扩词/优化事件 |
| `vibe_supply_status` / `vibe_pool_purge` / `vibe_sd_update` / `vibe_sub_list_update` / `vibe_pair_exclude` | 内部维护面 |

---

## 三、目标设计：20 个

**统一原则**：
1. `subscription_id` **全部可选** —— 只有一个订阅时自动使用，多个才要求指定
2. 「列表 / 详情 / 变体」用**参数**区分，不新增工具
3. 内部诊断收敛成一个 `vibe_doctor`，**不算业务工具**

### 账户（4）

| 工具 | 说明 |
|---|---|
| `vibe_register` | `mode="send"` 发验证码 / `mode="verify"` 完成注册 |
| `vibe_account` | `action="recover_send" | "recover_verify"`（找回 key） |
| `vibe_balance` | 余额 + 配额 + `set_currency=` / `lang=` 顺带改配置 |
| `vibe_set_notify` | 通知开关（保持独立，因为它和余额语义无关） |

### 订阅（4）

| 工具 | 说明 |
|---|---|
| `vibe_subscribe` | `action="create"`（默认）/ `"cancel"`；`update_sd=`（供需四段）/ `update_sublist=`（sub 清单） |
| `vibe_subs` | **一次返回**：订阅列表 + 每条订阅的线索统计（new/sent/delivered/rejected）+ **逐 sub 命中统计**。`subscription_id` 可选 |
| `vibe_catalog` | `query=` 检索候选 sub（合并 catalog + search） |
| **`vibe_sub_health`** | 订阅诊断。**保留独立**（见下） |

> **为什么 `vibe_sub_health` 不并入 `vibe_subs`**（2026-10-19 实测后定的）
>
> 它们回答的是**两个不同的问题**，不是"同一件事的两种粒度"：
>
> | | `vibe_subs` | `vibe_sub_health` |
> |---|---|---|
> | 问题 | 我有哪些订阅、各自产出多少 | **这个订阅为什么产出不够** |
> | 字段 | 列表 + stats(new/sent/delivered/rejected) + 逐 sub 命中 | quota / line / pooled_today / stock / gap / gap_reason / setup / collecting_ok / last_opt / delivered_month / delivered_total / config_missing / missing / next_steps（**14 个独有字段**） |
> | 查询 | 1 次聚合 | **12 条**（配额、日线、缺口、配置完备度、采集状态、优化事件、交付累计…） |
> | 频率 | 高（进 app 首屏） | 低（判断"要不要扩词"时） |
>
> **并入列表的代价**：N 个订阅 × 12 查询。10 个订阅 = 120 次，20 个 = 240 次 —— 首屏会明显变慢。
>
> **用 `subscription_id` 切换模式也不行**：那实际上就是"传 id 变详情"的模式开关，
> 只是把 `detail=` 换了个名字，且返回结构完全不同（列表 vs 单一诊断），调用方更难判断拿到什么。
>
> **符合 owner 原则**：他要的是"能一次给全就给全"（读数据给全字段），
> 不是"把所有查询塞进一个入口"。`vibe_sub_health` 是**诊断动作**，不是"读同一份数据的另一个字段集"。

### 线索（4）

| 工具 | 说明 |
|---|---|
| `vibe_leads` | `status="new"（默认）| "rejected"`；`include_body=`；`mark=[...]`；`format="export"` |
| `vibe_delivered` | 列表；`lead_id=` 拿单条详情 |
| `vibe_score` | 回传评分；`discuss=True` 看分歧 |
| `vibe_recover_lead` | 恢复被误滤候选（保持独立：一次改状态的写操作） |

### 词表（1）

| 工具 | 说明 |
|---|---|
| **`vibe_keyword_edit`** | 唯一的**写**入口：`action` + `items` + `source` + `note` |
| **`vibe_keywords`** | 唯一的**读**入口：词表（`status=` 过滤）+ `history=True` 拿变更史 |

> **为什么不保留 `vibe_keyword_add` / `_add_batch` / `_remove` / `vibe_pair_exclude` / `vibe_opt_log`**
> （2026-10-19 owner 定调）：调用方全是 agent，不存在"必须单条手动"的场景；单条只是批量的 `n=1`。
> 一个入口 = 一份校验 = 一处限流，不会出现"加单个漏了去重、批量没走审计"的分叉。

**合并必须保住的参数**（实测原签名，不能丢）：

| 原工具 | 原参数 | 合并后落点 |
|---|---|---|
| `vibe_keyword_add` | `kw`, `kw_type`, `source`, `note` | `items[].kw` / `items[].kw_type` / `source` / `note` |
| `vibe_keyword_add_batch` | `keywords[]`, `source`, `note` | 同上（单条 = 长度 1 的 `items`） |
| `vibe_keyword_remove` | `kw`, `force`, `note`, `purge_pool` | `items[].kw` / `items[].force` / `note` / `items[].purge_pool` |
| `vibe_pair_exclude` | `kw`, `sub`, `mode`, `note` | `items[].kw` / `items[].sub` / `items[].mode` / `note` |
| `vibe_opt_log` | `outcome`, `reason`, `n_new_kw`, `n_replaced` | `action="log_opt"` 时的 `items[0]` 字段 |
| `vibe_keywords` | `status` | `vibe_keywords(status=)` |
| `vibe_kw_history` | `limit` | `vibe_keywords(history=True, limit=)` |

**完整签名**

```
vibe_keyword_edit(
    action,           # add | remove | exclude_pair | log_opt
    items=[...],      # 对象数组，结构随 action 变（见下表）
    source="user",    # user（用户/agent 手动）| auto（编排器生成）—— 溯源字段，必须保留
    note="",          # 变更备注，落 kw_change_log
)
```

| action | `items[]` 每项的结构 |
|---|---|
| `add` | `{"kw": "词", "kw_type": "phrase|keyword"}` |
| `remove` | `{"kw": "词", "force": false, "purge_pool": false}` |
| `exclude_pair` | `{"kw": "词", "sub": "社区", "mode": "..."}` |
| `log_opt` | `{"outcome": "...", "reason": "...", "n_new_kw": 3, "n_replaced": 1}` |

> **`source` 为什么不能丢**：它是**数据溯源**（这个词是用户加的、还是编排器自动生成的），
> 不是行为区分。丢了之后 `kw_change_log` 无法区分人工/自动，优化器就没法判断"这条要不要动"。

> **为什么 `items` 用对象数组而不是扁平参数**：`kw_type` 只对 add 有意义、
> `force`/`purge_pool` 只对 remove 有意义 —— 塞进顶层签名会变成 10+ 个大部分时候用不到的参数。
> 对象数组让每个 action 只带自己那几个字段，且天然批量。

### 内容探索（2）

| 工具 | 说明 |
|---|---|
| **`vibe_sub_posts`** | **一个工具查任何顺序**：`order="score"\|"comments"\|"new"\|"old"` × `window_days` × `limit` + `cursor` 翻页。**默认返回完整帖（含正文）** |
| `vibe_community` | `kind="commenters"\|"profile"\|"safety"`（关注"人"和"安全数据"，不是帖） |

> **`vibe_sub_top_posts` + `vibe_sub_corpus` 合并为 `vibe_sub_posts`**（2026-10-19 owner 定调）
>
> 两者的差别只有**排序**和**时间窗口**，本来就是同一件事：
>
> | 原工具 | 等价调用 |
> |---|---|
> | `vibe_sub_top_posts(sub, sort="score", window_days=90, limit=20)` | `vibe_sub_posts(order="score", window_days=90, limit=20)` |
> | `vibe_sub_top_posts(sub, sort="new")` | `vibe_sub_posts(order="new")` |
> | `vibe_sub_corpus(sub, order="new", limit=200)` | `vibe_sub_posts(order="new", limit=200)` |
> | `vibe_sub_corpus(sub, order="old")` | `vibe_sub_posts(order="old")` |
>
> **参数（4 个，就够查任何东西）**
>
> ```
> vibe_sub_posts(
>     sub,                      # 哪个社区
>     order="score",            # score | comments | new | old
>     window_days=90,           # 时间窗口；0 = 不限时间（扫全库）
>     limit=20,                 # 返回条数
>     cursor="",                # 翻页：原样传回上一页的 next_cursor
>     refresh=False,            # 可选：先按需刷新这批的赞数（仅 score/comments 有意义）
> )
> ```
>
> **为什么保留 `cursor`**：全量扫一个 sub 可能几千帖（实测 alphaandbetausers 3,417 帖），
> `limit=200` 要翻 18 页，不可能一次返回。`cursor` 对调用方是黑盒——
> `order=score/comments` 时内部是偏移量，`order=new/old` 时内部是 `(created_utc, post_id)`
> 时间游标（后者在数据变化时不会漏/重），**调用方只管把它原样传回来**。
>
> **语义边界没有变**：`order=new/old` 仍然是"服务端零语义的时间翻页，排序归 agent"；
> `order=score/comments` 是服务端排序（原来 top_posts 就是这个行为）。合并不引入新的隐藏语义。
>
> **`include_body` 参数删除**：默认就带正文（**完整帖 = 线索 = 计费**，见 §7.5）。

### 外联（1）

| 工具 | 说明 |
|---|---|
| `vibe_outreach` | `what="advice" | "profile" | "log"`；`log.action="sent" | "declare" | "confirm"` |

### 聚合（3）

| 工具 | 说明 |
|---|---|
| `vibe_app_bootstrap` | 首屏聚合读（不变） |
| `vibe_bundle` | 批量只读（不变） |
| `vibe_delivery` | 交付物（不变） |

### 内部（1，不计入业务工具面）

| 工具 | 说明 |
|---|---|
| `vibe_doctor` | 吸收 `vibe_perf` / `vibe_supply_status` / `vibe_pool_purge`（**不含 `vibe_sub_health`** —— 它属于订阅域，并入 `vibe_subs`） |

**合计 4+4+4+1+2+1+3 = 19 业务 + 1 内部 = 20。**

---

## 四、旧 → 新映射表（兼容依据）

| 旧名 | 新调用方式 |
|---|---|
| `vibe_verify` | `vibe_register(mode="verify", email=, code=)` |
| `vibe_recover_key` | `vibe_account(action="recover_send", email=)` |
| `vibe_recover_verify` | `vibe_account(action="recover_verify", email=, code=)` |
| `vibe_set_currency` | `vibe_balance(set_currency="cny")` |
| `vibe_set_lang` | `vibe_balance(lang="zh-CN")` |
| `vibe_mark_leads` | `vibe_leads(mark=[...])` |
| `vibe_list_subs` | `vibe_subs()` |
| `vibe_unsubscribe` | `vibe_subscribe(action="cancel", subscription_id=)` |
| `vibe_sub_health` | `vibe_subs()` —— 健康字段已包含在返回里，不需要单独取 |
| `vibe_sub_catalog` | `vibe_catalog(query=)` |
| `vibe_sub_search` | `vibe_catalog(query=)` |
| `vibe_subs`（原 sub 命中统计语义） | `vibe_subs()` —— 与订阅列表是同一个返回，命中统计是其中的字段 |
| `vibe_rejected` | `vibe_leads(status="rejected")` |
| `vibe_rejected_body` | `vibe_leads(status="rejected", include_body=True)` |
| `vibe_export_leads` | `vibe_leads(format="export")` |
| `vibe_get_delivered` | `vibe_delivered(lead_id=)` |
| `vibe_submit_score` | `vibe_score(scores=[...])` |
| `vibe_score_discuss` | `vibe_score(discuss=True)` |
| `vibe_keyword_add` / `vibe_keyword_add_batch` | `vibe_keyword_edit(action="add", items=[...])`（单条 = `items=["词"]`） |
| `vibe_keyword_remove` | `vibe_keyword_edit(action="remove", items=[{"kw": ...}])` |
| `vibe_kw_history` | `vibe_keywords(history=True)` |
| `vibe_pair_exclude` | `vibe_keyword_edit(action="exclude_pair")` |
| `vibe_sd_update` | `vibe_subscribe(update_sd=)` |
| `vibe_sub_list_update` | `vibe_subscribe(update_sublist=)` |
| `vibe_sub_top_posts` | `vibe_sub_posts(order="score", window_days=90, limit=)` |
| `vibe_sub_corpus` | `vibe_sub_posts(order="new", window_days=0, limit=, cursor=)` |
| `vibe_top_commenters` | `vibe_community(kind="commenters", sub=)` |
| `vibe_commenter_profile` | `vibe_community(kind="profile", author=)` |
| `vibe_sub_safety` | `vibe_community(kind="safety", sub=)` |
| `vibe_account_ramp` | `vibe_warmup(what="ramp")` |
| `vibe_warmup_subs` | `vibe_warmup(what="subs")` |
| `vibe_warmup_prompt` | `vibe_warmup(what="prompt", sub=)` |
| `vibe_warmup_log` | `vibe_warmup(what="log", sub=, ...)` |
| `vibe_warmup_logged` | `vibe_warmup(what="logged")` |
| `vibe_warmup_status` | `vibe_warmup(what="status", enabled=)` |
| `vibe_warmup_threads` | `vibe_warmup(what="threads", sub=)` |
| `vibe_outreach_advice` | `vibe_outreach(what="advice", delivered_id=)` |
| `vibe_outreach_profile` | `vibe_outreach(what="profile", ...)` |
| `vibe_outreach_sent` | `vibe_outreach(what="log", action="sent", ...)` |
| `vibe_outreach_declare` | `vibe_outreach(what="log", action="declare", ...)` |
| `vibe_outreach_confirm_link` | `vibe_outreach(what="log", action="confirm", ...)` |
| `vibe_perf` | `vibe_doctor(what="perf")` |
| `vibe_supply_status` | `vibe_doctor(what="supply")` |
| `vibe_pool_purge` | `vibe_doctor(what="purge")` |
| `vibe_opt_log` | `vibe_keyword_edit(action="log_opt", items=[{"outcome":..., "reason":..., "n_new_kw":...}])` —— **保留能力**：skill 包的 kw_mine / kw_opt 工作流依赖它记账 |
| `vibe_post_body` | **删除**（正文已在拉取结果里；只有 post_id 想单取的场景由 `vibe_sub_corpus(post_id=)` 兜底，见 §7.5） |
| 其余（`vibe_leads` / `vibe_delivered` / `vibe_keywords` / `vibe_register` / `vibe_balance` / `vibe_set_notify` / `vibe_subscribe` / `vibe_recover_lead` / `vibe_app_bootstrap` / `vibe_bundle` / `vibe_delivery`） | 保留原名 |

---

## 四·五、参数落点核对（2026-10-19 全量核对，**实施前必看**）

> 方法：提取 58 个工具的**完整签名**（含默认值），逐个对照合并后的落点。
> 结论：**按工具名合并是不够的** —— 有 7 个参数会静默丢失，其中 1 个是核心能力。

### 4.5.1 差点丢掉的参数（必须保留）

| 参数 | 原工具 | 作用 | 丢了的后果 |
|---|---|---|---|
| **`peek`** | `vibe_leads` | **不计费的只读通道**：返回 `status='sent'`（**已领取但未评分**）的清单，含正文 + `claimed_by`（谁领的）+ `yield_health`（产出体检）+ `pool_stats`（库存数字）。解决"换标签/换设备后待评分清单丢失"（agent 领的条目人在 app 里看不到，实测徽标"待评分 1"而列表为空） | **丢掉后：已计费的评分工作会断在半路** —— 换设备就找不到待评条目，agent 领的那批人永远看不到。注意它**不是**"预览未领取的货"（那个能力不存在），而是"找回未完成的评分" |
| `source` | `vibe_leads` | 线索来源标记（agent / 其他） | 无法区分渠道，统计失真 |
| `subscription_id` | `vibe_set_lang` | 语言可**按订阅**设 | 只能全局设语言，多订阅用户语言串味 |
| `sort` | `vibe_sub_search` | 目录排序（默认 `subscribers`） | 目录检索无法按订阅数排 |
| `order` | `vibe_delivered` | 已交付列表排序 | 列表固定顺序 |
| `override` | `vibe_submit_score` | 覆盖已提交的评分 | 评错了改不了 |
| `respond_id` / `response` | `vibe_score_discuss` | 回应评分分歧 | 只能看分歧、不能回应 |
| `kw_type` / `force` / `purge_pool` | keyword 组 | 见 §三 | 见 §三 |
| `enable_competitor_kw` / `track_type` | `vibe_subscribe` | 订阅行为开关 | 订阅无法配置 |
| `body_max_chars` / `max_body_chars` / `refresh_max` | top_posts / corpus | 正文截断、按需刷新上限 | 无法控制单条正文长度 |
| `min_n` / `min_avg` / `include_bots` | `top_commenters` | 评论者筛选阈值 | 头部评论者名单质量失控 |

> **关于 `peek` 的一个常见误解**（2026-10-19 澄清）：它不是"先看一眼会有什么货再决定领不领"。
> 未领取的帖子**没有免费预览**——`pool_stats.new` 只给个数。`peek` 看的是
> **已经付过费的** `status='sent'` 条目，所以 `cost_usd: 0.0` 是"不重复收费"，不是"免费看货"。

### 4.5.2 参数爆炸的合并组（**建议不合**）

| 合并 | 原参数总数 | 合并后签名参数数 | 问题 |
|---|--:|--:|---|
| 养号 6 → 1 | 15 个不同参数 | **≥15** | `what=` 七个分支各自一套参数（`recheck` / `sub+post_id+title+body+draft` / `sub+post_id+draft+comment_id+permalink` / `enabled` / `sub+days+limit` / `sub+limit+order+refresh+force` / `subscription_id`），压成一个签名后 10+ 个参数大部分时候用不到 |
| 外联 5 → 1 | 9 个 | **≥9** | `delivered_id`/`lead_id`/`permalink`/`reddit_username`/`reddit_karma`/`reddit_account_age_days`/`draft`/`include_body`/`include_prompt` |
| 线索 4 → 1 | 10 个 | **≥10** | `subscription_id`/`limit`/`offset`/`source`/`peek`/`status`/`include_body`/`format`/`mark`/`outcome` |

**建议**：合并的收益是"少一个工具名"，代价是"一个签名承载 N 套语义"。
当参数集**互不重叠**且**每组 ≥4 个**时，合并后 agent 更容易选错参数——这时**保持拆分更好**。

具体建议：
- **养号拆回 2 个**：`vibe_warmup`（读：subs/logged/threads，参数少）+ `vibe_warmup_act`（写：prompt/log/status）
- **外联保持 1 个**（参数虽多但语义连贯：都是"对某条交付做动作"）
- **线索保持 1 个**（`peek`/`mark`/`status`/`format` 都是对"我的线索"的不同视角，可以接受）

### 4.5.3 合并后各工具的完整签名（实施直接用）

```
# 账户（4）
vibe_register(email, mode="send"|"verify", code="")
vibe_account(action="recover_send"|"recover_verify", email, code="")
vibe_balance(lang="", set_currency="", subscription_id=0)   # lang 可按订阅设
vibe_set_notify(enabled)

# 订阅（3）
vibe_subscribe(product="", action="create"|"cancel", subscription_id=0,
                enable_competitor_kw=True, track_type="outreach",
                update_sd={supply_side,demand_side,core_friction,demand_pain},
                update_sublist=[...], sublist_mode="replace", note="")
vibe_subs(subscription_id=0)   # 一次返回：列表+线索统计+健康+sub 命中
vibe_catalog(query="", offset=0, limit=25, sort="subscribers")

# 线索（4）
vibe_leads(subscription_id=0, status="new"|"rejected", limit=20, offset=0,
            source="agent", peek=False, include_body=True, format=""|"export",
            mark=[{lead_id, outcome}])
vibe_delivered(lead_id=0, delivered_id=0, subscription_id=0,
                limit=50, offset=0, order="new")
vibe_score(scores=[...], override=False, discuss=False, limit=10,
            respond_id=0, response="")
vibe_recover_lead(lead_ids=[...])

# 词表（2）
vibe_keywords(subscription_id=0, status="all", history=False, limit=30)
vibe_keyword_edit(action, items=[...], source="user"|"auto", note="")

# 内容探索（2）
vibe_sub_posts(sub, order="score"|"comments"|"new"|"old", window_days=90,
                limit=20, cursor="", body_max_chars=4000, refresh=False, refresh_max=50)
vibe_community(kind="commenters"|"profile"|"safety", sub="", author="",
                focus_sub="", limit=20, min_n=3, min_avg=0.0, sort="total",
                include_bots=False)

# 养号（1 或 2，见 §4.5.2 建议）
vibe_warmup(what, sub="", post_id="", title="", body="", draft="",
             comment_id="", permalink="", enabled=None, days=30, limit=50,
             order="new", refresh=True, force=False, recheck=False, subscription_id=0)

# 外联（1）
vibe_outreach(what="advice"|"profile"|"log", action="sent"|"declare"|"confirm",
               delivered_id=0, lead_id=0, permalink="", draft="",
               include_body=True, include_prompt=True,
               reddit_username="", reddit_karma=-1, reddit_account_age_days=-1)

# 聚合（3）
vibe_app_bootstrap()
vibe_bundle(calls=[...])
vibe_delivery(subscription_id=0, format="json", limit=200, include_body=True,
               fields="", since="", before_id=0)

# 内部（1）
vibe_doctor(what="perf"|"supply"|"purge", minutes=60, subscription_id=0,
             kw="", sub="", out_of_scope=False, dry_run=True)
```

## 四·六、养号功能整组下线（2026-10-19 owner 定调）

> owner 原话：「养号我觉得应该整个砍掉，这个功能很不成功，用了效果不好还不如不用。
> 用户应该自己在 sub 池里分析哪些 sub 适合自己养号，而不是所有用户都用同一个养号 sub 池、
> 同一套话术，这样很快就会被封了。」

### 4.6.1 数据佐证（生产实测，2026-10-19）

| 指标 | 数值 |
|---|--:|
| 养号订阅（`product_subs.track_type='warmup'`） | **35** |
| 抓取的养号帖（`lead_pool.track_type='warmup'`） | **92,017** |
| 实际发出（其中 `status='delivered'`） | **9** |
| 记账（`warmup_log`） | **1** |
| 草稿（`warmup_draft`） | **4** |

**转化率 = 9 / 92,017 ≈ 0.01%** —— 吃掉 9.2 万条帖的存储与取货预算，只换回 9 条真实行为。

### 4.6.2 产品判断（owner）

**核心问题不是"做得不好"，是"方向错了"**：

- 所有用户共用**同一个养号 sub 池** + **同一套话术**
- 这在 Reddit 侧是**高度可识别的模板化行为**，很快会被判定为操纵
- 正确的做法是让用户**自己在候选 sub 池里分析哪些适合自己的账号**，而不是我们替他选

也就是说：养号不该是一个"我们提供内容"的功能，最多是"我们提供 sub 候选与安全数据"。
后者的能力已经有了 —— `vibe_community(kind="safety")` + `vibe_sub_catalog`。

### 4.6.3 下线范围

**① MCP 工具（7 个，全删不合并）**

```
vibe_warmup_subs      vibe_warmup_prompt    vibe_warmup_log
vibe_warmup_logged    vibe_warmup_status    vibe_warmup_threads
vibe_account_ramp     （养号体检，一并下线）
```

**② 代码（注意：养号不是独立子功能，它嵌在主线上）**

| 位置 | 现状 | 处理 |
|---|---|---|
| `pipeline/warmup.py`（1,117 行） | 养号本体 | 删除 |
| `pipeline/warmup_sub.py` | "养号 = 一条订阅" | 删除 |
| `pipeline/warmup_match.py` | 养号帖匹配 | 删除 |
| `product_match.py:825-828` | `is_warmup_sub_id()` 分支，养号帖进同一个 `lead_pool` | 移除分支 |
| `lead_order.py:122` | `track_type` 第 15 列，**领取端据此分流回执与计费口径** | 移除 warmup 分支（只留 outreach） |
| `karma_obs.py:47` | karma 统计按 warmup/outreach 分开 | 合并为单一 outreach 口径 |
| `sub_safety.py:148-158` | 建表 `warmup_draft` / `warmup_log` | 停止建表（存量表保留只读） |
| `v3_scheduler.py:1270` | monitor 腿里的"养号复查"（每 6h，已有 try/except） | 删除该段 |
| `scripts/backfill_warmup_comments.py` | 一次性回填 | 删除 |
| `scripts/ops/inspect.py` / `monitor_check.py` | 巡检里的养号项 | 移除 |

**③ 数据**

| 数据 | 量 | 处理建议 |
|---|--:|---|
| `lead_pool` 养号帖 | 92,017 / **约 107 MB** | **保留**（见 4.6.3b） |
| `warmup_draft` | 4 | 保留（无成本） |
| `warmup_log` | 1 | 保留（无成本） |
| `product_subs` 养号订阅 | **35** | 状态改 `cancelled`，**不物理删** |

#### 4.6.3b 为什么"保留数据"比"删数据"更安全（2026-10-19 实测）

**① 空间不是理由**：`lead_pool` 202 MB，养号行约 107 MB，而**整个库 28 GB** —— 占 **0.38%**。
删掉省不了空间，却要动数据。

**② 删数据会碰跨文件契约**：`lead_order.py` 的 `RETURNING` 列数**必须等于** `vibe_leads`
的解包元数（历史上改错过一次，线上每次领取都 `ValueError`，客户拉不到线索约 1 小时）。
删行不改列数则无影响，但一旦顺手改列就会踩这个雷。

**③ 真正必须做的是加过滤 —— 这是隐藏风险**

`lead_order.py` 里 `track_type` 只是**返回列**（第 14 列 `TRACK_IDX`），
**WHERE 里没有按它过滤**：

```python
# 现状：领取端靠第 14 列分流（养号按"发出的评论"计费），但查询不过滤
" COALESCE(track_type, 'outreach')"     # ← 只是 SELECT 出来的一列
```

⇒ **如果只删工具、不加过滤，那 92,017 条养号帖会混进正常线索领取**。

**必做改动**（一行，在 `lead_order.py` 的 WHERE 里）：

```sql
AND COALESCE(track_type, 'outreach') = 'outreach'
```

保留第 14 列不动（解包元数不用改），只是让 warmup 行永远选不出来。
这样：**数据还在（可回溯），但用户永远领不到养号帖**。

**④ 文案**

- `site/app.html`（养号界面）
- `publish/vibedollar-skill/SKILL.zh-CN.md`（工作流里的养号步骤）
- `publish/vibedollar-skill/references/` 下的养号说明

**订阅归属核实（2026-10-19）**

| account_kind | 数量 | 说明 |
|---|--:|---|
| `test` | 19 | 显式测试邮箱 |
| `internal` | 12 | 营销/内部账号 |
| `customer` | 4 | **实际是自己人**，不是外部客户：`690861018@qq.com`（巡检报告收件邮箱）/ `baixu1986@qq.com` / `jueling100@126.com` / `duanshuyong0@qq.com` |

`account_kind` 的判定规则是"除 internal/test 外一律算 customer"，所以这 4 个只是
**没被自动识别成测试账号**。**没有陌生客户在用养号** → 不需要用户通知与宽限期。

### 4.6.4 执行顺序（不可颠倒）

```
① 停掉养号取货入口（`product_match.py:825-828` 的 warmup 分支）—— 不再产生新数据
② **`lead_order.py` 的 WHERE 加 `track_type='outreach'` 过滤** —— 否则存量 92,017 条
   养号帖会混进正常领取（见 4.6.3b，这是最关键的一步，漏了就是线上事故）
③ 摘掉 7 个 MCP 工具（旧名直接报 tool_removed，指向 vibe_community / vibe_sub_catalog）
④ 35 条养号订阅状态改 `cancelled`（**不物理删**；数据保留，见 4.6.3b）
⑤ 删代码文件（warmup.py 等）+ 巡检项 + 文案
⑥ 更新 AOCI 条目（warmup 相关 4 条）

**不做的事**：不删 `lead_pool` 那 92,017 行、不删 `warmup_draft`/`warmup_log`、
不物理删订阅。理由见 4.6.3b —— 占 0.38% 空间、删了碰契约、且无法回溯。
```

**注意 ①② 的顺序**：先停取货（不再产生新行），再加过滤（把存量挡在领取之外）。
反过来的话，中间会有一段"存量还在、领取不过滤"的窗口，用户会领到养号帖。

### 4.6.5 替代路径（下线后用户该用什么）

| 原来用养号做什么 | 下线后用 |
|---|---|
| 找适合养号的社区 | `vibe_sub_catalog(query=)` 自己筛 |
| 判断某社区的安全边界 | `vibe_community(kind="safety", sub=)` |
| 看社区里什么内容被认可 | `vibe_sub_posts(order="score")` + `vibe_community(kind="commenters")` |

**我们不再替用户生成养号内容**——这正是 owner 指出的方向错误。

### 4.6.6 执行记录（2026-10-19 完成，七步全部落地）

| 步 | 内容 | 提交 | 线上验证 |
|---|---|---|---|
| ① | 停取货（`product_match`） | `15fedfc` | `run_product_pipeline` 返回 `skipped: warmup_retired` |
| ② | 领取加 `track_type` 过滤（`lead_order.claim_sql`） | `15fedfc` | 养号订阅 430 可领条数 **2,639 → 0** |
| ③ | 7 个工具变 `_retired` stub | `52f1670` | 线上 `_retired(` 8 处（1 定义 + 7 调用） |
| ④ | 35 条订阅改 `cancelled` | 线上 UPDATE 34 | 改后 35 条全 cancelled |
| ⑤ | 删 4 个代码模块 | `c24ad1a` | 线上移到 `backup/warmup_removed_*/`，服务正常 |
| ⑥ | 文案（skill 包 + 前端隐藏） | `962865e` / `bcae63f` / `3a4a99e` | 公网 JS 含过滤逻辑，`?v=20261019a` |
| ⑦ | AOCI 同步 | `32d6a00` | 109 条，`stage=aligned complete=true` |

**过程中的关键发现（都已修复）**

1. **`lead_order` 的 `track_type` 只是返回列、WHERE 里从没过滤** —— 不加过滤，存量 9.2 万条养号帖会混进正常线索领取，用户花钱领到的是养号社区的梗图帖。这是本次最危险的一处。
2. **`warmup_sub.ensure(key, conn)` 每次调 `vibe_subs` 都会幂等创建/激活养号订阅** —— 不删它，刚置 cancelled 的 35 条会被重新拉起来。
3. **`_corpus_size_order` 借住在 `warmup.py`** —— 它是通用的"按评论语料量排序"，被 `outreach_advice` 用着，删模块前必须先拆迁。
4. **我误删了 5 个工具**（`commenter_profile` / `top_commenters` / `sub_top_posts` / `post_body` / `warmup_subs`）—— 非贪婪正则在 CRLF 文件里吃过头，靠 `1i.a` 守卫（表头数 vs 装饰器数）发现，已从 HEAD 插回。

**线上终态**

```
mcp-server + v3-backend   active
MCP 握手                   200
8769                       单实例
养号订阅                   35 条全 cancelled
存量 92,255 行             保留（占 0.38%），但被过滤挡住
AOCI                       109 条（原 113），12,273 tokens
```

**遗留（B 方案，本轮未做）**：`app.js` 59 处 / `app-texts.js` 34 处 / `app.html` 4 处前端养号逻辑保留，
只是入口被过滤隐藏。等回滚窗口过了再彻底删。

## 五、兼容策略：**旧名不保留，直接报错**（2026-10-19 owner 定调）

> owner 原话：「不需要保留，只要访问旧接口有正确返回报错就行了。」

### 5.1 原则

**不留转发层，不留过渡期。** 旧工具名当场失效，报错必须让调用方**一眼知道怎么改**。

理由：留转发 = 两套并存 = 校验/限流/审计各写两份（正是工具膨胀的成因）。
一次性切断，报错当成迁移文档。

### 5.2 报错必须自带可执行的新调用

**`replacement` 字段必须是完整参数、可直接照抄，agent 拿到后能立刻重试，不需要再来问一次。**

```python
# ① 工具被合并 —— 最常见
{
  "ok": False,
  "error": "tool_moved",
  "message": "vibe_rejected 已移除。改用：vibe_leads(status=\"rejected\")",
  "replacement": {"tool": "vibe_leads", "args": {"status": "rejected"}}
}

# ② 工具被合并但参数也变了（如 keyword 的批量化）
{
  "ok": False,
  "error": "tool_moved",
  "message": "vibe_keyword_add 已移除。改用：vibe_keyword_edit(action=\"add\", items=[\"your word\"])",
  "replacement": {"tool": "vibe_keyword_edit",
                  "args": {"action": "add", "items": ["<要加的词>"]}}
}

# ③ 工具名拼错 —— 给最接近的候选，不给一堆无关的
{
  "ok": False,
  "error": "tool_not_found",
  "message": "没有 viber_leads。你是不是要 vibe_leads？",
  "suggestions": ["vibe_leads", "vibe_delivered"]
}

# ④ 工具被删除（正文已默认返回，不再有补读工具）
{
  "ok": False,
  "error": "tool_removed",
  "message": "vibe_post_body 已删除：vibe_sub_top_posts / vibe_sub_corpus 现在默认返回正文。"
             "只有 post_id 时用 vibe_sub_corpus(post_id=...)",
  "replacement": {"tool": "vibe_sub_corpus", "args": {"post_id": "<post_id>"}}
}
```

### 5.3 内部工具（用户不该看到的）

`vibe_perf` / `vibe_supply_status` / `vibe_pool_purge` 并进 `vibe_doctor` 后，
旧名**直接从工具面摘除**（不注册），所以调用方看到的是 `tool_not_found`，
`suggestions` 里给 `vibe_doctor`。

### 5.4 迁移成本由谁承担

- **我们**：一次性改完 21 个工具 + 旧名 stub（只回错误）+ 62 处文案
- **调用方**：按报错改调用。因为 `replacement` 是完整参数，改造成本是一次机械替换

### 5.5 上线窗口

**切换是原子的**——部署瞬间所有用旧名的 agent 都会失败，直到它们按报错改正。
建议在业务低峰部署，并提前把报错模板和映射表（§四）发出去。

## 六、对外文案定位（改前清单）

### 6.1 站点（5 处）

| 文件:行 | 原文片段 |
|---|---|
| `site/account.html:244` | `Product subscriptions: use <code>vibe_unsubscribe` |
| `site/app.html:65` | `(vibe_set_notify` |
| `site/app.html:70` | `由 agent 侧 vibe_set_notify` |
| `site/app.html:130` | `订阅由客户的 agent 走 MCP (vibe_subscribe` |
| `site/app.html:240` | `app / skill agent / 营销自建 agent 同一读面 (vibe_kw_history` |

### 6.2 Skill 包（49 处）

| 文件 | 提到工具名的次数 |
|---|--:|
| `publish/vibedollar-skill/README.md` | **28** |
| `publish/vibedollar-skill/references/billing.zh-CN.md` | 10 |
| `publish/vibedollar-skill/references/billing.md` | 8 |
| `publish/vibedollar-skill/SKILL.md` | 至少 1（工作流表第 ⑥ 步） |
| `publish/vibedollar-skill/scripts/kw_mine.md` | 2 |
| `publish/vibedollar-skill/scripts/kw_opt.md` | 1 |
| `publish/vibedollar-skill/references/use-cases.md` | 2 |
| `publish/vibedollar-skill/references/use-cases.zh-CN.md` | 2 |
| `publish/vibedollar-skill/references/mcp-config.md` | 1 |
| **根 `README.md`** | **13** |

### 6.3 待确认

- `README.md`（根目录）—— 需再扫一次是否含工具名
- `llms.txt` —— **不存在**（若曾规划过，需补）
- SKILL.md —— 需确认在 `publish/` 下还是根目录

---

## 七、新文案草稿

### 7.1 站点文案（`site/app.html` 等）

**原文**（app.html:130）：
> 订阅由客户的 agent 走 MCP (vibe_subscribe)

**新文**：
> 订阅由你的 agent 通过 MCP 创建（`vibe_subscribe`）；取消用同一个工具，传 `action="cancel"`。

**原文**（app.html:65 / 70，通知开关）：
> `vibe_set_notify`

**新文**：不变（该工具保留原名）。

**原文**（account.html:244）：
> Product subscriptions: use `vibe_unsubscribe`

**新文**：
> To cancel a subscription, call `vibe_subscribe` with `action="cancel"`.
> （旧名 `vibe_unsubscribe` 仍可用至 2026-11-16）

### 7.2 Skill 包 README（28 处，逐处替换）

**原则**：只改工具名与调用示例，**不动卖点句式**。示例：

**旧**：
```
vibe_rejected 列出被判不相关的候选
```
**新**：
```
vibe_leads(status="rejected") 列出被判不相关的候选
```

**旧**：
```
vibe_keyword_add / vibe_keyword_add_batch / vibe_keyword_remove
```
**新**：
```
vibe_keyword_edit(action="add" | "remove", items=[...])
```

### 7.3 公开文案的红线（不得违反）

删除/重写工具说明时**不得**出现：

- ❌ 关键词扩展方法论、`signal_lexicon` 词表、阈值（20/60/5/2）
- ❌ 基础设施信息（Cloudflare 隧道、托管节点、服务状态行）
- ❌ 任何"我们内部怎么算"的描述

只讲：**你需要什么 / 我们提供什么 / 费用如何 / 如何使用**。

### 7.4 计费文案（与本次合并无关，但改文案时会遇到）

现有承诺（`site/pricing.html`）：
> 线索在你首次领取时计费（评分、重复查看、导出免费）

本次工具合并**不改变**计费口径。若后续要把「按热度拉取」纳入计费，
需单独出方案并同步改这一句 + `mcp_server.py` 里 19 处「免费」文案。

---

## 七点五、内容拉取的计费与体积（2026-10-19 owner 定调，新增条款）

> owner 原话：「`vibe_sub_top_posts` 和 `vibe_sub_corpus` 直接带 body 并计费，
> 不要单独的 `vibe_post_body`。所有获取帖子的动作都返回全字段给用户。」
> 「不用回传是否相关，只要拉取就计费。」

### 7.5.1 计费口径

**概念前提（2026-10-19 owner 定调）**：拿到一个**完整的帖**（含正文），
就等同于**领取一条线索** —— 不区分是从 `vibe_leads` 拿的，还是从
`vibe_sub_top_posts` / `vibe_sub_corpus` 拿的。**我们不要求用户的用途**，只统一计费口径。

所以**不需要新增"内容拉取计费"这个条款**——它本来就落在"首次领取计费"的定义里。
要改的只是那些写着"免费"的说明：它们现在不成立了。

| 项 | 规则 |
|---|---|
| **触发点** | 拿到完整帖（= 领取线索），不依赖 `vibe_submit_score` 之类的相关性回传 |
| **计费单位** | **按条去重** |
| **去重依据** | `delivered_log` 唯一索引 `(api_key, url)` —— 同一个帖第二次拉**不重复计费** |
| **共用配额** | 与线索领取共用月配额（Free 1,000 / Starter 3,000 每日交付上限同口径） |
| **不覆盖** | `vibe_sub_catalog`（目录检索）、`vibe_sub_info`（安全数据）—— 不含帖子正文，不计费 |

按条去重的好处：**时间窗口重叠导致同一条帖出现在两次拉取里，不会被扣两次**；
翻页拉同一批也不会重复扣。这和现有「重复查看免费」的承诺是同一条逻辑。

### 7.5.2 体积约束（不砍字段，只限条数）

一条帖全字段（含正文 + 评论数 + 作者 + 时间）约 4–8 KB。100 条 ≈ 400–800 KB。

| 约束 | 值 | 理由 |
|---|---|---|
| `limit` 默认 | **20** | 一次往返拿够用的一屏，不炸 agent 上下文 |
| `limit` 上限 | **100** | 硬阀，超了回显 `limit_clamped` |
| `body_max_chars` | 4000（默认） | 超长正文截断并标 `body_truncated` |
| 单次响应目标 | ≤ 800 KB | 超过就建议调用方用 `offset` 翻页 |

**原则**：控制体积用**条数**，不用"砍字段"。字段要么全给，要么不给——不让调用方猜。

### 7.5.3 `vibe_post_body` 删除后**没有替代，也不需要**（2026-10-19 owner 纠正）

**不接受 `vibe_sub_corpus(post_id=)` 这种重载。**

理由：`vibe_sub_corpus` 的设计是「按时间确定性翻页、服务端零语义」，
参数是 `sub` + `cursor`；单取一个 `post_id` 既不需要 sub，也和"零语义翻页"直接冲突。

而"只有 post_id、没有正文"这个场景**在新设计下不存在**：
agent 的 post_id 只可能来自 `vibe_sub_top_posts` / `vibe_sub_corpus`，
而这两个工具现在**默认就返回完整帖（含正文）** —— 拿到 id 的同时已经拿到正文了。

**结论**：`vibe_post_body` 直接删除，不留替代。真要按 id 找，属于"翻回去看那一页"，
用原来的 cursor 重取，不需要专门工具。

### 7.5.4 对外承诺：`pricing.html` **一个字都不用改**

`site/pricing.html` 现写：

> 线索在你首次领取时计费（评分、重复查看、导出免费）

**这句继续成立**（2026-10-19 owner 定调）：不论用户以何种方式领取一个完整的帖子，
都等同于领取一条线索；我们不要求用户的用途，只统一收费口径。
既然"完整帖 = 线索"已经在定义里，就没有新条款要写。

真正要改的只有**内部/工具面的"免费"说明**——它们现在与事实不符：

| 位置 | 现状 | 改成 |
|---|---|---|
| `vibe_sub_top_posts` docstring | 「`include_body` **免费**，与 `vibe_sub_corpus` 一致」 | 删除（`include_body` 参数本身也删了，默认就带正文） |
| `vibe_sub_corpus` docstring | 同上表述 | 改成"返回完整帖，按领取线索计费" |
| `vibe_sub_catalog` / `vibe_sub_info` | — | **保持免费**（不含帖子正文，不是线索） |

`mcp_server.py` 里另外 16 处「免费」需逐个确认归属——凡是描述"拿到完整帖"的，
都改成计费口径；凡是描述"读自己的已领线索 / 评分 / 导出 / 目录检索"的，保持不变。

### 7.5.5 对外文案的红线（仍然适用）

计费说明可以写清楚"按条计费、重复拉免费"，
**不得**写我们怎么算相关度、用了什么词表/阈值、数据从哪个上游来（隧道/节点也不行）。

## 八、实施计划

> **不保留兼容 ⇒ 不能分阶段上线。** 中间态会出现"新名可用但旧名还活着"的两套并存，
> 那正是要消灭的东西。所以 P0–P4 必须在**同一次发布**里完成。

| 阶段 | 内容 | 预计 |
|---|---|---|
| **P0** | 实现 21 个新工具（含 `vibe_subs` 全字段返回、内容拉取带正文） | 4h |
| **P1** | 旧名改 stub：**只返回 §5.2 的四类错误**，不做任何转发 | 2h |
| **P2** | `subscription_id` 全部可选（取用户唯一订阅） | 2h |
| **P3** | 文案同步：站点 5 处 + skill 包 49+ 处 + 根 README 13 处 + 工具面 19 处「免费」 | 2h |
| **P4** | 本地回归（21 个工具逐个跑通 + 旧名四类报错各验一次） | 2h |
| **P5** | 低峰期一次性发布 | — |

**回滚方式**：整包回滚到上一版（因为是一次性切换，没有中间态可停）。

---

## 九、已确认的决策（2026-10-19 owner）

| # | 原问题 | 决策 |
|--:|---|---|
| 1 | 粒度够不够 | **20 个（合并 top_posts + corpus 后）** |
| 2 | 保留期 4 周是否合适 | **不保留**。旧接口只要返回**正确的报错**即可（见 §五） |
| 3 | `vibe_opt_log` 停用影响 | **不能停**。skill 包的 `SKILL.md:131` / `scripts/kw_mine.md` / `kw_opt.md` 都在用它记账 → 并入 `vibe_keyword_edit(action="log_opt")` |
| 4 | `vibe_subs` 两种语义是否拆开 | **不拆、也不用 `detail=` 参数**。列表返回时**直接带上全部命中统计字段**（线索统计 + 健康 + sub 命中） |

### 仍然开放的一点（不阻塞 P0）

- ~~`vibe_sub_corpus(post_id=)` 单条重载~~ → **不做**。该场景在新设计下不存在
  （agent 从 top_posts/corpus 拿 id 时已同时拿到正文），且与 corpus 的"零语义翻页"设计冲突
- 部署时点：一次性切换会让所有旧名调用方当场失败，需选低峰并提前通知

