# MCP 工具面精简方案（58 → 23）

> 状态：**设计稿，未改任何代码**。基线：`vibedollar_v2/mcp_server.py`（8,478 行，58 个 `@mcp.tool`）。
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

## 三、目标设计：23 个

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

### 订阅（3）

| 工具 | 说明 |
|---|---|
| `vibe_subscribe` | `action="create"`（默认）/ `"cancel"`；`update_sd=`（供需四段）/ `update_sublist=`（sub 清单） |
| `vibe_subs` | 列表；`detail="health"` 拿健康；`subscription_id` 可选 |
| `vibe_catalog` | `query=` 检索候选 sub（合并 catalog + search） |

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
| `vibe_keyword_edit` | `action="add" | "remove" | "exclude_pair" | "log_opt"`；**只保留批量入口** `items=[...]`，加一个词就是 `items=["词"]` |

> **为什么不保留 `vibe_keyword_add` / `_add_batch` / `_remove`**（2026-10-19 owner 定调）：
> 调用方全是 agent，不存在"必须单条手动"的场景；单条只是批量的 `n=1`。
> 一个入口 = 一份校验 = 一处限流，不会出现"加单个漏了去重、批量没走审计"的分叉。
>
> 读面合并进 `vibe_keywords`（词表 + `history=True` 变更史）——**读**只有一处，**写**只有一处。

### 内容探索（2）

| 工具 | 说明 |
|---|---|
| `vibe_sub_top_posts` | 某社区热帖榜，**默认返回全字段（含正文）** |
| `vibe_sub_corpus` | 逐贴扫某 sub 语料，**默认返回全字段（含正文）** |

> **删除 `vibe_post_body`**（2026-10-19 owner 定调）：它存在的唯一理由是"上面两个工具
> 默认不带正文，补读要按 id 直取"。既然拉取时就已经带了正文，这个补读工具就没有场景了。
>
> **不再用 `include_body` 参数区分**：能一次给全就给全，不让调用方猜"要不要正文"。
> 需要控制体积用 `limit`（条数），不用"砍字段"。
>
> `vibe_community(kind="commenters"|"profile"|"safety")` 保留在内容探索域，共 3 个工具。

**合计修正**：4+3+4+1+3+1+1+3 = **20 业务** + 1 内部 = **21**

### 养号（1）

| 工具 | 说明 |
|---|---|
| `vibe_warmup` | `what="subs" | "prompt" | "log" | "logged" | "status" | "threads" | "ramp"`（`ramp` 吸收 `vibe_account_ramp`） |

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
| `vibe_doctor` | 吸收 `vibe_perf` / `vibe_supply_status` / `vibe_pool_purge` / `vibe_sub_health` |

**合计 4+3+4+2+4+1+1+3 = 22 业务 + 1 内部 = 23。**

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
| `vibe_sub_health` | `vibe_subs(detail="health")` |
| `vibe_sub_catalog` | `vibe_catalog(query=)` |
| `vibe_sub_search` | `vibe_catalog(query=)` |
| `vibe_subs`（sub 命中统计） | `vibe_subs(detail="subs")` |
| `vibe_rejected` | `vibe_leads(status="rejected")` |
| `vibe_rejected_body` | `vibe_leads(status="rejected", include_body=True)` |
| `vibe_export_leads` | `vibe_leads(format="export")` |
| `vibe_get_delivered` | `vibe_delivered(lead_id=)` |
| `vibe_submit_score` | `vibe_score(scores=[...])` |
| `vibe_score_discuss` | `vibe_score(discuss=True)` |
| `vibe_keyword_add` / `vibe_keyword_add_batch` | `vibe_keyword_edit(action="add", items=[...])`（单条 = `items=["词"]`） |
| `vibe_keyword_remove` | `vibe_keyword_edit(action="remove", items=[...])` |
| `vibe_kw_history` | `vibe_keywords(history=True)` |
| `vibe_pair_exclude` | `vibe_keyword_edit(action="exclude_pair")` |
| `vibe_sd_update` | `vibe_subscribe(update_sd=)` |
| `vibe_sub_list_update` | `vibe_subscribe(update_sublist=)` |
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
| `vibe_opt_log` | `vibe_keyword_edit(action="log_opt", outcome=, reason=, n_new_kw=)` —— **保留能力**：skill 包的 kw_mine / kw_opt 工作流依赖它记账 |
| `vibe_post_body` | **删除**（正文已在拉取结果里；只有 post_id 想单取的场景由 `vibe_sub_corpus(post_id=)` 兜底，见 §7.5） |
| 其余（`vibe_leads` / `vibe_delivered` / `vibe_keywords` / `vibe_sub_top_posts` / `vibe_sub_corpus` / `vibe_register` / `vibe_balance` / `vibe_set_notify` / `vibe_subscribe` / `vibe_recover_lead` / `vibe_app_bootstrap` / `vibe_bundle` / `vibe_delivery`） | 保留原名 |

---

## 五、兼容策略：旧名保留 + 报错带新用法

### 保留期：4 周

旧工具名**不删**，改成薄壳转发到新实现。这样：

- 已接入的 agent 无感
- 我们拿到干净的新接口
- 到期后统一摘除

### 报错信息（用户要求：必须包含新用法）

**两种情况都要带新用法**：

```python
# ① 旧工具被调用时 —— 正常转发，但结果里带迁移提示
{
  "ok": True,
  "data": {...},
  "deprecated": {
    "tool": "vibe_rejected",
    "replaced_by": "vibe_leads(status=\"rejected\")",
    "sunset": "2026-11-16",
    "note": "旧名仍可用，但请改调 vibe_leads(status=\"rejected\", include_body=true)；"
            "本工具将在 2026-11-16 后移除。"
  }
}

# ② 旧工具入参已不被支持时 —— 明确报错 + 可直接照抄的新写法
{
  "ok": False,
  "error": "unsubscribe_requires_action",
  "message": "vibe_unsubscribe 已合并进 vibe_subscribe。请改调："
             "vibe_subscribe(action=\"cancel\", subscription_id=123)",
  "replacement": {
    "tool": "vibe_subscribe",
    "args": {"action": "cancel", "subscription_id": 123}
  }
}

# ③ 已合并的写操作 —— 指向新工具，并说明能力没丢
{
  "ok": False,
  "error": "tool_merged",
  "message": "vibe_opt_log 已并入 vibe_keyword_edit。记账能力不变，请改调："
             "vibe_keyword_edit(action=\"log_opt\", outcome=\"mined\", reason=..., n_new_kw=3)",
  "replacement": {"tool": "vibe_keyword_edit", "args": {"action": "log_opt"}}
}

# ④ 工具名拼错/不存在 —— 给出最接近的候选
{
  "ok": False,
  "error": "tool_not_found",
  "message": "没有 viber_leads 这个工具。你是不是要 vibe_leads？",
  "suggestions": ["vibe_leads", "vibe_delivered"],
  "all_tools": "调 vibe_app_bootstrap 可一次拿齐当前可用的工具面说明"
}
```

**实现要点**：`replacement` 字段必须是**可直接照抄的完整调用**（工具名 + 参数），
不是文字描述——agent 会直接拿它重试。

---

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

### 7.5.3 `vibe_post_body` 删除后的唯一兜底

只有 `post_id`、不知道它在哪个 sub 时，用：

```
vibe_sub_corpus(post_id="abc123")   # 单条直取，同样返回全字段、同样计费
```

**注意**：这是同一工具的重载形态，不是新工具。若 owner 认为"只有 post_id"这个场景
根本不该存在（agent 都是从榜/语料里拿 id），那连这个重载都可以不做。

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

| 阶段 | 内容 | 风险 | 预计 |
|---|---|---|---|
| **P0** | 5 个内部工具并成 `vibe_doctor`，`vibe_opt_log` 停用 | 极低（用户本不用） | 1h |
| **P1** | 旧名薄壳转发 + `deprecated` 提示（不改调用方） | 低 | 2h |
| **P2** | 五组成对合并（leads/delivered/keywords/warmup/outreach） | 中（改实现） | 3h |
| **P3** | `subscription_id` 全部可选（取用户唯一订阅） | 中（触碰鉴权路径） | 2h |
| **P4** | 文案同步（站点 5 处 + skill 包 49 处） | 低（文本） | 2h |
| **P5** | 4 周后摘除旧名 | — | — |

**每阶段独立可回滚**，P0/P1 可以先上，观察一轮再继续。

---

## 九、待你确认

1. **23 这个粒度**够不够，还是再激进一点（比如把「内容探索」4 个也并成 `vibe_sub(kind=)`）
2. **保留期 4 周**是否合适
3. ~~`vibe_opt_log` 停用影响~~ → **已查清，不能停用**：skill 包的 `SKILL.md:131`、
   `scripts/kw_mine.md:37,94`、`scripts/kw_opt.md:26`、`README.md:162` 都在用它记账。
   已改为并入 `vibe_keyword_edit(action="log_opt")`，能力保留（客户端 app 不调它，`site/app.html` 只调 3 个工具）
4. **`vibe_subs` 的两种语义**（订阅列表 vs sub 命中统计）是否该彻底拆开而不是靠 `detail=` 区分
