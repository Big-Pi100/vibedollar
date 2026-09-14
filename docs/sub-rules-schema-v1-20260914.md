# sub rules 结构化 schema v1（草案，待 owner 冻结）— 2026-09-14

> **依据**：owner 2026-09-14 定"先做 1,159 pilot → 搞清楚规则基本形态 → 提炼 schema → 再全量"。
> 本文的数据基础是**实测**，不是推断：Arctic rules 端点 + 1,008 个 sub / **8,505 条规则**的形态频次。
> **本文只冻结 schema，不含实现代码**。

---

## 0. 一句话

规则来源定为 Arctic 的 **`/api/subreddits/rules?subreddits=a,b,c`**（返回**结构化规则数组**：
`short_name` / `description` / `priority`），入库到 `sub_catalog.rules_json`（JSONB 真源），
再从其中**投影少量提升列**供查询；每个字段带**来源标注**与**原文证据**。

## 1. 数据来源与口径（实测确认）

| 项 | 事实 |
|---|---|
| 端点 | `/api/subreddits/rules?subreddits=a,b,c` —— 参数是**复数**、逗号分隔（单数 `subreddit` 报 Unknown query parameter） |
| 单请求规模 | 实测 568 / 522 / 137 个 sub 各 1 请求成功；**1,000 个会 414 URI Too Long** → 按 URL 长度切批（脚本 `MAX_URL=6000`） |
| 限流 | 单 sub 偶发 `422 Timeout. Maybe slow down a bit` → 退避重试（文档亦称"数据库冷启动，再试一次常可"） |
| 覆盖（pilot） | **1,008 个 sub 有规则**（8,505 条）/ **137 个确认无规则**（HTTP 200 但 `data` 空）→ 100% 可解释 |
| 成本 | pilot 1,145 个 = **3 个请求**；全库 ≈ 200–250 个请求 |
| **归档 ≠ 实时** | r/SaaS 归档 **7 条** vs owner 当前页面 **11 条**（Arctic 文档：subreddit 元数据"只不常更新"）→ 必须带 `fetched_at` + 展示规则页链接 |
| 旧来源降级 | `submit_text`（版主自写发帖须知，覆盖率仅 **64%**、且 r/SaaS 这类大 sub 恰好为空）→ 保留为**补充文本**，不再作主源 |

## 2. `rules_json` 结构（真源，原文只增不改）

```json
{
  "schema_version": 1,
  "source": "rules_api",
  "fetched_at": "2026-09-14 21:0x:xx",
  "rules_url": "https://www.reddit.com/r/<sub>/about/rules/",
  "raw": [ {"priority": 0, "short_name": "Submission Guidelines", "description": "..."} ],
  "missing": false,
  "gates":  {"min_account_age_days": null, "min_karma": null, "flair_required": true,
             "selfpromo_ratio_pct": null},
  "flags":  ["no_selfpromo", "no_selling", "no_links"],
  "conditions": ["AMA / Surveys / Polls require approval"],
  "evidence": {"no_selfpromo": "No Vendor Spam on posts or comments"},
  "by":     {"no_selfpromo": "rules_api", "min_account_age_days": "llm"},
  "disagreements": [],
  "unknown_codes": []
}
```
纪律：`raw` **不改写**；结构化字段是**派生**（可重算/回退）；`missing: true` = 归档无规则（阴性缓存，
避免每次增量重复请求、并让覆盖率可解释）。

## 3. 字段清单（19 个）—— 全部**实测 ≥5 命中**才入选

命中数 = 1,008 个 sub 中"规则文本提到该形态"的 sub 数（`short_name`+`description` 合并扫描，
故是**提及口径**；精口径由第 5 节的映射+双跑产出）。

| # | 字段 | 类型 | 实测命中 | 提升列 | 备注 |
|---|---|---|---|---|---|
| 1 | `no_selfpromo` | bool | **797** | ✅ `has_no_selfpromo` | 含 spam/advertising/vendor spam/solicit |
| 2 | `topic_scope` | bool | 664 | — | "只允许某话题"（**不是禁令**，是范围） |
| 3 | `no_low_effort` | bool | 661 | — | low-effort/quality/memes（提及口径被 spam 撑大） |
| 4 | `title_format` | bool | 643 | — | 标题格式/长度/模板要求 |
| 5 | `behaviour_soft` | bool | 458 | — | Be Civil/Respectful/Reddiquette（行为规范，**不产出触达判定**） |
| 6 | `approval_required` | list | 379 | — | AMA/survey/poll 等**需审批**（≠禁止，别混） |
| 7 | `no_links` | bool | 306 | — | 含短链/间接链接（`no_short_links` 作为子标记） |
| 8 | `no_reposts` | bool | 296 | — | |
| 9 | `flair_required` | bool | 253 | ✅ | |
| 10 | `nsfw_18` | bool | 252 | — | |
| 11 | `no_selling` | bool | 224 | — | 含 fundraising/soliciting |
| 12 | `no_doxing` | bool | 195 | — | 个人信息/隐私 |
| 13 | `megathread` | bool | 192 | — | 指定帖/日常帖要求 |
| ~~14~~ | ~~`account_age_karma`~~ | — | 158（**探针桶**） | — | **⚠️ 这不是字段**：它是扫频次时的一个正则桶（年龄+karma 合扫）。**正式形态必须拆成数值门槛**，见下 |
| 15 | `no_dm` | bool | 58 | — | |
| 16 | **`no_service_offers`** | bool | **11** | — | ⚠️ "我给你审/测/做" —— **直接约束我们的 outreach 写法** |
| 17 | `no_piracy` | bool | 17（标题） | — | 从高频标题发现（No Piracy 17） |
| 18 | `no_politics` | bool | 13（标题） | — | 同上 |
| 19 | `spoilers` | bool | 13（标题） | — | 同上（对我们的用途=低，但高频存在） |

**数值门槛字段（稀疏但高价值）**：
`min_account_age_days` / `min_karma` / `min_comment_karma` / `selfpromo_ratio_pct`
—— 在 740 条 `submit_text` 上确定性正则只抽到 **6 / 2 / — / 2** 条；**LLM 的主要增量就在这**（如
`r/fashionreps` "account MUST be over 30 days"、`r/entrepreneur` "require 10 comment karma"）。

**提升列（首版 5 个，pilot 后按命中率增删）**：
`min_account_age_days` / `min_karma` / `flair_required` / `selfpromo_ratio_pct` / `has_no_selfpromo`
—— 索引：`gin (rules_json jsonb_path_ops)`（`@> '{"flags":["no_selfpromo"]}'`）+ 对门槛列建部分索引。

## 4. 三种"来源"与各自职责（防字段不统一的核心）

| 来源 | 负责什么 | 幻觉风险 |
|---|---|---|
| `rules_api`（`short_name` 直接映射） | flags/conditions 的**主体**（标题就是规则本身） | **零** |
| `regex_v1`（确定性） | 数值门槛 + flags 的地板；与 LLM **双跑对照** | 零（漏检为主） |
| `llm`（deepseek v4 flash） | 只处理 `description` 里的**隐含门槛/条件式** | 有 → 强制 evidence 为**原文子串**，否则整条降级 |

## 5. 提炼与验收口径

- **映射**：`short_name` → 19 字段的确定性映射表（词表 + 同义归并，如 `No Spam`/`Spam`/`no spam` → `no_selfpromo`）；
- **双跑**：regex 与 LLM 各出一版 → 不一致进 `disagreements`（分别标"正则漏"/"LLM 编"）；
- **提案池**：schema 外的发现进 `proposed_keys`，**≥5 个 sub 命中**才提升为正式字段（owner 定）；
- **验收（可证伪）**：
  1. `raw` 与 Arctic 响应**逐字一致**（抽样 10 个 sub 比对）；
  2. 硬编码 3 个黄金样例：`r/SaaS`（归档 7 条，含 "No Direct Sales…"）、`r/3Dprinting`（9 条，含 "Less than 10% Self Promotion"）、`r/fashionreps`（10 条，含账号 30 天）；
  3. 每个 flag 的 `evidence` 必须是**该 sub `raw` 的子串**（否则判失败）；
  4. `gates` 数值范围：age 1–3650 天 / karma 1–1e6 / ratio 1–50，越界置 NULL；
  5. 全库跑完后：`rules_json IS NOT NULL` = 总行数（有规则 + 阴性缓存都算已处理）。

## 6. 待 owner 决策（4 点）

1. **19 个字段是否照此冻结**？（我建议冻结；`spoilers` 对我们价值低，可留 JSON 不做提升列）
2. **提升列首版 5 个**是否同意？（pilot 后按命中率增删）
3. **LLM 范围**：只处理 `description`（8,505 条规则文本，≈10⁶ 字符量级）还是也让它复核 `short_name` 映射？
4. **全量时机**：pilot schema 冻结后立刻 `--scope all`（200–250 请求），还是等消费侧（触达）接线一起做？
