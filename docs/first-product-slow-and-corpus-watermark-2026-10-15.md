# 初次建 product 为什么"慢" + "存量水位"设计（v2 更正版）

> 日期：2026-10-15　｜　触发：owner「用户初次建立 product，相关帖子很慢，库里如果有的话应该很快就搜出来了才对吧？
> 如果没有，设计一个水位，提醒用户修改关键词和 sub 面」
> 方法：**只读排查**（读代码 + 生产 `run_log` / `lead_pool` 实测），**未改任何 MCP 代码**
>
> **v2 更正**：owner 指出「agent 会取配置关键词和 sub」，并点名 **product id=461**。
> 照此实测后，v1 的**核心结论（原因②）是错的** —— 详见 §二。

---

## 〇、实测对象：product id=461（owner 指定）

| 字段 | 值 |
|:--|:--|
| `product_subs.id` | **461** |
| `product_subs.product_id` | 276（`product_keywords` 用的是这个键）|
| `api_key` | `…fbd8771b…`（同账号下另有 375/400/445 三个产品 —— **一账号多产品**）|
| `created_at` | **2026-10-15 17:11:37** |
| `last_run_at` / `last_run_n` | 17:13:22 / 0 |
| `total_leads` | 8 |

### 实测时间线（全部有一手证据）

| 时刻 | 事件 | 证据 |
|:--|:--|:--|
| 17:11:37 | 订阅创建；后台线程立即触发一次匹配 —— **非阻塞**（`threading.Thread(daemon=True)`） | `mcp_server.py:2141` |
| 17:11:37 | 该次触发**撞冷启动闸门**：`pipeline_blocked gate=no_keywords,no_sub_list kw_count=0 sub_list_count=0 action=vibe_keyword_add,vibe_sub_list_update` | `run_log` |
| 17:11:37 | `pipeline_sub … trigger=subscribe blocked=no_sub_list` | `run_log` |
| **17:12:28** | **agent 写入 24 个关键词**（`source=auto`） | `product_keywords` |
| **17:12:36** | **agent 写入 20 个 sub**（`source=agent`） | `product_sub_list` |
| 17:12:52 | `face_sd`（供需面分析，LLM） | `run_log` |
| **17:13:22** | `fresh_kw ran=1 s461:pooled=8` → **首批 8 条入池** | `run_log` + `lead_pool` |
| 17:13:22 | `stale_judge stock=8 pending=0 — 循环停摆: 有货没人判` | `run_log` |
| 17:22:49 / 17:24:12 | 后续 3 + 4 条（共 15） | `lead_pool` |

**⇒ 订阅 → 首批候选 = 105 秒；配置完成 → 首批 = 46 秒。**

---

## 一、owner 的两个判断：都对

### 1.1 「agent 会取配置关键词和 sub」✅ 对（v1 在这里判错）

**v1 的错误**：断言「`vibe_keyword_add` / `vibe_sub_list_update` **不触发**匹配 ⇒ 配完只能干等 ~10 分钟」。

**真实机制**：`v3_scheduler.run_fresh_kw_subs()`（`v3_scheduler.py:231`）

```
每 FRESH_KW_INTERVAL=60 秒扫一次:
  product_subs JOIN product_keywords
  WHERE status='active' AND product_id>0
    AND (last_run_at='' OR last_run_at IS NULL OR MAX(pk.created_at) > ps.last_run_at)
  → 命中即对该订阅立刻跑 run_product_pipeline
```

- 判据是「**词表比 `last_run_at` 新**」⇒ **agent 补词/扩词/重建词表都会被自动覆盖**
- 幂等：跑完 `sync_total_leads` 前移 `last_run_at` → 下 tick 不再命中
- 代码注释原文：「词表刚生成（新建/重建/扩词）的订阅**不该等下一轮 30min，应立即匹配入池**。实测均值 0.8s，可忽略。」

**461 就是活证据**：17:12:28 配词 → **17:13:22** 出 8 条（= 下一个 60s 节拍）。

**⇒ 待配时间上限是 60 秒，不是 10 分钟。**

> 另：`vibe_keyword_add_batch` 的 `source` **默认就是 `auto`**，docstring 原文「添加后**下次产品管线匹配即生效**」——
> 与「agent 会取配置」一致。

### 1.2 「库里如果有，应该很快就搜出来」✅ 对，且已实测坐实

`run_product_pipeline` 契约原文：**「取词 → 匹配 → raw 入池 (score=0, **零 LLM**)」** ⇒ 匹配就是**纯库内 FTS**。

**实测（461 的真实词表 × 真实 sub 清单，只读）**：

| 指标 | 实测 |
|:--|--:|
| 清单内 `post_store` 帖数 | **4,125** |
| 词数 | 24 |
| **匹配总耗时** | **0.44 秒**（单词最慢 0.076s） |
| 零 LLM 调用 | ✅ |

**⇒ 匹配层不是瓶颈，1 秒内的事。**

---

## 二、真正的"慢"在哪 🔴 —— **命中率**，不是速度

### 2.1 关键数据：**18/24 个词零命中（75%）**

> ⚠️ **v3 更正**：本文档 v2 写的是「21 个词零命中（87.5%）」—— **数错了**。
> 2026-10-15 由 `keyword_health` 实测复核为 **18/24 = 75.0%**（6 个词有命中：5/6/4/3/2/1）。
> 错误来源：手工数 24 行输出时漏看了 3 个 hit>0 的词。**教训：这类计数必须交给代码，不能手数。**

```
关键词                                    命中
app to learn words while reading           5
forget words after looking them up         6
how do you remember vocabulary from read   4
words i look up never stick                3
spaced repetition while reading            2
want to build a sentence mining workflow   1
其余 18 个                                  0
-----------------------------------------------
总命中 21（含重复）  ；match_posts 去重后 = 0（已入池的被 scored_posts 正确过滤）
```

**⇒ 清单里有 4,125 篇帖，词表只捞到 21 条。**这就是 owner 感知到的"搜不出来"。

### 2.2 根因：**词是"描述性长句"，而匹配是 AND 语义**

匹配走 `post_store.fts_match(...)` → PG `tsv @@ websearch_to_tsquery('english', kw)`
（`post_store.py:1751`）。`websearch_to_tsquery` 对多词是**隐式 AND**（含词干化）——
**所有词必须都出现**。于是：

| 词 | 词数 | 命中 | 说明 |
|:--|:--:|:--:|:--|
| `any app that adds words you tap to a review queue` | **11** | 0 | 描述句，无人逐字这么写 |
| `ebk reader with built in dictionary and review` | **8** | 0 | 同上 |
| `tool to collect new words from articles` | 7 | 0 | 同上 |
| `lingq alternative` / `migaku alternative` / `readlang alternative` | 2 | **0** | 短但**领域黑话**，Reddit 口语里不这么讲 |
| `app to learn words while reading` | 6 | 5 | **口语化**的少数 |

### 2.3 全库横向对比：这是**剂量-反应关系**，不是个例

| pid | 词数中位 | 命中率 | 零命中词占比 |
|:--|:--:|:--:|:--:|
| 232 | 2 | **225.85%** | 0% |
| 216 | 2 | 83.59% | 4% |
| 182 | 4 | 88.28% | 0% |
| 228 | 2 | 34.75% | 0% |
| 211 | 3 | 31.34% | 9% |
| 208 | 3 | 28.53% | 27% |
| 212 | 3 | 26.91% | 12% |
| **461（276）** | **5** | **≈4.2%** | **75.0%** |
| 183 | 6 | 14.25% | 33% |
| 187 | 6 | 6.52% | 20% |
| 203 | 4 | 6.58% | 24% |
| 139 | 5 | 3.52% | 0% |

**规律**：词数中位 **2–3** ⇒ 命中率 **27–225%**；词数中位 **4–6** ⇒ 命中率 **3.5–14%**。

全库汇总：**总查询 5,491,513 / 总命中 461,006 = 8.39%**，**零命中词 2,733 / 5,115（53%）**。

### 2.4 三条次要因素（真实存在，但都不是 461 的主因）

| # | 因素 | 对 461 是否成立 |
|:-:|:--|:--|
| ① | 订阅那次的 `_v3_immediate` **必然空转**（创建时词表/清单必为空）。**这是设计使然**，且 `pipeline_blocked` 已带 `action=…` 指引 | ✅ 成立（但不构成"慢"——它本来就是一次预期内的 no-op） |
| ② | 配置补齐后靠 `fresh_kw` 的 **60s 节拍**（不是即时） | ✅ 成立（46s） |
| ③ | sub 不在拉取池（`needs_pull`）= 库里真没料 | ❌ **不成立** —— 461 的 **20/20 全在池** |
| ④ | `stale_judge`:「有货没人判」—— raw 入池后需**客户端判分**，判分前候选停在 `score=0` | ⚠️ 461 触发过（17:13:22），后续 6 条 delivered 说明判分跑通了 |

---

## 三、"存量水位"设计（v2：**主指标改成命中率**）

### 3.1 口径修正 —— 水位**不能**用"库存量"

461 是反例：**库存 4,125 篇（看着很足），命中率 4%**。
若水位只看库存，会给出"✅ 充足"的**错误结论**。

### 3.2 要算的三件事（对"该订阅 sub 清单 × 当前词表"，**纯读、毫秒级**）

| # | 量 | 来源 | 用途 |
|:-:|:--|:--|:--|
| 1 | `subs_in_pool` / `subs_needs_pull` | **已有**（`vibe_sub_list_update` 回执） | 区分"库里没料" vs "有料没匹配上" |
| 2 | `stock_raw` | 清单内 `post_store`(+`comment_store`) 行数 | 供给侧体量（461 = 4,125） |
| 3 | **`zero_hit_kws` / `kws_total`** ⭐ | `product_keywords.hit_count=0` 的占比（**已有字段，无需新算**） | **主判据** |
| 4 | `stock_matched` | 用当前词表做 FTS 命中计数 | 能立刻交付的候选上限 |

### 3.3 分档与提示（这才是"提醒改关键词/扩 sub 面"）

| 水位 | 判据 | 提示与动作 |
|:--|:--|:--|
| 🔴 **词太窄** | **零命中词 > 60%** 且 `stock_raw` 充足 | **「库里有 4,125 篇，但 24 个词里 21 个一条没命中 → 词太长/太具体，砍到 2–3 个词、用口语说法」** |
| 🔴 **无料** | `stock_raw` ≈ 0 或 `needs_pull` 占比高 | 「这些 sub 还没取货（已排队）→ 也可先换**已在池**的 sub」 |
| 🟡 **偏薄** | `0 < stock_matched < 日线 × K` | 「只够撑 X 天 → **扩 sub 面**（`vibe_sub_search` + `vibe_sub_list_update --mode add`）」 |
| ✅ **充足** | 零命中词低 且 `stock_matched ≥ 日线 × K` | 「够支撑，后台持续补新」 |

> 日线口径**复用** `vibe_sub_health` 已有的 `line = 2×(配额/30)`，不另造。

### 3.4 出口（放在用户必然看到的地方）

1. **`vibe_keyword_add*` / `vibe_sub_list_update` 回执**：直接带**零命中词占比** + 水位档 + **下一步动作**
2. **`vibe_sub_health`**：新增 `corpus_stock{raw, matched, zero_hit_pct, level, advice}`
3. **`vibe_leads` 的 `waiting` 文案**：带"在等什么"（配置缺 / 待取货 / 已入池待判分）
4. **`vibe_subscribe` 回执**：把「创建后立即开始」改成**诚实版**——"还需配词表 + sub 清单，配完 ≤60s 出候选"

### 3.5 建议同时修的两件

| # | 修法 | 收益 |
|:-:|:--|:--|
| 4.1 | `vibe_keyword_add*` / `vibe_sub_list_update` 收尾时，若"配置由不全翻转为齐全"→ **立即触发一次**（复用 `_v3_immediate`） | 配完**立刻**出候选，把 60s 节拍压到 0 |
| 4.2 | `vibe_subscribe` 那次 `_v3_immediate` 改成「配置齐全才触发」，或保留但**回执里说明它是预期 no-op** | 少一行会被误读的 `pooled=0` 日志 |

---

## 四、优先级

| 序 | 动作 | 成本 | 收益 |
|:-:|:--|:--|:--|
| **1** | **水位主指标 = 零命中词占比**，回在 `keyword_add*` / `sub_list_update` / `sub_health` 三处 | 小（字段已有，纯读聚合） | **直接回答 owner 的问题**：库里有没有料 + 词有没有用 |
| 2 | 4.1 配置补齐即触发 | 小（1 处公共函数 + 2 处调用） | 消灭 60s 节拍等待 |
| 3 | `vibe_leads` 的 `waiting` 文案带"等什么" | 小 | 消除"点了没反应" |
| 4 | 4.2 空转触发语义化 | 小 | 日志干净 |

> ⚠️ 本轮**未改任何 MCP 代码**（属客户侧契约，按铁律：先报告 → 请示 → 再实施）。
> 待 owner 拍板后按上表顺序落地。

---

## 五、v1 → v2 更正清单

| v1 的结论 | v2 实测 | 判定 |
|:--|:--|:--|
| 「`vibe_keyword_add` / `vibe_sub_list_update` **不触发**匹配」 | `run_fresh_kw_subs` 每 60s 扫"词表比 `last_run_at` 新"的订阅并立即跑 | ❌ **v1 错** |
| 「配完要**干等 ~10 分钟**」 | 461 实测 **46 秒**（60s 节拍内） | ❌ **v1 错** |
| 「订阅那次触发是**机制缺陷**」 | 是**设计使然**（创建时配置必为空），且 `pipeline_blocked` 带 `action` 指引 | 🟠 **定性过重** |
| 「慢在 `needs_pull`（库里没料）」 | 461 **20/20 sub 全在池**，库里 4,125 篇 | ❌ 对 461 不成立 |
| 「匹配零 LLM，应该很快」 | **0.44 秒**，坐实 | ✅ 对 |
| — | **新增**：真瓶颈 = **命中率 4.2% / 零命中词 75%**（v3 复核值），根因 = 长词 × AND 语义 | 🆕 **v2 新增** |

---

## 六、已实施：零命中词上报 + 好词范例（owner 定调，2026-10-15）

> owner 原话：「**最重要的是零命中的词要报告给 agent，让 agent 修改关键词，最好给 agent
> 反馈最佳的关键词范例，例如里边 vibedollar 自订阅的关键词多轮优化后效果就很好**」

### 6.1 新增 `product_match.keyword_health(conn, sub_id)`

纯读、零 LLM。**为什么不用现成的 `product_keywords.hit_count`**：它是**累积列**，
新词要先跑几轮才有数 —— 而 agent 最需要反馈的时刻恰恰是**刚写完词**。
所以这里用当前语料**实时** FTS 实测（实测 ~32ms/词，封顶 60 词）。

判级与动作：

| verdict | 判据 | 给 agent 的动作 |
|:--|:--|:--|
| `keywords_too_narrow` | 零命中 ≥ 60% | 「库内有 N 篇但 M/K 个词一条没命中 → 按 playbook 改成**用户口语句式**，用 `vibe_keyword_add_batch` 覆盖，≤60s 生效」 |
| `keywords_weak` | 零命中 ≥ 30% | 「把 `zero_hit` 里最长的几个改短并改成口语问句」 |
| `no_corpus` | 清单内语料 < 200 | 「**不是词的问题** —— 先换/加已在拉取池的 sub，或等取货」 |
| `no_keywords` | 词表空 | 「先补词，写词前先看 playbook」 |
| `ok` | 其余 | 正常 |

### 6.2 新增 `KW_PLAYBOOK`（范例库，直接回给 agent）

- **why**：匹配是 `websearch_to_tsquery` 的**隐式 AND**（每个实词都必须出现）
- **rules** ×5：写用户口语 / 砍无实义连接词 / 竞品用大众名+自然动作 / 领域黑话可用 / 长度不是唯一因素
- **templates** ×7：`how to <X>` / `<X> while <Y>` / `where to find <X>` / `<动作> <具体对象>` …
- **好例（风格 A · 口语问句 4-6 词）**：product 139（vibedollar 自订阅，19 词**零命中 0/19**，
  清单内 166,116 篇命中 3,350 篇，累计入池 **4,813** 条）
  `how to get first customers`(2,615) / `find customers on reddit`(400) / `where to find b2b clients`(164) …
- **好例（风格 B · 短名词短语 2-3 词）**：product 397 PulseBoard（**零命中 0/10**）
  `feedback tool`(2,908) / `feature requests`(433) / `product roadmap`(269)；
  product 400 WalkLoop（**零命中 0/12**）`pet sitter schedule`(64) / `dog walking app`(58)
- **反例**：product 461 实测零命中的原词（`any app that adds words you tap to a review queue` …）

### 6.3 挂载出口（agent 必经的三处）

| 出口 | 加的东西 | 为什么 |
|:--|:--|:--|
| **`vibe_keyword_add_batch`** ⭐ | ① **工具说明里写进 rules/句式/正反例**（agent 调用前必读）② 返回带 `keyword_health` + `playbook` | **写完词当场看到哪些是死的** —— 这是 owner 要的"报告给 agent 让 agent 改" |
| `vibe_keywords` | 返回带 `keyword_health` | agent "看词表"时就知道哪些词废了 |
| `vibe_sub_health` | `data.keyword_health` | 与 `setup` / `pool_gap` 并列的健康维度 |

### 6.4 🔴 性能坑（已修，并加了回归守卫）

第一版直接写 `SELECT count(*) FROM post_store WHERE lower(sub) IN (…)` →
**实测 12.25s**（走 `idx_post_sub_utc` 扫 179 万行；product 139 的体检总耗时 **15.25s**，
会把 MCP 工具调用拖垮）。

**修法**：外层套 `LIMIT 2001`（我们只需知道"够不够"，不需要精确值）→
实测 **18ms**（有语料）/ **0.16ms**（零语料），**快 680 倍**。
超上限时 `corpus_posts = 2001` 且 `corpus_capped=True`，文案用 `≥2000`，不把封顶值说成真实总量。

**修复后实测（4 个真实产品，全部 < 1s）**：

| 产品 | 耗时 | verdict | 零命中 |
|:--|--:|:--|:--|
| 461（新建，有问题） | **0.49s** | `keywords_too_narrow` | 18/24 (75.0%) |
| 139（vibedollar 自订阅） | **0.93s** | `ok` | 0/19 (0.0%) |
| 400（WalkLoop） | **0.33s** | `ok` | 0/12 (0.0%) |
| 397（PulseBoard） | **0.71s** | `ok` | 0/10 (0.0%) |

> **`test_keyword_health.py` K6 就是为了钉死这条**：断言语料计数的 SQL **必须**带外层 LIMIT。

### 6.5 验证

- `tests/test_keyword_health.py`：**33/33 PASS**（判级/边界/性能封顶/输出契约/playbook/降级）
- 回归：`test_doc_contract_guards` ALL PASS · `test_store_alerts` 49/49 ·
  `test_pool_phase_flags` 58/0/3
- **生产只读端到端**：4 个真实产品跑通（上表）；`/opt` 未改动
- 新增代码全部 `py_compile` 通过；仓库两份文件保持**纯 CRLF**（部署前仍需 LF 归一）

> ⏳ **未部署**（按铁律：MCP 属客户侧契约，改完先本地+只读验证，等 owner 放行再上线）。

### 6.6 顺带发现（未处理，需 owner 拍板）

**`decide_kw()` 的退役存在假阴性**：product 139 的 11 个 `retire` 词
（`how to find b2b leads` / `find first customers saas` / `cold outreach targeting` …）
在 **2026-09-01~09-03** 只跑了 `qc=3~11` 轮、0 命中就被永久淘汰
（`MIN_QUERIES=3` + `RETIRE_SCORE=1.0` + `hit<=1`）；而 **v2.2 sub 锚点是 2026-09-09 才上线**。

**拿它们在当前语料上实测 → 能命中 10–385 篇**；其中
**仅这 11 个退役词能命中、现役词命中不到的帖 = 399 篇（占现役 3,350 篇的 12%）**
—— 因为 `get_product_kws` 只取 `status IN ('active','monitor')`，`retire` **永久不参与匹配**。

⇒ 建议（待批）：给退役词加**复活机制**（定期用当前语料复测，命中恢复即转回 active），
或把 `MIN_QUERIES` 从 3 提高、并在淘汰前要求"语料已就绪"。

---

## 七、已实施：**领贴产出体检 `yield_health`**（owner 定调，2026-10-15）

> owner 原话：「**agent 领贴的时候会看到词和 sub 的命中率，然后去优化关键词**」

§六 解决的是"**写完词的那一刻**"能看到问题（`keyword_add_batch` 实时反馈）；
本节解决"**领贴的那一刻**"—— 领完（或发现没货）时必须能当场知道**为什么**。

### 7.1 挂在 2 个出口（`_sub_yield_health` 一份实现，两条路径共用）

| 出口 | 字段 | `source_status` | 为什么在这 |
|:--|:--|:--|:--|
| `vibe_leads` | `yield_health` | `ok` | 领完就知道本批是哪几个 sub 贡献的、哪些词是死的 |
| `vibe_leads` | `yield_health` | `waiting` / `exhausted` | **最需要** —— 没货时必须回答"为什么没货" |
| `vibe_leads` | `yield_health` | `config_missing` | 同上 |
| `vibe_leads` | `yield_health` | `pending`(**peek**) | **计费前提下的免费通道**：看一眼不用先领一批（领贴"首领即计费"） |
| **`vibe_sub_health`** | **`sub_yield`** | — | 体检语义更对口，与同处的 `keyword_health`（管**词**）并列 —— 两者合起来才是「**扩词 vs 换 sub**」的完整依据 |

> `vibe_leads.yield_health.subs` 与 `vibe_sub_health.sub_yield` **是同一份实现（`_sub_yield_health`）的输出**
> —— 生产实测两者 JSON **完全相等**（`True`）。改一处即改两处，不会漂移。

### 7.2 返回结构

```json
"yield_health": {
  "keywords": {
    "total": 31, "ran": 31, "never_ran": 0,
    "zero_hit_n": 18, "zero_hit_pct": 58.1,
    "zero_hit": ["…按**词长降序**…"],          // 越长的越该砍成 2~3 短词
    "top": [{"kw": "app to learn words while", "hit": 6}]   // 只列**真有命中**的
  },
  "subs": {
    "total": 14, "yielded": 4, "zero_yield_n": 10,
    "zero_yield": ["Brainscape", "clozemaster", "duolingo", …],
    "zero_yield_stock": {"duolingo": 804, "EnglishLearning": 598, "medicalschoolanki": 96},
    "stock_probed": 10,
    "best": [{"sub": "languagelearning", "leads": 12}, {"sub": "Anki", "leads": 7}]
  },
  "advice": "10/14 个 sub **至今 0 产出**（其中 8 个库里有料 —— 问题在词不在 sub）→ …"
}
```

**`zero_yield_stock` 是这套设计的核心** —— 它把"没产出的 sub"分成两类，直接指向不同动作：

| 零产出 sub 的库存 | 含义 | 该做什么 |
|:--|:--|:--|
| **有料**（duolingo 804 篇） | 词没覆盖到这个社区的用语 | **改词** |
| **没料**（0） | 这个 sub 根本没被取货 | **换 sub**（`vibe_sub_catalog` 挑 `in_pool=true`） |

### 7.3 为什么**不**跑实时 FTS（与 §六 `keyword_health` 的关键区别）

| | `keyword_health`（§六） | `leads_yield_health`（本节） |
|:--|:--|:--|
| 挂在哪 | `keyword_add_batch` / `keywords` / `sub_health` | `vibe_leads` 的 4 条路径 |
| 口径 | **实时 FTS**（逐词查当前语料） | **`hit_count` 历史列**（实际跑出来的） |
| 为什么 | 刚写完的词**没有历史数** | 领贴时词表**已跑过若干轮** |
| 成本 | ~32ms/词 × ≤60 词 | **0 次 FTS**（实测 helper 自身 **8–17ms**） |

**口径一致性已实测**：461 的 `hit_count=0` 的 18 个词，与实时 FTS 判定**完全一致**（18/31）。

### 7.4 生产实测

| 订阅 | 状态 | 耗时 | 体检结果 |
|:--|:--|--:|:--|
| **461**（owner 已在优化中：词 24→31、sub 20→14） | `pending`(peek) | **232–293 ms** | 零命中 **18/31 (58.1%)**；sub 14 个里 **10 个零产出，其中 8 个库里有料** |
| **461**（池空） | `waiting` | 252 ms | 同上 |
| **139**（vibedollar 自订阅，对照组） | — | 17 ms | 零命中 **0/19**；**20/20** sub 都有产出 ✅ |
| **461**（`vibe_sub_health`） | — | 1508 ms（其中 `sub_yield` 仅 ~10ms，其余是该工具原有的实时 FTS `keyword_health`） | `sub_yield` 与 peek 的 `yield_health.subs` **JSON 完全相等** ✅ |

**461 暴露的正是这套设计要抓的**：`duolingo` 库里有 **804 篇**、`EnglishLearning` **598 篇**，
却**一条候选都没产出** —— 词表完全没覆盖这两个社区的用语。
`advice` 直接给结论：「**库里有料的改词（词的问题）、库里没料的换 sub**」。

### 7.5 覆盖与风险

- **分支覆盖**：实测了 `peek`（内联调用路径）与 `waiting`（`_yh` 变量复用路径），
  `ok` 分支与 peek **走完全相同的写法** ⇒ 两条路径都已覆盖（`ok` 未单独实测 —— 领贴计费）
- **严格只读**：全是 `SELECT`（peek 的"不改状态"语义未破）
- **异常安全**：任何异常降级成 `{"err": ...}`，**不影响领贴主流程**
- **兼容性**：只在 `data` 里**新增键**，既有键（`source_status` / `posts` / `pool_stats`）**全未变**
- ⚠️ `zero_yield_stock` 对零产出 sub 的库存探测**封顶 12 个**（逐个走 `idx_post_sub_lower`，~18ms/个）
