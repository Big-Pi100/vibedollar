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
                "approval_required", "spoiler_tag_required", "comment_format_required"),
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
}
CANONICAL_CODES = frozenset(c for _cs in CANONICAL_ENUM.values() for c in _cs)
CODE_GROUP: dict[str, str] = {c: g for g, cs in CANONICAL_ENUM.items() for c in cs}


def canon_code(code: str) -> str:
    """LLM/历史 code -> canonical code; **不在闭集内(越界)返回空串** (调用方计数+落 unmapped)。"""
    c = (code or "").strip()
    if not c:
        return ""
    c = CANONICAL_ALIASES.get(c, c)
    return c if c in CANONICAL_CODES else ""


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
