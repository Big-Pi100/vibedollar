"""`short_name` → 稳定 code 的**确定性映射**（schema v1 §3，owner 2026-09-14 批准实施）。

纪律（写死在实现里）：
  · 只做**短语级**匹配（小写 + 去标点）——**不做语义推断**；隐含门槛/条件式交给 LLM 复核
  · 落不到的 `short_name` **不猜**：收进 `unmapped`（进提案池，≥5 命中才提升为正式字段）
  · `policy` 三态只认**明文的允许语**（如 "Promotion is ok here, but…" → conditional）；
    没有明文 = `unknown`，绝不默认 banned
  · `enforcement` 只在原文明确时给值（ban / remove / mod_review），否则 unknown
  · `applies_to` 取"该 code 的默认适用面"（发帖类规则默认 post），LLM 复核阶段可纠正

用法（业务机）：
    python -m vibedollar_v2.pipeline.sub_rules_map            # 在 pilot 的 rules_json 上出映射覆盖率
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

# (正则, 分组, code, applies_to)
PHRASE_MAP: list[tuple[str, str, str, str]] = [
    (r"\bspam\b|no spam|spam-?enabling", "bans", "no_selfpromo", "both"),
    (r"self[\s-]?promo", "bans", "no_selfpromo", "both"),
    (r"advertis|promotion|promotional|promo\b", "bans", "no_selfpromo", "both"),
    (r"vendor", "bans", "no_selfpromo", "both"),
    (r"fundrais|solicit|begging", "bans", "no_soliciting", "both"),
    (r"\bsell(ing)?\b|no buying|for sale|marketplace", "bans", "no_selling", "both"),
    (r"\blinks?\b|url", "bans", "no_links", "both"),
    (r"repost|duplicate|cross-?post", "bans", "no_reposts", "post"),
    (r"low[\s-]?effort|low[\s-]?quality|shitpost|\bmemes?\b", "bans", "no_low_effort", "post"),
    (r"\bdms?\b|direct message|private message", "bans", "no_dm", "both"),
    (r"review/audit|\broast\b|create something for you|offer(ing)? services",
     "bans", "no_service_offers", "comment"),
    (r"\bdox|personal information|privacy", "notes", "reddit_wide", "both"),
    (r"pirat", "topic_bans", "no_piracy", "both"),
    (r"politic", "topic_bans", "no_politics", "both"),
    (r"\bnsfw\b|\bnsfl\b|18\+", "topic_bans", "no_nsfw_content", "both"),
    (r"\bflair\b", "process", "flair_required", "post"),
    (r"\btitle", "process", "title_format", "post"),
    (r"\bsurvey|\bpoll|\bama\b", "process", "approval_required", "post"),
    (r"megathread|stick(?:y|ied)|daily thread|weekly thread|pinned", "process",
     "megathread_required", "post"),
    (r"relevan|on[\s-]?topic|related to|must be about|only .{0,20}posts", "scope", "scope", "both"),
    (r"civil|respectful|be nice|reddiquette|be kind|excellent to each", "notes",
     "behaviour_soft", "both"),
]
POLICY_CONDITIONAL = [r"promotion is (ok|allowed|fine)", r"self[\s-]?promo\w* (is|are) (ok|allowed)",
                      r"you may (post|promote)", r"allowed (as long as|if)"]
POLICY_BANNED = [r"\bno (self[\s-]?promo|advertis|promotion|spam|vendor)",
                 r"\bno selling", r"will be (removed|banned)"]
ENFORCE = [(r"\bbann?ed\b|\bwill get you banned\b|\bpermanent ban", "ban"),
           (r"will be removed|get removed|\bremoved\b", "remove"),
           (r"mod approval|require approval|held for|review by mod", "mod_review")]


# -- canonical 词表 (owner 2026-09-18 批准的改码表; 冻结在文档 §2.4 机器可读块) --
# 为什么要有**闭集**: short_name 有 69,690 种自由文本, 而"把自由文本变成 code"正是
# 长尾的根因 (实测 122,683 条未映射 = 38,187 行)。所以 LLM 复核**只允许从这个闭集里
# 选 code**, 越界一律置空并计数 (落 unmapped) —— 绝不让 LLM 自造 code 长进结构化结果。
# 与本模块 PHRASE_MAP 的关系: PHRASE_MAP 的 code 仍是 **det**(确定性猜测, 17+1 个取值),
# det -> canonical 的映射表在 scripts/merge_sub_rules.py 的 **DET_CANONICAL**(唯一真源);
# 本表是"canonical 能取哪些值"的真源, 两者由 tests/test_rules_leg.py 交叉守卫。
# ── content_type_restricted 的**组归属开关** (owner 2026-09-18 任务C; **一行翻转**) ──
# 为什么**独立成组** (语义): `process` 是**发帖流程/格式**要求 —— 标题格式 / 必选 flair /
#   必须发到置顶帖 / 需版主审批; 而 content_type_restricted 是**内容形式**限制 ——
#   只允许静态图 / 禁视频 / 禁截图 / 禁相册 / 禁链接帖。两者都发生在"发帖"这一刻, 但回答的是
#   两个不同问题: "帖子要**走什么流程**" vs "帖子可以是**什么形态**"。混在同一组里, 任何
#   **按组渲染**的消费方都会把"流程要求"与"形式限制"读成同一类提示 (agent 侧语义不准)。
#   历史: 2026-09-14 撤码(垃圾箱 618 条) → 2026-09-18 任务B 配证据门复立(当时归 process)
#   → 2026-09-18 任务C owner 质疑"是否该独立", 实测语义不同 ⇒ 独立成 content_form。
# **回退成本 = 一行**: 把本值改回 "process" ⇒ ctr 自动并回 process、content_form 组消失
#   (doc §2.4 机器可读块 + 守卫 C10/C14 会同时红 —— 故意的: 形状变更必须全链同步)。
CTR_GROUP: str = "content_form"
# 闭集的**基表** (不含 ctr —— 它由上面的开关决定落哪一组)。**不要再手写第二份枚举**。
_BASE_ENUM: dict[str, tuple[str, ...]] = {
    "bans": ("no_selfpromo", "no_links", "no_short_links", "no_low_effort", "no_reposts",
             "no_dm", "no_soliciting", "no_service_offers", "no_fundraising",
             "no_hate_speech", "no_harassment", "no_trolling", "no_personal_attacks",
             "no_misinformation",
             # 2026-09-18 任务C (owner 明确要求**立码**): AI 内容族 / 自动化族。
             #   为什么落 **bans** (两族都是"禁止某类内容/行为"): 原文全是 "No AI content" /
             #     "No bots" 这类**禁令**; 不是话题禁区(topic_bans 禁的是某**话题**)、不是
             #     流程要求(process)、也不是内容形式限制(content_form 限的是**形态**)。
             #   **一个概念一个码**: 各拼法全部走下面的 alias 表 (canon_code 归一),
             #     不是每个拼法立一个码。
             #   规模实测 (全量 sub_rule_llm 13,630 行 / 提案名 1,692 种):
             #     AI 81 条/81 sub (11 种拼法) → 过证据门 78; 自动化 24 条/24 sub (8 种)→ 24。
             #   证据门见下面 EVIDENCE_GATES (拿不出证据词 → **不落码**, 留 proposed)。
             "no_ai_generated_content", "no_automated_engagement"),
    "topic_bans": ("no_nsfw", "no_piracy", "politics", "no_crime", "no_medical"),
    "process": ("title_format_required", "flair_required", "megathread_required",
                "approval_required", "spoiler_tag_required", "comment_format_required"),
    "notes": ("be_civil", "sitewide", "moderator_discretion", "read_the_faq", "scope"),
    "gates": ("gate_account_age", "gate_karma"),
}
# 组装 (**单点**): 基表 + CTR_GROUP 开关 —— CODE_GROUP/canon_code/闭集全由它派生。
CANONICAL_ENUM: dict[str, tuple[str, ...]] = {g: tuple(cs) for g, cs in _BASE_ENUM.items()}
CANONICAL_ENUM[CTR_GROUP] = CANONICAL_ENUM.get(CTR_GROUP, ()) + ("content_type_restricted",)
# 旧 code -> canonical。**只做纯改名**; 语义合并(3 合 1)只在 det 侧做 —— 见 DET_CANONICAL。
#   behaviour_soft     -> be_civil   : 原文全是 Be civil/respectful/nice/Follow Reddiquette
#   no_nsfw_content    -> no_nsfw    : 与社区属性 community_over18 方向相反, 名字短一点
#   title_format       -> title_format_required : 与 flair_required/megathread_required 同构
#   reddit_wide        -> sitewide   : Reddit **全站**规则, 不是本版规则 (notes 组, 不产判定)
#   no_politics        -> politics   : 话题**值**本身 (写进 topic_bans)
#   no_selling         -> no_soliciting : 3 合 1 的"卖"
# 注意 **no_service_offers 故意不归一**: 活消费方 outreach_advice.RULE_SERVICE_OFFERS
#   依赖这个 code (它直接约束"我帮你审/做"的写法, doc §3.1 称为小众但真实)。
#   把它并进 no_soliciting 会让那条提示对几千个 sub 误触发 —— 语义不同, 不能合。
#   它的 **det** 仍按改码表并进 no_soliciting (见 DET_CANONICAL), 因为 det 侧本来就没落过。
CANONICAL_ALIASES: dict[str, str] = {
    "no_nsfw_content": "no_nsfw",
    "title_format": "title_format_required",
    "behaviour_soft": "be_civil",
    "reddit_wide": "sitewide",
    "no_politics": "politics",
    "no_selling": "no_soliciting",
    # ── 2026-09-18 任务A: 另一支**老检测器** (sub_rules.FLAG_PATTERNS) 的历史 code ──
    # 为什么必须并入同一张表: sub_rules.py 写的 rule_flags / rule_evidence 用的是
    #   FLAG_PATTERNS 的**老名** (nsfw_18 / megathread / points_to_wiki / survey_banned),
    #   而 merge_sub_rules 写的 rules_json.structured 早已按 canonical 归一 ——
    #   同一个库、同一个概念两套名字 = 消费方按字面量比较必然有一边静默失效。
    #   **不另写一份映射**: 归一一律走本表 + can_code()。
    #   · 纯改名 (与上面同族): nsfw_18 是 no_nsfw_content 更早的名字(同一个意思);
    #     megathread 是 megathread_required 更早的名字(FLAG_PATTERNS 里含 sticky/pinned,
    #     与 PHRASE_MAP 的 megathread|sticky|pinned 同源)。
    #   · **落点决策** (不是纯改名, 就近落 canonical; 两条都不产判定):
    #     points_to_wiki「规则在 wiki/自己去看」→ notes 的 read_the_faq
    #       (同属"记录但不产判定"; 实测 19,680 条 = rule_flags 的绝大多数, 不能丢也不能自造 code);
    #     survey_banned「禁征集问卷/调研」→ bans 的 no_soliciting
    #       (与 no_selling / no_soliciting / no_service_offers 的"求/卖/揽活"同族)。
    "nsfw_18": "no_nsfw",
    "megathread": "megathread_required",
    "points_to_wiki": "read_the_faq",
    "survey_banned": "no_soliciting",
    # ══ 2026-09-18 任务B (第二轮): 高频提案的 alias 收敛 ═══════════════════════
    # 背景: 闭集复跑实测提案池 = 321 行 / 90 种, 其中前几名是**同一个概念的多种拼法**
    #   (no_ai_content 16 + no_ai_generated_content 12 / no_bots 12 / no_doxxing 14 +
    #    no_personal_(in)formation 8+6 + no_pii 6 + no_pii_sharing 2 + no_phi_sharing 2)。
    # 纪律 (owner 定的"不滥立新码"): 闭集里**已有等价概念**的就 alias 过去, 不新立;
    #   闭集里**没有**等价概念的 (AI 内容 / 自动化) **只收敛提案名**, 不开新 code ——
    #   是否立码交给下面的门槛规则 + owner 决策 (见 doc §2.7)。
    #
    # A. 真别名 (target 在闭集内, canon_code 会接受并归一):
    #    no_doxxing 一族 → **sitewide**: "dox / personal information / privacy" 在
    #      PHRASE_MAP 里本来就落 notes 的 reddit_wide → DET_CANONICAL 归一到 sitewide
    #      (Reddit **全站**规则, 不产判定)。所以这族的等价 canonical 就是 sitewide ——
    #      不是新概念, 是本版 schema 早就定好的落点 (§2.4 的 reddit_wide 决策)。
    "no_doxxing": "sitewide",
    "no_doxing": "sitewide",
    "no_personal_information": "sitewide",
    "no_personal_info": "sitewide",
    "no_pii": "sitewide",
    "no_pii_sharing": "sitewide",
    "no_phi_sharing": "sitewide",
    "no_private_info": "sitewide",
    # ══ 2026-09-18 任务C: AI 内容族 / 自动化族 **立码** (owner 明确要求) ══════════════
    # 背景: 上一轮(任务B)闭集里没有这两族的等价概念, 只把拼法收敛成提案名 (PROPOSAL_CANON),
    #   规模够不到 §2.7 门槛 ⇒ 不立码。本轮 owner **拍板立码** (两族是真实语义, 不值得
    #   等规模涨上来; 越过门槛的记录见 doc §2.7)。
    # 纪律: **一个概念一个码** —— 下面每个成员都是同一概念的**拼法**, 全部 canon_code 归一到
    #   唯一 canonical; 不是"每个拼法立一个码"。
    # 收词依据 = 全量 sub_rule_llm 实测 (13,630 行里的 27 种相关拼法), 逐个交代:
    #   A. AI 内容族 → **no_ai_generated_content**
    #      · no_ai_content / no_ai_generated_content : 两个主拼法 (30 + 35 条)
    #      · ai_generated / ai_generated_content / chatgpt_banned / no_chatgpt :
    #        owner 点名的同义拼法 (本轮库里还没出现, 预防性登记 —— 下次模型自造时直接归一)
    #      · no_llm_content / llm_content : LLM 是 AI 的同义词 (实测 1 条)
    #      · no_ai_posts / no_ai_slop : 同一个禁令的另一种说法 (各 1 条)
    #      · no_ai_art / no_ai_artwork / no_ai_generated_art / no_ai_images /
    #        no_ai_generated_images : "AI 生成图像" 族 (7+1+1+1+2 条) —— 禁的是**来源**
    #        (AI 生成), 不是**形态**(content_form), 所以归这一族而不是 content_form
    #      · no_nonconsensual_ai_content : 非自愿 AI 内容 (1 条), 同为 AI 内容禁令
    #      **故意不收** (语义不同, 留作普通提案):
    #        no_ai_tech_support (禁"AI 技术求助**话题**") / no_crypto_nft_ai_promo (禁推广) /
    #        ai_disclosure_required · ai_attribution_required · ai_art_advocacy_redirect
    #        (是**披露/标注要求**或重定向, 不是禁令 —— 与 bans 组语义不符)
    #   B. 自动化族 → **no_automated_engagement**
    #      · no_bots (17 条, 主拼法) / no_automation / automated_engagement
    #      · bot_accounts / no_bot_accounts / no_bot_posts
    #      · no_bots_ai_ban_evasion / no_spambots / no_karma_bots / no_automated_appraisals
    #      **故意不收**: no_automod_circumvention (规避 automod, 不是自动化参与) /
    #        bot_support_redirect (重定向) / no_save_bots (语义不明) / flair_auto_assigned
    #        (flair 自动分配, 不是参与行为)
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
    "no_automated_appraisals": "no_automated_engagement",
}
# **提案池专有**的规范名 (不在闭集内, 只做提案收敛)。2026-09-18 任务C 起**为空** ——
#   原先登记的两个提案桶 (no_ai_generated_content / no_automated_engagement) 已由 owner
#   批准**立码**, 所以它们不再是"只收敛不落码"的名字。常量保留: 守卫 C11c 用它区分
#   "alias 的 target 只有两种身份 (闭集 code / 提案名)", 空集 = 全部 identity 都是 code。
PROPOSAL_CANON: frozenset[str] = frozenset()
# ── 立新码门槛 (2026-09-18 任务B; 机器可读块 doc §2.7) ──────────────────────
# 只有**同时**满足下面三条才立新 canonical code:
#   ① 闭集里**没有等价概念** (能 alias 进现有 code 的都不算新概念);
#   ② 规范化提案名在**全量 LLM 复核表**上命中 >= NEW_CODE_MIN_HITS 条规则,
#      且覆盖 >= NEW_CODE_MIN_SUBS 个不同 sub;
#   ③ owner 批准 (达到门槛只进评审队列, **不等于自动立码** —— 沿用 owner
#      ">=5 命中才提升为正式字段"的精神)。
# 数字怎么来的 (可判伪): 实测分布 167 → 39 → 14 → 11 → 11 → 9 → 8 → 5 … 在 39 之后断崖;
#   门槛 50 落在断崖里 —— 本轮**能且只能**放进 content_type_restricted (167 条/152 sub),
#   把 no_ai_generated_content (39/39) 与 no_automated_engagement (14/14) 挡在门外,
#   与"本轮只立 content_type_restricted"的结论互相印证。
NEW_CODE_MIN_HITS = 50
NEW_CODE_MIN_SUBS = 20
# 组名 / 字段名 / 占位词 —— **明令禁止当 code 返回**的 token 清单 (值恒为空)。
# 为什么单列 (2026-09-18 任务A): 闭集复跑 37 条越界里 25 条是这类 token
#   (unknown 14 / notes 6 / process 3 / topic_bans 1 / reddit_wide 1) —— 根因是
#   **prompt 少了一句硬约束**, 不是模型不会。它同时用于:
#     ① 生成 prompt 的"禁止 token"清单 (单一真源, 改了这里 prompt 自动跟着变);
#     ② 解析层把 off_enum 分类成 group(此表命中, 改 prompt 可修) vs invented(自造, 进提案池)。
# ⚠️ 不变量: 本表与 CANONICAL_CODES **必须互斥** —— 把合法 code 放进来会把好数据拦掉。
#   注意 'scope' / 'sitewide' 是**合法 canonical code**, 故意不在本表 (prompt 里另有
#   "只有真讲话题范围才选 scope"的语义约束, 见 llm_review_sub_rules.PROMPT)。
# 2026-09-18 任务A 第二轮 (prompt c): 又抓到两族"别的字段的值被当 code 返回" ——
#   · enforcement 值 (ban / remove / mod_review): 实测 r/BreakUps 的
#     "outside links will be reviewed before posted" → code 填了 mod_review;
#   · 其余字段字面量 (banned/conditional/allowed/applies_to 的 post|comment|both/
#     confidence 的 high|medium|low) —— 同一族的预防性登记, 让 prompt 的禁止清单覆盖全。
NON_CODE_TOKENS = frozenset({
    # 组名 (2026-09-18 任务C: + content_form —— 新组名必须登记, 否则模型会把组名当 code 返回,
    #   而解析层会把它误分类成 invented 而不是 group; 守卫 C8 保证本表与闭集**互斥**)。
    "bans", "topic_bans", "process", "content_form", "notes", "gates", "by", "group", "code",
    "unknown", "unspecified", "none", "null", "n/a", "reddit_wide",
    "applies_to", "enforcement", "policy", "evidence", "confidence",
    "proposed_code", "proposed", "short_name", "description",
    "ban", "remove", "mod_review", "banned", "conditional", "allowed",
    "post", "comment", "both", "high", "medium", "low",
})
CANONICAL_CODES = frozenset(c for _cs in CANONICAL_ENUM.values() for c in _cs)
CODE_GROUP: dict[str, str] = {c: g for g, cs in CANONICAL_ENUM.items() for c in cs}

# ── raw 指纹 (2026-09-18 P0: 时间戳判据 + 人工顺序纪律 → 内容判据 + 互斥锁) ──────
# 背景 (owner 2026-09-18 P0, 线上实测): 合并腿写 `rules_analyzed_at=now()` 之后, 只要该行
#   `rules_json.raw` 是**之后**才刷新/变化的, 分析腿就会认为"已分析" → 新 raw 与依赖它的
#   结构化**永远不会被重算**。原先只靠注释里的"先分析后合并"这条**人工顺序纪律**, 没有任何
#   结构保障; 线上实测已经攒下 **3,804 行** `rules_analyzed_at` 非空、`rule_flags`/
#   `rule_evidence` **全空**的"假已分析"行 —— 正是这条链的产物。
#
# 修法: 把"这行 raw 有没有被消费过"从时间戳换成**内容判据** —— 落一列指纹, 判据 =
#   `analyzed_raw_hash IS NULL OR analyzed_raw_hash <> raw_fingerprint(当前 raw)`。
#   指纹必须由**同一个函数**算: 两边各写一份实现, 只要算法差一点(键序/分隔符/None 处理),
#   结果就**永远不相等** → 要么每轮全表重跑(白烧), 要么永远不重跑(静默漏), 两种都是灾难。
#   所以本函数是**唯一入口**, 三条腿都调它:
#     · 分析腿 vibedollar_v2/pipeline/sub_rules.py  (`--missing` 判据 + 写入)
#     · 合并腿 scripts/merge_sub_rules.py           (写入 —— 它与分析腿共享"已分析"语义)
#     · 回填脚本 scripts/backfill_rules_raw_hash.py (存量回填)
#   守卫: tests/test_rules_leg.py 断言三条腿的源码里都出现 `raw_fingerprint(` (单一真源)。
#
# 规范化口径 (为什么不能直接 hash(str(raw))):
#   · jsonb 从 PG 取回来是 dict —— **键序**由存储/驱动决定, 直接 dumps 会因键序漂移;
#   · 于是固定 `sort_keys=True` + 稳定分隔符 `(",", ":")`(紧凑, 无空格) + `ensure_ascii=False`
#     (中文规则文本不转义 → 人工核对时所见即所得, 字节更小);
#   · `None`(rules_json 为 NULL = **从没抓过**) 与 `[]`(抓到了但归档无规则 = **阴性缓存**)
#     必须是**两个不同的指纹** —— 合并成一个会把"没抓过"误判成"确认无规则"。
FINGERPRINT_JSON_KW = {"sort_keys": True, "separators": (",", ":"), "ensure_ascii": False}


def raw_fingerprint(raw) -> str:
    """`rules_json.raw` → 稳定指纹 (md5 hex, 32 位)。**全链唯一实现**, 别处不许再写一份。

    raw 接受: DB 驱动已解析的对象 (list/dict/None), 或等价的 JSON 文本 (str/bytes ——
    先 json.loads 再规范化, 便于把 SQL 侧 `(rules_json->'raw')::text` 直接传进来)。
    用途仅"判变没变"(非安全用途), 所以 md5 足够。
    取不到/序列化不了时**不抛异常**: 退化成 repr(raw) 仍然稳定 —— 让判据给出"变了",
    而不是让整条腿崩在指纹上 (宁可多分析一次, 不可静默漏)。
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            pass                      # 不是合法 JSON → 原样(仍稳定)
    try:
        blob = json.dumps(raw, **FINGERPRINT_JSON_KW)
    except Exception:  # noqa: BLE001
        blob = repr(raw)
    return hashlib.md5(blob.encode("utf-8", "replace")).hexdigest()


def canon_code(code: str) -> str:
    """LLM/历史 code -> canonical code; **不在闭集内(越界)返回空串** (调用方计数+落 unmapped)。"""
    c = (code or "").strip()
    if not c:
        return ""
    c = CANONICAL_ALIASES.get(c, c)
    return c if c in CANONICAL_CODES else ""


def new_code_threshold_ok(hits: int, subs: int) -> bool:
    """提案是否达到**立新码门槛** (数字见 NEW_CODE_MIN_HITS/NEW_CODE_MIN_SUBS)。

    注意它**不**回答"有没有等价概念" —— 那一条只能靠 alias 表反查 + 人工判定,
    所以本函数为真 = "进 owner 评审队列", 不是"自动立码"。
    """
    return int(hits) >= NEW_CODE_MIN_HITS and int(subs) >= NEW_CODE_MIN_SUBS


def canon_proposal(code: str) -> str:
    """提案码 -> **规范提案名** (只收敛同一概念的多种拼法; 不改变 code 落点)。

    与 canon_code 的区别 (2026-09-18 任务B):
      · canon_code     只认**闭集内**的 code; 越界返回空 (仍被拦 → 落提案池)。
      · canon_proposal 连**闭集外的规范提案名**也认 (PROPOSAL_CANON) —— 它只做
        "no_ai_content 与 no_ai_generated_content 别再各算一个提案"这件事。
    为什么不把提案名塞进闭集: 闭集是**落库 code** 的取值域, 一个还没被 owner 批准立码的
      概念进去就变成了既成事实 (09-14 的 content_type_restricted 垃圾箱事故就是这个成因)。
    """
    c = (code or "").strip()
    return CANONICAL_ALIASES.get(c, c) if c else ""


def out_of_enum_kind(code: str) -> str:
    """越界 code 的**显式分类** (供计数与定位: 是 prompt 漏约束还是真新语义)。

    · "group"    = 组名/字段名/占位词 (NON_CODE_TOKENS; **改 prompt 能修**, 不该进提案池)
    · "invented" = 自造码 (可能是真新语义 → 走立码门槛)
    · ""         = 不是越界 (闭集内, 或空串)
    """
    c = (code or "").strip().lower()
    if not c:
        return ""
    if c in CANONICAL_CODES:
        return ""
    return "group" if c in NON_CODE_TOKENS else "invented"


# ── **证据门** (2026-09-18 任务B 立 ctr / 任务C 立 AI·自动化两族; **单一真源**) ──
# 为什么必须有 (09-14 的教训): content_type_restricted 一上线就是全库第一高频 (618 条),
#   其中 45% 拿不出原文里的具体内容形式词 → 一个近半数站不住的 code 比没有更糟。
# **单一真源**: scripts/llm_review_sub_rules.py (复核时拦) 与 scripts/merge_sub_rules.py
#   (提案升格时拦) 都调本文件 —— 两边各写一份迟早分叉。**拿不出证据词 ⇒ 不落码, 留 proposed**。
# 口径 (owner 2026-09-18 任务C 点名): AI 族要 ai/chatgpt/llm/generated/machine…;
#   自动化族要 bot/automated/script/automation…; 证据 = LLM 的 evidence + 规则标题原文。
CTR_EVIDENCE_RE = re.compile(
    r"\b(only|static|image|images|photo|photos|video|videos|gif|gifs|screenshot|screenshots|"
    r"album|compilation|link posts?|text posts?|media)\b", re.I)
# AI 内容族的证据词。为什么是这些 (实测 81 条提案里 78 条命中, 3 条确实拿不出证据):
#   · 英文主干: ai / a.i. / artificial intelligence / chatgpt / gpt / llm / openai /
#     generative / midjourney / stable diffusion / dall-e —— 都是"AI"本身的名字;
#   · machine[- ]generated / generated: owner 点名的证据词 (generated 单用会宽一点, 但本门
#     只在**提案名已经是 AI 族**时才生效 —— 不是独立判决, 是"提案有没有原文支撑");
#   · large language model: 实测 r/NewToReddit 的原文写全称没缩写 → 不收会把真案例误拦;
#   · ia: 西/葡/法语的 "AI" (实测 r/ConselhosLegais "Inteligência Artificial" 与
#     r/AskMeuf "générées par IA" 两例) —— 边界锚定到整词, 不会命中 media/India 之类子串。
_AI_WORDS = (r"ai|a\.i\.|ia|artificial intelligence|large language models?|chatgpt|gpt|llm|"
             r"openai|machine[- ]generated|generated|generative|midjourney|stable diffusion|"
             r"dall[- ]?e")
AI_EVIDENCE_RE = re.compile(r"(?<![a-z0-9])(" + _AI_WORDS + r")(?![a-z0-9])", re.I)
# 自动化族的证据词。为什么含复合词 (botposting / spambots / karmabots):
#   实测 r/196 "Real botposting hours." 与 r/starterpacks "Spambots will be banned on sight."
#   都是**真**禁令, 只是词形不被 \bbot\b 命中 —— 这是正则不够宽, 不是语义不足, 所以补上;
#   仍不放开到"含 bot 子串就算"(bottom/bottle 会误命中)。
_AUTO_WORDS = (r"bot|bots|spambots?|karmabots?|botposting|automated|automation|automod|"
               r"robot|robots|script|scripts|scripted")
AUTOMATION_EVIDENCE_RE = re.compile(r"(?<![a-z0-9])(" + _AUTO_WORDS + r")(?![a-z0-9])", re.I)


def ctr_evidence_ok(evidence: str, short_name: str = "") -> bool:
    """content_type_restricted 的落码闸门: 证据(或标题原文)里必须有**具体内容形式词**。"""
    return bool(CTR_EVIDENCE_RE.search((evidence or "") + " " + (short_name or "")))


def ai_evidence_ok(evidence: str, short_name: str = "") -> bool:
    """no_ai_generated_content 的落码闸门: 证据(或标题原文)里必须有 **AI 类词**。"""
    return bool(AI_EVIDENCE_RE.search((evidence or "") + " " + (short_name or "")))


def automation_evidence_ok(evidence: str, short_name: str = "") -> bool:
    """no_automated_engagement 的落码闸门: 证据(或标题原文)里必须有 **bot/自动化类词**。"""
    return bool(AUTOMATION_EVIDENCE_RE.search((evidence or "") + " " + (short_name or "")))


# 门表 (**唯一真源**): code -> 判据函数。**没有登记的 code = 无门** (恒真)。
#   为什么用表而不是散落的 if: ① merge 与 llm_review 都遍历它, 新增受门 code 只改一处;
#   ② 守卫能穷举"受门 code ⊆ 闭集" 且 each 判据函数真跑正/reverse。
EVIDENCE_GATES: dict = {
    "content_type_restricted": ctr_evidence_ok,
    "no_ai_generated_content": ai_evidence_ok,
    "no_automated_engagement": automation_evidence_ok,
}


def evidence_ok(code: str, evidence: str, short_name: str = "") -> bool:
    """受门 code 的证据闸门总入口 (**单一真源**); 未登记的 code 视为无门 = True。"""
    fn = EVIDENCE_GATES.get(code or "")
    return True if fn is None else bool(fn(evidence, short_name))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%/+-]", " ", (s or "").lower())).strip()


def map_one(short_name: str, description: str = "") -> dict:
    """单条规则 → {group, code, applies_to, policy, enforcement, evidence} 或 unmapped。"""
    sn = _norm(short_name)
    desc = _norm(description)
    hit = None
    for pat, group, code, ap in PHRASE_MAP:
        if re.search(pat, sn, re.I):          # 先看标题(权威), 再看描述
            hit = (group, code, ap)
            break
    if hit is None:
        for pat, group, code, ap in PHRASE_MAP:
            if re.search(pat, desc, re.I):
                hit = (group, code, ap)
                break
    if hit is None:
        return {"unmapped": short_name}
    group, code, ap = hit
    evidence = (short_name or "")[:160]          # 证据 = 标题原文（schema v1 要求原文子串）
    policy = "unknown"
    for pat in POLICY_CONDITIONAL:
        if re.search(pat, desc, re.I):
            policy = "conditional"
            break
    if policy == "unknown":
        for pat in POLICY_BANNED:
            if re.search(pat, (sn + " " + desc), re.I):
                policy = "banned"
                break
    enf = "unknown"
    for pat, val in ENFORCE:
        if re.search(pat, desc, re.I):
            enf = val
            break
    return {"group": group, "code": code, "applies_to": ap, "policy": policy,
            "enforcement": enf, "evidence": (short_name or "")[:160],
            "matched_text": (description or "")[:160] if hit else ""}


def map_rules(raw: list) -> dict:
    out = {"bans": [], "topic_bans": [], "scope": None, "process": [], "notes": [],
           "unmapped": []}
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        m = map_one(r.get("short_name") or "", r.get("description") or "")
        if "unmapped" in m:
            out["unmapped"].append(m["unmapped"])
            continue
        item = {"code": m["code"], "applies_to": m["applies_to"],
                "enforcement": m["enforcement"], "evidence": m["evidence"]}
        if m["group"] == "bans":
            item["policy"] = m["policy"]
            out["bans"].append(item)
        elif m["group"] == "topic_bans":
            out["topic_bans"].append(item)
        elif m["group"] == "process":
            out["process"].append(item)
        elif m["group"] == "notes":
            out["notes"].append(m["code"])
        else:
            out["scope"] = {"text": m["evidence"]}
    return out


def main() -> int:
    from vibedollar_v2.pipeline import metrics
    c = metrics._conn()
    try:
        rows = c.execute("SELECT display_name, rules_json FROM sub_catalog "
                         "WHERE rules_json IS NOT NULL").fetchall()
        n_sub = n_rule = n_mapped = 0
        from collections import Counter
        code_cnt, unmapped, enf_cnt, pol_cnt = Counter(), Counter(), Counter(), Counter()
        for nm, rj in rows:
            d = rj if isinstance(rj, dict) else json.loads(rj)
            raw = d.get("raw") or []
            if not raw:
                continue
            n_sub += 1
            res = map_rules(raw)
            n_rule += len(raw)
            code_cnt.update(i["code"] for g in ("bans", "topic_bans", "process")
                            for i in res[g])
            code_cnt.update(res["notes"])
            enf_cnt.update(i["enforcement"] for g in ("bans", "topic_bans", "process")
                           for i in res[g])
            pol_cnt.update(i.get("policy", "unknown") for i in res["bans"])
            unmapped.update(res["unmapped"])
            n_mapped += len(raw) - len(res["unmapped"])
        print("sub=%d  规则条数=%d  已映射=%d (%.1f%%)  未映射=%d"
              % (n_sub, n_rule, n_mapped, 100.0 * n_mapped / max(n_rule, 1),
                 n_rule - n_mapped))
        print("\n--- code 命中 (规则条数口径) ---")
        for k, v in code_cnt.most_common(20):
            print("  %-22s %d" % (k, v))
        print("\n--- selfpromo policy 三态分布 ---")
        for k, v in pol_cnt.most_common():
            print("  %-14s %d" % (k, v))
        print("\n--- enforcement 分布 ---")
        for k, v in enf_cnt.most_common():
            print("  %-14s %d" % (k, v))
        print("\n--- 未映射 short_name top15 (→ 提案池, ≥5 命中才提升) ---")
        for k, v in unmapped.most_common(15):
            print("  %-4d %s" % (v, k[:60]))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
