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

## 2. `rules_json` 结构（冻结）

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
