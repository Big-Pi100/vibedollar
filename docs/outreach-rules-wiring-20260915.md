# 触达侧接线：把 sub rules 接进判定 / 任务书 / 卡片（owner 2026-09-15 批准）

> 数据侧已就绪：`sub_catalog.rules_json`（原文 `raw` + 结构化 `structured`）。
> 产品用到的 **1,142 个 sub = LLM 精提取口径**；全库其余为**确定性口径**（抓取中）。
> 本文冻结 owner 批准的 7 条决策 + 实施清单（**尚未写代码**）。

---

## 一、7 条决策（owner 2026-09-15「同意」）

| # | 决策 | 落地口径 |
|---|---|---|
| 1 | **blocker 只放一条**：`gate_account_age` / `gate_karma` × L4 实填值不满足 | 硬 blocker（"你的账号 5 天，该社区要 30 天"）。**其余规则一律只作提示** —— 规则是归档快照（r/SaaS 归档 7 条 vs 当前 11 条），拿它一票否决会误杀 |
| 2 | **`no_selfpromo` 的 `policy` 三态** | `banned` → verdict 降级"谨慎回"；**`conditional` → 显式中性/加分**（"该社区允许有条件推广，但别提自家产品名"）；`allowed` → 中性 |
| 3 | **`no_service_offers` 进 L3 自检** | 新增 L3 第 8 条 + 草稿硬约束同步：**不得承诺"我帮你审/测/做/送"**（现 L3 只禁推销自家产品） |
| 4 | **草稿任务书** | 放「规则要点（命中项 + **原文片段**）+ 规则页链接」，**标注"归档快照"**；不放整篇规则（均值 433 字会挤掉 few-shot） |
| 5 | **卡片** | 规则要点一行 + **出处标签**（`rules_api` / `submit_text` / **无数据**）+ `fetched_at` + 链接；**`enforcement`（ban/remove/mod_review）上卡片**；**"无数据"必须显示"未知"，绝不能显示"无限制"** |
| 6 | **第一批只接 4 个 code** | `no_selfpromo`(三态) / `gate_account_age` / `gate_karma` / `no_service_offers`。其余 18 个 code 进 `layers`，不产判定、不写卡片（避免一次性铺 22 条 zh/en 文案） |
| 7 | **界面不暴露技术来源** | 不显示"LLM/正则"；**只显示"有规则 / 无规则 / 未知"**。全库覆盖率可在页脚/说明里如实提一句 |

---

## 二、实施清单（文件级）

### A. `vibedollar_v2/pipeline/outreach_advice.py`
1. `advise()` 增读 `sub_catalog.rules_json`：
   `SELECT rules_json, COALESCE(submit_text,'') FROM sub_catalog WHERE lower(display_name)=lower(?)`
   → 产出 `rules` 段：`{available, source, fetched_at, url, bans[], gates{}, enforcement_notes[]}`
   （只取**第一批 4 个 code** + `scope` 文本摘要）。
2. `build_verdict()`：
   - **blocker**：`gate_account_age` × L4 `reddit_account_age_days`；`gate_karma` × L4 `reddit_karma`
     → 不满足 → `acct_age_block` / `karma_block`（**仅在 L4 已填时**；未填 → `unknowns.gate_unverifiable`）
   - **reason**：`no_selfpromo.policy=="banned"` → `rule_no_selfpromo`（降级 careful）；
     `policy=="conditional"` → `rule_selfpromo_conditional`（中性提示）
3. `l3_check()` 增第 8 条：**禁"代为审阅/制作/赠送"**（正则：`i'?ll (review|audit|check|test|build|make|design) (it|this|your)`、
   `happy to (review|build|make)`、`dm me (and )?i'?ll`）；`DRAFT_RULES` 同步加一条。
4. `draft_prompt()` 增「该社区规则要点（归档快照）」段：命中项 + 原文片段（≤300 字）+ `rules_url`。

### B. `vibedollar_v2/mcp_server.py`
- `vibe_outreach_advice` docstring 增 `rules` 段与新增 code 的说明；
- 返回体无需改结构（`rules` 由 `advise()` 带出）。

### C. `site/js/app-texts.js` + `site/js/app.js` + `site/app.html`
- 新增 zh/en 键：`out.r.rule_no_selfpromo` / `out.r.rule_selfpromo_conditional` /
  `out.r.acct_age_block`(带 `{need}/{have}`) / `out.r.karma_block` / `out.r.l3_failed.no_service_offers`；
- 卡片：规则要点一行 + 出处标签（`out.rule.srcApi/srcSubmit/srcNone`）+ `fetched_at` + 链接；
- `?v=` 递增（app.js / app-texts.js），走 `scripts/check_asset_versions.py --update`。

### D. 测试
- `_tools/test_outreach_advice.py` 增断言：
  ① `rules.available=false` 时卡片文案为「未知」而**不是**「无限制」；
  ② `policy=conditional` 不产生 blocker；
  ③ `gate_account_age=30` + L4=5 → **blocker**；L4 未填 → `unknowns`（不猜）；
  ④ `no_service_offers`：含"happy to review your setup"的草稿**必须被 L3 抓出**。

---

## 三、验收口径（可证伪）

1. 黄金样例：`r/fashionreps`（`gate_account_age=30`）→ L4 账号 5 天时出 **blocker**；
2. `r/SaaS`（归档 `no_selfpromo=conditional`）→ **不得**降级为"别回"；
3. `rules.available=false`（如全库尚未抓到的 sub）→ 卡片显示「未知 + 规则页链接」，**禁止**出现"无限制"字样；
4. L3 第 8 条：3 条构造草稿全部被抓（`i'll review it` / `happy to build this for you` / `DM me and I'll test it`）；
5. 门禁：`prepush --fast` 全绿 + R1–R15 + 资产 `?v=` 一致（新增 i18n 键不得缺 zh/en）。

## 四、明确不做（本轮）

- 不接其余 18 个 code 的判定与卡片文案（先观察第一批 4 个的实际使用）；
- 不给用户暴露"LLM/正则"来源差异；
- 不做全库 LLM 精提取（按 owner 定的：只做产品用到的 sub + 新增 sub）。
