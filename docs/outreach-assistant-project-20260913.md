# 触达助手（Outreach Assistant）立项与调查 — 2026-09-13

> **owner 定调**：「立项，先调查，然后写文档」+「我们现在虽然获得了线索，但是缺乏
> 触达，Reddit 对发帖的管理还是很严格的，很容易被封禁」。
> 本文 = 调查结论 + 可行性核查 + 方案/阶段/验证 + 借鉴清单。**尚未开工实现**（先文档后代码）。

## 0. 一句话

**我们已经有"发现"（线索），缺"触达"（怎么把它变成一次安全的对话）。**
本项目做的是**触达助手（建议 + 草稿 + 风险提示 + 人工闸）**，**不是自动发帖机**。

## 1. 问题定义

| 现状 | 缺口 |
|---|---|
| `lead_pool` 有线索（url / body / 判定理由 / score / comment_id），`delivered_log` 有交付快照 | 客户拿到链接后**自己去回帖**；回什么、能不能回、会不会被删/被封，全靠客户自己判断 |
| Reddit 对自我推广极严：**sub 规则 / flair 强制 / AutoMod karma+账号年龄门槛 / 删帖率** | 我们**没有任何 sub 级"可回复性"数据**；一封号 = 客户白干 + 我们背书受损 |
| 竞品 `reddit-growth-mcp` 只给"发帖建议"（不代发） | 说明**"只给建议"是当前唯一跑通的低风险形态** |

## 2. 调查：同行怎么做的（可借鉴的事实）

### 2.1 `reddit-growth-mcp`（latent-9，MIT，免费）

- **不代发帖**：不需要账号/API key，纯公共档案（Arctic Shift）→ 输出"去哪发/发什么/会不会被删 + 草稿 0–100 分"。
- 方法论 6 条（直接可借）：
  1. **删帖率 + 安全标签**（safe / moderate / strict）；
  2. **AutoMod 过滤 ≠ 被删**（标"不确定"，因常被事后放行）；
  3. **分数 settled ≈ 36h** → 分析**排除最近 2 天**；
  4. **中位数排名**（防单条爆款带偏）+ **最小样本门槛** + **置信度标注**；
  5. **反点击诱饵**（只在社区确实惩罚时才扣分）；
  6. **诚实 Limitations**（相关性、非保证；流量为估算）。

### 2.2 `gtm-coding-agent` / **Clearbox**（shawnla90）—— 同定位、且已把触达做成技能

| 它的资产 | 内容（对我们最值钱的部分） |
|---|---|
| 技能 `reddit-engage` | **value-first 回复 + 逐条人工确认闸（approve-each-one human gate）** ← 正是我们要的形态 |
| 技能 `reply-engine` | **受限模板：≤18 词回复** + **把 sub 规则钉在同一张表的标签页**（rules-pinned sheet tab） |
| 章节 22「Headless LinkedIn Outreach」 | **用客户自己的账号发**（Playwright）+ **SQLite 台账** + **只读观测者**；结论："**连接备注才是战役，跟进不是**" |
| 技能 `reddit-agency` | 11 视图表 + 引导式 Notion brief + **多账号记分卡**（agency 交付形态） |
| 章节 19 + Reachability Grading | **证据分层**："检索到 ≠ AI 引用 ≠ 精确 citation ≠ 互动 ≠ 业务结果，**分开记**"；**只对作者主页自述的公司域名做富化**，其余进人工复核；评级要与既有基线**并排对比并坦白重叠**（10,088 行：6,776 一致 / 819 纠正 / 793 基线漏掉） |
| 分发打法 | MIT 仓库 + 23 章网页书 + 模板/prompt/starter + **Releases 当订阅**（star/watch 触发）+ demo 视频 + 付费引擎（clearbox.to 7 天试用）+ agency 技能 |

**结论**：触达侧的"正确形态"已经被验证过 —— **价值优先的短回复 + 逐条人工确认 + 规则可查 + 从客户自己账号发 + 台账可审计**；**代发/批量私信是红线**。

## 3. 可行性核查（我们的数据够不够）

| 需要的数据 | 我们有没有 | 结论 |
|---|---|---|
| 线索（帖/评论 + 正文 + 为什么相关） | ✅ `lead_pool`（url/body/comment_id/reason/score）+ `delivered_log`（正文快照） | 可直接用 |
| 目标 sub 的**发帖时间窗 / flair / 标题风格** | ✅ 可从 `post_store`(264 万帖: sub/created_utc/score/comments_count/body) 统计 | 可做（中位数 + 样本门槛） |
| 目标 sub 的**删帖率** | ✅ **档案里有**（2026-09-13 实测，见下） | 可直接算 |
| **AutoMod / karma / 账号年龄门槛 / sub 规则文本** | ❌ 无（`removed_by_category='automod_filtered'` 只能告诉我们"被 AutoMod 拦过"） | 需抓 sub 规则（公开 sidebar/wiki）+ 标注为**推断/不确定**（宁缺勿猜） |
| 客户账号状态（karma/年龄） | ❌ 无（客户自己的账号） | 做成**客户自填**（表单三项）或不做门槛判断，改为风险提示 |

**P0 调查已完成（2026-09-13，owner 指令"看 Arctic 档案"）：档案含移除字段，无需凭据。**

```
posts/search 原始键 (100/100 条样本都有):
  removed_by_category  ← 样本值: "automod_filtered"
  removed_by / removal_reason / mod_note / mod_reason_by / mod_reason_title / mod_reports
  banned_at_utc / approved_at_utc / approved_by
  被删帖 selftext = "[removed]"
comments/search: 有 removal_reason/mod_note…, **无 removed_by_category** (评论靠 body="[removed]"/"[deleted]")
```

→ **结论**：删帖率**可由档案直接算**（这正是竞品 `analyze_acceptance` 无凭据也能跑的原因：档案里同时存了**存活帖与被删帖**）。
**按 owner 定调：暂不申请 Reddit API 凭据** —— 本路线已足够，凭据只用于"精确 live diff 消歧"（`automod_filtered` 是否后来被放行），可后置。
**注意口径**（照抄竞品的严谨）：`removed_by_category='automod_filtered'` 属**不确定**（常被事后放行），要与确认移除**分开计**；确认移除才计入 strict 标签。

→ **可行性结论**：**删帖率/安全标签现在就能做（档案路线，无凭据）**；P0 只剩"抓 sub 规则文本"一件小事。

## 3.5 安全的定义：**四层复合判定**（2026-09-13 owner 追问后更正）

> owner：「判定安全是判定 sub 安全还是什么安全？」
> **更正**：本文早期版本把"安全"写成了 sub 级风险标签 —— 那是**四层里的一层**。
> 客户真正要的是一个结论：**「照这份草稿、在这条帖下、用我这个账号去回，会不会被删/被封？」**

| 层 | 判定对象 | 数据来源 | 可自动 | 对**回复**场景的权重 |
|---|---|---|---|---|
| **L1 小区 sub** | 该社区对自我推广/回复的容忍度：**评论移除率**、规则摘要、是否强制 flair、NSFW/类型 | 档案（**评论**有 `removal_reason`、被删评论 `body=[removed]/[deleted]`；帖有 `removed_by_category`/`link_flair_text`）+ `sub_catalog.public_description`（已有） | ✅ | **背景权重**（非主判据） |
| **L2 帖子/线索 thread** | **这一条**能不能回：已删（`removed_by_category`）/`locked`/`archived`/`over_18`/mod 公告（`stickied`/`distinguished`）/太老/已有人回过同样内容 | 我们已有的 `post_store`/`lead_pool` 列 + 按需查档案 | ✅ | **高（可一票否决）** |
| **L3 内容 draft** | 这份回复**像不像广告**：链接/品牌词/推销句式/全大写/emoji 堆砌/点击诱饵/长度/是否真回答问题 | **纯函数自检**（零数据依赖） | ✅ | **最高**（我们能控，也是被删主因） |
| **L4 账号 account** | 客户账号有没有资格发言：karma 档/账号年龄/是否被该 sub ban/是否 shadowban | **我们看不到** → 客户**自填**；sub 规则门槛只能"提示" | ❌ | 高（门槛不过，发啥都白搭） |

**两条关键修正**：

1. **主判据不是 sub 删帖率，而是「L3 内容自检 + L2 帖状态」**；竞品的 `removal-aware verdict` 本质是"把 L1 基础率折进 L3 草稿判定" → 输出**复合结论**，不是给用户一堆 sub 属性。它的 `analyze_acceptance` 只覆盖 L1+规则、`evaluate_draft` 覆盖 L3；**我们是回帖场景**，必须补 **L2、L4**。
2. **L1 要用「评论的移除率」，不是「帖子的删帖率」**：AutoMod 的 karma/年龄/flair 门槛多卡**发帖**；回帖主要受"自我推广/无价值回复"规则 + mod 人工移除约束 → posts 删帖率高 ≠ 回复会被删。档案里**评论**带 `removal_reason`/被删`body`，可算**评论级移除率**，才与场景对齐。（早期版本只提"删帖率"是错的。）

**输出形态（对外只给一个结论）**：

```
vibe_outreach_advice(lead_id) →
  verdict: 可以回 / 谨慎回 / 别回        ← 复合（四层合成）
  layers: { L2: {blockers:[...]},          ← 一票否决项
            L3: {checks:[...], pass:bool}, ← 草稿自检明细
            L1: {comment_removal_rate, automod_rate, strictness_label, sample_n, confidence},
            L4: {karma_note, age_note, gate_hint} }
  draft: "≤18 词价值优先回复"
  evidence_level: { source_disposition, permalink, retrieval, engagement, outcome }  ← 分层记，不混称
```

**因此后端影响比 §4 原列更小**：只有 **L1 需要落表**（`sub_safety`）+ 台账 `outreach_log`；
**L2 现算、L3 纯函数（零存储）、L4 客户自填**（见 §4 与 §9）。



| 档 | 能力 | 谁在发 | 风险 | 本项目的取舍 |
|---|---|---|---|---|
| **A 建议+草稿（先做）** | 每条线索附：**可回复性**（时间窗/flair/规则要点/风险标签 + 置信度）+ **价值优先回复草稿**（≤18 词，先帮到人，不推销）+ **反点击诱饵自检** | 客户自己 | 低 | ✅ P0/P1 目标 |
| B 半自动 | A + **客户账号一键复制/半自动发送** + **台账**（发了什么、哪条线索、结果） | 客户自己（我们只准备+记账） | 低 | ✅ P2（借 Ch22 的"自家账号 + ledger + 只读观测"） |
| C 代发/群发 | 我们代发或批量私信 | 我们 | **高（ToS/封号/声誉）** | ❌ **红线，不做** |

**MCP 工具面（拟定，按 §3.5 四层口径修正）**：
- `vibe_outreach_advice(lead_id)` → **复合 `verdict`（可以回/谨慎回/别回）+ 四层明细**（L2 阻断项 / L3 自检项 / L1 背景标签与置信度 / L4 门槛提示）+ `draft`（≤18 词）+ `evidence_level`（分层记，不混称）
- `vibe_sub_safety(sub)` → L1 数据：`{comment_removal_rate, post_removal_rate, automod_rate, strictness_label, sample_n, confidence, rules_source}`（**有数据才报，没有就显式 `unknown`**；**主口径 = 评论移除率**）
- `vibe_outreach_log(lead_id, action, note)` → 台账（已复制/已发送/已回复/无效；追加写）
- L2 不单独给工具（在 `advice` 里现算）；L3 是纯函数（自检明细随 `advice` 返回）；L4 由客户在 app 端自填

## 5. 阶段计划

| 阶段 | 内容 | 前置 | 交付 |
|---|---|---|---|
| ~~**P0 只读调查**~~ **已完成** | ✅ 档案含 `removed_by_category`（帖子 100/100 样本；评论无此键）→ **可算删帖率，无需凭据**；剩"抓 sub 规则文本" | — | 结论见 §3（2026-09-13 实测） |
| P1 sub 安全与建议（1–2 天） | `sub_safety` 数据（确认移除率/`automod_filtered` 单列/样本量/置信度）+ `vibe_outreach_advice` v1（时间窗+flair+风险标签，无草稿） | P0 ✅ | MCP 工具 + 巡检指标 |
| P2 草稿 + 人工闸（1–2 天） | ≤18 词价值优先模板 + 反点击诱饵 + **逐条人工确认**（客户账号） + 台账表 | P1 | 台账 + 采纳率 |
| P3 半自动 + 记分卡（可选） | 一键复制/半自动 + 多账号记分卡 + 客户可见证据记分卡（agency 交付形态） | P2 | 客户包 |

## 6. 红线（写进代码与文案）

1. **不代发、不群发、不私信轰炸**；只做建议/草稿/风险提示，发送由**客户自己的账号**完成。
2. **价值优先**：草稿只帮到人，不带链接/不推销（推销由客户自己决定加不加）。
3. **逐条人工确认**（approve-each-one）；无"一键全发"。
4. **不确定就说不确定**：AutoMod 过滤标"不确定"；删帖率无数据时返回 `unknown`，不编。
5. **可审计**：每次建议/草稿/发送进台账（`outreach_log`），客户与我们都可回溯。

## 7. 验证口径与度量

| 指标 | 口径 |
|---|---|
| 覆盖率 | 有 `replyability` 的线索占比（目标 ≥90%；无数据的显式 unknown 也算覆盖） |
| 采纳率 | 草稿被复制/使用 ÷ 给出草稿数 |
| 存活率 | 客户账号发出后 24h/72h 未被删的比例（**唯一能证明"触达有效"的硬指标**） |
| 转化 | 触达 → 回复 → 会话 → 成交（与 `delivered_log` 对齐） |
| 白盒 | 规则判定与草稿生成须有测试 + 反证（沿用本项目既有纪律） |

## 8. 借鉴清单（逐条落到我们）

| 来源 | 借鉴 | 落点 |
|---|---|---|
| reddit-growth-mcp | 删帖率+安全标签 / AutoMod 不确定 / settled 36h 排最近 2 天 / 中位数 + 样本门槛 + 置信度 / 反点击诱饵 | P1/P2 的判定与文案 |
| reddit-engage | value-first + **逐条人工闸** | P2 交互设计 |
| reply-engine | **≤18 词模板 + 规则钉在表上** | P2 模板 + UI（规则与草稿同屏） |
| Ch22 | **自家账号 + SQLite 台账 + 只读观测** | P2/P3 台账 |
| Ch19 / Reachability | **证据分层（检索≠引用≠互动≠结果）**、只对自述域名富化、与基线并排并坦白重叠 | 交付报告与 `evidence_level` 字段 |
| 分发 | OSS 章节/模板/starter + Releases 当订阅 + demo | 见 `keyword-plan-20260913.md` §3 与 `vibedollar-marketing-plan.md` §9 |

## 9. 待定（要 owner 拍的）

1. ~~是否申请 Reddit API 凭据~~ **已定（owner 2026-09-13）**：**暂不申请** —— 档案路线已够；凭据仅用于"精确 live diff 消歧 AutoMod 是否被放行"，后置可选。
2. **L1 口径**（§3.5 修正）：`sub_safety` 以 **评论移除率为主**（推荐，贴合回帖场景）+ 帖子删帖率作参考，还是两者并报等权？
3. **L4 客户自填**：app 端是否加"账号三项"（karma 档 / 账号年龄 / 是否被该 sub ban 过）？不加 → L4 只能给**自查清单**，给不出判定。
4. **覆盖范围**：P1 先做我们的 **207 锚点**（订阅面）还是全池？
5. **交付形态**：只给 MCP 工具，还是同时给"客户可见证据记分卡/客户包"（agency 客群）？
6. **实现口径**：L1 **按需查档案 + 缓存**（推荐：每 sub 一次 `posts|comments/search?limit=100` → 写 `sub_safety` 带 7 天 TTL）vs 采集时落库（给 264 万行 `post_store` 加 `removed_by_category` 列）。

## 10. 定案与新增事实（2026-09-13 owner 拍板 + 实测）

### 10.1 四项定案（§9 对应项已关闭）

| # | 决定 | 依据 / 落地含义 |
|---|---|---|
| 1 | **L1 = 评论移除率为主** | owner：*"触达主要是在对应的帖子下发评论、和评论下回复评论"* → 实测线索形态同样如此：**帖级 102,439（97.7%）/ 评论级 2,381（2.3%）**；故 L1 必须以**评论**移除率为准（帖子删帖率仅作参考） |
| 2 | **L4 = app 端加自填 + agent 端要能获取** | 账号三项（karma 档 / 账号年龄 / 是否被该 sub ban 过）app 端录入 → **落库**（键 = api_key）→ `vibe_outreach_advice` 必须能**读**；另需写入工具（拟 `vibe_outreach_profile(...)`）供 agent 端记录 |
| 3 | **覆盖范围 = 207 锚点** | 定义见 §10.2 |
| 4 | **实现 = 按需查档案 + 缓存** | 机制与成本见 §10.3（不落大表、不重拉历史） |

### 10.2「207 锚点」是什么（实测口径）

> **锚点 = 我们在保证数据的 sub 集合**：`sub_monitor` 中 `status='active'` 的 sub（**去重大小写后 207 个**）。

```
A 订阅清单(active 订阅的搜索面 product_sub_list) distinct sub = 161
B 池内 active distinct sub                                  = 207
A ⊆ B（A∩B = 161）→ A∪B = 207             ← "锚点" = B
池内行数: active 231 / paused 2 / retired 1218   (231 行 → 207 distinct → 24 个大小写/重复)
sub_reserve 分层: high 42 / low 128 / deep 61     (= 231 → 同样含 24 个重复)
```

即：**161 个被 active 订阅引用（客户要的搜索面）＋ 46 个只在池内**（池侧供给）= **207**。
**P1 覆盖面 = 这 207 个**（先把 L1 数据做全，成本见 §10.3），全池后议。

**新增数据质量发现（待议）**：`sub_monitor`/`sub_reserve` 里同一 sub 有 **24 个大小写/重复行**（231 行 → 207 distinct）。
`cleanup_expired` 用 `LOWER(sub)` 比 tier → **不影响清理正确性**；但建议做一次**小写归一 + 去重**（231 行小表，改动极小），与 `post_store` 53% 大写/`split_subs=0` 的现象一起收口。

### 10.3「按需查档案 + 缓存」指什么（机制与成本）

**不是**新增长期跑批的采集链路，而是**懒加载**：

```
① MCP/app 需要某 sub 的 L1 数据 → 先查缓存表 sub_safety
② 命中且 fetched_at 在 TTL(7 天) 内 → 直接返回（0 次外部请求）
②' 缺失/过期 → 返回 unknown（附"已排队"）+ 该 sub 进待取队列
③ tick 节流消费（每 N 轮 1 个，与"评论锚点刷新"同款接续步）或 cron：
      1 次 GET /api/comments/search?subreddit=X&limit=100&sort=desc
      → 数被删评论（body="[removed]"/"[deleted]" 或 removal_reason 非空），
        **确认移除与 automod_filtered 分开计** → 写 sub_safety(...)
④ 下次调用即命中缓存
```

**为什么**：MCP 调用**不许在请求里现拉外部 API**（今天已吃过"长任务卡住单线程主循环/请求被拖死"的教训）；缓存让绝大多数调用是纯 DB 读。
**成本**：每 sub 每 7 天 1 次 → 207 锚点 ≈ **30 请求/天**（配额 ~1,400/小时，占比 ≈0.1%，可忽略）。
**对比"采集时落库"**：要给 264 万行 `post_store` 加列 + 回头重拉历史（大表变更 + 大量请求）→ 不选。

### 10.4 触达两种形态对设计的影响（实测）

| 形态 | 线索量 | 需要读什么 | 现状 |
|---|---|---|---|
| **帖下评论**（reply to post） | 102,439（97.7%） | 帖正文（`post_store`）+ 帖状态（L2） | 正文可得性**待测**（`lead_pool` **无 `post_id` 列** → 靠 `url` 映射到 `post_store`） |
| **评论下回复评论**（reply to comment） | 2,381（2.3%）；delivered 里仅 14 | **父评论正文** | ✅ **100% 可得**（2,381/2,381 在 `comment_store`；`lead_pool.comment_id` 存在） |

→ `vibe_outreach_advice` 需**按形态出两套草稿**；评论级必须读父评论正文才能"先帮到人"；帖级正文可得性在 P1 先补测一次（`url → post_store` 命中率）。

### 10.5 存活/移除的查询形态（2026-09-13 实测，回答 owner 问"是精确查询还是怎样"）

**是两种形态，各司其职** —— 别混：

| 形态 | 端点（实测可用） | 返回 | 语义 | 成本 |
|---|---|---|---|---|
| **A 精确（逐条）** | `GET /api/posts/ids?ids=<id,id,...>`<br>`GET /api/comments/ids?ids=<...>` | **该条自己的**状态：`removed_by_category / locked / archived / over_18 / stickied / distinguished / selftext` | **事实**（这一条现在是不是被删/被锁） | **批量可行：一次 100 个 id 全部返回**（实测 10/50/100 均 100%）→ **100 条线索 = 1 请求** |
| **B 抽样（按 sub）** | `GET /api/comments/search?subreddit=X&limit=100&sort=desc`<br>`GET /api/posts/search?...` | **率**（100 条里有几条被删） | **估计**（这个 sub 的移除率，带样本量/置信度/TTL） | 1 请求 / sub / 7 天（207 锚点 ≈ **30 请求/天**） |

**实测样本（2026-09-13 22:21）**：

```
A: posts/ids?ids=1upfnnv → removed_by_category=None locked=False archived=False over_18=False
   comments/ids?ids=p9jndl1 → body=..., removal_reason=None mod_note=None
   A2 批量: 10/50/100 个 id → 全部返回 (100/100) ✓

B: wicked_edge  评论 n=100 被删 0 (0%)   | 帖 n=100 被删  7 (7%)
   ClaudeAI     评论 n=100 被删 3 (3%)   | 帖 n=100 被删 99 (99%)
```

**两条重要结论**：

1. **`ClaudeAI` 帖 99% 被删** —— 与竞品 README 自述的 *"r/ClaudeAI: 96% removed, strict"* **同量级吻合**（外部交叉验证 ✓ 方法学可信）。
   同时 **帖 99% vs 评论 3%** 说明：**用帖子删帖率做 L1 会把大多数 sub 误判成"极严格"** → **再次证明 L1 必须用评论移除率**（owner 的判断被数据支持）。
2. **L2 应该用批量精确查**（不是抽样）：`posts/ids|comments/ids` 一次 100 个 id → **"打开 app 时批量校验我这页线索是否已删/已锁"** 的成本是 1 个请求 → 这是**最便宜、最有用的防撞墙**（避免客户去回一个已删帖），建议进 P1（甚至排在草稿之前）。

**必须带上的诚实标注**（不许把估计当事实）：

| 场景 | 标注 |
|---|---|
| L1 抽样率 | 带 `sample_n` + `confidence` + `fetched_at`（TTL 7 天）；样本不足 → `unknown` |
| L2 逐条状态 | 带 `checked_at` + **短 TTL（建议 1 天）**；语义是"**档案时点**未被移除"，**不是**"永远安全" → 草稿里明写"发前再确认一眼" |
| `removed_by_category='automod_filtered'` | **不确定**（可能事后被放行）→ 与"确认移除"分开计，不计入 strict |
| 档案 vs 本地 | 我们库里是**抓取时快照**（`post_store` 无 removed 列）→ 存活状态**必须回档案查**，不能本地判 |

### 10.6 定案（owner 2026-09-13）：**抽样为主 + 精确只查"已评分相关"**

> owner：「应该以抽样为主，在 sub 清单里更新删帖率和删评论率作为参考，而精确查询只应该查用户评分后相关的帖子」→ **确认为最终口径**，补 3 条细则。

| 层 | 形态 | 落点 | 触发 / TTL | 成本（207 锚点 + 已评分相关清单） |
|---|---|---|---|---|
| **L1 抽样（主）** | 每 sub 的 **删帖率 + 删评论率**（+ 时段/发帖量/flair 出现率，同请求白拿） | **sub 清单**（`sub_safety`，随 sub 展示作**参考**） | 定时，**TTL 7 天** | ≈ **30 请求/天** |
| **L2 精确（辅）** | 逐条 `removed_by_category/locked/archived/...` | 线索详情/列表 | ① **点开某条即时查**；② **每日对"已评分 relevant 且未触达"清单批量保鲜**（100 id/请求）；**TTL 1 天** | 每日**几十**请求 |

**为什么不给全部线索做精确查**：10.4 万条 → ≈**1,048 请求/轮**，且查完即陈旧 → 纯浪费。按 owner 口径只查"用户已表达兴趣"的部分，成本 **<0.3% 配额**。

**三条细则（必须落地，否则会误导用户）**：

1. **两个率都存，但显式标明"评论移除率 = 回帖主参考"**。实测 `ClaudeAI` **帖 99% / 评论 3%** —— 若只显示删帖率，用户会把几乎所有 sub 判成"极危险"而**不敢回帖**。（竞品只给单一 `strict` 标签，正是"只用帖子率"的后果。）
2. **精确查的两个触发点**（比"仅评分后"更贴合使用时机）：① **点开/展开线索时即时查**（同屏最有价值）；② **每日对"已评分 relevant 且未触达"清单批量保鲜** → 列表打开即知存活。
3. **抽样请求顺手多产出（零额外成本）**：样本含 `created_utc / score / num_comments / link_flair_text` → 白拿**最佳时段、发帖量（活跃度）、flair 出现率（是否强制）**，直接补 L3 的时间窗与 flair 建议。

**诚实边界（写进 UI 文案）**：抽样率只是**参考权重**，**不是安全保证** —— 评论移除率 3% 的 sub 也可能因"内容像广告 / 账号门槛不过"删你的回复；真正的判据仍是 **L3 内容自检 + L4 账号 + 该 sub 规则**。
