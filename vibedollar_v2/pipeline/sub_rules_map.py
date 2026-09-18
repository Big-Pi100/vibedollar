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
CANONICAL_ENUM: dict[str, tuple[str, ...]] = {
    "bans": ("no_selfpromo", "no_links", "no_short_links", "no_low_effort", "no_reposts",
             "no_dm", "no_soliciting", "no_service_offers", "no_fundraising",
             "no_hate_speech", "no_harassment", "no_trolling", "no_personal_attacks",
             "no_misinformation"),
    "topic_bans": ("no_nsfw", "no_piracy", "politics", "no_crime", "no_medical"),
    "process": ("title_format_required", "flair_required", "megathread_required",
                "approval_required", "spoiler_tag_required", "comment_format_required",
                # 2026-09-18 任务B (第二轮): **复立** content_type_restricted。
                #   为什么是 process 组: 它约束的是"**帖子可以是什么形式**"(只允许静态图/
                #   禁视频/禁截图), 与 title_format_required/flair_required 同属
                #   "发帖时对帖子的要求"; 不是行为禁令(bans), 也不是话题禁区(topic_bans)。
                #   为什么这轮能立(09-14 撤过): 09-14 一上线就成垃圾箱(618 条, 45% 拿不出
                #   原文约束词); 现在有**证据门** ctr_evidence_ok() —— 证据里没有具体
                #   内容形式词就**不许**落这个 code (llm_review 与 merge 两边同一支判据)。
                #   规模实测: 8,424 条闭集复跑里 113 条提议它 = 唯一成规模的真新语义。
                "content_type_restricted"),
    "notes": ("be_civil", "sitewide", "moderator_discretion", "read_the_faq", "scope"),
    "gates": ("gate_account_age", "gate_karma"),
}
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
    # B. 仅**提案池收敛** (target 不在闭集内; canon_code 对它们仍返回空 = 仍被拦 + 计数):
    #    值在 PROPOSAL_CANON 里显式登记, 守卫测试保证"alias 的 target 只有这两种身份"。
    "no_ai_content": "no_ai_generated_content",
    "no_bots": "no_automated_engagement",
}
# 只做**提案池收敛**、不落 code 的规范提案名 (不在闭集内)。两个名字是"暂不立码"的提案桶,
#   不是 canonical code; 消费者不会看到它们 (只出现在 structured.proposed)。
PROPOSAL_CANON = frozenset({"no_ai_generated_content", "no_automated_engagement"})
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
    "bans", "topic_bans", "process", "notes", "gates", "by", "group", "code",
    "unknown", "unspecified", "none", "null", "n/a", "reddit_wide",
    "applies_to", "enforcement", "policy", "evidence", "confidence",
    "proposed_code", "proposed", "short_name", "description",
    "ban", "remove", "mod_review", "banned", "conditional", "allowed",
    "post", "comment", "both", "high", "medium", "low",
})
CANONICAL_CODES = frozenset(c for _cs in CANONICAL_ENUM.values() for c in _cs)
CODE_GROUP: dict[str, str] = {c: g for g, cs in CANONICAL_ENUM.items() for c in cs}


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


# ── content_type_restricted 的**证据门** (2026-09-14 撤码的教训; 2026-09-18 任务B 复立) ──
# 为什么必须有: 09-14 它一上线就是全库第一高频 (618 条), 其中 45% 拿不出原文里的具体
#   内容形式词 → 一个近半数站不住的 code 比没有更糟。现在只认证据里真有形式词的:
#   静态图/图/照片/视频/gif/截图/相册/合集/链接帖/文本帖/media。
# **单一真源**: llm_review_sub_rules.py (复核时拦) 与 merge_sub_rules.py (提案升格时拦)
#   都调这一支 —— 两边各写一份迟早分叉。
CTR_EVIDENCE_RE = re.compile(
    r"\b(only|static|image|images|photo|photos|video|videos|gif|gifs|screenshot|screenshots|"
    r"album|compilation|link posts?|text posts?|media)\b", re.I)


def ctr_evidence_ok(evidence: str, short_name: str = "") -> bool:
    """content_type_restricted 的落码闸门: 证据(或标题原文)里必须有**具体内容形式词**。"""
    return bool(CTR_EVIDENCE_RE.search((evidence or "") + " " + (short_name or "")))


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
