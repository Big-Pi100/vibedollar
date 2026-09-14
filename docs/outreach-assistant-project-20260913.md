# 触达助手（Outreach Assistant）立项与调查 — 2026-09-13

> **owner 定调**：「立项，先调查，然后写文档」+「我们现在虽然获得了线索，但是缺乏
> 触达，Reddit 对发帖的管理还是很严格的，很容易被封禁」。
> 本文 = 调查结论 + 可行性核查 + 方案/阶段/验证 + 借鉴清单。**尚未开工实现**（先文档后代码）。
>
> **本文已 review 一致性（2026-09-13 收尾）**：修正了 §4 标题丢失（结构性）、
> L1 TTL/请求数口径不一（30 vs 41）、`replyability` 与 `verdict` 混用、
> §9 待定项与 §10 定案的重复、flair 数据来源写错、触发点"两个 vs 三个"等 8 处。
>
> **定案补记（2026-09-13 晚，owner 复核后）**：§9-6 交付形态、§9-7 频率常量均已定 —— **§9 已无待定项**；
> 新增 **§11 客户端首屏**（含"**客户端 = 数据生产面**"这一对我此前结论的更正、"记分卡需不需要等数据"的更正、
> 推广门禁、实测名单/使用家底、数据质量注记），并更正本文原"台账 `outreach_log` 未建表"的说法 ——
> **台账字段早已存在于 `delivered_log`**，缺的只是回填入口。
>
> **再补（同日，owner 追问"用户触达能否监控"）**：新增 **§12 触达监控** —— 实测证明**零凭据**即可在用户发出评论后
> **约 2–4 分钟**发现（Arctic Shift 按作者查，4/4 命中），并能区分"被 mod/AutoMod 删"与"用户自己删"
> → **§7 的存活率第一次可自动采集，不再依赖用户回填**；L4 相应由三项扩为**四项**（加 `reddit_username` —— 监控的唯一前提）；
> 阶段计划新增 **P2b 触达监控**。
>
> **再补（同日，owner 要求核对表结构改动）**：新增 **§13 表结构改动清单** ——
> 按 owner "**不为了省而省、保查询效率、不要 JSON 列、表结构一次到位**（post_store/comment_store 缺列的教训）"
> 重写为 **2 个新表（`sub_safety`、`user_sub_ban`）+ 5 张表共 21 个新列，全部标量/原生类型、零 JSON**，
> 并**顺手补齐两处历史缺列**（`comment_store.parent_id`、`post_store.flair`）；
> 取消原计划的 `outreach_log` / `outreach_event` 两个新表。
> 另实测出两件事：① 大小写重复会把 207 锚点的 join 放大到 **237 行**（故 L1 用独立小表 PK=`lower(sub)`，
> 而不是给 70k 行的共享表 `sub_catalog` 加列）；② 我此前把 `revisit_count/last_revisit` 当成"复查计数"是**错的**
> —— 它记的是"用户打开详情弹窗"，已在 §12.3 更正。
>
> **§13 已定稿（owner 批准）**；同日另按 owner 批准**执行**了 `delivered_log` 三列的字面 `''` 污染清理
> （369/369/368 行，备份 + 单事务 + 双端 md5 一致，总行数未变），根因与**待批的 1 条止血 DDL** 见 **§13.10**。
>
> **P1 已实施并上线（2026-09-14，owner 说"开始"后当天完成）**：新增
> `vibedollar_v2/pipeline/sub_safety.py` + 第 34 个 MCP 工具 `vibe_sub_safety` ×
> + tick 接续步（与评论锚点错相）；§13 定稿的 **2 表 21 列全部落库**；
> 线上核验与残留清单见 **§14**。

## 0. 一句话

**我们已经有"发现"（线索），缺"触达"（怎么把它变成一次安全的对话）。**
本项目做的是**触达助手（建议 + 草稿 + 风险提示 + 人工闸）**，**不是自动发帖机**。

## 1. 问题定义

| 现状 | 缺口 |
|---|---|
| `lead_pool` 有线索（url / body / 判定理由 / score / comment_id），`delivered_log` 有交付快照 | 客户拿到链接后**自己去回帖**；回什么、能不能回、会不会被删/被封，全靠客户自己判断 |
| Reddit 对自我推广极严：**sub 规则 / flair 强制 / AutoMod karma+账号年龄门槛 / 删帖率** | 我们**尚未采集任何 sub 级"可回复性"数据**（档案里有原始字段，见 §3） |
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
| 目标 sub 的**发帖时间窗 / 活跃度 / 标题风格** | ✅ 可从 `post_store`(264 万帖: sub/created_utc/score/comments_count/body) 统计 | 可做（中位数 + 样本门槛） |
| 目标 sub 的**flair 使用/是否强制** | ⚠️ `post_store` **无 flair 列** → 只能从**档案抽样**取（`link_flair_text`，见 §10.6 细则③） | 走抽样，白拿 |
| 目标 sub 的**删帖率 / 删评论率** | ✅ **档案里有**（2026-09-13 实测，见下） | 可直接算 |
| **AutoMod / karma / 账号年龄门槛 / sub 规则文本** | ❌ 无（`removed_by_category='automod_filtered'` 只能告诉我们"被 AutoMod 拦过"） | 需抓 sub 规则（公开 sidebar/wiki）+ 标注为**推断/不确定**（宁缺勿猜） |
| 客户账号状态（karma/年龄） | ❌ 无（客户自己的账号） | 做成**客户自填**（表单三项，见 §10.1 定案②） |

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
| **L2 帖子/线索 thread** | **这一条**能不能回：已删（`removed_by_category`）/`locked`/`archived`/`over_18`/mod 公告（`stickied`/`distinguished`）/太老/已有人回过同样内容 | 我们已有的 `post_store`/`lead_pool` 列 + **按需查档案（批量精确）** | ✅ | **高（可一票否决）** |
| **L3 内容 draft** | 这份回复**像不像广告**：链接/品牌词/推销句式/全大写/emoji 堆砌/点击诱饵/长度/是否真回答问题 | **纯函数自检**（零数据依赖） | ✅ | **最高**（我们能控，也是被删主因） |
| **L4 账号 account** | 客户账号有没有资格发言：**Reddit 用户名**（§12 监控的唯一前提）/karma 档/账号年龄/是否被该 sub ban/是否 shadowban | **我们看不到** → 客户**自填**（§10.1 定案②）；sub 规则门槛只能"提示" | ❌ | 高（门槛不过，发啥都白搭） |

**两条关键修正**：

1. **主判据不是 sub 删帖率，而是「L3 内容自检 + L2 帖状态」**；竞品的 `removal-aware verdict` 本质是"把 L1 基础率折进 L3 草稿判定" → 输出**复合结论**，不是给用户一堆 sub 属性。它的 `analyze_acceptance` 只覆盖 L1+规则、`evaluate_draft` 覆盖 L3；**我们是回帖场景**，必须补 **L2、L4**。
2. **L1 要用「评论的移除率」，不是「帖子的删帖率」**（owner 已定案，见 §10.1）：AutoMod 的 karma/年龄/flair 门槛多卡**发帖**；回帖主要受"自我推广/无价值回复"规则 + mod 人工移除约束 → posts 删帖率高 ≠ 回复会被删。档案里**评论**带 `removal_reason`/被删`body`，可算**评论级移除率**，才与场景对齐。（早期版本只提"删帖率"是错的。）

**输出形态（对外只给一个结论）**：

```
vibe_outreach_advice(lead_id) →
  verdict: 可以回 / 谨慎回 / 别回        ← 复合（四层合成）
  layers: { L2: {blockers:[...]},          ← 一票否决项
            L3: {checks:[...], pass:bool}, ← 草稿自检明细
            L1: {comment_removal_rate, post_removal_rate, automod_rate,
                 strictness_label, sample_n, confidence, fetched_at},
            L4: {karma_note, age_note, gate_hint} }
  draft: "≤18 词价值优先回复（按形态两套：帖下评论 / 评论下回复）"
  evidence_level: { source_disposition, permalink, retrieval, engagement, outcome }  ← 分层记，不混称
```

**后端影响（定稿口径）**：只有 **L1 需要落表**（`sub_safety`）+ 台账（**复用已有的 `delivered_log`**：其 `outcome/marked_at/revisit_count/last_revisit` 字段早已存在、却 863/868 空白 —— 见 §11.2）（+ L4 账号档案落库）；
**L2 走"批量精确查 + 缓存"、L3 纯函数（零存储）** —— 见 §4 与 §10。

## 4. 方案（三档，owner 之前已认可 A 优先）

| 档 | 能力 | 谁在发 | 风险 | 本项目的取舍 |
|---|---|---|---|---|
| **A 建议+草稿（先做）** | 每条线索附：**四层复合判定**（L1 背景 + L2 阻断 + L3 自检 + L4 门槛）+ **价值优先回复草稿**（≤18 词，先帮到人，不推销）+ **反点击诱饵自检** | 客户自己 | 低 | ✅ **P1/P2 目标** |
| B 半自动 | A + **客户账号一键复制/半自动发送** + **台账**（发了什么、哪条线索、结果） | 客户自己（我们只准备+记账） | 低 | ✅ P2/P3（借 Ch22 的"自家账号 + ledger + 只读观测"） |
| C 代发/群发 | 我们代发或批量私信 | 我们 | **高（ToS/封号/声誉）** | ❌ **红线，不做** |

**MCP 工具面（拟定，按 §3.5 四层口径）**：
- `vibe_outreach_advice(lead_id)` → **复合 `verdict`（可以回/谨慎回/别回）+ 四层明细**（L2 阻断项 / L3 自检项 / L1 背景标签与置信度 / L4 门槛提示）+ `draft`（≤18 词，两形态）+ `evidence_level`（分层记，不混称）
- `vibe_sub_safety(sub)` → L1 数据（字段与 §13.2 表列一一对应）：`{c_removal_rate, c_removed_n, c_sample_n, p_removal_rate, p_removed_n, p_sample_n, automod_rate, automod_n, flair_rate, top_hours, rules_text, fetched_at, source}` + 推导字段 `{confidence, strictness_label}`（**推导项不落库**）；**有数据才报，没有就显式 `unknown`**；**主口径 = 评论移除率**
- `vibe_outreach_log(lead_id, action, note)` → 台账（写 **`delivered_log.outcome`**：有效/无效/已联系；复用 `marked_at`。**v1 不新建表**；将来若要记"同一线索的多次触达事件"，再建事件表 —— 见 §11.2）
- `vibe_outreach_profile(...)` → L4 账号**四项**写入（**Reddit 用户名** + karma 档 / 账号年龄 / 是否被该 sub ban 过；app 端也写同一处，agent 端可读可写）
- L2 不单独给工具（在 `advice` 里现算/查缓存）；L3 是纯函数（自检明细随 `advice` 返回）

## 5. 阶段计划

| 阶段 | 内容 | 前置 | 交付 |
|---|---|---|---|
| ~~**P0 只读调查**~~ **已完成** | ✅ 档案含 `removed_by_category`（帖子 100/100 样本；评论无此键）→ **可算删帖率，无需凭据**；剩"抓 sub 规则文本" | — | 结论见 §3（2026-09-13 实测） |
| **P1 sub 安全 + L2 防撞墙** ✅ **已完成 2026-09-14**（实施记录见 §14） | ① `sub_safety`（两率 + automod 单列 + 样本量/置信度/TTL + 白拿时段/flair）；② **L2 批量精确校验**（100 id/请求，点开/列表页/发送前，见 §10.7）；③ `vibe_sub_safety`；④ 补测帖级正文可得性（`url → post_store` 命中率，见 §10.4） | P0 ✅ | MCP 工具 + 巡检指标 |
| P2 草稿 + 人工闸 + **客户端首屏**（1–3 天） | **客户端首屏（§11.4：一条线索卡 = 结论 + 理由 + 草稿 + 一键标记）** + ≤18 词价值优先模板（**帖下评论 / 评论下回复两形态**）+ 反点击诱饵 + `vibe_outreach_advice` + **逐条人工确认**（客户账号） + 台账（**复用 `delivered_log`**，§11.2） | P1 | **客户端首屏可用** + outcome 回填率 + 采纳率 |
| **P2b 触达监控**（1–2 天，§12） | 按用户名自动发现用户触达（`author` 查询）+ 存活复查（`ids` 批量 100/请求）+ `delivered_log` 加 `outreach_comment_id`/`outreach_state` + L4 加 `reddit_username` | P2（需用户先发过） | **自动产出 outcome / 存活率**（不依赖用户回填） |
| P3 半自动 + 记分卡（可选） | 一键复制/半自动 + 多账号记分卡 + 客户可见证据记分卡（agency 交付形态）。**前提：已有 outcome 回填数据**（§11.3/§11.5）；**无数据时不建空壳** | P2 | 客户包 |

## 6. 红线（写进代码与文案）

1. **不代发、不群发、不私信轰炸**；只做建议/草稿/风险提示，发送由**客户自己的账号**完成。
2. **价值优先**：草稿只帮到人，不带链接/不推销（推销由客户自己决定加不加）。
3. **逐条人工确认**（approve-each-one）；无"一键全发"。
4. **不确定就说不确定**：AutoMod 过滤标"不确定"；无数据时返回 `unknown`，不编。
5. **可审计**：每次建议/草稿/发送进台账（**复用 `delivered_log`**，见 §11.2），客户与我们都可回溯。

## 7. 验证口径与度量

| 指标 | 口径 |
|---|---|
| 覆盖率 | 有 `verdict`（复合判定）的线索占比（目标 ≥90%；无数据的显式 `unknown` 也算覆盖） |
| 采纳率 | 草稿被复制/使用 ÷ 给出草稿数 |
| 存活率 | 客户账号发出后 24h/72h 未被删的比例（**唯一能证明"触达有效"的硬指标**）。**由 §12 自动采集，不依赖用户回填**；且区分"被 mod/AutoMod 删"与"用户自己删" |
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

## 9. 待定项（**已全部结清**，此处仅留痕备查；定案见 §10 与 §11）

1. ~~是否申请 Reddit API 凭据~~ **已定**：暂不申请（见 §10.1 说明）。
2. ~~L1 口径~~ **已定（§10.1 ①）**：评论移除率为主 + 帖子删帖率作参考。
3. ~~L4 客户自填~~ **已定（§10.1 ②）**：app 端加自填，且 agent 端可读（含写入工具）。
4. ~~覆盖范围~~ **已定（§10.1 ③ / §10.2）**：207 锚点。
5. ~~实现口径~~ **已定（§10.1 ④ / §10.3）**：按需查档案 + 缓存（TTL 分层见 §10.7）。
6. ~~交付形态~~ **已定（2026-09-13 owner 认可修正版，见 §11）**：**MCP 工具 + 客户端首屏**（线索卡：结论/理由/草稿/一键标记）；完整"客户可见证据记分卡/客户包"（agency 客群）**降为 P3、且以 outcome 数据为前提**，不做空壳。
7. ~~频率常量复核~~ **已定（2026-09-13 owner 复核同意）**：§10.7 的 v1 初始值（TTL 3/7/14 天、`SUB_SAFETY_EVERY_TICKS=30`、样本 100）**照此开工**；后续只按 §10.7「自适应校准」规则调整。

## 10. 定案与新增事实（2026-09-13 owner 拍板 + 实测）

### 10.1 四项定案（§9 对应项已关闭）

| # | 决定 | 依据 / 落地含义 |
|---|---|---|
| 1 | **L1 = 评论移除率为主** | owner：*"触达主要是在对应的帖子下发评论、和评论下回复评论"* → 实测线索形态同样如此：**帖级 102,439（97.7%）/ 评论级 2,381（2.3%）**；故 L1 必须以**评论**移除率为准（帖子删帖率仅作参考）；实测反例见 §10.5 |
| 2 | **L4 = app 端加自填 + agent 端要能获取** | 账号**四项**（**Reddit 用户名** ← §12 监控的唯一前提 + karma 档 / 账号年龄 / 是否被该 sub ban 过）app 端录入 → **落库**（键 = api_key）→ `vibe_outreach_advice` 必须能**读**；另需写入工具 `vibe_outreach_profile(...)` 供 agent 端记录 |
| 3 | **覆盖范围 = 207 锚点** | 定义见 §10.2 |
| 4 | **实现 = 按需查档案 + 缓存** | 机制见 §10.3、频率见 §10.7（不落大表、不重拉历史） |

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
**P1 覆盖面 = 这 207 个**（先把 L1 数据做全，成本见 §10.7），全池后议。

**新增数据质量发现（待议）**：`sub_monitor`/`sub_reserve` 里同一 sub 有 **24 个大小写/重复行**（231 行 → 207 distinct）。
`cleanup_expired` 用 `LOWER(sub)` 比 tier → **不影响清理正确性**；但建议做一次**小写归一 + 去重**（231 行小表，改动极小），与 `post_store` 53% 大写/`split_subs=0` 的现象一起收口。

### 10.3「按需查档案 + 缓存」指什么（机制）

**不是**新增长期跑批的采集链路，而是**懒加载**：

```
① MCP/app 需要某 sub 的 L1 数据 → 先查缓存表 sub_safety
② 命中且 fetched_at 在 **该 sub 的分层 TTL** 内（见 §10.7：高价值 3 天 / 池内 7 天 / 锚点外 14 天）
   → 直接返回（0 次外部请求）
②' 缺失/过期 → 返回 unknown（附"已排队"）+ 该 sub 进待取队列
③ tick 节流消费（**每 30 轮 1 个，且与"评论锚点刷新"错相**）或 cron：
      1 次 GET /api/comments/search?subreddit=X&limit=100&sort=desc
      → 数被删评论（body="[removed]"/"[deleted]" 或 removal_reason 非空），
        **确认移除与 automod_filtered 分开计** → 写 sub_safety(...)
④ 下次调用即命中缓存
```

**为什么**：MCP 调用**不许在请求里现拉外部 API**（今天已吃过"长任务卡住单线程主循环/请求被拖死"的教训）；缓存让绝大多数调用是纯 DB 读。
**成本**：见 §10.7（**≈41 请求/天**，配额 ~33,600/天 → ≈0.12%，可忽略）。
**对比"采集时落库"**：要给 264 万行 `post_store` 加列 + 回头重拉历史（大表变更 + 大量请求）→ 不选。

### 10.4 触达两种形态对设计的影响（实测）

| 形态 | 线索量 | 需要读什么 | 现状 |
|---|---|---|---|
| **帖下评论**（reply to post） | 102,712（97.7%） | 帖正文（`post_store`）+ 帖状态（L2） | ✅ **实测命中率 96.62%**（102,712 条里 **99,245** 条正文在库；`url` 解析出 post_id **100% 成功**）—— 见 §14.4 |
| **评论下回复评论**（reply to comment） | 2,381（2.3%）；delivered 里仅 14 | **父评论正文** | ✅ **100% 可得**（2026-09-14 复测仍 **2,381/2,381** 在 `comment_store`） |

→ `vibe_outreach_advice` 需**按形态出两套草稿**；评论级必须读父评论正文才能"先帮到人"。

### 10.5 存活/移除的查询形态（2026-09-13 实测，回答 owner 问"是精确查询还是怎样"）

**是两种形态，各司其职** —— 别混：

| 形态 | 端点（实测可用） | 返回 | 语义 | 成本 |
|---|---|---|---|---|
| **A 精确（逐条）** | `GET /api/posts/ids?ids=<id,id,...>`<br>`GET /api/comments/ids?ids=<...>` | **该条自己的**状态：`removed_by_category / locked / archived / over_18 / stickied / distinguished / selftext` | **事实**（这一条现在是不是被删/被锁） | **批量可行：一次 100 个 id 全部返回**（实测 10/50/100 均 100%）→ **100 条线索 = 1 请求** |
| **B 抽样（按 sub）** | `GET /api/comments/search?subreddit=X&limit=100&sort=desc`<br>`GET /api/posts/search?...` | **率**（100 条里有几条被删） | **估计**（带样本量/置信度/TTL） | 分摊后 **≈41 请求/天**（207 锚点，见 §10.7） |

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
2. **L2 用批量精确查**（不是抽样）：`posts/ids|comments/ids` 一次 100 个 id → **"列表页/打开某条时批量校验是否已删/已锁"** 成本 = 1 请求 → **最便宜、最有用的防撞墙**，排进 **P1**（见 §5）。

**必须带上的诚实标注**（不许把估计当事实）：

| 场景 | 标注 |
|---|---|
| L1 抽样率 | 带 `sample_n` + `confidence` + `fetched_at`（TTL **分层**，见 §10.7）；样本不足 → `unknown` |
| L2 逐条状态 | 带 `checked_at` + **短 TTL（1 天）**；语义是"**档案时点**未被移除"，**不是**"永远安全" → 草稿里明写"发前再确认一眼" |
| `removed_by_category='automod_filtered'` | **不确定**（可能事后被放行）→ 与"确认移除"分开计，不计入 strict |
| 档案 vs 本地 | 我们库里是**抓取时快照**（`post_store` 无 removed 列）→ 存活状态**必须回档案查**，不能本地判 |

### 10.6 定案（owner 2026-09-13）：**抽样为主 + 精确只查"已评分相关"**

> owner：「应该以抽样为主，在 sub 清单里更新删帖率和删评论率作为参考，而精确查询只应该查用户评分后相关的帖子」→ **确认为最终口径**，补 3 条细则。

| 层 | 形态 | 落点 | 触发 / TTL | 成本 |
|---|---|---|---|---|
| **L1 抽样（主）** | 每 sub 的 **删帖率 + 删评论率**（+ 时段/发帖量/flair 出现率，同请求白拿） | **sub 清单**（`sub_safety`，随 sub 展示作**参考**） | 定时，**TTL 分层**（§10.7：3/7/14 天） | **≈41 请求/天** |
| **L2 精确（辅）** | 逐条 `removed_by_category/locked/archived/...` | 线索列表/详情 | **三处触发**（列表页批量 / 点开即时 / 发送前现查）+ **每日保鲜**（已评分 relevant 未触达，100 id/请求）；**TTL 1 天**（发送前不吃缓存） | 每日**几十**请求 |

**为什么不给全部线索做精确查**：10.4 万条 → ≈**1,048 请求/轮**，且查完即陈旧 → 纯浪费。按 owner 口径只查"用户已表达兴趣"的部分，成本 **<0.5% 配额**（详见 §10.7 总成本）。

**三条细则（必须落地，否则会误导用户）**：

1. **两个率都存，但显式标明"评论移除率 = 回帖主参考"**。实测 `ClaudeAI` **帖 99% / 评论 3%** —— 若只显示删帖率，用户会把几乎所有 sub 判成"极危险"而**不敢回帖**。（竞品只给单一 `strict` 标签，正是"只用帖子率"的后果。）
2. **L2 的触发点已细化为三处**（比"仅评分后"更贴合使用时机，完整表见 §10.7）：① **列表页批量**（当前页可视线索，1 请求/页）；② **点开/展开即时查**；③ **发送前强制现查**（不吃缓存）。**每日保鲜**只覆盖"已评分 relevant 且未触达"清单。
3. **抽样请求顺手多产出（零额外成本）**：样本含 `created_utc / score / num_comments / link_flair_text` → 白拿**最佳时段、发帖量（活跃度）、flair 出现率（是否强制）**，直接补 L3 的时间窗与 flair 建议。

**诚实边界（写进 UI 文案）**：抽样率只是**参考权重**，**不是安全保证** —— 评论移除率 3% 的 sub 也可能因"内容像广告 / 账号门槛不过"删你的回复；真正的判据仍是 **L3 内容自检 + L4 账号 + 该 sub 规则**。

### 10.7 频率设置（抽检 + 精确校验，2026-09-13 定）

**L1 抽样（sub_safety）—— 按价值分层 TTL + 量化排期（避免拍脑袋）**

| 分层 | TTL | 依据 |
|---|---|---|
| **高价值**（被 active 订阅引用 / 近 30 天有交付，≈161 个） | **3 天** | 客户最可能在这些 sub 行动 |
| 池内其他（≈46 个） | **7 天** | 仅背景参考 |
| 锚点外（按需触发的 sub） | **14 天** | 价值低，只按需取 |

**为什么不是"每天抽"**：`n=100`、`p=3%` 时 1σ 抽样误差 ≈ **±1.7pp**（95% CI ±3.3pp）——**日内真实变化通常小于抽样噪声**，加频率只是加噪声；要更准应**加样本**（±1pp 需 n≈1100）而非加频率。

**排期**：207 锚点 ÷ 均 TTL 5 天 ≈ **41 个/天**；tick≈70s（~1230 轮/天）→ **每 30 轮取 1 个**（≈每 35 分钟 1 个 sub）。
⚠️ **必须与"评论锚点刷新（每 20 轮 1 个）"错相** —— 同一轮不做两件外部请求，否则 tick 周期被拉长（今天的教训：tick 周期决定整条调度的心跳）。

**L2 精确校验 —— 四处触发（前三处"用户要动它"时即时查 + 一处每日保鲜）**

| 触发 | 频率 | TTL |
|---|---|---|
| **列表页批量**（当前页可视线索，≤100 id/请求） | 用户翻页时 | **1 天**（同页复用） |
| **点开/展开某条线索** | 用户驱动（估 20–100/天），**即时查** | **1 天**（24h 内复用） |
| **点"复制草稿/准备发送"** | 同上（**最后一道防撞墙**，价值最高） | **强制现查**（不吃缓存） |
| **每日批量保鲜**"已评分 relevant 且未触达" | **每天 1 轮**（每 100 id = 1 请求） | 1 天；**>7 天未触达 → 降为每周 1 轮** |

**为什么 TTL=1 天**：档案状态是**档案时点**快照；用户今天要发，昨天查过基本仍准，再旧就该重查。**>7 天未触达**（用户不关心）不必天天保。

**总成本**：L1 ~41 + L2 即时 ~20–100 + L2 保鲜 1–10 = **~60–150 请求/天**（配额 ≈33,600/天 → **~0.2–0.4%**；同时 C2/接力 ~900/h、tick ~200/h → 不构成竞争）。

**自适应校准（怎么知道频率设对了）**：

| 机制 | 规则 |
|---|---|
| 命中率 | L1 缓存命中率目标 **>90%**；L2 TTL 内复用率同理 |
| 波动 → 自动调 TTL | 同一 sub 连续两次抽样的率差 **>2σ（抽样误差）** → 该 sub TTL **7→3 天**；连续 3 轮稳定 → 可放宽回 7 天 |
| 失败不写假值 | 撞 429 → 指数退避（沿用 `_RATE_LIMITED`）→ 返回 `unknown` |
| 样本不足 | `sample_n < 30` → 标 `low confidence`，**不参与判定** |
| 插队 | 用户正在看/刚问过的 sub → **不等排期，立即取**（价值最高） |

**初始常量（v1，一处集中可调）**：`SUB_SAFETY_TTL_HIGH=3d / MID=7d / LOW=14d`、`SUB_SAFETY_EVERY_TICKS=30`、`SUB_SAFETY_SAMPLE=100`（高价值可 300）、`THREAD_CHECK_TTL=1d`、`THREAD_CHECK_BATCH=100`、`THREAD_REFRESH_DAILY=1`、`THREAD_STALE_WEEKLY=7d`。

> **owner 复核（2026-09-13）：同意** —— 上述 v1 常量**照此开工**，不再议；运行后按本节「自适应校准」的规则（命中率 >90%、波动 >2σ 降 TTL、`sample_n<30` 不参与判定、429 退避返回 `unknown`）自行调整。

## 11. 客户端首屏与推广门禁（2026-09-13 晚，owner 追问后新增）

> owner：*"同意，但数据要攒这么久吗？而且这个做完应该就可以做真正的推广了，营销推广里积攒的邮件也不少了，
> 客户端还是很重要，怎么能给用户一眼就知道有用很重要"*

### 11.1 两处更正（都是对我此前说法的自我更正）

**更正①「记分卡要等 2–4 周数据」——说错了。** 要分清两类内容：

| 类别 | 内容 | 何时可用 |
|---|---|---|
| **不需任何累积** | 这条线索**能不能回**（L1 安全 + L2 帖状态 + L3 草稿自检）、原帖原话、为什么是需求、现成草稿 | **P1/P2 上线当天就有** |
| **需累积** | 存活率、采纳率、多账号记分卡 | 首日样本 = 1，**只要有入口就自然生长** |

→ 首屏只用"不需累积"那类；记分卡**边用边长**，无数据时显示"暂无数据"而不是 0%。

**更正②"台账 `outreach_log` 未建表"——不准确。** 见 §11.2：**台账字段早就在表上了**，缺的只是回填入口。

### 11.2 更正：台账早就有了，缺的是回填入口（实测 2026-09-13）

`delivered_log` 现有列：

```
id, api_key, url, ts, title, subreddit, outcome, marked_at,
revisit_count, last_revisit, sub_id, url_hash, body, post_id
```

→ **`outcome / marked_at / revisit_count / last_revisit` 这四列就是触达台账**（结论 / 标记时间 / 回访次数 / 末次回访），
**早就存在**。但实测：**`outcome` 863/868 是空的**（NULL 494 + 空串 369），只有 valid 3 / contacted 1 / invalid 1。

**结论（本文最重要的一条设计原则）**：

> **客户端不是"记分卡的展示面"，而是"数据的生产面"。**
> 有回填入口 → 第一天起就有数据；没有入口 → 等 4 个月还是空表。
> 因此把"客户端首屏"放在 P2，不是体验优化，而是**数据闭环的必要条件**。

**落地取舍**：**P2 不新建 `outreach_log`** —— 先复用 `delivered_log`（顶多加 1–2 列）。
仅当将来需要"同一条线索的多次触达事件"（第一次没回、隔周再触达）时，才建事件表（P3）。

### 11.3 推广资产与使用家底（实测 2026-09-13，只读查询）

| 维度 | 实测数字 | 含义 |
|---|---|---|
| **可推广邮件名单** | `startup_pipeline` 111 行 / **75 个不同邮箱**；`sub_status`: **subscribed 80** / pending 31；`email_status`: found 77 / none 34 | **名单不大**（~80 人），但够做首批；**全部已发过邮件**（`email_sent_at` ≤ 2026-08-23） |
| **真实客户** | `api_keys` 34 个：`account_kind` **test 19 / internal 12 / customer 3**；带邮箱仅 9 个 | 真实客户 **3 个**；⚠️ **别把"20 个 distinct key"读成 20 个客户** |
| **产品被用的情况** | `delivered_log` **868 条交付 / 20 个 key**（2026-08-15 → 09-12）；`usage_log` 692 次 / 25 个 key（→ **09-13 23:00**） | 有真实使用流量，但主要来自内部/测试 key |
| **用户实际在调什么** | `vibe_leads` 11,246 / `vibe_list_subs` 6,920 / `vibe_submit_score` 3,490 / `vibe_balance` 724 / `vibe_delivered` 562 / `vibe_unsubscribe` 490 | 说明用户**在评分、在管理订阅** → §10.6"只查用户评分后相关的"**有数据基础** |
| **触达结果回填率** | `outcome` 空白 **863/868 = 99.4%** | **触达效果数据 = 0** → 记分卡现在做必然是空壳 |

### 11.4 首屏设计：怎么让人**一眼**就知道有用

**首屏放"一条线索卡"，不是仪表盘。**

```
┌────────────────────────────────────────────────┐
│ r/SaaS · 3 小时前 · 42 分            [需求信号] │
│ 「我们试了三个工具都不行，有人推荐吗？」        │
├────────────────────────────────────────────────┤
│ 为什么是需求：发帖人在找替代方案，并提到预算已批 │
│ 能不能回：🟡 谨慎回                            │
│   ① 该 sub 评论移除率 3%（样本 100）           │
│   ② 这条帖未删、未锁、未归档                    │
│   ③ ⚠️ 你的账号 karma 偏低（L4 自填）          │
├────────────────────────────────────────────────┤
│ 现成草稿（≤18 词）                [一键复制]    │
│ 「我们踩过同样的坑，最后是自己写脚本解决的…」   │
├────────────────────────────────────────────────┤
│ [有效] [无效] [已联系] [稍后]     ← 一键标记    │
└────────────────────────────────────────────────┘
```

**三条原则**：

1. **模型在背后，用户只看三样**：**结论 + 证据 + 下一步**。不暴露我们的四层模型（L1–L4 是内部结构）。
2. **先给"当下的事实"，再给"历史的比率"**。新用户第一天的记分卡必然空 → **首屏绝不能是"存活率 --%"**，
   而应是"今天有 N 条值得回的线索"。
3. **每个动作顺手留一个数据点**：复制草稿 → 记一次；点标记 → 写 `delivered_log.outcome`。
   **用户做最省力的事，我们拿到最需要的数据** → 记分卡自己就长出来了。

### 11.5 推广门禁（什么时候可以"真正推广"）

**门禁三项（全绿才推）**：

1. 触达助手可用（P1 安全数据 + P2 草稿/人工闸）；
2. **客户端首屏可用**（§11.4）；
3. **`outcome` 能产出**：app 上一个回填按钮 **或** §12 自动监控兜底 —— **二者至少有一**（推荐两者都有：自动为主、人工可覆盖）。

**为什么必须先有第 3 项**：名单只有 **~80 人**（subscribed），**一人只有一次第一印象**；
而现状 **99.4% 的 outcome 是空的** —— 在这个状态下推出去，等于把名单再浪费一次，
**推完照样拿不到任何效果数据，下一次推广还是瞎推**。

### 11.6 顺手发现的数据质量注记（**待议，本次未动任何数据/代码**）

1. `startup_pipeline.created_at` **全部是 `2026-08-24 12:56:25 .. 12:58:08`**（明显是批量回填），
   而 `email_sent_at` 到 `2026-08-23` → **不能用 `created_at` 判断名单收录时间/新鲜度**。
2. `api_keys.created_at` / `last_active_at` 是 **text 类型且两种格式混存**
   （`2026-08-13T10:15:30` vs `2026-08-30 12:39:41`）→ 查活跃度时 `> now()` **直接报错**，
   字符串比较也不可靠 → **将来做用户增长/活跃统计必踩坑**，建议统一为 `timestamptz`（改表需 owner 批准）。
3. `delivered_log` 的 `outcome` / `marked_at` / `last_revisit` 曾有**字面 `''`（2 字节）污染**
   （369 / 369 / 368 行，且**仍在以 ~165 行/周新增**）；正常"空"是**空串（0 字节）**494 行（**不是 NULL**）。
   → **已于 2026-09-13 清理完毕**（备份 + 单事务 + 双端 md5 核对，见 §13.10）；
   根因（列默认值被污染 + INSERT 省略这三列）**待批 1 条 DDL 止血**（见 §13.10 末）。
4. `sf_rows`/`scoring_feedback` = 22,720 行（自动产生的模型反馈）→ 与"人工回填"是两回事，勿混用。

## 12. 触达监控：我们能否看见用户真的发了？（2026-09-13 owner 追问后新增）

> owner：*"用户的触达，我们能否进行监控？用户在线索下发了评论、对评论进行了回复——我们能否监控到，看看如何实现"*

### 12.1 结论：**能，且不需要任何 Reddit 凭据**（实测 2026-09-13，在本机 43.160.214.151 上真实发起）

| 路径 | 实测结果 | 判定 |
|---|---|---|
| **Arctic Shift 按作者** `/api/comments/search?author=<用户名>&limit=100&sort=desc` | ✅ 返回该用户最近 100 条评论（含 `link_id` / `parent_id` / `body` / `score` / `permalink`） | **主路径** |
| **Arctic Shift 按帖** `?link_id=t3_<post_id>&limit=N` | ✅ 返回该帖下全部评论 | 主路径 |
| **Arctic Shift 按 id 批量** `?ids=<cid,...>`（实测 100 个/请求） | ✅ | 复查路径 |
| Reddit 直连 JSON（`reddit.com` / `api.reddit.com` / `old.reddit.com`） | ❌ **全部 403**（返回 190 KB 拦截页） | **不可用 —— 方案不得依赖** |
| Reddit RSS `<thread>/.rss` | ✅ 200（46 KB，含 `<name>/u/<用户名`、`<id>t1_<cid>`、`<updated>`） | 兜底（字段弱：无移除标记、无 score） |

**近实时实测（决定"能不能刚发完就看见"）**：从热门 sub 取 4 个刚发评论的活跃用户，再按用户名反查：

```
MadManD3vi0us     他 2 分钟前发的评论 → 已能查到 ✅（延迟 0.03 h）
TheorySudden5996  → 已能查到 ✅（0.05 h）
mt-beefcake       → 已能查到 ✅（0.05 h）
Fidel___Castro    → 已能查到 ✅（0.06 h）
4/4 命中，端到端延迟约 2–4 分钟
```

→ **用户发出后约 2–4 分钟即可发现，无需凭据。**

### 12.2 能监控的三件事（正好补上 §7 缺的三格）

| 监控项 | 怎么查 | 依赖字段 |
|---|---|---|
| **① 发了没有**（采纳） | `author=<用户名>` 取最近 100 条 → 与 `delivered_log.post_id` 匹配 `link_id` | `author / link_id / parent_id / created_utc / permalink` |
| **② 还活着吗**（存活率） | 同一 `id` 隔 24h / 72h / 7d 复查（`ids=` 批量 100/请求） | `body`（`[removed]` = 被删；`[deleted]` = 用户自删）、`removal_reason`、`mod_note`、`banned_at_utc`、`approved_at_utc` |
| **③ 有人回他吗**（互动/转化） | 同帖列表里找 `parent_id == t1_<他的评论 id>`；`score` 变化量 | `parent_id / score / author` |

**形态自动区分**：`parent_id` 为 `t3_*` = **帖下评论**；`t1_*` = **评论下回复** → 与 §10.4 的两种触达形态天然对齐。

### 12.3 实现（v1，零凭据）

**唯一硬前提：用户的 Reddit 用户名。** 三种取法：

| 取法 | 需要什么 | 可靠性 |
|---|---|---|
| **a. 用户在 app 自填**（L4 四项之一，见 §10.1 定案②） | 无 | 高，需用户填一次 |
| **b. 用户粘贴自己评论的 permalink**（`/r/x/comments/<post>/<slug>/<cid>/`） | 无 | 高 —— **一次给出 username + comment_id + 帖子**，且顺带验证他没说假话 |
| c. Reddit OAuth（`read` 授权） | 注册 Reddit app + 用户点授权 | 最自动，但**实测已证明不需要** → 维持 §10.1"暂不申请凭据" |

**匹配逻辑**：

```
for 每个有 reddit_username 的用户 U:
    cs = AS('/comments/search?author=U&limit=100&sort=desc')      # 1 请求 = 该用户全部最近动作
    for c in cs:
        c.link_id   == 't3_'+delivered_log(U).post_id    → 形态 = 帖下评论
        c.parent_id == 't1_'+delivered_log(U).评论线索id  → 形态 = 评论下回复
        → 记 outreach_comment_id = c.id + 首见时间 + permalink
    # 复查：T+24h/72h/7d，ids=cid,... 批量 100
    → 判定 存活 / 被删 / 自删 / 未知 → 写 outreach_state
```

**落点：几乎不用改表** —— `delivered_log` 当初就是为这个留的位：

```
已有列（直接用）  post_id          ← 与 link_id 匹配（**实测 868/868 已填 ✓** 匹配键健康）
                 outcome          ← 监控发现即自动写（owner 定案）
                 marked_at        ← = 首次发现时间
**明确不复用**    revisit_count / last_revisit
                 ← 实测语义是"**用户打开详情弹窗**的回访计数"（`pipeline/metrics.py:180`：
                   "详情级调用记回访 (revisit_count+1) — 防翻页虚高"），与我们的监控复查
                   **不是一回事** → 混用会把"用户看了几次"和"我们查了几次"搅在一起
必需加 8 列       见 §13.4（锚点 / 匹配到的账号 / 存活状态 / 被删原因 / 发布时间 /
                 复查时间 / 赞数 / 回复数）
（不放在这）      reddit_username  → 放 **api_keys**（按用户，不是按交付，见 §13.4）
```

**写入规则（owner 2026-09-13 定案）**：监控发现"他发了 / 被删了"→ **自动写 `delivered_log.outcome`**；
存活细节写 `outreach_state`；**不再新建 `outreach_log` / `outreach_event` 表**。

### 12.4 频率与成本

| 任务 | 形态 | 频率 | 成本（按 20 活跃用户估） |
|---|---|---|---|
| 发现（他发了什么） | `author=` + **`after=<上次检查时间>`** → 只取**增量**（见 §12.7-2 实测） | 每用户每 6 小时 1 次；**用户点"我已发送"时立即** | ≈80 请求/天（不随线索数增长） |
| 存活复查 | `ids=` 100 个/请求 | T+24h / 72h / 7d 各一次 | 每天新增 50 条触达 ≈ 1 请求/天 |
| 互动（score/回复） | 随存活复查同一批 id | 同上 | 0 额外 |

→ 与 §10.7 的 L1/L2 同一量级，**总量仍在配额 1% 以内**；**必须与既有外部请求错相**（同一轮不做两件外部请求，沿用教训）。

### 12.5 战略价值：把 §11.2 的"99.4% 空白"变成自动产出

- **§7 的存活率第一次真正可算** —— 不求用户回填；
- §11.5 推广门禁第 3 项（outcome）有了**自动兜底**，不再是纯 UI 依赖；
- **自报 vs 实测**：用户说"我发了"但查不到 → 要么没发、要么换了账号 —— **这是实测数据，不是自报**。

### 12.6 红线与边界（必须写进代码与文案）

1. **只查用户主动给我们的用户名**，且**只与他自己领过的线索匹配**；**不追踪第三方、不给任何 Reddit 用户建画像**。
2. **不保证 100% 发现**：只取最近 100 条；用户改名/换账号/隐私受限会漏 → 标 `unknown`，**不编**。
3. **Reddit 直连 JSON 对本机 IP 是 403** → 只走 Arctic Shift；RSS 仅兜底。
4. **监控只读**：不改写、不互动、不代发（红线见 §6）。
5. **用途单一**：结果只用于"该线索的效果"与"用户的采纳/存活统计"，不作其他推断。

### 12.7 已测结论与待议（2026-09-13 更新）

**已实测解决（owner 要求"现在测"）**：

1. ~~`parent_id` 过滤~~ → **owner 定：用不到，不再调查**。方案本就改用"同帖列表 + 本地匹配"。✅ 关闭
2. **`author` 查询的分页与上限（已测）**：
   - `limit` **上限 = 100**（实测 `limit=500/1000/5000` 全部返回 `n=0`）；
   - **无 `offset` 参数**（返回 `Unknown query parameter: 'offset'`）；
   - **支持时间窗 `after` / `before`**，且 **`sort=asc&after=...` 可向前翻页**（实测：`after=2026-01-01` → 65 条、`before=2026-01-01` → 100 条、两者组合 → 79 条）；
   - → **正确用法 = 增量抓取**：`author=<用户名>&after=<上次检查时间>&sort=asc&limit=100` —— **只返回新增**，既省请求又不会因 100 条上限漏掉活跃用户；若单周期新增 >100 条，再按时间窗翻页（极罕见）。
3. ~~自动写 vs 人工确认~~ → **owner 定：自动写 `delivered_log.outcome`**。✅ 关闭
4. ~~新列归属~~ → **owner 定：加在 `delivered_log`**（不建 `outreach_event` 表）。✅ 关闭
5. **表结构改动清单** → 见 **§13**（1 新表 + 6 列，已逐条论证必要性）。✅ 关闭

**仍待议**：无（§12 全部结清）。

## 13. 表结构改动清单（owner 要求：只做必要修改，不胡乱加表）

> owner：*"另外现在的方案对数据库表结构的修改有哪些，确保都是必要修改，不要胡乱加表"*
> + 追加：*"不用为了省而省，还要保证查询效率，JSON列不考虑。主要是表结构要清晰，不要有冗余也不要缺，
> 之前的 post_store 和 comment_store 建表时缺列，造成很多不便"*
>
> **总结论：`2` 个新表 + `5` 张表共 `21` 个新列。全部为标量/原生类型（无 JSON）；一次加全，避免重演"建表缺列"。**
>
> **状态：✅ 已定稿（2026-09-13 owner 批准"定稿"）** —— 本文即 P1 的 DDL 清单，等 owner 说"开工"后执行。

### 13.0 判定标准（从 post_store/comment_store 的教训反推）

**"缺列"的痛，缺的是"判定、匹配、审计必需"的列**（`comment_store` 缺 `created_utc`/`score`、`post_store` 缺 flair），
不是缺展示字段。因此本次标准是：

| 类别 | 处置 |
|---|---|
| **判定 / 匹配 / TTL / 审计 必需** | **一次加全**（宁可多一列，不可事后补） |
| **同一请求已能拿到、只是没地方存**（如 flair、parent_id） | **加**（否则等于每次都白拿又丢掉，且日后要回填 264 万行） |
| **纯展示且可由现有列推导**（如 confidence、thread_verdict） | **不加**（避免派生状态漂移） |
| **多值属性（1:N）** | **子表**（JSON 不用、逗号串会再痛一次） |

### 13.1 总览

| 表 | 改动 | 用途 / 为什么必须有 |
|---|---|---|
| **`sub_safety`（新表 #1）** | 16 列，PK = `lower(sub)` | L1 安全数据 + TTL 缓存；库内无任何同类存储（已查 `information_schema`） |
| **`user_sub_ban`（新表 #2）** | 4 列，PK = `(api_key, lower(sub))` | L4"是否被**该** sub ban 过"是 **1:N**（一个用户可被多个 sub ban）→ 标量列装不下、JSON 不用 → 只能子表 |
| `api_keys` | +3 列 | L4 自填（用户名 / karma / 账号年龄） |
| `delivered_log` | +8 列 | 触达监控：锚点 / 账号 / 状态 / 证据 / 时间 / 互动 |
| `lead_pool` | +8 列 | L2 现查结果缓存（TTL 1 天 + 列表页直接筛，避免每次重查） |
| `comment_store` | +1 列 | **补历史缺列** `parent_id`（同一次抓取即可回填，零额外请求） |
| `post_store` | +1 列 | **补历史缺列** `flair`（他点名的那个痛点） |

### 13.2 新表 #1 `sub_safety`（为什么不能塞进 `sub_catalog`）

**实测证据（2026-09-13）**：

```
sub_catalog      70,561 行；UNIQUE 索引在 display_name（精确大小写）
                 19 组大小写重复 → distinct lower = 70,542
sub_monitor      231 行 active → 207 distinct（24 行大小写/重复）

case-insensitive join（sub_monitor.active ↔ sub_catalog）实测 = 237 行  ← 不是 207！
```

→ 若把 L1 的率/TTL 直接加列到 `sub_catalog`，写入与读取都会**撞上大小写歧义**（一行数据可能对上 2 行、或写到非锚点那一行），
且 `sub_catalog` 是**接力流程（C2/C6）正在写的共享表**，不宜混入另一套生命周期。

→ **独立小表**（PK = `lower(sub)`）：**一份数据一行、无歧义**、只 207+ 行、不动 70k 行共享表。
**附带好处**：`sub_monitor` / `sub_reserve` / `sub_catalog` 的"大小写归一清理"由此**从"必须"降为"可选"**（不改任何生产数据）。

```
sub_safety(
    sub               text PRIMARY KEY,   -- lower(sub)；归一后作主键 → 无大小写歧义
    -- ① 评论移除率（主口径，§10.1）：率 + 分子 + 分母 都存（率可重算、可审计）
    c_removal_rate    real,
    c_removed_n       integer,
    c_sample_n        integer,
    -- ② 发帖删帖率（参考口径，§10.6 细则①）：与①来自两次不同请求 → 分子分母必须各存
    p_removal_rate    real,
    p_removed_n       integer,
    p_sample_n        integer,
    -- ③ AutoMod 过滤（"不确定"，单独计，§3 / §10.5）
    automod_rate      real,
    automod_n         integer,
    -- ④ 白拿数据（同一请求已返回，§10.6 细则③）
    flair_rate        real,
    top_hours         smallint[],         -- 最活跃时段（PG 原生数组，非 JSON）
    -- ⑤ sub 规则（P0 剩项）：文本 + 来源 + 抓取时间，与抽样各自独立更新
    rules_text        text,
    rules_url         text,
    rules_fetched_at  timestamptz,
    -- ⑥ 抽样本身
    source            text,               -- 来源端点（如 arctic-shift comments/search）
    fetched_at        timestamptz         -- TTL 判定（3/7/14 天，§10.7）
)
```

**关键取舍（逐条对应"清晰 / 不冗余 / 不缺"）**：

| 决定 | 理由 |
|---|---|
| 存**分子 + 分母**，不只存率 | 只存率则口径一变就无法重算；`post_store` 的教训就是"原始值比派生值重要" |
| `c_sample_n` / `p_sample_n` **分列** | 评论与帖子是**两次不同请求**（§10.5），一个 `sample_n` 描述不了两个率 |
| **不设** `confidence` 列 | 由 `sample_n` 推导（`n<30` → low，§10.7），派生值不落库 |
| `automod_rate` **单列** | `automod_filtered` 语义是"不确定"（§3/§10.5），不能混进确认移除率 |
| `top_hours` 用 `smallint[]` | 多值但**类型明确、可 `= ANY` 查询**；不用 JSON（你已否决），也不必为展示字段建子表 |
| `rules_*` 三列现在就加 | §3 明说 P0 只剩"抓 sub 规则文本"；现在不加，将来又是"缺列"（正是 `post_store` 的病） |

### 13.3 新表 #2 `user_sub_ban`（L4"被哪个 sub ban 过"）

```
user_sub_ban(
    api_key     text,          -- 我们的用户
    sub         text,          -- lower(sub)
    note        text,          -- 用户自述（可选）
    created_at  timestamptz,
    PRIMARY KEY (api_key, sub)
)
```

**为什么必须建表**：`是否被该 sub ban 过` 是 **1:N**（一个用户可被多个 sub ban）——
标量列装不下、JSON 你不要、逗号串将来必重做（又是 `post_store` 那类痛）。
主键 `(api_key, sub)` 正好是 L4 门槛提示的查询路径：**"该用户在目标 sub 被 ban 过吗"= 一次主键命中**。

### 13.4 加列明细（3 张表 19 列）

**`api_keys` +3**（L4 自填，全部标量、无 JSON）
```
reddit_username         text        -- §12 监控的唯一前提（按作者查）
reddit_karma            integer     -- 自填 karma（用数值不用"档"：可比较、可查询、可告警）
reddit_account_age_days integer     -- 自填账号年龄（天）
```

**`delivered_log` +8**（触达监控；实测 `post_id` 868/868 已填 → 匹配键健康 ✓）
```
outreach_comment_id     text        -- 他自己那条评论的 id（复查锚点）
outreach_author         text        -- 实测匹配到的用户名（账号会换，审计必需）
outreach_state          text        -- alive / removed / self_deleted / unknown
outreach_removal_reason text        -- 被删原因原文（mod_note / removal_reason）= 证据
outreach_posted_at      timestamptz -- 他发评论的时间（档案返回）
outreach_checked_at     timestamptz -- 我们最后一次复查（TTL 1 天，§10.7）
outreach_score          integer     -- 末次看到的赞数（互动）
outreach_replies_n      integer     -- 末次看到的回复数（互动）
```
**复用**：`outcome`（发现即自动写，owner 定案）、`marked_at`（= 首次发现时间）。
**明确不复用**：`revisit_count` / `last_revisit` —— 实测其语义是"**用户打开详情弹窗**的回访计数"
（`pipeline/metrics.py:180`：*"详情级调用记回访 (revisit_count+1) — 防翻页虚高"*），
与我们的监控复查**不是一回事**，混用会把"用户看了几次"与"我们查了几次"搅在一起。

**`lead_pool` +8**（L2 现查结果缓存：TTL 1 天 + 列表页可直接筛，避免每次重查）
```
thread_removed          boolean     -- removed_by_category 非空
thread_locked           boolean
thread_archived         boolean
thread_over18           boolean
thread_stickied         boolean     -- mod 公告
thread_distinguished    boolean     -- 版主身份发言
thread_dup_hit          text        -- 重复触达命中的评论 id（"已有人回过同样内容"）
thread_checked_at       timestamptz -- TTL 1 天
```
用**原生 boolean** 而不是一个 `thread_state` 字符串：布尔可组合、可索引、无歧义；
**不设** `thread_verdict`（"可回/谨慎/别回"由这些布尔现算，避免派生状态漂移）。

### 13.5 顺手补齐历史缺列（你点名的痛，2 列）

| 表 | 加列 | 为什么现在加 |
|---|---|---|
| `comment_store` | `parent_id text` | 实测**当前没有**这列（`comment_id,post_id,sub,author,body,url,score,fetched_at,matched_at,tsv,created_utc`）。而档案的评论对象**本来就返回 `parent_id`** → 同一次抓取零额外请求即可回填。缺它就无法区分"顶层评论 / 回复评论"，也做不了"谁回了谁" |
| `post_store` | `flair text` | 你点名的缺列（`link_flair_text`）。L1 抽样与抓帖请求**都返回 flair** → 顺手存下，日后要算 flair 使用/是否强制时不必回捞 264 万行 |

### 13.6 考虑过但**不加**（附理由，避免日后被问"为什么没加"）

| 项 | 不加的理由 |
|---|---|
| `outreach_log` 新表 | 取消 —— 台账字段已在 `delivered_log`，owner 已定"自动写 `outcome`" |
| `outreach_event` 事件表 | 取消 —— owner 已定"新列加在 `delivered_log`"；v1 不需要多次触达事件历史 |
| `confidence` 列 | 派生值（由 `sample_n` 算），落库会漂移 |
| `thread_verdict` 列 | 同上（由 6 个布尔现算） |
| 多账号记分卡表 / 客户包表 | P3，且当前无数据（§11.3：真实客户 3 个、outcome 99.4% 空） |
| `post_store.removed_by_category` | **有意不加**：抓取时快照多为空，而存活判定必须**回档案查实时值**（§10.5 已定）；存它会误导成"本地可判存活" |
| 为 `sub` 名归一而改现网数据 | 选独立表（PK=`lower(sub)`）后已无歧义 → 降为可选，不动生产数据 |
| 把 `api_keys` 时间列改成 `timestamptz` | 属既有遗留（§11.6-2），**本次不动**（改类型要重写表 + 需批准），但新列一律 `timestamptz` |

### 13.7 时间类型：新列一律 `timestamptz`

现有的 text 时间列**已经咬过我们**：`api_keys.last_active_at > now()` 直接报错、同一列两种格式混存（§11.6-2）。
L1/L2 的 TTL 判定（`fetched_at + interval '7 days' > now()`）是**核心查询**，用 text 必然再错一次。

→ 因此：**新增时间列全部 `timestamptz`**（`fetched_at` / `rules_fetched_at` / `outreach_*_at` / `thread_checked_at` / `created_at`）。
代价：MCP 输出处需显式 `isoformat()`（`mcp_server.py` 里只有一处 `json.dumps`，其余走 SDK 序列化 → 不依赖 SDK 对 `datetime` 的行为）。
既有 text 列保持不动（迁移是另一件事，需单独批准）。

### 13.8 索引

**当前不需要新增**（都走已存在的路径）：
- `sub_safety`：PK 即命中；`vibe_sub_safety(sub)` = 一次主键查找
- `user_sub_ban`：PK `(api_key, sub)` 即命中
- `delivered_log`：写回/读取走现有唯一索引 `uq_delivered_log (api_key, url)` 前缀；监控批次按 `api_key` 取
- `lead_pool`：主键 + `uq_lead_pool_sub_urlhash` 已够

**唯一可能要加的**：`sub_safety.top_hours` 用 `= ANY` 反查"哪个 sub 在 9 点活跃"——只有真做该功能才加 GIN，届时再评估。

### 13.9 落地纪律（沿用本项目验证过的做法，避免重演事故）

1. **加列一律 nullable、无 default** → PG 只改元数据、不重写表（`delivered_log` 868 行 / `api_keys` 34 行 / `lead_pool` 10.5 万行均无风险）。
2. **DDL 必须走守卫路径**：`_pg_column_exists` 前置检查 + `_pg_try_ddl`（`lock_timeout=3s`）。
   ⚠️ **禁止**裸写 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` —— 它会**先拿锁再判断存在性**，正是 4.5 小时锁事故的成因（见 `post-store-lock-incident-and-ddl-guard-20260913.md`）。
3. **幂等**：把新表/新列写进既有 `_pg_ensure_schema` 清单，并在 `_tools/test_post_store_ddl_guard.py` 一类测试里断言对象数。
4. **生产 DDL 需 owner 批准**后单独执行；本次未执行任何 DDL。
5. **污染清理（已在 2026-09-13 执行完毕，owner 批准）** —— 实测范围、根因与结果见 **§13.10**。

### 13.10 污染清理记录（2026-09-13 执行，owner 批准）

**现象（实测）**：`delivered_log` 的三个列被写入了**字面 `''`（2 字节，两个单引号）**：

| 列 | 污染行数 | 正常"空"的形态 |
|---|---|---|
| `outcome` | **369** | 空串（0 字节）494 行 —— **不是 NULL**（NULL 数为 0） |
| `marked_at` | **369** | 空串 494 行 |
| `last_revisit` | **368** | 空串 492 行 |

其余文本列（`title`/`body`/`subreddit`）**无一污染**（早前用"含撇号"粗筛出的 98/212 行是**英文标题里的合法撇号**，精确按 2 字节比对后为 0 —— 再次印证"粗筛不能当结论"）。

**根因（代码级，已定位）**：`mcp_server.py:1963` 的 INSERT **只列了 9 个列**
（`api_key, url, url_hash, title, subreddit, ts, sub_id, body, post_id`），
**故意不写** `outcome` / `marked_at` / `last_revisit` → 这三列吃**列默认值**；
而这三列在库里的默认值本身就是那个**被污染的两引号串**（`title`/`subreddit` 的默认值同样被污染，但因 INSERT 显式传值而不可达，故 0 污染）。
→ 与我们在 `mcp_server` 修过的 `comment_id` 默认值污染**是同一类 bug**。
→ **仍在新增**：污染行的 `ts` 跨 2026-08-28 → **2026-09-12**，**近 7 天 165 行**。

**已执行的清理（数据）**：

```
备份   /opt/vibedollar/backup/delivered_log_quote_pollution_20260914_000853.csv
       370 行（含表头 371 行）  md5 = d3170b55469685efa149f2248355fd6b
       双端核对：/tmp 临时文件 md5 == backup 目录副本 md5  ✅
更新   psql -1（单事务）：
       UPDATE delivered_log SET outcome      = '' WHERE outcome      = chr(39)||chr(39);  -- 369
       UPDATE delivered_log SET marked_at    = '' WHERE marked_at    = chr(39)||chr(39);  -- 369
       UPDATE delivered_log SET last_revisit = '' WHERE last_revisit = chr(39)||chr(39);  -- 368
结果   outcome=0  marked_at=0  last_revisit=0；总行数 868 **未变**；
       合法值完好：nonempty_outcome = 5（valid 3 / contacted 1 / invalid 1）
口径   归一为**空串**（与表内 494/492 行的既有空值形态一致），**不是 NULL**
```

**待批（1 条 DDL，未执行）**：把被污染的列默认值改回空串，否则清理会被继续写脏：

```sql
ALTER TABLE delivered_log
  ALTER COLUMN outcome       SET DEFAULT '',
  ALTER COLUMN marked_at     SET DEFAULT '',
  ALTER COLUMN last_revisit SET DEFAULT '',
  ALTER COLUMN title         SET DEFAULT '',   -- 同批污染，当前不可达，一并清干净
  ALTER COLUMN subreddit     SET DEFAULT '';
```
性质：**仅改元数据、不重写表、瞬时完成、无需重启服务**（改的是默认值，不动任何存量行）。
**代价说明**：不修则按现速率**每周再脏 ~165 行**。
（另一条等价路线是改代码：让该 INSERT 显式写这三列 —— 那要改 `mcp_server.py` + 部署重启；
建议 DDL 先止血，代码在 P2b 动 `mcp_server` 时一并显式化。）

### 13.11 ⚠️ 系统性问题：**20 张表 74 列**的默认值同源污染（2026-09-14 实测；**owner 已批准，修复已执行** → 见 §13.12）

修 `delivered_log` 时顺手全库扫了一遍，发现这是**同一个 bug 的更大范围**，不是孤例。

**证据 A —— 默认值形态**（用临时表 `DEFAULT ''` 做基准：正确形态 `column_default` 长度 = **8**）
被污染的形态长度 = **12**，且**非空字面被整段包进引号**：

```
intended DEFAULT ''          -> 实际值: ''            (2 字节)
intended DEFAULT 'active'    -> 实际值: 'active'      (8 字节, 含引号!)
intended DEFAULT 'pending'   -> 实际值: 'pending'
intended DEFAULT 'outreach'  -> 实际值: 'outreach'
intended DEFAULT 'new'       -> 实际值: 'new'
intended DEFAULT 'free'      -> 实际值: 'free'
```

**涉及 24 张表、约 80 个列**（完整清单见 `_tools/audit_default_pollution.sql` 的输出）。
机制 = 历史上某条 DDL 执行路径把 SQL 里的引号**统一加倍**了（`DEFAULT ''` → `DEFAULT ''''`），
与 `f34470b` 那次 `lead_pool.comment_id` 修复是**同一个源头**；该源头现已不再活跃，但**错误默认值留在库里**。

**证据 B —— 实际数据被写脏（两类，且其中两条仍在实时增长）**

| 列 | 污染值 | 行数 / 总行数 | 是否仍在增长 |
|---|---|---|---|
| `lead_pool.delivered_at` | `''`（2 字节） | **81,287 / 105,003（77%）** | ⚠️ **是** —— 最新污染行 `created_at` = **2026-09-14 00:05:39**（= 最新行本身） |
| `lead_pool.sent_at` | `''` | **81,135** | ⚠️ **是**（同上） |
| `scoring_feedback.sys_verdict` | `''` | **22,776 / 22,780（99.98%）** | ⚠️ **是** —— 最新 = **2026-09-14 00:00:21** |
| `lead_pool.kw` | `''` | 397 | 待测 |
| `scoring_feedback.kw` | `''` | 397 | 待测 |
| `product_keywords.removed_at` | `''` | 4,089 / 12,398 | 待测 |
| `sub_monitor.last_observed` | `''` | 1,296 / 1,451 | 最新 = 2026-09-10（**疑已停**） |
| `sub_feedback.status` | **`'active'`（带引号）** | **805 / 1,430** | 待测 |
| `sub_feedback.top_kws` | `''` | 13 | 待测 |
| `sub_pull_state.paused_at` | `''` | 204 / 234 | 待测 |
| `product_subs.track_type` | **`'outreach'`（带引号）** | 42 / 238 | 待测 |
| `api_keys.last_active_at` | `''` | 1 / 34 | 待测 |

**⚠️ 不是污染（假阳性，已逐一核实）**：`post_store.title`（167）、`post_store.body`（15）、
`comment_store.body`（1）里"首尾都是引号"的值，是**正文里本来就有的引号**
（例如标题 `'AI will replace animation studios'`、含 `''` 转义的英文长文）。
→ 再次印证：**"含引号"不等于"污染"，必须按字节长度与形态判定。**

**影响（代码级证据，不是推测）**：

1. **计费保护被破坏** —— `mcp_server.py:278`：
   `COALESCE(NULLIF(sent_at,''), NULLIF(delivered_at,''), created_at)`
   污染值是 2 字节的 `''`，**`NULLIF(delivered_at,'')` 清不掉它** → 该 COALESCE 返回垃圾串而不是 `created_at`
   → 启动时的"存量回填首领时间"写出垃圾（这段代码的注释写明用途是**防改造后重复计费**）。
2. **一致性审计大量假阳性** —— `mcp_server.py:2058-2059 / 2072-2073`：
   `WHERE sys_verdict != '' AND sys_verdict != user_verdict`
   污染值让 22,776 行"看起来已由系统评分且与用户不一致" → **一致性审计被灌入海量假分歧**。
3. **状态过滤静默漏行** —— `sub_feedback.status` 的值是 **`'active'`（带引号）** 805 行，
   任何 `WHERE status='active'` 都**匹配不到**这 805 行；`product_subs.track_type='outreach'`（42 行）同理。

**修复方案（三步 —— ①②owner 已批准并**已执行**，见 §13.12；③ 随 P2b）**：

| 步 | 内容 | 性质 |
|---|---|---|
| 1 | **默认值批量修正**：24 表 ~80 列 `SET DEFAULT <正确值>` | 元数据改动、瞬时、不重写表、不重启。**必须走"先查 `information_schema` 确认是污染形态 → 才 ALTER"** + `lock_timeout`（`mcp_server.py:488-491` 已记录教训：无条件 `SET DEFAULT` 会拿 **ACCESS EXCLUSIVE** 锁，进程启动即可卡死） |
| 2 | **数据清理**：按类映射 `''`→`''`(真空串)、`'active'`→`active`、`'outreach'`→`outreach`、`''`→`''`… | 生产数据写入：备份 + 双端 md5 + 单事务 + 前后核数（沿用 §13.10 的做法） |
| 3 | **代码根治**：让相关 INSERT 显式写这些列（不再依赖默认值） | 需改 `mcp_server.py` / `pipeline/*` + 部署；`delivered_log` 那条已在 §13.10 承诺随 P2b 做 |

**已完成（本次）**：`delivered_log` 的 5 列默认值已修正并**行为验证**（§13.10）；
`lead_pool.comment_id` 是 `f34470b` 家族的既有修复。

### 13.12 系统性污染修复执行记录（2026-09-14，owner 批准"1+2 现在做，3 随 P2b"）

**第 1 步：默认值修正（已完成）**

- 用 SQL 精确推导（`column_default` 去掉 `::text` → 去外层引号 → 反转义 → 若仍是"被引号包住"的形态，则再剥一层得到应然值），
  然后**逐条 `ALTER`**（`\gexec`，**每条自动提交** → 锁只持有微秒级，不跨 74 条语句）+ 会话级 `lock_timeout='3s'`。
- 结果：**20 张表 74 列全部修正；复核 `remaining=0`** ✓
- **行为验证**（`lead_pool` 插一行省略 8 个目标列 → 回滚）：
  `status='new'`（正确默认值），`delivered_at/sent_at/kw/title/reason/intent/subreddit` **长度全部 = 0** ✓
  回滚后 `probe_rows_left=0`，`lead_pool` 仍 105,003 行 ✓

**第 2 步：存量数据清理（已完成，238,004 个值）**

谓词是**精确**的：`列 = chr(39) || <应然值> || chr(39)`（应然值为空串时即匹配 2 字节的 `''`）。
**不使用**"首尾是引号"这种模糊判定 —— 否则会误伤 `post_store.title` 里
`'AI will replace animation studios'` 这类**真实正文**（已实测：这些列精确匹配数 = **0**）。

```
api_keys.last_active_at               1
lead_pool.delivered_at           81,287
lead_pool.sent_at                81,135
lead_pool.kw                        397
scoring_feedback.replied_at      22,779
scoring_feedback.reply           22,779
scoring_feedback.sys_verdict     22,776
scoring_feedback.kw                 397
scoring_feedback.user_reason          3
product_keywords.removed_at        4,089
sub_monitor.last_observed           1,296
sub_feedback.status（'active' 带引号）  805
sub_feedback.top_kws                   13
sub_pull_state.paused_at              204
sub_pull_state.last_pull_at             1
product_subs.track_type（'outreach'）    42
                                 ─────────
                                  238,004
```

**备份（8 个 CSV，全部双端 md5 一致）** —— `/opt/vibedollar/backup/pollution_cleanup_20260914_002546/`

| 文件 | 行数 | md5 |
|---|---|---|
| lead_pool.csv | 81,685 | `bbf1a5891c96dd66144e6253e96beb73` |
| scoring_feedback.csv | 22,780 | `43d71b1424f1f4f165fecb8453957fce` |
| product_keywords.csv | 4,090 | `6125864c3076bd378a420397cdf027e2` |
| sub_monitor.csv | 1,297 | `3c51d3257442cfdfbc754ef0268b2d1c` |
| sub_feedback.csv | 819 | `ba5878ec8300ce62a6575a983b90cdbc` |
| sub_pull_state.csv | 205 | `1ece7d97922ee376a2e247f92f9edd42` |
| product_subs.csv | 43 | `edd31392ad8c4e8eb98c658d08afcbac` |
| api_keys.csv | 2 | `57432e10bff06a899fcc72928d37adcc` |

**核验（全部通过）**：

- 目标列残留污染：`lead_pool` 三列 = 0；`scoring_feedback` 四列 = 0；`product_subs` 带引号 = 0；`sub_feedback` 带引号 = 0
- **修复即刻生效的证据**：`sub_feedback.status` 现在 `status='active'` 能匹配 **1,108** 行
  （此前 805 行是带引号的 `'active'`，任何 `status='active'` 都**看不见它们**）；`product_subs.track_type='outreach'` 228 行
- **未丢行**：8 张表行数前后完全一致（105,003 / 22,780 / 12,398 / 1,451 / 1,430 / 234 / 238 / 34）
- 顺带核实：`lead_pool.first_claimed_at` **无污染**（此前担心启动回填写进垃圾值 —— 实测为 0）

**第 3 步（待做，随 P2b）**：让相关 `INSERT` **显式写这些列**（不再依赖默认值），根治。
`delivered_log` 那条已在 §13.10 承诺；范围应含 `lead_pool` / `scoring_feedback` / `sub_feedback` / `sub_pull_state` 等。

## 14. P1 实施记录（2026-09-14，已上线验证）

### 14.1 交付物

| 项 | 位置 | 说明 |
|---|---|---|
| **新增模块** | `vibedollar_v2/pipeline/sub_safety.py`（≈600 行） | L1 抽样 + L2 精确校验 + 读侧视图 + CLI，全部自带守卫式 DDL |
| **DDL（§13 定稿）** | 同上 `ensure_schema()` + `post_store._pg_ensure_schema` | `sub_safety`(16 列) + `user_sub_ban`(4 列) + **21 列**加在 `api_keys`/`delivered_log`/`lead_pool`/`comment_store`/`post_store` |
| **tick 接续步** | `sub_pull.tick_once` → `sub_safety.step()` | 每 30 轮 1 个 sub，**错相到 15/45/75…**（评论锚点是 20/40/60… 全偶数 → 永不撞轮） |
| **MCP 工具** | `mcp_server.vibe_sub_safety(sub)`（第 34 个工具） | 返回两率 + automod + flair/时段 + confidence/strictness + 诚实边界文案 |
| **测试** | `_tools/test_sub_safety.py`（31 断言）+ `_tools/verify_p1_live.py` | 纯函数单测 + 线上端到端 |

### 14.2 上线核验（线上实测，非静态检查）

```
schema      sub_safety 16 列 / user_sub_ban 建好; lead_pool 8 个 thread_* 列;
            post_store.flair + comment_store.parent_id 补上
服务        7/7 active; mcp-server 监听 8769; v3-backend 重启后正常 tick
单元测试    31/31 通过 (含两个回归点: 前缀剥离不可用字符集语义 / 错相)
L1 抽样     SaaS        评论 n=100 移除率 19%  删帖率 53%
            buildinpublic 评论 n=100 移除率  7%  删帖率 22%
            ClaudeAI    评论 n=100 移除率  6%  删帖率 99%  automod 73%  flair 100%
            3Dprinting  评论 n=100 移除率  1%  删帖率 12%  flair 100%
错相验证    step() 第 15 轮触发抽样; 第 14/16/30 轮 skipped=not_due ✅
**调度自证** v3-backend 重启后**第 15 轮 tick (00:49:54) 自动抽了 r/ADHD**（`tick15_row=adhd`,
            非手动）→ tick 接续步在**生产调度里真的跑通了**；实测 tick 周期 **61–68s**
            （run_log 相邻批次间隔）→ 1330 轮/天 ÷ 30 ≈ **44 次抽样/天**（§10.7 估算 41 同量级）
L2 校验     20 条线索 → **1 个请求**(100/批): 命中 20, 其中已删 3 / 未锁 0 / 重复交付 0
视图        known=true 全字段返回; 未抽过的 sub → known=false + queued=true (**不编造**)
MCP 协议    initialize→tools/list→**tools/call** 真实调用通过: `tools_total=34`、
            `vibe_sub_safety` 已注册、返回 structuredContent 全字段; 未抽过的 sub 正确回
            `known=false`+`queued=true`
```

**`ClaudeAI` 是活证据**：帖 99% / 评论 6% —— 与竞品 README 自述的 "96% removed, strict"
同量级交叉吻合；同时**再次证明主口径必须用评论移除率**（只看删帖率会把 99% 的 sub 判成"别去"）。
另外它的 `automod 73%`（该 sub 大量自动过滤）与 `flair 100%`（强制 flair）都是白拿到的判据。

### 14.3 三条设计取舍（写在代码里，便于复核）

1. **不用 `fetch_subreddit_posts`** —— 它会把已删帖**过滤掉**（line 168），拿去算删帖率恒等于 0；
   改用 raw 端点（`_get` 直连 `posts/search`）。
2. **快速失败** —— 抽样走 `retries=1, timeout=15`：单请求最坏 15s、两个 30s，
   **不会把 60s 的 tick 心跳拉长到分钟级**（tick 周期决定整条调度的心跳，§10.7 教训）。
3. **`_strip_kind` 不用 `lstrip("t13_")`** —— 那是字符集语义，会把以 1/3 开头的 base36 id 剥坏
   （与 `subname.norm_sub` 的 `lstrip("r/")` 同类 bug）。已写成回归断言。

### 14.4 ④ 帖级正文可得性补测（P1 第 4 项，实测 2026-09-14）

| 线索形态 | 条数 | 正文在库 | 命中率 |
|---|---|---|---|
| 帖级（`comment_id` 为空） | 102,712 | **99,245** | **96.62%** |
| 评论级（有 `comment_id`） | 2,381 | **2,381** | **100%** |

`url` → post_id 解析成功率 **100%**（102,712/102,712）。
→ **L3 草稿层要用的正文，96.6% 的帖级线索 + 100% 的评论级线索都能直接拿到**；
剩余 3.4%（约 3,467 条）正文不在库 = 未被我们抓过的那批帖（多为池外/新 sub）→ 草稿降级为"用标题 + 线索 reason"。

### 14.5 预填与覆盖进度（2026-09-14 00:51）

`sub_safety` **65 / 207 锚点**已就绪（其中 tier-2 = 被订阅引用的高价值锚点，**还剩 99 个待抽**）。

- 一次性预填两批（20 + 40 个，共 120 个请求）：**60/60 成功、0 次 429**。
  命令即 `python -m vibedollar_v2.pipeline.sub_safety --sample --due --limit N`（价值优先排序）。
- 剩余 99 个由调度以 **≈44/天** 的节奏补完（约 2.3 天），**无需人工值守**；
  急着要全覆盖可再跑一次上面的命令（`--limit 99`）。

**这批数据立刻就有产品价值** —— 抽到的"评论移除率 ≥15%"的 sub，正是客户最想去回帖的地方：

```
seo_digital_marketing 52%   saassales 50%   nocodesaas 47%   invoice 43%
leadgeneration 41%          nails 36%       postgresql 34%   ppc 30%
marketresearch 24%          seo 20%         entrepreneur 17%
（另有 19 个 sub 强制 flair、11 个有 AutoMod 活动）
```

→ **`vibe_sub_safety` 现在能直接告诉客户"这个 sub 别去"/"发帖必须先选 flair"**，
而不是让他们自己撞一次删帖。

### 14.6 残留补齐记录（2026-09-14 同日完成，owner 说"先补残留"）

| # | 残留 | 状态 | 证据 |
|---|---|---|---|
| 1 | `post_store.flair` / `comment_store.parent_id` 无写入方 | ✅ **已补** | provider `_post_to_dict` 带出 `link_flair_text`、评论滚动映射带出 `parent_id`；`upsert_posts`/`upsert_comments` 落列（老行只补空值）。**运行时探针**：写探针帖 → 读回 `flair=ProbeFlair` ✅、探针评论 → 读回 `parent_id=t3_zzprobe1` ✅、**残渣 = 0** ✅ |
| 2 | `sub_safety.rules_*` 未采集 | ✅ **已补（附重要更正）** | 见下方 §14.6.1 |
| 3 | L2 三个 UI 触发点 | ✅ **原语已交付** | 新增 `check_leads_now(lead_ids)`（**同一条写回路径**，`mode=immediate`）+ CLI `--check-now --ids`；线上实测 10 条真实线索 → **1 个请求**、命中 10。**UI 触发本身属 P2 首屏**（这一条到此为止，不再欠） |
| 4 | `--scored-only` 每日保鲜未接调度 | ✅ **已接** | `v3_scheduler.run_daily` 新增 **-3.4e**（上限 200 条 = 2 请求；"未触达"= `delivered_log.outreach_*` 为空）。线上实测该查询路径：leads=50、**1 请求** |
| 5 | 覆盖不足 | ✅ **已推到 179/184 有两率、137 有政策** | 见 §14.5；tier-2 待补 35 个由调度 ≈44/天 在 1 天内补齐；也可 `--sample --due --limit N` / `--meta --force --limit N` 一键推满 |

#### 14.6.1 「抓 sub 规则文本」的结论（P0 剩项，有解但换了来源）

**官方规则端点拿不到**（实测 2026-09-14）：`/r/<sub>/about/rules.json`、`/about.json`、
`/wiki/config/automoderator.json` 对本机 IP **全部 403**（与 Reddit 直连 JSON 同源封锁）。

**但找到了更好的替代** —— Arctic 的 `/api/subreddits/search`（零凭据）返回：
- **`submit_text`** = 版主自写的发帖须知，**常常直接就是规则**。实测 **88 个 sub** 拿到了
  非空规则文本，质量很高，例如：
  ```
  r/3dprinting  → "#RULES  * Posts must be 3D Printing Related  * No memes …"
  r/advice      → "###Please ensure that you have read the [rules and guideline…"
  ```
- 没有 `submit_text` 的用 `public_description` 兜底，并在文本前加 `[public_description]` 前缀
  **标明出处**（宁缺勿猜 —— 不把简介冒充规则）。当前 131 个 sub 有规则文本、其中 88 个是真规则。
- `rules_url` 一律写该 sub 的**规则页地址**（我们抓不动，但**人能点开看**）。
- 另加 4 列（**新增 DDL，已上线**）：`sr_restrict_commenting`、`sr_restrict_posting`、
  `sr_link_flair_enabled`、`sr_submit_text` —— 这些是"能不能说上话"的**硬门槛**。

**⚠️ 一个必须记下的教训（差点把噪音当信息发出去）**：第一版我把
`restrict_posting` 也做成门槛，结果**80/80 个 sub 全部显示"限制发帖: 需被批准"**。
回查原始值才明白：该字段在 Reddit 上**近乎恒为 true**（连 r/AskReddit 都是 true ——
它含"发帖先进 mod 审核队列"之意），**当门槛就是纯噪音**。
→ 现在 `gates` **只用有区分度的字段**：`restrict_commenting`（实测 2/79）与
`link_flair_enabled`（实测 67/100）；`restrict_posting` 仍照存为原始事实，但不进 gates。

**同日线上验证还抓到我自己的另一个 bug**：`due_leads(scored_only=True)` 里我把
`outreach_*` 写成了 `lead_pool` 列，实际在 `delivered_log` → 线上直接
`UndefinedColumn`。已改为按 url 走 `NOT EXISTS (delivered_log …)` 并复测通过。
（再次印证：**静态检查证明不了运行时** —— 这两处都是跑起来才暴露的。）

#### 14.6.2 顺带拿到的产品级结论（179 个 sub 有数据）

最严的（客户该躲开）与最松的（最该去回帖）：

```
最严:  dogtraining 67% | juststart 54% | seo_digital_marketing 52% | saassales 50%
       startup_ideas 49% | seogrowth 48% | sidehustle 48% | nocodesaas 47%
       invoice 43% | sideproject 43%
最松:  dogadvice 0% | appgiveaway 0% | breakups 0% | productmanagement 0% | dogowners 0%
```

**这张表本身就是产品**：客户原本要在这些社区各撞一次删帖才知道，现在一次查询就知道该去哪、
哪里要先选 flair（67/100 的 sub 发帖需选 flair）。

## 15. P2 实施记录（2026-09-14，已上线并用无头浏览器实拍核验）

### 15.1 交付物

| 层 | 交付 | 位置 |
|---|---|---|
| **后端** | `vibe_outreach_advice(lead_id)`（第 35 个工具）+ 四层判定/草稿/L3 自检模块 | `vibedollar_v2/mcp_server.py`、`vibedollar_v2/pipeline/outreach_advice.py`（新） |
| **前端** | 新增「触达」tab（第 2 位）+ 线索卡（结论/理由/草稿/一键复制/一键标记） | `site/app.html`、`site/js/app.js`、`site/js/app-texts.js`（27 个 `out.*` 键，zh+en） |
| **人工闸** | 一键标记走**既有** `vibe_mark_leads`（落 `delivered_log.outcome`）—— 复用契约，不另造 | — |

**零 LLM**：判定是规则、草稿是模板（2 形态 × 3 变体）、自检是纯函数 —— 与全站"服务端零 LLM"一致。
**红线落实**：不代发/不群发（页脚明写）、逐条人工确认、无数据一律降级"谨慎回"并把缺口写出来。

### 15.2 线上核验（三层证据，都不是静态检查）

1. **MCP 协议层**：`tools/list` → `tools_total=35`、`vibe_outreach_advice` 已注册；
   真实线索 `delivered_id=3459` → 返回"谨慎回" + 3 个草稿（全部通过 L3）+ 四层明细 + 证据分层。
2. **归属校验**：别人的 key 读同一条 → `ok=false`（越权读不到）。
3. **浏览器实拍**（无头 chromium，真实登录 → 选订阅 → 切 tab）：
   ```
   页签在: true     面板字节: 6068     卡片数: 6
   结论徽标: ["谨慎回","谨慎回","谨慎回"]   ← 前 3 张自动取建议, 其余懒加载"看建议"
   动作按钮: 复制草稿 / 换一条 / 标记成交·有效 / 标记已触达 / 标记无效 / 看原帖 ↗
   首卡: r/technicalwriting · 谨慎回 · 标题 · ≤18词提示 · 帖下评论 · 为什么(2-3 条) · 草稿 · why
   页脚: 逐条人工确认… · 证据分层…
   JS 错误: (无)
   ```
   截图：`_tools/out/shot-1-pending.png`（视觉基线）、`shot-2-outreach.png`（本次新增）。

### 15.3 「视觉统一」是怎么保证的（owner 明确要求）

1. **一个组件都不新增**：卡片完全复用既有解剖 —— 头部 chips（`.pend-row-hd` + `.t-mono`）→
   标题（`.pend-title`，2 行截断）→ 正文（`.pend-body`，3 行截断）→ 动作行（`.card-acts`）；
   判定/标记类动作**一律中性 `.act`**，红绿只留给结果徽标（R1）。
2. **同一数据源与刷新点**：`state.deliveredHist` + `loadDelivered()`，与「相关线索」完全共用
   （在 `loadDelivered` 的成功/失败分支里与 `renderRelatedPane()` 并列调用 `renderOutreachPane()`）。
3. **同一套页面骨架**：`paneHd(标题+说明)` / `skRows(n)` 骨架屏 / `paneEmpty(图标+为什么+下一步)`，
   加载态绝不伪装成空态。
4. **文案全走 i18n**：27 个 `out.*` + `wb.tabOutreach`（zh/en 齐），无写死中文（R10）。
5. **门禁全过**：UI 约定 R1–R15 ✅ / 资产 `?v=` 一致 ✅ / CSP 无内联 ✅ / `node --check` ✅ / prepush 9/9 ✅。

### 15.4 一条部署教训（值得记住）

推送后我轮询"新版 `?v=` 的 URL"想确认上线，结果**连续 9 次都取到旧内容** —— 因为我在 rsync
完成前就请求了那个**全新的 URL**，Cloudflare 把这个 MISS 的旧内容**缓存到了新版本号下**。
用带随机参数的 URL 复测立刻拿到新文件（`CF-Cache-Status: MISS`）→ 部署其实早就成功了。
**教训：验证部署不要用"将要生效的新 URL"去预热，先等部署完成或直接加缓存破坏串。**

### 15.5 残留（都不是 P2 验收口径）

1. **L4 账号自填表单**（app 端 `reddit_username/karma/年龄`）—— 列已建（P1），表单属 P2b。
2. **触达监控**（写 `delivered_log.outreach_*`、按用户名发现触达、24h/72h 存活复查）—— P2b。
3. **§13.12 第 3 步**：让相关 INSERT 显式写那批曾被默认值污染的列。

## 16. owner 反馈修正记录（2026-09-14 当天）

> owner：*"Outreach 中英文混杂，所有 Draft 都是同一句话，这句话怎么来的？"* —— **两条都成立**，
> 而且第二条是设计缺陷（不是渲染 bug）。

### 16.1 「这句草稿哪来的」

来自 `outreach_advice._DRAFTS["post"][0]` —— **我写死的模板第一条**；UI 一律取 `drafts[0]`，
于是每张卡都长一样。修法：

- 每形态 3 → **6 条变体**（共 12 句，互不相同），全部预先通过 L3 自检；
- 服务端回 `draft_start`（按 `delivered_id` 轮转），前端据此取默认值 → **同一屏不再重复**；
- 草稿语言显式标注「**英文草稿（Reddit 上就用英文回）**」，避免被当成界面语言错乱。

### 16.2 「中英文混杂」= 我违反了仓库 R14

根因：`blockers/reasons/unknowns` 与草稿的 `why` 原本都是**服务端中文散句** —— 切到英文界面时
那些句子仍是中文（R14「服务端文案按语言取」防的正是这个）。

修法：**服务端只回稳定 code + 参数**（`{"code":"c_rate_care","rate":19}` / `why_code:"ask_first"`），
由前端按语言渲染：
- `outreach_advice.CODES`（17 个）+ `DRAFT_WHY_CODES`（12 个）= 唯一契约清单；
- `app-texts.js` 每个 code 各配 zh/en；
- 测试把契约钉住：**判定结果与草稿对象里不得出现任何中文散文** + 每个 code 双语齐备。

**客观验收**（EN 模式实拍）：`中文残留字符数 = 0`、`中文片段 = []`、零 JS 错误。
（第一轮修完还剩 44 个中文字符，正是草稿 `why` 那批 —— 靠这个"残留字符数"指标才逮到。）

### 16.3 两个过程教训（都记在案）

1. **`--update` 会掩盖"忘记 bump `?v=`"**：我改了 JS 内容后只跑 `asset-versions --update`，
   校验照样通过，但 Cloudflare 会继续按旧 URL 发旧文件（叠加 §15.4 的预热污染）。
   **规矩：内容一改就 bump，`--update` 只负责刷新清单。**
2. **我又用 PowerShell 文本 cmdlet 重写了 UTF-8 的 `app.html`**（`-replace`/`Set-Content`），
   直接把它写成 GBK → 检查器报 `UnicodeDecodeError`。已 `git checkout` 回滚并用 edit 工具重做。
   —— **owner 那条"绝不用 pwsh 文本 cmdlet 过 UTF-8"是对的，这次代价是一次回滚。**

### 16.4 合并进「相关线索」（owner：*"Outreach 应该合并到 Related，而不是独立页面"*）

**已按此重构**：撤掉独立「触达」tab，把建议**内嵌**进相关线索卡片。

- `site/js/app.js` / `app.html` **回退到 P2 之前的干净状态**（避免留下死代码），再重新内嵌 ——
  净 **−98 行**（+123 / −221）；`wbTabOutreach` / `outreach-pane` / `WB_TABS` 等接线全部移除。
- 卡片内位置：正文之后、动作行之前插 **结论 + 为什么 + ≤18 词草稿**；
  `[复制草稿][换一条]`（未取建议时为 `[看建议]`）放进卡片**既有** `.card-acts` 的右侧 `nav` 组
  —— **动作行仍然只有一行**（R2）。
- 视觉零新增：复用 `.lead-top / .mi / .lead-body / .pend-why / .act`，一个新组件都没加。
- 数据源与绑定不变：`state.deliveredHist` + `vibe_outreach_advice`；首屏前 3 条自动取建议，
  其余保持「看建议」懒加载；`bindRelAdvice(pane)` 在既有绑定之后调用。
- `rel.sub` 文案改为明说"每条都带触达建议：能不能回、为什么、≤18 词草稿"。

**线上实拍验收**（EN 模式，`_tools/out/shot-related-advice.png`）：
无独立 tab ✅ / 6 张卡 / 前 3 张带建议 / **动作行单行**（Mark validation·contacted·invalid ‖ Copy draft·Another·Details·Open on Reddit）/
三张卡草稿各不相同 ✅ / **中文残留 0** ✅ / 零 JS 错误 ✅。

**顺带发现（非本次改动引入，待你定）**：相关线索卡片的 sub 标签渲染成 **`r/r/technicalwriting`**
（代码是 `'r/' + d.subreddit`，而接口返回的 `subreddit` 已带 `r/` 前缀）—— 这是 P2 之前就有的，
要改的话是一行的事。**（已修：见 §16.5）**

### 16.5 sub 前缀归一（已修）

不是删掉一个 `r/`，而是**归一** —— 因为 sub 名的前缀**来源不一致**（有的接口给 `SaaS`，有的给 `r/SaaS`）：

```js
function subLabel(s) {
  var t = String(s == null ? '' : s).trim().replace(/^\/?r\//i, '');
  return t ? 'r/' + esc(t) : 'r/?';
}
```

**6 处调用点**（相关线索、待评分、回收、交付详情 ×2、恢复卡片）全部换成 `subLabel()`。
验收：归一表（`r/technicalwriting`/`technicalwriting`/`/r/SaaS`/`R/SaaS`/空值 全部正确）+
线上实拍首卡显示 `r/technicalwriting`。
**过程教训**：第一遍按 grep 看到的 5 行改完，自查计数发现还剩 1 处漏网（待评分卡片在另一段模板里）
—— **"改完数一遍"比"看着改完了"可靠**。

## 17. P2b 实施记录（2026-09-14，已上线并端到端验收）

### 17.1 交付物

| 项 | 位置 | 说明 |
|---|---|---|
| **监控核心** | `vibedollar_v2/pipeline/outreach_monitor.py`（新） | 发现 / 登记 / 存活复查 / 日步 + CLI；纯函数（状态判定、线索匹配、复查节奏）可单测 |
| **2 个新工具** | `vibe_outreach_sent(lead_id)`、`vibe_outreach_profile(...)` | **工具面 35 → 37** |
| **调度接续** | `v3_scheduler.run_daily` 新增 **-3.4f** | ① 有用户名的用户做增量发现 ② 到期触达做存活复查 |
| **UI** | 相关线索卡片动作行 | `[我已发送]`（起存活时钟）+ L4 未填时 `[填 Reddit 用户名]` |

**机制（零凭据，实测过的端点）**：
```
发现   /comments/search?author=<用户名>&after=<上次>&sort=asc  → 只取增量 (limit 上限 100)
       · 帖级线索: 评论 link_id == t3_<post_id>          → 命中
       · 评论级线索: parent_id == t1_<线索评论 id>       → 命中 (优先)
复查   /comments/ids?ids= 批量 100/请求 → 存活/被删/自删 + 赞数
互动   /comments/search?link_id=t3_<post> → 数 parent_id == 我们的评论 → 回复数
登记   delivered_log.outreach_* 八列 + **outcome 自动写 `contacted`**(仅当为空, 不覆盖用户标记)
```

**频率（§10.7）**：发现每用户每 6 小时（≈80 请求/天 @20 活跃用户）；复查 T+24h/72h/7d，100 个/请求。

**红线（写进模块头部与工具 docstring）**：只查**用户自己给的用户名**；只与**他自己领过的线索**匹配；
只读不互动；查不到标 `unknown` 并说明"刚发可能要几分钟进档案"，**不编造**。

### 17.2 线上端到端验收（真实 MCP 协议 + 库核对）

```
部署      4 文件备份 + 双端 md5 一致 + 线上 compile; 7/7 服务 active
工具面    tools_total=37; vibe_outreach_sent / vibe_outreach_profile 均在列
单测      21/0 (线上跑)
[A] before  outcome=[] author=[] state=[]
[B] profile 填探针用户名/karma/年龄 → ok=true 落库
[C] sent    调 vibe_outreach_sent(3459) → found=false, state=unknown (诚实说明"可能还没进档案")
[D] after   **outcome=[contacted]** author=[vibedollar_probe_user] state=[unknown] checked=[2026-09-14 11:38:51]
[D] 结论    → "自动写 outcome" 这条 owner 定案**真的生效**了; 且只写空值, 不覆盖用户手动标记
[E] discover --discover → fetched=0 / leads_unregistered=2 / matched=0 (探针用户名无评论 → 不误判)
[F] 清理    探针用户名已清掉 (测试账号不留痕)
```

### 17.3 待优化（不影响功能）

1. ~~L4 用户名输入用的是浏览器原生 `prompt()` —— 观感不统一~~ → **已改，见 §17.4**。
2. `outreach_replies_n`（"有没有人回他"）目前**只在新命中时**查一次（1 请求/命中）；
   复查时不再更新 —— 若要"回复数随时间变化"需另加同帖列表请求。
3. `--discover` 的 CLI 与日步都按"每 6 小时"节流，`节流依据是 `max(outreach_checked_at)` ——
   对**从未登记过**的用户首次会立即跑一遍（符合预期）。

### 17.4 流程重构：账号设置进侧栏 · 去掉「我已发送」· 评分后自动监控（owner 2026-09-14）

> owner：*"输入换成 app 对话框 —— 这个应该放在左侧栏，类似一个个人信息弹窗，因为全局只用设置一次，
> 而且也不用「我已发送」按钮，应该在评分后就自动监控，如果用户没有触达，就提醒待触达，
> 如果已经回复了，就监控"*

| 项 | 之前 | 现在 |
|---|---|---|
| **设置入口** | 相关线索卡片里的 `[填 Reddit 用户名]`（原生 `prompt()`） | **左侧栏「Reddit account」一行**（与 Health 同款 `.side-healthbtn` 样式，含状态回显）+ **同款表单弹窗**（复用 `#dlgWrap/#dlgTitle/#dlgBody/#dlgOk/#dlgCancel`，三个输入：用户名 / karma / 账号年龄） |
| **触发监控** | 用户点 `[我已发送]` | **不需要按钮**：线索一判为相关（进 delivered）就在监控集合里；发现按用户名自动跑（每 6h 每用户），命中即登记并起 **T+24h/72h/7d** 存活时钟 |
| **待触达提醒** | 无 | 卡片 chip：`待触达 / 已回复·存活 / 已回复·被删 / 已回复·自删 / 已登记·待确认`；**页头显示「N 条待触达」** |
| **数据来源** | 需逐条调 `vibe_outreach_advice` | `vibe_delivered` 列表**直接带** `outreach_*` 四字段（`metrics.list_delivered` 扩了列）→ 前端**零额外请求**即可统计与渲染 |

- `vibe_outreach_sent` 工具**保留**（给 agent 做"立刻确认某一条"），但**UI 不再有按钮**，
  其 docstring 已改写说明这点（避免文档与界面互相矛盾）。
- `vibe_outreach_profile` 支持**只读模式**（不传字段 = 读当前档案），侧栏回显用它；
  且侧栏只在会话内取一次（`PROFILE_LOADED`），语言切换不重复往返。

**线上实拍（EN）**：独立 tab 无 ✅ / 6 张卡 / 3 张带建议 / 首卡 chip = `Not yet replied`（待触达）✅ /
动作行**已无「我已发送」** ✅ / **中文残留 0** ✅ / **零 JS 错误** ✅。
门禁：`node --check` / R1–R15 / 资产 `?v=` / prepush **9/9** 全过。

## 18. §13.12 第 3 步落地：代码侧根治默认值污染（2026-09-14）

§13.11 的污染（20 张表 74 列）此前只修了**默认值**与**存量数据**；凡是**省略该列**的 INSERT
仍会依赖默认值 —— 一旦 DDL 路径再出问题就会复发。这一步把它根治：

### 18.1 两件事一起做

**① 已知"省略列"的 INSERT 全部改成显式写**（实测污染最重的几处）：

| 文件 | INSERT | 显式补上的列 | 对应污染量 |
|---|---|---|---|
| `product_match.py` ×2 | lead_pool 帖级 / 评论级 | `delivered_at, sent_at` | **81,287 / 81,135 行** |
| `post_driven_match.py` | lead_pool 行业词 | `delivered_at, sent_at` | 同上 |
| `mcp_server.py` | delivered_log | `outcome, marked_at, last_revisit` | 369 / 369 / 368 行 |
| `mcp_server.py` + `metrics.py` | scoring_feedback ×2 | `sys_verdict, replied_at, reply` | **22,776 / 22,779 / 22,779 行** |

> 这与代码里**已有的先例一致**（`product_match` 早就为 `comment_id` 显式写 `''`，注释写着
> "走列默认会得到垃圾字面（DEFAULT 被多重转义成 `''''::text`）"）—— 现在把它推广到其余列。

**② 全库自愈守卫**（比逐列打补丁更强）：`_init_db` 里原来只盯 `lead_pool.comment_id` 一列，
现在改成**扫 `information_schema` 全库**，用与 §13.12 相同的推导还原应然值：

```
column_default 去掉 '::text' → 去外层引号 → 反转义(''→') → 若仍被引号包住 → 剥一层 = 应然值
                       （正确空串 'active' 等 → 推导为"正常", 一律不动）
```

覆盖**全部历史列 + 将来新增的列**；只在检测到污染时才发 `ALTER`（它拿 ACCESS EXCLUSIVE 锁，
无条件执行会在有长事务时卡住启动 —— 与 4.5h 停产事故同族）。

### 18.2 回归测试（`_tools/test_explicit_columns.py`）

- **源码断言**：上述 6 处 INSERT 必须含对应列；守卫必须存在且用"还原"而非"一律置空"
  （后者会把 `DEFAULT 'active'` 误改成空串 —— 我第一版差点这么写）。
- **推导单测**：`''::text`（正确空串）→ 不动；`'active'::text`（正常）→ 不动；
  `''''::text`（污染空串）→ 还原成空串；`'''active'''::text`（污染字面量）→ 还原成 `active`。
- **线上不变量**：查 `information_schema` 断言"污染形态的列数 = 0"。

### 18.3 残留 —— **已收尾**（owner 2026-09-14 "要"）

`sub_pull`（sub_monitor / sub_pull_state）、`feedback` 与 `sub_system`（sub_feedback）、
`word_pool` 与 `mcp_server` 的 product_keywords、`mcp_server` 的 product_subs / api_keys ——
已逐处显式化完毕（共 **6 处**补齐）：`api_keys.last_active_at`、`product_keywords.removed_at`（3 处）、
`sub_feedback.top_kws`、`sub_feedback.status`。其余 INSERT 经枚举确认**本就显式写了**这些列。

**新增门禁工具** `_tools/enum_explicit_columns.py`：正则枚举所有 `INSERT ... INTO <表> (...)`，
按表核对"曾被污染的列"是否在列清单里：

```bash
python _tools/enum_explicit_columns.py          # 打印工作清单 + 每处源码原文
python _tools/enum_explicit_columns.py --check  # 有遗漏则退出码 1 (可当回归门禁)
# 现状: 共 10 处 INSERT 涉及这些表; 仍需显式化 0 处 ✅
```

（写它时踩了个小坑并修掉了：SQL 由多段 Python 字符串拼接，列名会被拼进 `"` 与空白 ——
归一化时必须把引号一起去掉，否则 `"sys_verdict` 会被误判成缺列；另外要跳过被注释掉的代码块。）

### 18.4 遗留重复文件已归档（owner 2026-09-14"归档"）

**怎么发现的**：本地枚举器报"10 处 / 0 缺口"，线上却报"15 处 / 4 缺口" —— 差额落在
**服务器上有、仓库里没有的 4 个 9/5 架构清理残余副本**：

```
vibedollar_v2/pipeline/mcp_server.py   (8/25, 51KB)  ← 与真模块同名的**旧副本**
vibedollar_v2/pipeline/pdm_r13.py      (8/25)
vibedollar_v2/v3s_r15.py / v3s_r16.py  (8/26)
```

**为什么是隐患**：`vibedollar_v2/pipeline/mcp_server.py` 是一份**未打补丁的旧 mcp_server**
（既没有 §13.12 的显式列，也没有自愈守卫）—— 谁要是少写一层路径
（`from vibedollar_v2.pipeline import mcp_server`）就会加载到它。

**处置**：确认**零引用**（全库 grep 无引用文件；systemd `ExecStart` 用的是
`vibedollar_v2/mcp_server.py` 与 `vibedollar_v2.v3_scheduler`）→ **移动而非删除**到
`backup/legacy_20260914/`，双端 md5 逐一核对：

```
mcp_server.py  dd75e0aff0a3c71e55ee3c597c6ec77d   ← 归档副本 md5 == 原文件 md5
pdm_r13.py     24d0e023af22ea5ba451af53e32fdc21
v3s_r15.py     e3be5a44635132d53eb22f508ca8b890
v3s_r16.py     b3fe02a10636bac8c226f441483e4726
```

顺带清掉对应 `__pycache__/*.pyc`；活树复核 4 个文件均已移出；服务 active。
**线上枚举：15 处/4 缺口 → 11 处/0 缺口** ✅（0 缺口 = 显式化覆盖完整）。

## 19. 决策留痕：**不做**"待触达邮件催办"（owner 2026-09-14）

> owner：*"邮件不用改，如果用户一直都领取线索，没有理由不触达"*

- **明确不做**：服务端"N 天未触达就发邮件"的催办链路。
- **理由（owner 判断）**：**持续领取线索的用户本身就是高意愿用户** —— 他一直在领，就没有理由不去触达；
  再发邮件催是**打扰**，不是帮助。
- **保留的是界面内状态**（§17.4）：相关线索页头「N 条待触达」+ 卡片 chip
  `待触达 / 已回复·存活 / 已回复·被删 / 已回复·自删` —— 它是**状态展示**，不是催办通道。
- **邮件提醒维持现状**：`notify_leads` 开关仍只服务"**候选积压**"这一件事，逻辑不动。

## 20. 草稿改由 **agent 写**（owner 2026-09-14 选方案 ①）

> owner：*"让 agent 写，把 12 句原文作为案例加载 prompt 示例中"*

**背景（§19 之后 owner 追问"草稿是怎么产生的"）**：原草稿是 `_DRAFTS` 里的**固定模板**
（2 形态 × 6 变体 = 12 句），服务端零 LLM 所以**不读线索内容** → 不一定贴题。
方案 ① = 把"写"交给有 LLM 的一侧，服务端只提供**任务书 + 约束 + 范例**（仍然零 LLM）。

`vibe_outreach_advice(lead_id, draft="")` 现在返回三样：

| 字段 | 内容 | 用途 |
|---|---|---|
| **`draft_prompt`** | **给 agent 的写作任务书**：线索上下文（sub / 标题 / 正文摘录 ≤4000 字 / 关键词 / 我们的结论 / 判定理由 code / 该社区评论移除率与门槛）+ **7 条硬约束** + **12 句通过自检的范例**（按形态分组的 few-shot） | agent 用自己那侧的 LLM 据此写一版**贴题**的 |
| `drafts[]` | 那 12 句模板本身（+ `draft_start` 轮转） | app 立即能用的**兜底**；也是任务书里范例的来源 |
| **`draft_check`** | 把成稿放进 **`draft` 参数**传回来 → 服务端按**同一套 L3 规则**逐项复核 | agent 写完自检，或让服务端把关 |

**7 条硬约束**（与 L3 自检同一套）：≤18 个英文词 / **先帮到人**（问具体问题或给经验）/
不带链接域名 / 不推销（不提自家产品、不用 check out·sign up·DM me）/ 不点击诱饵 /
非全大写 + emoji≤1 / **贴合这条线索**（用对方的具体处境换掉泛泛说法 —— 正是模板做不到的那点）。

**线上验收**：
```
draft_prompt 含 **全部 12 句范例** + 7 条约束 + 线索标题 + 该社区移除率(19%) + 判定理由 code ✅
不传 draft → draft_check = None ✅
坏草稿 "Check out our product at https://x.com — DM me now!" → 被 L3 抓出 ✅
好草稿 → draft_check.pass = true ✅
测试: 本地 58/58, 线上 69/69 (含 live 的成稿复核) ✅
```

**未做（如需再说）**：把 agent 写好的草稿**存回后台**并在 app 卡片上显示（需在 `delivered_log`
加一列 + 一个写入工具）；当前 app 仍展示 12 句模板作兜底。

### 20.1 已补：agent 那版草稿存回后台 + app 卡片优先显示（owner 2026-09-14 "补"）

| 环节 | 实现 |
|---|---|
| **新列** | `delivered_log.outreach_draft TEXT` —— 由 `sub_safety.ensure_schema` **幂等补**（无需手工 DDL，服务重启即建） |
| **交稿语义** | `vibe_outreach_advice(lead_id, draft="...")` = **复核 + 落库**（返回 `draft_check` 逐项结果 + `draft_saved`） |
| **读取** | 同一个工具返回 `outreach_draft` 与 `draft_source`（`agent` \| `template`） |
| **app 卡片** | **agent 那版排第 0 位优先显示**，下方标注「为你这条线索定制（agent 写的；发出前你自己过一遍）」；「换一条」在 **[agent 版] + 12 句模板**之间循环（≥2 版才出现该按钮） |
| **红线未变** | 仍然**不代发**：草稿只是准备好，复制与发送由用户自己的账号完成；模板继续作兜底 |

**线上端到端验收**：
```
outreach_draft 列已由 ensure_schema 建好 = 1 ✅
交稿 advise(lead_id=3459, draft="What does your current setup look like? …")
  → "draft_saved":true  "draft_source":"agent" ✅
库里 stored=[What does your current setup look like? Happy to share what worked for] ✅
再取建议 (不带 draft) → "outreach_draft":"…"  "draft_source":"agent" ✅ (app 卡片据此显示)
```

## 21. 缺陷修复：写草稿的 agent 原来**看不到正文**（owner 2026-09-14 追问后修）

> owner：*"生成草稿和判定分数的 agent 有没有读取帖子的 body？"* —— 一体检就发现问题：
> **判定层读了，草稿层没读**，而且文档写的是读了。

### 21.1 体检结论（两条路径不一致）

| 路径 | 读到正文？ | 代码证据 |
|---|---|---|
| **判定分数**（`vibe_leads` / `vibe_delivered` / `vibe_rejected`） | ✅ **读** | `vibe_leads` 的 SELECT 带 `body`，`_mk_pending_item` 回 `body[:40000]`（pending 找回分支同样带）；`vibe_delivered` 载荷 `body[:40000]`，且 `_attach` 会从 `comment_store`/`post_store` 反查补齐并回写 `lead_pool.body`；`vibe_rejected` **默认含全文**（前端列表传 `include_body=false` 才降级 220 字预览，另有 `vibe_rejected_body` 按需取全文） |
| **写草稿**（`vibe_outreach_advice`） | ❌ **没读** | `outreach_advice.record_lead_state()` 的 SELECT 是 `id, url, post_id, title, subreddit, ts, outreach_draft` —— **没有 body**。于是 `draft_prompt()` 里那行 `- 正文/评论摘录: body[:400]`（有 `if _body:` 守卫）**从不触发**；`advise()` 回执里也没有 body 字段。写草稿的 agent 实际只有：标题(≤300 字) + `r/sub` + 关键词 + verdict/reasons + L1 社区门槛 |

**两个后果**（都是这次才暴露）：

1. §20 的工具文档写着"线索上下文（sub / 标题 / **正文摘录** / 关键词 / …）"—— **文档 ≠ 实现**；
2. §20 的 7 条硬约束最后一条"**贴合这条线索**（用对方帖子里/评论里的具体处境换掉泛泛的说法）"
   **在数据上不可执行**。**这才是"草稿偏泛"的机制性原因，不是模型写不好。**

### 21.2 数据面：修了不是白修（线上只读实测）

| 口径 | 条数 | 有正文 |
|---|---|---|
| `delivered_log` 全库 | 868 | 403（多源回退后 407）|
| **2026-09-01 起交付** | 224 | **219 = 97.8%** |
| comment 形态 | 428 | 350 = 81.8% |
| post 形态（**全部是 08-15/16 老批次**） | 440 | 53 = 12%（`post_store` 兜底 **0** 条）|

空的那 461 条几乎全是 8 月中旬的老交付——那时还没有 body 快照，语料表也兜不住。
**当前产线线索 97.8% 都能取到正文**，所以这不是"修了也没用"。

### 21.3 修法（owner 定调：**回执给全文 ≤40000，与 `vibe_leads` 同口径**）

| # | 改动 | 位置 |
|---|---|---|
| 1 | `record_lead_state()` 增读正文，走 `metrics.delivered_body()` **多源回退**（交付快照 → `lead_pool` → `post_store` → `comment_store`）—— **纯 DB 查询，仍不发外部请求（守 §10.3）** | `outreach_advice.py` |
| 2 | 回执新增 `body`（≤ `DRAFT_BODY_CAP` = 40000）+ `body_source`（`snapshot`/`lead_pool`/`post_store`/`comment_store`/`empty`） | 同上 |
| 3 | 任务书摘录上限 400 → **4000**（`DRAFT_BODY_EXCERPT`）—— 同一响应里也带全文，摘录只是让任务书自洽 | 同上 |
| 4 | 工具 docstring 同步：正文已真的进任务书 + 两个新字段 + "`body_source=empty` 时**别硬编具体处境**（unknown 不许编）" | `mcp_server.py` |

### 21.4 验收（本地 → 线上 → 真实 MCP 三层）

```
本地单测    61/61 (新增 4 条: 带正文入任务书 / 无正文不输出该行 / 摘录截断=常量 / 有正文才带)
线上单测    76/0  (含 --live: body=766 字符 来源=snapshot 任务书含摘录)
真实 MCP    initialize → tools/call vibe_outreach_advice(delivered_id=3459)
            ok=true  body=766  body_source='snapshot'  任务书 2313 字 含正文摘录 ✅
部署纪律    导出 LF 版本上传 (三个文件新 CRLF 行 = 0) + 双端 md5 核对 + 备份 backup/body_fix_20260914_162747/
清单同步    mcp_server.py 改了 → scripts/systemd-scripts.json 同一次提交刷新 (4c18a04c → 4780b505)
```

**顺带修掉的过程问题**：第一版断言我写成 `prompt.count("x") == 4000`，被测试自己打回
（英文模板里本来就有字母 x）→ 改成按"摘录整行长度"判定。
**测试写错也要算错，不能改断言去迁就实现。**

### 21.5 教训

**服务端"零 LLM"不等于"数据齐备"**：判定层拿得到的东西，不等于写草稿那一层也拿得到 ——
两条路径各自 `SELECT`，**少取一个字段就静默降级成"只能靠标题"**。同类风险点要逐条对照
"这一层的输入是否真的在手"，而不是相信 docstring 的承诺。

### 21.6 追加：`include_body` 开关（owner 2026-09-14「加」）

回执给全文之后有一个新代价：**app 首屏会自动取 3 条建议**，每条都带一份 ≤40KB 正文
（典型 ≤2KB），而 **app 根本不读它**（正文另有来源：交付详情）—— 与 2026-09-06 那次
"首拉 20s"（回收列表 500 条 × ≤40k 全文）同族。所以加显式开关：

| 调用方 | 参数 | 效果 |
|---|---|---|
| **agent**（写草稿） | 默认 `include_body=True` | 回执带全文 ≤40000 + `body_source`；任务书带摘录 |
| **app**（只渲染判定/草稿） | `include_body=false` | **不查、不回传** —— `body=""`、`body_source="omitted"`、任务书也不带摘录（**流量真的省下来了**，不是只在界面上忽略） |

`site/js/app.js` 的 `outFetchAdvice` 已传 `include_body:false`；`app.js?v=20260914k`（已 bump）。
