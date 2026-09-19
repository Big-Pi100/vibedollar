# sub rules 结构化 schema v1（**冻结版**）— 2026-09-14

> 依据：owner 2026-09-14 定"先做 pilot 摸清规则基本形态 → 提炼 schema → 再全量"。
> 数据基础是**实测**：Arctic rules 端点（1,008 个 sub / **8,505 条规则**）+ 1,159 pilot 集。
> 本版吸收 owner 两轮核对（`account_age_karma` 混装、以及我自查出的 6 类同类问题）。
> **本文只冻结 schema，不含实现代码。**

---

## 0. 三条设计铁律（v1 的所有字段都必须服从）

1. **分性质、不混装**：行为禁令 / 话题禁区 / 话题范围 / 发帖流程 / 社区氛围 / 数值门槛 —— **六类分开**，各自独立字段组。
2. **三态优先于 bool**：凡"可能没有/可能没说/可能是允许"的，一律 `true|false|NULL`（NULL=未提及）或 `banned|conditional|allowed|unknown`；**绝不把"允许但有条件"压成 bool 禁止**（r/SaaS 的 "Promotion is ok here, but…" 就是反例）。
3. **每条结论带三重锚**：`evidence`（**原文子串**）、`by`（来源）、`applies_to`（管发帖还是管回评论）。

## 1. 数据来源与口径（实测确认）

| 项 | 事实 |
|---|---|
| 端点 | `/api/subreddits/rules?subreddits=a,b,c`（参数**复数**逗号分隔；单数会 Unknown query parameter） |
| 切批 | 568/522/137 个 sub 各 1 请求成功；**1,000 个 → 414 URI Too Long** → 按 URL 长度切（`MAX_URL=6000`） |
| 限流 | 偶发 `422 Timeout. Maybe slow down a bit` → 退避重试 |
| 覆盖（pilot） | **1,008 个有规则**（8,505 条）/ **137 个确认无规则**（HTTP 200 但 data 空）→ 100% 可解释 |
| 成本 | pilot 1,145 个 = **3 个请求**；全库 ≈ 200–250 个请求 |
| **归档 ≠ 实时** | r/SaaS 归档 **7 条** vs owner 当前页面 **11 条** → 必须带 `fetched_at` + 展示规则页链接 |
| 旧来源降级 | `submit_text`（覆盖率 64%、r/SaaS 这类大 sub 恰为空）→ 仅作**补充文本**，不作主源 |

## 2.0 `rules_json` 的**实测形状**（2026-09-18 业务机实测固化 —— 取代下面 §2 的示例）

> ⚠️ **实测更正**：下面的设计稿（2026-09-14）把 `bans`/`topic_bans`/`scope`/`process`/`gates`/…
> 画在 **顶层**；**实现把它们收在 `structured` 里** —— 由 `scripts/merge_sub_rules.py` 写入
> （合并腿），`scripts/fetch_sub_rules.py` 只写 `raw` + 出处元数据。
> 我最初按 `rules_json->'rules'` 探形状得到"不是数组"（`jsonb_array_length` 求和 = 0）——
> 那是因为**根本没有 `rules` 这个键**：数组叫 **`raw`**。真实形状如下（不是示例，是
> `jsonb_object_keys` 在 95,217 行上的**全量统计**）。

| 顶层键 | 行数 | 谁写 | 说明 |
|---|---|---|---|
| `schema_version` / `source` / `fetched_at` / `rules_url` / `raw` | **95,217（全部）** | `fetch_sub_rules.py` | 抓取腿一次写全 |
| `structured` | **95,217（全部）** | `merge_sub_rules.py` | 结构化对象（**不是**顶层键） |
| `missing` | **63,196** | `fetch_sub_rules.py` | **仅阴性缓存行**（请求成功但归档无规则）→ `raw: []` |

另外 **62,791 行 `rules_json IS NULL`** = **待补**（判据与实测见 §2.3）。

```json
{
  "schema_version": 1,
  "source": "rules_api",
  "fetched_at": "2026-09-15 12:01:05",
  "rules_url": "https://www.reddit.com/r/<sub>/about/rules/",
  "raw": [
    {"kind": "all", "priority": 0, "short_name": "Safe Place; No Hate",
     "created_utc": 1652993221, "description": "Just don't be hateful, racist, ...",
     "violation_reason": "Well, you did something."}
  ],
  "missing": true,                       // 仅阴性缓存行才有（此时 raw = []）
  "structured": {
    "bans": [ {"code": "no_selfpromo", "policy": "banned|conditional|allowed",
               "applies_to": "post|comment|both|unknown",
               "enforcement": "ban|remove|mod_review|unknown", "evidence": "...原文子串..."} ],
    "topic_bans": [ {"code": "no_nsfw", "applies_to": "post", "evidence": "..."} ],
    "scope": {"text": "SaaS / tech companies / founders"} ,
    "process": [ {"code": "flair_required", "applies_to": "post", "evidence": "..."} ],
    "content_form": [ {"code": "content_type_restricted", "applies_to": "post",
                       "evidence": "Only static images allowed"} ],
    "gates": {"min_account_age_days": null, "min_karma": null, "min_comment_karma": null,
              "min_link_karma": null, "selfpromo_ratio_pct": null,
              "negative_karma_moderated": null},
    "gates_stated": ["gate_karma"],
    "notes": ["be_civil"],
    "by": {"no_selfpromo": "rules_api"},
    "disagreements": [], "unmapped": [], "proposed": [],
    "merged_at": "2026-09-16 00:45:59"
  }
}
```

### 2.1 形状守卫（机器可读 —— 改了形状不改这里 = 测试红）

下面这个块由 `tests/test_rules_leg.py` 解析，并与代码里的三个常量**逐字比对**：
`fetch_sub_rules.PAYLOAD_KEYS` / `fetch_sub_rules.RAW_ITEM_KEYS` /
`merge_sub_rules.STRUCTURED_KEYS`（`fetch_sub_rules.payload_of()` 与
`merge_sub_rules` 的 `structured` 字面量都有 `assert`，新键不登记就已失败）。

<!-- RULES-JSON-SHAPE-START -->
```json
{
  "top_level": ["schema_version", "source", "fetched_at", "rules_url", "raw", "structured"],
  "structured": ["bans", "topic_bans", "scope", "process", "content_form", "gates",
                 "gates_stated", "notes", "by", "disagreements", "unmapped", "proposed",
                 "merged_at"],
  "top_level_negative_extra": ["missing"],
  "raw_item": ["kind", "priority", "short_name", "created_utc", "description", "violation_reason"]
}
```
<!-- RULES-JSON-SHAPE-END -->

### 2.2 字段归属（谁写哪一块 —— 消费方按这个分工排障）

| 列/键 | 写入方 | 判据 |
|---|---|---|
| `sub_catalog.rules_json`（`raw`/`rules_url`/`fetched_at`/`source`/`missing`） | `scripts/fetch_sub_rules.py` | 待补 = `rules_json IS NULL` |
| `sub_catalog.rules_json->structured` + `analyzed_raw_hash` | `scripts/merge_sub_rules.py` | 待补 = `STRUCT_PENDING_SQL`（缺 structured **或** structured 比它对应的 raw 旧，见 §2.10） |
| `rule_flags` / `rule_evidence` / `rules_analysis_source` / `rules_analyzed_at` / `analyzed_raw_hash` | `vibedollar_v2/pipeline/sub_rules.py --missing`（存量旧码归一: `--stale-codes`，§2.5-A） | **内容判据** `missing_reason()`（§2.10） |
| `rules_fetched_at` | **枚举器** `scripts/sub_catalog.py`（同响应白拿文本字段时）+ `fetch_sub_rules` | ⚠️ **不是**"有没有拉过 rules"的判据 |

三者由**接力阶段6**（`_tools/pool_phase_supervisor.sh` 的 `rules_backfill` + 配对腿
`rules_close`）**每循环自动跟**；2026-09-18 起**由互斥锁**（`_sub_catalog_rules.lock`，§2.10）
把并发写入者挡在门外，**顺序不再需要人工纪律**（合并腿不再写 `rules_analyzed_at`）。

### 2.3 待补判据（单一真源）

```sql
-- scripts/fetch_sub_rules.py 的 PENDING_SQL；接力阶段6 与 ops_check 第 14d 段都读它
WHERE rules_json IS NULL
```

- **阴性缓存不在此列**：归档确认无规则的行写成 `rules_json = {"raw":[],"missing":true}`，
  `rules_json` **不是 NULL** → 不会被反复重拉（逆测见 `tests/test_rules_leg.py` 的 D3）。
- **不能用 `rules_fetched_at`**：实测全表 158,008 行 100% 有值（枚举器写的），拿它判 pending
  会一行都选不出来。
- ⚠️ 走 `PgConn`（psycopg2 桥）的查询里**不能写 `jsonb ? 'structured'`** ——
  `vibedollar_v2/pipeline/db.py:178` 会把字符串外的 `?` 换成 `%s` → 语法错；用
  `jsonb_exists(rules_json, 'structured')`（函数形式，语义相同）。

---

### 2.4 canonical 闭集 + det→canonical 改码表（**冻结** —— 2026-09-18 owner 批准）

> 背景（业务机实测）：`structured.unmapped` 是**对象数组** `[{"det": <确定性猜测>,
> "short_name": <社区原文标题>}, …]`，实测 **122,683 条 / 38,187 行**，而 `det` 只有
> **17 个取值**（`short_name` 有 69,690 种自由文本）。**长尾的根因就是把自由文本变成 code**。
> 本节的闭集 + 改码表把这条长尾收敛到 0；`short_name` 从此只作**证据文本**。

两条**结构规则**（比表本身更重要，实现里写死）：

1. **`short_name` 永远只是证据文本，不做 code** —— 它落 `evidence` 字段（原文另存 `raw`，
   供人看/检索）。任何"把 short_name 映射成 code"的做法都是长尾的再生。
2. **LLM 复核是闭集** —— `scripts/llm_review_sub_rules.py` 的 prompt **只允许**从下面的
   `canonical_enum` 里选 code；越界一律置空 + **计数**（转 `proposed_code` 提案池，
   不写脏 code）。实测 65% 不一致（5,700/8,490）的一大部分就是"白名单比 canonical 宽"造成的。

<!-- RULES-CANONICAL-START -->
```json
{
 "canonical_enum": {
  "bans": ["no_selfpromo", "no_links", "no_short_links", "no_low_effort", "no_reposts",
           "no_dm", "no_soliciting", "no_service_offers", "no_fundraising",
           "no_hate_speech", "no_harassment", "no_trolling", "no_personal_attacks",
           "no_misinformation", "no_ai_generated_content", "no_automated_engagement"],
  "topic_bans": ["no_nsfw", "no_piracy", "politics", "no_crime", "no_medical"],
  "process": ["title_format_required", "flair_required", "megathread_required",
              "approval_required", "spoiler_tag_required", "comment_format_required"],
  "notes": ["be_civil", "sitewide", "moderator_discretion", "read_the_faq", "scope"],
  "gates": ["gate_account_age", "gate_karma"],
  "content_form": ["content_type_restricted"]
 },
 "aliases": {"no_nsfw_content": "no_nsfw", "title_format": "title_format_required",
             "behaviour_soft": "be_civil", "reddit_wide": "sitewide",
             "no_politics": "politics", "no_selling": "no_soliciting",
             "nsfw_18": "no_nsfw", "megathread": "megathread_required",
             "points_to_wiki": "read_the_faq", "survey_banned": "no_soliciting",
             "no_doxxing": "sitewide", "no_doxing": "sitewide",
             "no_personal_information": "sitewide", "no_personal_info": "sitewide",
             "no_pii": "sitewide", "no_pii_sharing": "sitewide",
             "no_phi_sharing": "sitewide", "no_private_info": "sitewide",
             "no_ai_content": "no_ai_generated_content",
             "ai_generated": "no_ai_generated_content",
             "ai_generated_content": "no_ai_generated_content",
             "chatgpt_banned": "no_ai_generated_content",
             "no_chatgpt": "no_ai_generated_content",
             "no_llm_content": "no_ai_generated_content",
             "llm_content": "no_ai_generated_content",
             "no_ai_posts": "no_ai_generated_content",
             "no_ai_slop": "no_ai_generated_content",
             "no_ai_art": "no_ai_generated_content",
             "no_ai_artwork": "no_ai_generated_content",
             "no_ai_generated_art": "no_ai_generated_content",
             "no_ai_images": "no_ai_generated_content",
             "no_ai_generated_images": "no_ai_generated_content",
             "no_nonconsensual_ai_content": "no_ai_generated_content",
             "no_bots": "no_automated_engagement",
             "no_automation": "no_automated_engagement",
             "automated_engagement": "no_automated_engagement",
             "bot_accounts": "no_automated_engagement",
             "no_bot_accounts": "no_automated_engagement",
             "no_bot_posts": "no_automated_engagement",
             "no_bots_ai_ban_evasion": "no_automated_engagement",
             "no_spambots": "no_automated_engagement",
             "no_karma_bots": "no_automated_engagement",
             "no_automated_appraisals": "no_automated_engagement"},
 "proposal_canon": [],
 "det_canonical": {
  "no_selfpromo": ["bans", "no_selfpromo"],        "behaviour_soft": ["notes", "be_civil"],
  "no_links": ["bans", "no_links"],                "no_nsfw_content": ["topic_bans", "no_nsfw"],
  "no_low_effort": ["bans", "no_low_effort"],      "title_format": ["process", "title_format_required"],
  "no_reposts": ["bans", "no_reposts"],            "flair_required": ["process", "flair_required"],
  "no_politics": ["topic_bans", "politics"],       "reddit_wide": ["notes", "sitewide"],
  "no_selling": ["bans", "no_soliciting"],         "no_soliciting": ["bans", "no_soliciting"],
  "no_service_offers": ["bans", "no_soliciting"],  "megathread_required": ["process", "megathread_required"],
  "approval_required": ["process", "approval_required"],  "no_dm": ["bans", "no_dm"],
  "no_piracy": ["topic_bans", "no_piracy"],        "scope": ["scope", "scope"]
 }
}
```
<!-- RULES-CANONICAL-END -->

**五个落点决策**（都不是"随便选的"，各有实测依据；改这里必须同时改代码 + 本块 + 测试）：

| 决策 | 落法 | 依据 |
|---|---|---|
| `no_politics` 4,331 条 | **不是 code** → 写进 `structured.topic_bans`，`code = "politics"`（话题**值**本身） | 话题禁区不是行为禁令；`politics` 是话题名，不是"no_"式禁令 |
| `reddit_wide` 4,322 条 | **不是 sub 规则**（Reddit 全站）→ `notes` 里的 `sitewide` 标，**不进 code、不进 topic_bans** | §3.6「非本版特有，无增量信息」；但要留痕可数，所以进"记录但不产判定"的 notes |
| `no_selling` + `no_soliciting` + `no_service_offers`（det 侧 6,995 条） | **3 合 1 → `no_soliciting`** | 三个 det 的原文在 Reddit 版规里同族（求/卖/揽活） |
| `scope`（第 18 个 det，实测 **15,596 条 / 14,306 个 sub**） | **2026-09-18 任务B owner 决定落**：`("scope","scope")` → `structured.scope = {"text": <规则标题原文, 落库截到 200 字>}` | 落 `scope.text` 会给 1.4 万个 sub 新填话题范围、改变活消费方 `outreach_advice` 的任务书 —— **本轮已实测该 diff**（§2.5：单行 ≤200 字，不撑爆） |
| `nsfw_18` / `megathread` / `points_to_wiki` / `survey_banned`（`sub_rules.FLAG_PATTERNS` 的老名） | **同一张 alias 表** → `no_nsfw` / `megathread_required` / `read_the_faq` / `no_soliciting` | 2026-09-18 任务A：`rule_flags`/`rule_evidence` 必须与 `structured` 同码。前两条纯改名；后两条是**就近落点**（`read_the_faq`=指向规则页、`no_soliciting`=征集问卷，都不产判定），见 §2.5 |

**2026-09-18 任务B（第二轮）追加的两个决策**（改这里必须同时改代码 + 本块 + 测试）：

| 决策 | 落法 | 依据 |
|---|---|---|
| `content_type_restricted`（按 §2.7 门槛立起来的码之一） | ~~`process` 组~~ → **2026-09-18 任务C 改判：`content_form` 组**（见下），`applies_to=post`；证据门 `sub_rules_map.ctr_evidence_ok()` | 它约束的是"**帖子可以是什么形式**"（只允许静态图 / 禁视频 / 禁截图）。09-14 撤过（618 条里 45% 拿不出原文约束词），本轮**配证据门**复立：证据里没有 `static/image/video/gif/screenshot/album/compilation/link post/text post/media` 之类形式词 → 不落码、留 `proposed` |
| `no_doxxing` / `no_doxing` / `no_personal_(in)formation` / `no_pii(_sharing)` / `no_phi_sharing` / `no_private_info` | **真别名 → `sitewide`**（notes 组，不产判定） | 闭集里**已有等价概念**：`PHRASE_MAP` 的 `dox|personal information|privacy` 本来就落 `notes.reddit_wide` → `DET_CANONICAL` 归一到 `sitewide`（Reddit **全站**规则）。所以这族不是新概念，是同一个落点的多种拼法 |
| `no_ai_content` → `no_ai_generated_content`；`no_bots` → `no_automated_engagement` | **2026-09-18 任务B 当时仅收敛提案名；任务C owner 拍板 → 已立码**（见下） | 任务B 的依据是"闭集里没有等价概念 + 规模够不到门槛"；任务C owner 判定这两族是**真实语义**，不值得等规模涨上来 → 立码（越过门槛的记录见 §2.7） |

**2026-09-18 任务C（第三轮）追加的三个决策**（改这里必须同时改代码 + 本块 + 测试）：

| 决策 | 落法 | 依据 |
|---|---|---|
| `content_type_restricted` **独立成 `content_form` 组** | 组名收敛到**一处常量** `sub_rules_map.CTR_GROUP = "content_form"`（**一行翻转**：改回 `"process"` 即回退）；`structured` 新增 `content_form` 键 | `process` 是**发帖流程/格式**要求（`title_format_required` / `flair_required` / `megathread_required` / `approval_required`），ctr 是**内容形式**限制（static / image / video / album / link post）—— 两者都发生在发帖这一刻，但回答"**走什么流程**" vs "**可以是什么形态**"两个不同问题。混组的代价：任何**按组渲染**的消费方会把两类读成同一类提示。**实测**：现行消费方 `outreach_advice.rules_view` 是**按 code 白名单**取的（不按组），所以本次迁移的 prompt diff = **0**（§2.9 有原始 diff） |
| 新增 `no_ai_generated_content`（AI 内容族） | **`bans` 组**；15 个拼法**全部做 alias**（`no_ai_content` / `ai_generated` / `chatgpt_banned` / `no_llm_content` / `no_ai_art` …）；证据门 `sub_rules_map.ai_evidence_ok()` | 原文全是 `No AI content` / `No ChatGPT posts` 这类**禁令**（禁某类**内容**）；不是话题禁区（AI 不是"话题"，是**来源/作者属性**）、不是流程要求、也不是内容形式限制（content_form 限的是**形态**，AI 禁的是**来源**）。规模实测 81 条/81 sub，过证据门 78 |
| 新增 `no_automated_engagement`（自动化族） | **`bans` 组**；10 个拼法**全部做 alias**（`no_bots` / `no_automation` / `bot_accounts` / `no_karma_bots` …）；证据门 `sub_rules_map.automation_evidence_ok()` | 原文全是 `No bots` / `No automated tools` 这类**行为禁令**（禁机器参与这一**行为**）。规模实测 24 条/24 sub，过证据门 24 —— **未达 §2.7 的 ≥50 条门槛，是 owner 明确越过的**（§2.7 有记录） |
| 证据门从"只判 ctr"扩成**门表** `sub_rules_map.EVIDENCE_GATES` | 受门三码（ctr / AI / 自动化）**同一张表**；`llm_review`（复核时拦）与 `merge`（提案升格时拦）都遍历它 | 拿不出证据词 ⇒ **不落码、留在 `structured.proposed`**（旧行为是只计数、并把它从池里丢掉 —— 那样"某 sub 想要某码但原文拿不出证据"就**看不见**了）。据此 `structured.proposed` 现在**允许出现受门码的名字**，但**只允许是这三个**（§2.9 有反查 SQL） |

**保留 `no_service_offers` 为合法 canonical code**（**不**做进 `no_soliciting`）：
活消费方 `outreach_advice.RULE_SERVICE_OFFERS` 依赖它（"禁提供服务要约"直接约束我们的
outreach 写法，§3.1 称其"小众但真实"）；并进 `no_soliciting` 会让那条提示对**几千个** sub
误触发 —— 语义不同，不能合。它的 **det** 仍按上表并进 `no_soliciting`（det 侧本来就没落过）。

**`rule_flags` / `rule_evidence` 也用同一张 alias 表（2026-09-18 任务A）**：
`vibedollar_v2/pipeline/sub_rules.py` 的检测器表 `FLAG_PATTERNS` 用的是**老名**，
落库前一律过 `sub_rules_map.canon_code()`（**不另写映射**）；`analyze()` 的返回值仍是检测器名
（`--stats` 的实测基线用的就是这套名字）。存量行由 `sub_rules.py --stale-codes` 反查
（判据 = `FLAG_PATTERNS` 里 `canon_code(c) != c` 的那些，**从闭集反推、不另写名单**）
重跑同一支 `analyze` 写回 —— **不是手工 UPDATE**。

**守卫（fail-closed，写在 `tests/test_rules_leg.py`）**：
① 本块 `canonical_enum`/`aliases` ↔ `sub_rules_map` 常量逐字比对；
② 本块 `det_canonical` ↔ `merge_sub_rules.DET_CANONICAL`（唯一真源）逐字比对；
③ **穷举**：`{c for _,_,c,_ in sub_rules_map.PHRASE_MAP}` 必须与 `DET_CANONICAL` 的键**完全相等**
   —— 新加一个 det 而不登记 = **测试红**（逼人来归类，而不是静默长尾）；
④ 动态真跑 `merge_sub_rules.build_structured()`：假行验证 5 类落点 + `unmapped` 空；
⑤ **A**：`sub_rules.FLAG_PATTERNS` 每个检测器名都必须 `canon_code()` 到闭集内（穷举，
   新加检测器不登记 alias = 测试红）+ 真跑 `canon_flags`/`canon_evidence` +
   **消费方源码里不得再出现旧码字面量** + `RULE_SERVICE_OFFERS` 语义不变；
⑥ **B**：`scope` 落点（真跑 `build_structured`，`scope.text` = 规则标题原文）+ 形状
   （`scope` 仍是 `{"text": ...}` 单键，**没有新增 structured 键**）+ **超长截断** ≤ `SCOPE_TEXT_MAX`。
⑦ **任务A/B 第二轮**（C8-C13）：`NON_CODE_TOKENS` 与闭集**互斥** + prompt 禁止清单现拼自它 +
   `content_type_restricted` 复立与**证据门**（正向/逆向都真跑 `build_structured`）+ 提案名
   收敛与升格（真跑）+ 立码门槛块 ↔ 常量 ↔ `new_code_threshold_ok()` 边界 + `--proposed` 入口存在。
⑧ **任务C 第三轮**（C14-C18）：形状全链同步（`content_form` 在 `STRUCTURED_KEYS` + 本块 + §2.1 块）
   + **一行开关** `CTR_GROUP`（基表里没有 ctr、组装式只有一处）+ **空组不渲染**（真跑 `group_lines`，
   置空后整行消失）+ 两族立码（每个拼法 `canon_code` 到**同一个** canonical）+ 证据门正/逆 +
   **受门码拦下后留 `proposed`**（真跑）+ **未知组 fail-closed**（真跑，抛 `AssertionError`）+
   别名表无悬空 target。

---

### 2.5 任务A/B 落地实测（2026-09-18）—— `rule_flags` 归一 + `scope` 落库

#### A. `rule_flags` / `rule_evidence` 归一到 canonical（**同一张 alias 表**）

| 口径（业务机实测） | 改前 | 改后 |
|---|---|---|
| `rule_flags` 非空行 | 21,829 | 21,590 |
| 旧名 token 残留（`points_to_wiki` 19,680 + `nsfw_18` 862 + `megathread` 337 + `no_selling` 73 + `survey_banned` 18） | 20,970 | **0** |
| `read_the_faq` / `no_nsfw` / `megathread_required` / `no_soliciting` | 0 / 0 / 0 / 0 | 19,386 / 874 / 356 / 92 |

- 落库走**脚本自己的写入路径**：`python -m vibedollar_v2.pipeline.sub_rules --stale-codes`
  （选中 20,316 行 / 7.3s / `canon_off_enum=0`）。判据由 `legacy_codes()` 从闭集反推，
  **没有手工 UPDATE**。
- 残留反查口径 = **token 相等**（`unnest(string_to_array(rule_flags,','))` ∪
  `jsonb_object_keys(rule_evidence)` 里等于旧名）→ **0 行**。
  为什么不用 `LIKE '%megathread%'`：canonical 的 `megathread_required` **含**该子串
  （字面包含口径会数出 363 行，全是新名）。
- 行数 21,829 → 21,590：其中 277 行的文本自上次分析后已变，重跑 `analyze()` 属**重新推导**
  （这正是 `--missing` 腿存在的理由），不是丢数据。
- **消费方清单**（全仓扫过；旧名在 `vibedollar_v2/**` + `scripts/**` 里 0 命中）：
  · 判定链：`vibedollar_v2/pipeline/outreach_advice.py`（`rules_view()` 读 `structured`；
    `RULE_SERVICE_OFFERS` 比 `no_service_offers`）、`site/js/app.js:2868`（同款比较）、
    `vibedollar_v2/mcp_server.py`（`vibe_outreach_advice` 的返回契约文档）。
  · 生产方：`scripts/merge_sub_rules.py`（写 `structured`）、`scripts/llm_review_sub_rules.py`（闭集）。
  · 无关读取：`scripts/ops/ops_check.py` / `inspect.py` 只数 `jsonb_exists(rules_json,'structured')`。
  · `vibedollar_v2/v3_scheduler.py`、`vibedollar_v2/pipeline/post_store.py`（只有列定义）**0 命中**。
  · 非生产诊断（`_tools/`，未纳 git）：`run_analyzer_sample.sh` 只按计数与 `no_selfpromo`（canonical）
    比较；`rules_fullscan.sh` / `rules_bands_scan.sh` 只计数；`test_sub_rules.py` 用 `analyze()` 的
    **检测器名**（本轮没改检测器名，故仍绿）。
  · **结论**：`rule_flags` / `rule_evidence` 在判定链上**没有任何读取方**（判定只吃
    `rules_json.structured`）—— 归一消除的是"同一个概念两套名字"这个隐患。守卫 A5 把
    "消费方不得出现旧名字面量"变成静态不变量。
- `RULE_SERVICE_OFFERS` 语义**未变**：`canon_code("no_service_offers") == "no_service_offers"`，
  生产路径冒烟（`read_sub_rules` 真读库）r/DigitalArt、r/podcasts 命中数 **20**，
  `draft_prompt` 里仍出「- **禁提供服务要约**: …」；全链路 `advise()` 真跑一条 `delivered_log`
  返回 `ok=True` / 2,150 字任务书。

#### B. `scope` 落进 `structured.scope`（第 18 个 det）

| 口径（业务机实测） | 改前 | 改后 |
|---|---|---|
| `structured.scope` 非空行 | 498 | **14,459**（本轮新增 13,961） |
| `scope.text` 长度 | — | min 1 / avg 33.0 / **max 200**（5 行被截断） |

- 落库：`python -m scripts.merge_sub_rules --scope` —— 选中 157,808 行 / **写入 13,961** /
  跳过无变化 143,847 / 129s。**没有新增 structured 键**（`STRUCTURED_KEYS` 不变，形状仍是
  `{"text": <规则标题原文>}`）。
- 抽样 3 条 `scope.text`：
  · `r/GalaxyFold` = `Posts should be related to the Galaxy Fold line of devices, or related subject matter e.g. Fold tech`
  · `r/MinionMasters` = `Consider keeping it private`
  · `r/StuckOnEscalators` = `1)`
- **消费方 prompt 前/后 diff**（用**生产同一支** `outreach_advice.rules_view` + `draft_prompt`
  真跑 `r/GalaxyFold`，原始 unified diff）：

```diff
@@ -13,0 +14 @@
+- 话题范围: Posts should be related to the Galaxy Fold line of devices, or related subject matter e.g. Fold tech
@@ -15 +15,0 @@
-- 归档里没有命中我们接的这 4 类规则 —— **这只是「没命中」, 不等于「没有限制」**, 按保守写
```

  任务书总长 1,930 → 1,985 字（**+55**）；另两个样例是 **−18 / −43** 字（「没命中」那行被
  「话题范围」替换）。**结论：撑不爆** —— 三级截断 `SCOPE_TEXT_MAX 200`（写库）≤
  `DRAFT_RULE_EXCERPT 300`（`rules_view`）→ 提示词层再截 200；200 字的极端样例任务书仍 <2.3k 字
  （r/bangalore 2,134 / r/playstation 2,291）。
- ⚠️ **已知语义限制（本轮未修，需要 owner 决策）**：`det=scope` 出自
  `sub_rules_map.PHRASE_MAP` 的**短语级**匹配，短标题（`Personal Attacks` 38 个、`Rule 1` 14 个、
  `Rules` 12 个…）是**描述命中**才判成 scope，而落库用的是 `short_name` 原文（证据纪律：必须是
  原文子串）→ 实测 **1,597 / 14,459（11%）** 的 `scope.text` 不在"话题范围"语域，其中 18 条
  短于 5 字。两个可选收紧（都属**新决策**，本轮没做）：① 只在 `short_name` 自身命中 scope 短语
  时才落；② 交 `llm_review_sub_rules` 复核后再落。
- 消费方影响面：**只有 agent 任务书**（`outreach_advice`）。前端卡片（`site/js/app.js` 的规则卡）
  只渲染 selfpromo 三态 / gates / gates_stated / `no_service_offers` / enforcement，**不渲染 scope**
  （`site/js/**` 里 `r.scope` 0 命中）→ 界面上不会因为本轮多出 1.4 万条 scope 而变化。

### 2.6 scope 复核闸门（**fail-closed** —— 2026-09-18 任务A2 owner 选方案②）

§2.5 那条"已知语义限制"（1,597 / 14,459 = 11% 的 `scope.text` 不在话题范围语域）已按
**方案②** 修掉：`scope.text` **必须经 LLM 复核判 `keep` 才落**。

- 复核入口：`scripts/llm_review_sub_rules.py --scope-review`（判据 = **标题文本本身**
  是不是话题范围陈述；只看标题，因为落库的 `scope` 只存标题原文，消费方看不到说明）。
  结果表 `sub_scope_llm`（PK = `sub` + `scope_text`，与落点一一对应），带
  `verdict` / `reason` / `confidence` / `prompt_version` / `run_id` / token 数。
- 闸门（`scripts/merge_sub_rules.py` 的 `build_structured`，**fail-closed**）：
  · `keep` → 落；`drop` → **不落**；**未复核 / verdict 越界 → 不落**。
  · 已落但被判 `drop` 的旧值会被 **`--scope` 清掉** —— 判据从"新值有没有"改成
    "**新旧值是否相同**"（相同才跳过），否则旧的脏值永远留在库里。
  · 候选枚举与落点**同源**：`merge_sub_rules.scope_candidate()` 与 `build_structured`
    共用 `resolve_rule()` —— 复核的文本逐字等于会落的值（不是两份判据）。
- 代价（可见即可接受）：新 sub 要等一次复核跑完才有 `scope`；复核会**花钱**（见下块口径，
  每次运行都打印调用次数 / 输入输出 token / 估算花费）。

<!-- RULES-SCOPE-REVIEW-START -->
```json
{
  "table": "sub_scope_llm",
  "verdicts": ["keep", "drop"],
  "prompt_version": "20260918-scope1",
  "gate": "fail-closed",
  "candidate_source": "merge_sub_rules.scope_candidate"
}
```
<!-- RULES-SCOPE-REVIEW-END -->

实测（2026-09-18 业务机，全量复跑，**原始输出**）：

- 候选 `scope.text`（与 merge 同源枚举）**14,921**；复核判 `keep` **13,501** /
  `drop` **1,609**（10.7%）/ `verdict` 越界 **0**。复核表 **15,110** 行。
- `merge_sub_rules --scope`（**脚本自己的写入路径**，无手工 UPDATE）：选中 158,306 行 →
  **实写 2,193 行**（其余 156,113 行新旧值相同被跳过）；结果 **14,459 → 13,337**（净 −1,122）。
  差额交代：候选里有 **462 个 sub 是复跑后才产生的**（LLM 复核把候选文本改成了 evidence），
  它们此前根本没落过 scope —— 所以"drop 1,584"不等于"净减 1,584"。
- **SQL 反查 3 条全 0**（脏值 0 残留的证据）：① `scope` 非空但复核表无 `keep` 判定 = **0**；
  ② 判 `drop` 却仍在库 = **0**；③ 原问题样例 `Personal Attacks` / `Rule 1` / `Rules` /
  `2.` / `USO` 在库 = **0**。
- 判定抽样（各 5 条，含理由）：keep —— `r/Erie`"Posts must be related to the city of Erie…" /
  `r/CanSkincare`"COMMENTS MUST BE ABOUT SKINCARE" / `r/ar15`"this is a sub about AR15s"；
  drop —— `r/TrueReddit`"Submission Statements Are REQUIRED"（发帖格式要求）/
  `r/gurgaon`"Rule 5: Use relevant user/post flairs"（flair 要求）/
  `r/Marenmorris`"Rule #1: Content"（编号 + 泛词）。原问题样例的判定全是 `drop`。
- 花费（DeepSeek 官方价页 `deepseek-flash`，**峰时**；API 回 `model=deepseek-flash`）：
  scope 复核 **15,110 次调用 / 输入 7.84M（缓存命中 4.59M）/ 输出 0.385M → ≈ $1.46**（谷时 ≈ $0.73）；
  code 复核复跑 **8,424 次 / 输入 8.16M（缓存命中 6.51M）/ 输出 0.533M → ≈ $1.17**（谷时 ≈ $0.59）。
- 巡检可见（`scripts/ops/ops_check.py` → `OUT["rules_leg"]`）：`scope_placed` /
  `scope_reviewed` / `scope_keep` / `scope_drop` / **`scope_dirty`**（落了但复核表里没有
  `keep` 判定 = 脏值残留，> 0 → 🟡）。表不存在时这三个数是 `None`（**不是 0**）——
  0 会被读成"复核过但全是 drop"。清理**前**实测 `scope_dirty=14,190` → 🟡；
  清理**后** `scope_dirty=0` → 不报。

---

### 2.7 立新码门槛（**可判伪**）—— 立起来的三个码 + **owner 越过门槛的记录**

> 背景（2026-09-18 任务B）：闭集复跑暴露 90 种提案，但"高频"不等于"该立码"。
> 09-14 的教训是 `content_type_restricted` 一上线就成了新垃圾箱（618 条，45% 拿不出
> 原文约束词）。所以先定**门槛**，再用门槛筛 —— 而不是看到高频就立。

**门槛（三条同时满足才立新 canonical code）**：

1. **闭集里没有等价概念** —— 能 alias 进现有 code 的都不算新概念（`no_doxxing`
   一族 → `sitewide` 就是"有等价概念"的例子，因此不立码）；
2. **规模**：规范化提案名（`sub_rules_map.canon_proposal`）在**全量** `sub_rule_llm` 上
   **命中 ≥ 50 条规则** 且覆盖 **≥ 20 个不同 sub**；
3. **owner 批准** —— 达到门槛只进评审队列，**不等于自动立码**（沿用 owner 的
   "≥5 命中才提升为正式字段"精神）。达不到门槛的落 `structured.proposed` 并**计数**
   （不静默丢弃、也不假装它是 code）。

⚠️ **owner 可越过门槛（2026-09-18 任务C 首次行使，必须留痕）**：门槛的作用是"别看到高频就立"，
**不是**给 owner 上的枷锁 —— owner 明确判定某语义真实、不值得等规模涨到门槛时**可以越过**。
越过必须**写清是越过**（不许事后把数字凑成达标）。本轮就是越过的：

- `no_ai_generated_content`：实测 **81 条 / 81 sub**（过证据门 **78**）—— 在**本轮**复核表口径下
  **数值上已过** 50/20 门槛（§2.7 当初的 39/39 是任务B 的 n=8,424 口径；此后复核表涨到 13,630 行，
  该族命中随之涨到 81）。**如实记录**：这一条不是"凑数过关"，也不是本次越过的主要对象。
- `no_automated_engagement`：实测 **24 条 / 24 sub**（过证据门 24）—— **只过 sub 门槛（24 ≥ 20），
  **不过条数门槛（24 < 50）**。这是本轮**真正被越过**的那一条。
- **越过理由（owner 原话口径）**：owner 判定 AI 内容 / 自动化两族是**真实语义**
  （不是长尾噪声：前者禁"AI 生成内容"，后者禁"机器参与"，在 Reddit 版规里各有独立表述与独立后果），
  **不值得等规模涨上来** —— 早晚要立，而"暂不立码"的代价是这两族只能躺在提案池里、消费方拿不到码。

数字怎么来的（**可判伪**）：任务B 时的提案分布（收敛后）
**167 → 39 → 14 → 11 → 11 → 9 → 8 → 5 → 4 …**，在 39 之后断崖；门槛 50 当时落在断崖里，
它**能且只能**放进 `content_type_restricted`（167 条 / 152 sub）。任务C 起上述三条均**立码**
（其中 `no_automated_engagement` 系 owner 越过，见上）。

<!-- RULES-NEW-CODE-THRESHOLD-START -->
```json
{
  "min_hits": 50,
  "min_subs": 20,
  "new_codes_this_round": ["content_type_restricted", "no_ai_generated_content",
                           "no_automated_engagement"],
  "owner_override": {
    "codes": ["no_ai_generated_content", "no_automated_engagement"],
    "round": "2026-09-18 任务C",
    "measured_raw": {"no_ai_generated_content": [81, 81],
                     "no_automated_engagement": [24, 24]},
    "measured_after_evidence_gate": {"no_ai_generated_content": [78, 78],
                                     "no_automated_engagement": [24, 24]},
    "threshold_met": {"no_ai_generated_content": true,
                      "no_automated_engagement": false},
    "met_but_overridden_anyway": ["no_ai_generated_content"],
    "only_actually_overridden": ["no_automated_engagement"],
    "reason": "owner 判定两族是真实语义, 不值得等规模涨到门槛; 自动化族 24<50 属明确越过"
  },
  "not_promoted_this_round": {}
}
```
<!-- RULES-NEW-CODE-THRESHOLD-END -->

守卫：`tests/test_rules_leg.py` 把 `min_hits`/`min_subs` 与
`sub_rules_map.NEW_CODE_MIN_HITS` / `NEW_CODE_MIN_SUBS` 逐字比对，并真跑
`new_code_threshold_ok()` 的边界（50/20 通过、49 或 19 不通过）；
C12 另比对 `new_codes_this_round` 与 `owner_override`（越过记录必须留在机器可读块里）。

### 2.8 任务A/B 第二轮实测（2026-09-18）—— prompt 补最后一道锁 + 提案收敛

#### A. prompt 补锁：off_enum `37 → 0`（**同 population n=8,424，逐字锁定 key**）

| 口径 | 改前（prompt 20260918） | 改后（prompt 20260918c） |
|---|---|---|
| `off_enum`（闭集外 code，解析层拦下） | **37**（组名/字段名 25 + 自造码 12） | **0** |
| 与确定性映射不一致（canonical 口径） | 5,163（**61.3%**） | 4,254（**50.5%**） |
| 新 code 提案（`proposed_code`） | 321 行 / 90 种 | 1,548 行 / 1,003 种 |
| `content_type_restricted` | 113 提案 / **0 落码**（不在闭集） | 151 提案 / **255 落码** |

- 三版实测（同一支脚本，只改 `PROMPT` + `PROMPT_VERSION`）：b 版（20260918b）37 → **5**；
  c 版（20260918c）→ **0**。**原因在 prompt，不在解析**：解析层 100% 拦下，越界分类
  （`group` / `invented`）落在 `sub_rule_llm.off_enum_kind`，可 SQL 反查。
- b 版残留 5 条样例（定位到两类 prompt 缺口）：
  · `r/CommunityManager` "No Web3-related Posts." / `r/eu4` "Rule 8: Temporarily banned topics" /
    `r/crochet` "Stale Topics…" / `r/PixelArt` "No NFT related posts" → 都填了**组名** `topic_bans`
    （闭集里没有 crypto/Web3/临时话题这类**具体**话题码）；
  · `r/BreakUps` "Outside links will be reviewed before posted." → 填了 **enforcement 值** `mod_review`。
- c 版据此加：**输出前自检**（code 必须逐字等于清单成员或空串）、**话题禁令无具体码必须留空**、
  **不许把 enforcement/policy 值当 code**；并把 enforcement/policy 字面量登记进
  `sub_rules_map.NON_CODE_TOKENS`（prompt 禁止清单与解析分类**同一张表**）。
- 花费（DeepSeek 官方价**峰时**；API 回 `model=deepseek-flash`）：
  · b 版 8,422 次调用 / 输入 10.38M（缓存命中 8.69M）/ 输出 0.524M → **$1.1862**（谷时 $0.5931）；
  · c 版 8,417 次 / 输入 12.66M（命中 10.97M）/ 输出 0.529M → **$1.2074**（谷时 $0.6037）。
- ⚠️ 两次 c 版覆盖交代：`--keys-file` 用 **TSV** 导出 population 时，17 行 `short_name` 含换行
  → 7 个 key 被拆断，c 版**静默少跑 7 条**（这 7 条 b 版已跑，`off_enum` 同为 0）。已给
  `--keys-file` 加 **JSONL** 支持并把这个坑写进代码注释（守卫 C13d）。
- ⚠️ **表级残留 1 条**（**不在**本任务 population 内，另一批 5,205 条 = prompt 20260918 的 `--all`
  尾巴）：改前 off_enum **114** → c 版复跑后 **1**（`r/MicrobrandWatches` "Authenticity matters:
  No replicas/counterfeits/fakes" → 自造码 `no_replicas`，`off_enum_kind=invented`）。它不是解析漏拦，
  而是模型自造新语义 → 按纪律去提案池。**全表 off_enum 151 → 1**。

#### B. 立码 + 别名收敛实测（落库全走脚本自有入口，**无手工 UPDATE**）

| 口径 | 改前 | 改后 |
|---|---|---|
| `content_type_restricted` 落码（`process` 组） | 0（不在闭集） | **386 条规则** |
| `structured.proposed` 非空行 | 421 | 534 |
| proposed 里**未收敛的同义拼法** | 存在（`no_doxxing` / `no_personal_info` / `no_ai_content` / `no_bots` …） | **0** |
| proposed 里混进的闭集 code | `scope` 42 等 | **0** |
| `structured` 里闭集外 code / notes | 0 | **0** |
| `unmapped` 非空行 | 0 | **0** |
| `scope.text` 非空 | 13,337 | 13,189 |
| scope 脏值残留（落了 scope 但复核表无 `keep`） | 0 | **0** |

- 入口：`merge_sub_rules --subs-file / --proposed / --unmapped`（本轮新增前两个）+
  `llm_review_sub_rules --scope-review`。**反查 0 残留** = 闭集外 code 0 / notes 0 /
  未收敛同义拼法 0 / 混进池的 code 0 / `unmapped` 行 0 / scope 脏值 0。
- 提案升格（merge 输出）：`proposal_promoted` **59 条规则**（`--subs-file` 2201 sub 口径）；
  `proposal_absorbed` 70；**证据门拦下（不进池）104**（`ctr_evidence_ok` 与 `llm_review` 同一支）。
- `scope.text` **−148** 的交代（**不是回归**）：LLM 复跑改了 evidence → 172 个候选**文本是新的**
  （未复核），按 fail-closed 当时不落；本轮补跑 `--scope-review --all`（172 次 / keep 149 /
  drop 23 / **$0.0163**）后仍少 148 —— 差额来自"新候选判 drop / 该 sub 已不再有 scope 候选"
  的 fail-closed 清值（同 §2.6 口径）。复核表 15,282 行（keep 13,650 / drop 1,632）。
- AI 内容 / 自动化两族**没有立码**（闭集无等价概念且规模 39/39、14/14 够不到 §2.7 门槛），
  只收敛提案名 —— **是否立码留给 owner**。
- 花费合计：1.1862 + 1.2074 + 0.7272（另一批清理）+ 0.0163（scope 复核） = **$3.1371**（谷时 $1.5685）。
  其中只有前两次在任务A 的报价范围内；第三次（5,205 批清理）是为"全表 off_enum 归 0"追加的，
  **事先未单独报价**，在此交代。

---

## 2. `rules_json` 结构（**设计稿（2026-09-14）** —— 实现形状见 §2.0）

```json
{
  "schema_version": 1,
  "source": "rules_api",
  "fetched_at": "2026-09-14 21:0x:xx",
  "rules_url": "https://www.reddit.com/r/<sub>/about/rules/",
  "missing": false,
  "raw": [ {"priority": 0, "short_name": "...", "description": "..."} ],

  "bans": [
    {"code": "no_selfpromo", "policy": "banned|conditional|allowed",
     "applies_to": "post|comment|both|unknown", "enforcement": "ban|remove|mod_review|unknown",
     "evidence": "No Vendor Spam on posts or comments"}
  ],
  "topic_bans": [ {"code": "no_piracy", "applies_to": "post", "evidence": "..."} ],
  "scope": {"text": "SaaS / tech companies / founders", "evidence": "..."},
  "process": [
    {"code": "flair_required", "applies_to": "post", "evidence": "remember to flair your post"},
    {"code": "approval_required", "value": ["ama","survey","poll"], "evidence": "..."}
  ],
  "gates": {
    "min_account_age_days": null, "min_karma": null,
    "min_comment_karma": null, "min_link_karma": null,
    "selfpromo_ratio_pct": null, "negative_karma_moderated": null
  },
  "notes": ["behaviour_soft: Be Civil", "reddit_wide: no doxing"],
  "by": {"no_selfpromo": "rules_api", "min_karma": "llm"},
  "disagreements": [], "unknown_codes": []
}
```

## 3. 分组字段表（实测命中数 = 1,008 个 sub 中"规则文本提到该形态"的 sub 数，**提及口径**）

### 3.1 `bans[]` —— 行为禁令（**决定我们能不能回、怎么写**）

| code | 实测 | 类型 | 要点 |
|---|---|---|---|
| `no_selfpromo` | **797** | `policy` 三态 | ⚠️ 必须三态：`banned`（禁）/ `conditional`（**允许但有条件**，如 r/SaaS）/ `allowed` / `unknown`；配 `selfpromo_ratio_pct` |
| `no_low_effort` | 661 | bool（**标注模糊**） | "low-effort/quality" 是**模糊标准、不可判定** → 记录但不产 blocker（计数被 `spam` 撑大） |
| `no_links` | 306 | bool | 与 `no_short_links` **分开**（"禁一切链接" vs "禁短链/间接链接"严格度不同，短链是规避手法） |
| `no_reposts` | 296 | bool | `applies_to=post`（回评论不适用） |
| `no_selling` | 224 | bool | **拆**：`no_selling` / `no_fundraising` / `no_soliciting`（语义不同） |
| `no_dm` | 58 | bool（**软性标注**） | 多为 "keep communication public" 的**说明**，不一定是禁令 → 三态 + evidence |
| `no_service_offers` | **11** | bool | ⚠️ **`applies_to=comment`**：禁"我给你审/测/做" —— **直接约束我们的 outreach 写法**（小众但真实） |

### 3.2 `topic_bans[]` —— 话题禁区（与行为禁令分开）

| code | 实测 | 说明 |
|---|---|---|
| `no_nsfw_content` | 252 | ⚠️ 由旧 `nsfw_18` **改名**：这是"**禁止 NSFW 内容**"；与社区属性 `community_over18`（接口 `over18`，意为"本版就是 18+"）**方向相反，必须分开** |
| `no_piracy` | 17（标题） | 高频标题发现 |
| `no_politics` | 13（标题） | 同上 |

### 3.3 `scope` —— 话题**范围**（不是禁令，独立字段）

| 字段 | 实测 | 说明 |
|---|---|---|
| `scope.text` | `topic_scope` **664** | "本版只谈 X" —— 是"允许什么"，**不能混进 bans**（混了会读成约束） |

### 3.4 `process[]` —— **发帖**流程要求（对"回评论"多不适用）

| code | 实测 | applies_to | 要点 |
|---|---|---|---|
| `title_format` | 643 | post | 太宽（"标题不能只有 X" + "必须带 tag"）→ 保留粗 bool，**细则进 evidence/conditions**，不硬塞字段 |
| `approval_required` | 379 | post | 受控枚举 `ama/survey/poll/giveaway/megathread`；⚠️ **"需审批" ≠ "禁止"**，且 `survey` 极易误命中（曾在 `research local pet sitters` 上踩过）→ 必须有 evidence |
| `flair_required` | 253 | post | ⚠️ 与接口字段 `flair_available`（`link_flair_enabled`，意为"启用了 flair 功能"）**分开** —— `enabled ≠ required`（旧 bug 同类：`restrict_posting` 恒 true 被当门槛） |
| `megathread_required` | 192 | post | **拆**：`megathread_required`（必须发到置顶帖=约束）vs `has_megathread`（本版有置顶帖=中性） |

### 3.5 `gates` —— 数值门槛（**必须拆开，理由见下表右侧**）

| 字段 | 类型 | 实测（740 条 submit_text 上的确定性正则） | 为什么不能合并 |
|---|---|---|---|
| `min_account_age_days` | int(天)\|NULL | **6** | 单位=天；交叉对象=L4 **账号年龄** |
| `min_karma` | int\|NULL | **2** | 总 karma；交叉对象=L4 **karma** |
| `min_comment_karma` | int\|NULL | — | Reddit 自己分维度（r/entrepreneur "require 10 **comment** karma"）→ 混一起会读成"总 karma 10" |
| `min_link_karma` | int\|NULL | — | 同上 |
| `selfpromo_ratio_pct` | int(1–50)\|NULL | **2** | r/3dprinting "Less than 10% Self Promotion" |
| `negative_karma_moderated` | bool\|NULL | — | **不是门槛而是审核策略**（r/weddingplanning "negative karma are held for mod approval"）—— 曾被我从 `min_karma` 里剔除，现在有正当位置 |

> **合并的代价（owner 提问的原点）**：合成一个 `account_age_karma` bool 后，连"门槛是多少"都答不出，
> 更**无法与 L4 账号信息交叉出 blocker**（"你的账号够不够格"这个最有价值的判定就没了）。

> **⚠️ 2026-09-19 实测（DQ1）**：`min_link_karma` / `min_comment_karma` /
> `negative_karma_moderated` 三个字段在 **158,676 行里 0 行有值**（全 NULL）——
> 数据源（Reddit 规则数组 + submit_text 确定性抽取）**抽不到分维度 karma 的数值**，
> 设计上保留这三列只是为了形状稳定。因此：
> ① **不把它们当数值门槛宣传**（任务书/卡片都不列）；
> ② 但**必须显式标「不可得」**——留白会被读成"该社区没有这项要求"。
> 唯一一份清单 = `outreach_advice.GATES_UNAVAILABLE`，响应字段 `rules.gates_unavailable`
> （+ `gates_unavailable_note`），任务书对应一行「不可得的门槛（归档抽不到数值，**不等于没有**）」。
> 对照：`min_karma` 883 行 / `min_account_age_days` 589 行有值。

> **⚠️ 2026-09-19 实测（DQ2）：`bans` 的 submit_text 兜底来源**
> 现象：`r/petsitting` 的 `rule_flags = 'no_selfpromo,read_the_faq'`（分析腿从
> `submit_text` 抽到）与 `structured.bans = []` **互相矛盾**——因为
> `rules_json.raw = []`（规则 API 对该 sub 没返回任何规则），而合并腿原先只看 `raw`。
> 但该 sub 的 `submit_text` 里确有 "Please no work/job offers, advertising your
> company…" —— 所以这是**合并腿的漏**，不是数据源没有。
> 修法（以 canonical 的 `structured` 为准，缺的**补进去**）：`build_structured` 在
> `st["bans"]` 为空时，用分析腿的 canonical flags 兜底补齐（只补已登记组的码），
> 并在既有的 `by{}` 里写 `submit_text`（**不新增顶层键**）。因为分析与 LLM 复核都
> 不在手上，`policy` / `enforcement` / `applies_to` 一律 `unknown` ——
> `policy=unknown` 的 `no_selfpromo` 在任务书里渲染成「本社区有禁自我推广规则
> （归档只给了规则本身，没判定允许/禁止的程度）—— 按保守写」。
> 消费侧同步：`rules_view.available` = 「`raw` 非空 **或** `structured` 有可判定内容」，
> 另出 `raw_available` 保留原语义（"规则 API 给过原文"）；`source` 在兜底路径下为
> `submit_text`，并带 `available_note` 说明 archived=False 但 available=True。

### 3.6 `notes[]` —— 记录但不产判定

| 内容 | 实测 | 说明 |
|---|---|---|
| `behaviour_soft`（Be Civil/Respectful/Reddiquette） | 458 | 社区氛围；**对"写一条价值回复"无约束力** |
| `reddit_wide`（doxing 等全站规则） | 195 | 非本版特有，无增量信息 |

### 3.7 每条结论的公共字段

`code` / `applies_to`(post|comment|both|unknown) / `enforcement`(ban|remove|mod_review|unknown) /
`evidence`（**原文子串**，校验失败则整条降级）/ `by`(rules_api|regex|llm) / `confidence`。

## 4. 提升列（首版收敛为 5 个）

`min_account_age_days` / `min_karma` / `selfpromo_policy`(text) / `flair_required`(bool) / `has_no_selfpromo`(bool)
—— 只提升"**能拿来做判定的**"；其余全留 JSON（避免 19 个半成品散列）。
索引：`gin (rules_json jsonb_path_ops)` + 门槛列部分索引。

## 5. 旧 19 字段 → 新结构 迁移映射（逐个交代去哪、为什么）

| 旧字段 | 新位置 | 理由 |
|---|---|---|
| `no_selfpromo` | `bans[].no_selfpromo` + **policy 三态** | 不能把"有条件允许"压成禁止 |
| `no_low_effort` | `bans[].no_low_effort`（标模糊，不产 blocker） | 模糊标准不可判定 |
| `no_links` | `bans[].no_links` + 独立 `no_short_links` | 严格度不同 |
| `no_reposts` | `bans[].no_reposts`（applies_to=post） | 回评论不适用 |
| `no_selling` | 拆 `no_selling`/`no_fundraising`/`no_soliciting` | 语义不同 |
| `no_dm` | `bans[].no_dm`（三态） | 多为软性说明 |
| `no_service_offers` | `bans[].no_service_offers`（applies_to=comment） | **约束我们写法**，独立保留 |
| `nsfw_18` | `topic_bans[].no_nsfw_content` | 与 `community_over18` 方向相反，必须改名分开 |
| `no_piracy`/`no_politics`/`spoilers` | `topic_bans[]` | 话题禁区，非行为禁令 |
| `topic_scope` | `scope.text`（**移出 bans**） | 是"允许什么"，不是约束 |
| `title_format` | `process[].title_format`（粗）+ 细则进 evidence | 粒度太杂 |
| `approval_required` | `process[].approval_required`（受控枚举） | 需审批≠禁止；`survey` 易误命中 |
| `flair_required` | `process[].flair_required`（与 `flair_available` 分开） | enabled ≠ required |
| `megathread` | 拆 `megathread_required` / `has_megathread` | 约束 vs 中性事实 |
| `behaviour_soft` | `notes[]` | 不产判定 |
| `account_age_karma`（探针桶） | **删除** → `gates` 4 个数值字段 + `negative_karma_moderated` | 合并无法交叉出 blocker |

## 6. 消费契约纪律（必须写进工具文案）

1. `priority` **只表顺序，不做强度推断**（顺序≠严重度）；
2. `missing: true` 只表示"**归档无数据**" → 消费侧显示「**未知 + 规则页链接**」，**绝不能显示"无限制"**；
3. 归档是**快照** → 一律展示 `fetched_at` 与 `rules_url`，提示"发前自行确认最新"；
4. 没命中 ≠ 没限制；关键词/LLM 只覆盖可机读的部分。

## 7. 验收口径（可证伪）

1. `raw` 与 Arctic 响应**逐字一致**（抽 10 个 sub 比对）；
2. **黄金样例**：`r/SaaS`（归档 7 条，含 "No Direct Sales…" → 应判 `conditional` 而非 banned）、`r/3Dprinting`（9 条，含 "Less than 10% Self Promotion" → `selfpromo_ratio_pct=10`）、`r/fashionreps`（10 条，含账号 30 天 → `min_account_age_days=30`）、`r/entrepreneur`（"10 comment karma" → `min_comment_karma=10`）；
3. 每条 `evidence` 必须是该 sub `raw` 的**子串**，否则判失败；
4. 数值范围：age 1–3650 / karma 1–1e6 / ratio 1–50，越界置 NULL；
5. 全库跑完后 `rules_json IS NOT NULL` = 总行数（有规则 + 阴性缓存都算已处理）。

## 8. 待 owner 决策

1. **本冻结版是否照此实施**（含三态 `policy`、`applies_to`、`enforcement` 三个新维度）？
2. `enforcement`（ban/remove/mod_review）**是否纳入首版**？它抽取难度较高（要从 description 判断后果），但**对"该不该去"的决策价值最高**。
3. LLM 范围：只处理 `description`（≈10⁶ 字符），还是也复核 `short_name→code` 的映射？

## 2.8 口径定稿（2026-09-18，owner 已批）—— 三条决策与不变量

### ① 两族**已立码**：AI 内容 / 自动化（2026-09-18 任务C owner 拍板；**取代**本节的"不立码"）
- **决策**：`no_ai_generated_content`（**bans** 组；15 个拼法全做 alias）与 `no_automated_engagement`（**bans** 组；10 个拼法全做 alias）**立 canonical 码**。
- **理由（owner 判定）**：两族是**真实语义** —— 前者禁"AI 生成的内容"、后者禁"机器参与" —— 不值得等规模涨到 §2.7 门槛；**越过门槛的记录（含"哪一条是真越过"）见 §2.7**。
- **组归属 = `bans`**（两族都是「禁止某类内容/行为」）：不是 `topic_bans`（AI 不是"话题"，是**来源/作者属性**）、不是 `process`（不是流程要求）、也不是 `content_form`（那限的是**形态**，AI/bot 限的是**来源/行为**）。
- **配套证据门**：`ai_evidence_ok()` / `automation_evidence_ok()`，与 ctr **同一张门表** `sub_rules_map.EVIDENCE_GATES`，`llm_review`（复核时拦）与 `merge`（升格时拦）**同一支** —— 拿不出证据词 ⇒ **不落码 + 留 `proposed`**。
- **`PROPOSAL_CANON` 因此清空**（不再有"只收敛、不落码"的提案名）。
- **落库不调 LLM**：提案早已在 `sub_rule_llm` 里，走 merge 自有的**提案升格**入口（`--subs-file` / `--proposed`），报告见 §2.9。

### ② `content_type_restricted` **独立成 `content_form` 组**（任务C 改判：owner 问"是否应该独立"）
- **决策**：canonical 组 = **`content_form`**（**不再**是 `process`）；组名收敛到**一处常量** `sub_rules_map.CTR_GROUP = "content_form"`（**一行翻转**即可回退，回退后 `content_form` 组自动消失）。
- **理由**：`process` 是发帖**流程/格式**要求（`title_format_required` / `flair_required` / `megathread_required` / `approval_required`）；`content_form` 是**内容形式**限制（static / image / video / album / link post…）。两者都发生在发帖这一刻，但回答的是"**走什么流程**" vs "**可以是什么形态**"两个不同问题 —— 混在一组，任何**按组渲染**的消费方都会把两类读成同一类提示。
- **形状变更全链同步**：`structured` 新增 `content_form` 键 → `STRUCTURED_KEYS` + §2.0/§2.1 机器可读块 + §2.4 闭集块 + merge 的 `build_structured` 分派 + 守卫（S6c / C14 / C17）。**未知组 fail-closed**：`build_structured` 遇到没登记的分组**直接抛 `AssertionError`**（旧行为是静默塞进 `notes`，会把"流程/形式限制"降级成"不产判定"）。
- **prompt 影响实测（任务要求"必须实测"）**：用**生产同一支** `outreach_advice.rules_view` + `draft_prompt` 真跑含 ctr 的 sub —— **迁移前/后 diff = 空（0 行 / 0 字）**。原因：`rules_view` **不按组渲染**，它按 **code 白名单**只取第一批 4 个 code（`no_selfpromo` / 两个 gate / `no_service_offers`）+ `scope`；`process` 与 `content_form` **都不进 prompt**。**"新行"不存在**，只有反事实增量（§2.9）。
- **配套证据门**：`ctr_evidence_ok()`（门表成员，同上）—— 拿不出形式词就不落码、**留 `proposed`**。

### ③ 不变量定义：看「落库脏 code」，不看 `off_enum` 是否为零
- **不变量（fail-closed，必须恒为 0）**：① 落库的 code 必须 ∈ `CANONICAL_ENUM`；② 闭集外 code / `notes` / `unmapped` 行 / scope 脏值 = 0；③ 解析层对越界 code **100% 拦截**（置空 + 计数 + 转 `proposed`）；④ **`content_form` 组只有 `content_type_restricted` 一类**、**`process` 组里 ctr 残留 = 0**（任务C）。
- **⚠️ 2026-09-18 任务C 修订（口径变更，必须留痕）**：`structured.proposed` **允许**出现受门码的名字（`content_type_restricted` / `no_ai_generated_content` / `no_automated_engagement`）—— 因为 owner 明令"证据不足 ⇒ 不落码、**留 proposed**"。所以 §2.8-B 的旧口径"proposed 里混进闭集 code = 0"**不再成立**，替换成更精确的：**proposed 里的闭集名必须全部 ∈ 受门三码**，且逐码与 `proposal_evidence_blocked` 计数对得上（反查 SQL 见 §2.9）。`proposed` 仍**不是**落库 code 的来源，消费方也不读它。
- **`off_enum` 是观测计数，不是不变量**：它是「模型提出了闭集外的 code」的次数。模型偶发自造语义是**预期行为**（本轮 c 版把 population 口径压到 **0/8,424**；全表残留 **1** 条，是另一批的 `no_replicas`，解析层已正确拦下、**未落库**）。
- **因此不再为清零调 API**：为把计数器清成 0 花 API 没有收益（下次复核还会冒出来），真正要守的是上面三条。`off_enum_kind`（group/invented）留作归因字段，巡检按 §2.6 口径展示。
- **配套**：prompt 已加 5 条硬约束（只许精确 enum 成员 / 无法映射留空 / 输出前自检 / 话题禁不许填组名 / enforcement 值不是 code），`NON_CODE_TOKENS` 为单一真源。

---

### 2.9 任务C 落地实测（2026-09-18）—— 两族立码 + ctr 独立成组

> **纪律**：落库**只走脚本自有入口**（`merge_sub_rules --subs-file` / `--proposed`），
> **没有手工批量 UPDATE**、**没有 VACUUM FULL**；本轮**没有调用任何 LLM API**
> —— 两族的提案早已在 `sub_rule_llm` 里，走的是 merge 的**提案升格**（④）。
> **本轮新增 API 花费 = $0**（无外部调用）。

#### A. population（可复现）

一个 **543 个 sub** 的定向重算人口，判据 = **受门码提案的 sub ∪ 已落 ctr 的 sub**：

```sql
-- 导出到 /tmp/gated_subs.txt (业务机); sub_rule_llm 里提案 canon 到受门三码的 sub
WITH fam AS (SELECT DISTINCT sub FROM sub_rule_llm
             WHERE proposed_code IN ('content_type_restricted',
               -- AI 族 15 拼法 + 自动化族 10 拼法 (与 CANONICAL_ALIASES 同集合)
               'no_ai_content','no_ai_generated_content','ai_generated','ai_generated_content',
               'chatgpt_banned','no_chatgpt','no_llm_content','llm_content','no_ai_posts',
               'no_ai_slop','no_ai_art','no_ai_artwork','no_ai_generated_art','no_ai_images',
               'no_ai_generated_images','no_nonconsensual_ai_content',
               'no_bots','no_automated_engagement','no_automation','bot_accounts',
               'no_bot_accounts','no_bot_posts','no_bots_ai_ban_evasion','no_spambots',
               'no_karma_bots','no_automated_appraisals')),
ctr AS (SELECT DISTINCT display_name AS sub FROM sub_catalog c,
          jsonb_array_elements(c.rules_json->'structured'->'process') b
        WHERE b->>'code' = 'content_type_restricted')
SELECT sub FROM (SELECT sub FROM fam UNION SELECT sub FROM ctr) u ORDER BY 1;
```

**入口与原始输出**（业务机 `/opt/vibedollar`）：

```
$ python -m scripts.merge_sub_rules --subs-file /tmp/gated_subs.txt
--subs-file /tmp/gated_subs.txt: 载入 543 个 sub
结构化合并: 选中 543 行 (--subs-file)
合并 sub = 543 (写入 543)
  规则条数合计            4851
  落 canonical (LLM 码)   3904
  落 canonical (det 映射) 377
  **未登记 det → unmapped 0** (fail-closed; 期望 0)
  LLM code 越界(闭集外)   0 {}
  提案升格为 code (任务B) 101 (闭集扩容后不必重跑 LLM; 证据门同一支)
  提案已是 code 未重复进池 32 (llm/det 已给出 code)
  提案证据门拦下(不落码, **留 proposed**) 229 (受门三码: ctr / AI / 自动化)
  scope.text 落库(复核判 keep) 254 / 判 drop 不落 26 / 未复核 0
$ python -m scripts.merge_sub_rules --proposed
结构化合并: 选中 665 行 (--proposed)   → 合并 sub = 665 (写入 0)
  --proposed 提案池无变化, 跳过不写 665     ← 池已收敛, 无新增要写
```

#### B. before / after（业务机实测原始数字）

| 口径 | 改前 | 改后 |
|---|---|---|
| `content_type_restricted` 落码 | **386 条 / 316 sub**（`process` 组） | **386 条 / 316 sub**（**`content_form` 组**） |
| **`process` 组里 ctr 残留** | 386 | **0** |
| `no_ai_generated_content` 落码 | 0（不在闭集） | **69 条 / 69 sub**（`bans`） |
| `no_automated_engagement` 落码 | 0（不在闭集） | **23 条 / 23 sub**（`bans`） |
| `structured.proposed` 非空行 / 种类 | 534 / 492 | **665 / 488** |
| `content_form` 非空行 | —（键还不存在） | **316**（= ctr 的 sub 数，一一对应） |
| `structured` 带 `content_form` 键的行 | 0 | **543**（本轮重算人口；见下"形状交代"） |
| `proposed` 里的闭集名 | `no_ai_generated_content` 7 · `no_automated_engagement` 1 | `content_type_restricted` **209** · `no_ai_generated_content` **3** · 自动化 **0** |
| 闭集外 code 残留（bans/topic_bans/process/content_form） | 0 | **0** |
| `notes` 里的闭集外值 | 0 | **0** |
| `unmapped` 非空行 | 0 | **0** |
| scope 脏值（落了但复核表无 keep） | 0 | **0** |
| `content_form` 组里非 ctr 的 code | — | **0** |
| `proposed` 里混进的**其它**闭集 code | 0 | **0** |

**两族落码会计（可判伪，SQL 见下）**：

| 族 | 提案条数 / sub | 落码 | 证据门拦下（留 proposed） | 被 llm/det 已给出的 code 吸收 |
|---|---|---|---|---|
| AI 内容（`no_ai_generated_content`） | 81 / 81 | **69 / 69** | 3 | 9 |
| 自动化（`no_automated_engagement`） | 24 / 24 | **23 / 23** | 0 | 1 |

- "被吸收"是**既定优先级**的结果（`resolve_rule`：LLM 码 > det 映射 > 提案升格）：例如
  r/apple 的 "No memes, direct images or contextless image/video posts." 被 det 判成
  `no_low_effort`（memes），于是该行的 AI 提案不升格 —— **不是丢数据**（提案去向可查）。
- **$229 vs 212 的交代**：merge 打印的 `提案证据门拦下 229` 是**规则条数**口径；
  `structured.proposed` 里数出来的 **209 + 3 = 212** 是 **(sub, 提案名) 去重后**的对数 ——
  差 17 来自**同一个 sub 内多条同族规则收敛成同一个提案名后被 `sorted(set(...))` 去重**
  （`proposed` 从来是集合，不是列表）。

**反查 SQL（全部返回 0）**：`process` 里 ctr 残留 / `content_form` 里非 ctr 的 code /
闭集外 code 残留 / `notes` 越界 / `unmapped` 非空行 / scope 脏值 / `proposed` 里其它闭集 code
—— 7 条口径逐条实测为 **0**（§2.8③ 的四条不变量 + 本轮新增两条）。

**形状交代（诚实记录）**：`content_form` 键**只存在于本轮重算过的 543 行**，
其余 **157,763 行**要等各自下一次重算（`--only-new` 接力腿 / `--subs-file` / `--scope`）才补上
这个**空数组**键 —— 本轮**没有**为了补一个空键去全表重写 15.8 万行
（那会把每一行的 `rules_analyzed_at` 无谓推到现在，并烧掉一次全表写）。
缺键在语义上**等价于空组**（消费方 `rules_view` 不读它；守卫 S6c/B2c 管的是**函数输出**的形状），
已由"反查 `process` 里 ctr 残留 = 0"覆盖真正的迁移目标。

#### C. 生产 prompt 前/后 diff（用**生产同一支** `rules_view` + `draft_prompt` 真跑）

对 4 个含 ctr 的 sub（`r/acrylicpainting` / `r/apple` / `r/2007scape` / `r/anime`），
把**迁移前**（ctr 在 `process`）与**迁移后**（ctr 在 `content_form`）的**真实 rules_json**
喂进同一支生产函数：

```text
=== 生产同一支 rules_view + draft_prompt 的前/后 (ctr: process -> content_form) ===
--- r/acrylicpainting ---
rules_view 前==后 : True
任务书长度 前 1868 / 后 1868 (Δ +0)
unified diff 行数 : 0
(空 diff —— 前/后逐字相同)
--- r/apple ---
rules_view 前==后 : True
任务书长度 前 2011 / 后 2011 (Δ +0)
unified diff 行数 : 0
--- r/2007scape ---   前 1991 / 后 1991 (Δ +0)   diff 行数 0
--- r/anime ---       前 1793 / 后 1793 (Δ +0)   diff 行数 0

=== 生产 prompt 里到底有没有 process / content_form 的痕 (全文 grep) ===
   content_form             in prompt: False
   content_type_restricted  in prompt: False
   flair_required           in prompt: False
   title_format_required    in prompt: False
   megathread_required      in prompt: False
   process                  in prompt: False
   任务书总长 1868 / 行数 41
```

**⚠️ 与任务假设不一致的实测结论（必须说清）**：任务的立论是"`rules_view`/`draft_prompt`
是**按组渲染**的，混组会让 agent 看到的提示语义不准"。**实测这个前提不成立**：
`rules_view` **不按组渲染** —— 它按 **code 白名单**只取第一批 4 个 code
（`no_selfpromo` / `gate_account_age` / `gate_karma` / `no_service_offers`）+ `scope`；
`process` 与 `content_form` **都不进 prompt**（上面 grep 已证）。
所以本次迁移的 prompt 影响 = **0 行 / 0 字**，**"新行"不存在**。
**拆组的价值因此落在"以后"**：① 组归属从此是**语义正确**的（任何未来的按组消费方都不会串）；
② 它是**一行可回退**的开关（`CTR_GROUP`）。
**反事实（未上线，仅估算）**：若真把 `content_form` 渲染成像 `scope` 那样的一行
（`- 内容形式限制: <evidence[:300]>`，与 `DRAFT_RULE_EXCERPT` 同级截断），
4 个样例的增量是 **+52 / +74 / +95 / +51 字**（任务书 1,793–2,011 → 1,846–2,086），
即 **< +100 字，撑不爆**（现基线 ~1.9k 字 / 41 行）。

#### D. 本轮证据（全链自证）

- **守卫**：`python tests/test_rules_leg.py` → **114/114 PASS**（104 → 114，新增 C14–C18 共 **10 条**：
  形状全链同步 / 一行开关 / 空组不渲染 / 两族立码 / 证据门正逆 / 拦下留池 / 未知组 fail-closed）。
  本轮**改了形状**，按纪律**同步改了文档 §2.0 / §2.1 / §2.4**（改形状不改文档 = 红）。
- **部署自证（`deploy_python.py`，LF 归一 md5 双端）**：
  `sub_rules_map.py` `14f0e024e7b6` · `merge_sub_rules.py` `c597f574521f` ·
  `llm_review_sub_rules.py` `3e4fb9b0a69b` —— 三行**线上 = 仓库**；
  `check_systemd_scripts.py --check` → **12 条 / 漂移 0 / 缺失 0**（`merge_sub_rules.py` 在清单内，
  已 `--update` 并同步到业务机）。
- **推前检查**：`python scripts/prepush_check.py` → **11/11 通过**。
- **纪律**：本次改动**未 `git add/commit/push`**（由 owner 统一提交）；
  部署脚本已提示"线上领先仓库"，**提交前线上与仓库存在未提交差异是预期状态**。
- **临时物**：SQL/导出/度量脚本一律放 `/tmp`（业务机）与本机临时目录，**仓库根未留垃圾**。

---

## 2.10 内容判据 + 互斥锁（2026-09-18 P0，owner 已同意）

### 为什么改（线上实测，不是推测）

老链路的"已分析"判据是**时间戳**：分析腿看
**rules_analyzed_at IS NULL OR rules_fetched_at > rules_analyzed_at**，
而**合并腿也在写 rules_analyzed_at=now()** —— 于是：

- 合并腿把一个 raw 结构化了 → 时间戳推到现在 → 分析腿认为"这行已经分析过"；
- 若分析腿当时**根本没跑过这行**（典型：sub_rules --missing --limit 20000 只处理订阅数前 2 万，
  而 merge_sub_rules --only-new 是**无上限**地把所有缺 structured 的行都补了），这行就
  **永远不会被分析**；
- 唯一防线是注释里的"先分析后合并"——**人工顺序纪律**，一条命令就能绕过。

**线上实测**（2026-09-18）：rules_analyzed_at 非空、而 rule_flags / rule_evidence **全空**的行
= **3,804 行**（且 rules_analysis_source = 空串，说明分析腿从没在这行落过值）。
这就是本 P0 要修的静默漏。

> 口径（本轮固化）：**rules_analyzed_at 非空 ≠ 这行被分析过**。
> 判断"分析过没有"看 **rules_analysis_source <> 空串**（分析腿每次都写它）或 **analyzed_raw_hash**。

### 改法（一列 + 两条腿 + 一把锁）

| 件 | 位置（单一真源） | 口径 |
|---|---|---|
| 指纹函数 | vibedollar_v2/pipeline/sub_rules_map.**raw_fingerprint(raw)** | md5(json.dumps(raw, sort_keys=True, separators=(',',':'), ensure_ascii=False))；**None（没抓过）与 []（阴性缓存）必须是不同值** |
| 列 | sub_catalog.**analyzed_raw_hash TEXT** | DDL 走 post_store.SUB_CATALOG_RULES_COLUMNS + _pg_column_exists/_pg_try_ddl（**禁裸 ALTER**）；走 metrics._conn 的那几条腿用 post_store.ensure_rules_columns(c) |
| 分析腿判据 | sub_rules.**missing_reason()** | ① no_analysis（时间戳为空）→ ② hash_null → ③ **hash_mismatch（自愈主判据）** → ④ text_stale（旧时间戳兜底；仍必要：枚举器刷新 submit_text 时**不改** raw） |
| 分析腿写 | analyze_all 的那条 UPDATE | rules_analyzed_at 与 analyzed_raw_hash **同生同死** |
| 合并腿写 | merge_sub_rules 的那条 UPDATE | **只写** rules_json + analyzed_raw_hash；**不再写** rules_analyzed_at（该语义归分析腿独占） |
| 合并腿增量判据 | STRUCT_STALE_SQL | 缺 structured **或** merged_at < rules_json.fetched_at（raw 被原地刷新 → 自动重算；实测今天该式为真的行 = **0**，所以不产生额外回填量） |
| 存量回填 | scripts/backfill_rules_raw_hash.py（默认 dry-run，--apply 才写） | 只回填"**可证明对应**"的行：有 structured ∧ merged_at >= rules_fetched_at ∧ **rules_analysis_source <> 空串**；**绝不重写** rules_analyzed_at；其余留 NULL → 下次分析腿重新分析（自愈入口） |
| 互斥锁 | vibedollar_v2/pipeline/sub_rules_lock.py + /opt/vibedollar/_sub_catalog_rules.lock | 阶段6 与三个手工入口（fetch_sub_rules / sub_rules / merge_sub_rules）进入前**必须**持有；原子 O_EXCL；被**活着的** pid 持有 → 明确报错 + **退出码 9**（fail-closed：不等待、不绕过）；死 pid / pid 被复用 / 锁龄 > 6h → 回收并打日志 |

**为什么合并腿必须停止写 rules_analyzed_at**（不是顺手改的，是缺一不可的两条）：
给合并腿加上指纹写入后，分析腿判据里"指纹不一致"这一条会被合并腿**提前消费掉** ——
"合并腿落了 structured、分析腿从没跑过"的行会被判成已分析，**本次要修的 bug 反而被固化**。
所以：① 合并腿停写该时间戳；② 分析腿判据保留 rules_analyzed_at IS NULL（no_analysis）。

**锁的量级（fail-closed 不是"整个看守退出"）**：阶段6 取不到锁 → **跳过本循环 rules 腿**
并打日志（不抓取、不写库），下个循环再试 —— 为一个手工入口把整条接力停摆是把小事故升级。

**守卫**：tests/test_rules_leg.py（含 P1–P7 内容判据 + LK1–LK9 锁，其中 LK7/LK8/LK9 是
**真跑**：真锁文件 / 真第二个进程被拒 / 真 EXIT trap 释放）+ tests/test_sub_rules_lock.py
（26 条真跑：获取-释放、第二者被拒、死 pid 回收、锁龄阈值、坏锁回收、异常路径释放、CLI 契约）。


## 2.11 口径补充（2026-09-18 owner 已定 / P0 验收后补记）

### ① structured.proposed 允许出现「受门三码」
- 证据不足（拿不出证据词）的提案**保留在池里**，因此 `structured.proposed` 允许出现 `content_type_restricted` / `no_ai_generated_content` / `no_automated_engagement` 这三个**受门码**。
- **不变量（替换旧的「proposed 里混进闭集 code = 0」）**：proposed 里的闭集名必须 ⊆ 受门三码，且与 `proposal_evidence_blocked` 对得上；**其它**闭集 code 在 proposed 里 = 0（反查实测成立）。
- 理由：证据不足时留住「哪条规则 + 什么证据」才可追溯；只计数不进池会丢掉上下文。回退方式：去掉合并腿里 `proposed.append(prop)` 一处即可。

### ② submit_text 不补（owner 已定）
- `submit_text` 非空约 **20.2%**（31,970 行）。它是**枚举端点**的字段（由 C6 分带轮转刷新 `rules_fetched_at`），20.2% 是长尾 5–500 订阅 sub 的**真实非空率** —— **上游本来就没有**，不属缺口、不补、不手工造。

### ③ content_form 缺键一律视为空（fail-closed）
- `content_form` 键目前只在**本轮重算过的行**存在（316 行 ctr + 543 行重算），其余约 157,763 行**没有该键**（等各自下次重算补空键；**不为补键全表重写**，那会无谓刷新 `rules_analyzed_at`）。
- 因此**所有消费方必须把「缺键」当空**（fail-closed）；若某处按"键不存在"走别的分支或报错，视为 bug。

### ④ 「analyzed_at 非空」≠「已分析」（P0 修正，重要）
- 2026-09-18 P0 前，合并腿会写 `rules_analyzed_at=now()`，线上实测因此攒了 **3,804 行「假已分析」**（`rules_analyzed_at` 非空但 `rule_flags`/`rule_evidence` 全空）→ 分析腿永久跳过它们，结构化停留在旧文本。
- **修正后**：该时间戳语义归**分析腿独占**（合并腿不再写）；判据看 **`analyzed_raw_hash`（内容指纹）**，`missing_reason()` = `no_analysis → hash_null → hash_mismatch（自愈主判据）→ text_stale（兜底）`。
- 存量已保守回填 **153,376** 行（判据 `merged_at>=rules_fetched_at ∧ rules_analysis_source<>''`），留 NULL 5,093 行由分析腿自愈；一次性跑完后覆盖率 **100.00%**（158,469/158,469），独立复算「指纹 ≠ 当前 raw」= 0，`--missing --dry` 幂等（pending 0）。
- ⚠️ 因此**以后不要再引用历史报告里的「analyzed=100% / pending_analysis=0」**作为"已分析"的证据 —— 那个数字当时被假已分析抬高过。

- 评论时间口径（零行 = 上游缺陷、兜底即正确、不再追补）见 `docs/core/02-data-model.md`「评论时间口径」一节（2026-09-18 定稿）。
