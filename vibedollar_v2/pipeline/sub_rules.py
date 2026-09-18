"""sub 规则**结构化分析** (2026-09-14) —— 确定性关键词/正则, 零 LLM。

**为什么**: 触达建议里从来没有"分析 sub 的 rules"(owner 2026-09-14 追问)。规则文本此前
连入库都没有(见 `docs/sub-catalog-rules-backfill-plan-20260914.md` §1–§2: 接口返了是我们没取),
更没有结构化。本模块把规则文本抽成**可查询的结构化字段 + 原文证据片段**。

**输入出处(必须区分, 见 `source` 参数)**:
  · `submit_text`      = 版主自写的**发帖须知**(常常直接就是规则列) —— 唯一可产出判定的来源
  · `public_description` = 侧栏**简介**兜底 —— **不是规则**; 实测命中率 0–4/62,
    所以**只允许产出 `points_to_wiki`(指向规则页)**, 不产出任何禁令/数值(宁缺勿猜)

**诚实边界(写进代码, 也要写进消费方文案)**:
  1. 这不是 Reddit 官方 `about/rules.json`(本机 IP 403, P1 已实证), 是版主自写文本;
  2. 关键词**只覆盖少数规则**: 实测门槛类 28% / 软性 26% / points_to_wiki 57%
     —— **没命中 ≠ 没限制**;
  3. 数值**只抽明文写出的**("account must be over 30 days" → 30), 不推断、不猜;
  4. 证据片段必须是原文子串(测试断言), 便于人工核对。

**实测命中率基线(69 条真 submit_text, 2026-09-14 实现后复测 —— 改动正则必须复现这些数)**:
  no_selfpromo 17 / flair_required 12 / points_to_wiki 39 / no_links 6 / nsfw_18 3 /
  megathread 2 / no_selling 1 / no_dm 1 / selfpromo_ratio_pct 1 /
  min_account_age_days 1 (fashionreps 30 天) / min_karma 1 (entrepreneur 10)
  ※ 探索期曾报 no_selling 4 / 账号类 3(混合正则) —— 那版更松, 会把"要求披露所售产品"、
    "negative karma 审核策略"、"已被 no_selfpromo 覆盖的 selling"都算进来。
    精确口径见 docs/sub-catalog-rules-backfill-plan-20260914.md §13.4.1。

**落库码 = canonical (2026-09-18 任务A)**: `analyze()` 的返回值仍是**检测器名**(上表那套 ——
改正则要复现的基线用的也是这套名字); 但**写进 `rule_flags` / `rule_evidence` 之前一律过
`sub_rules_map.canon_code()`**(同一张 alias 表, **不另写映射**) —— 否则同一个库里
`rules_json.structured` 用 canonical、这两列用老名, 消费方按字面量比较必有一边静默失效。
越界(闭集外)不写脏码: 丢弃 + 计数(`canon_off_enum`); `tests/test_rules_leg.py` 的穷举腿
保证"FLAG_PATTERNS 的每个检测器都能归一到闭集内", 新加检测器不登记 alias = 测试红。

**`--stale-codes` (2026-09-18 一次性归一)**: `--missing` 只选"没分析过 / 文本比分析新"的行,
  所以**存量**行里的老名不会被它重写。本模式按 `legacy_codes()`(= FLAG_PATTERNS 里
  `canon_code(c) != c` 的那些, **从闭集反推、不另写名单**)**反查存量行并重跑同一支 `analyze`**
  —— 走的就是本模块自己的写入路径(同一条 UPDATE), 不是手工 UPDATE。
"""
from __future__ import annotations

import json
import re
import time

from vibedollar_v2.pipeline import sub_rules_map as RM

# ── 信号表 (正则经真实语料校准; 见模块头"实测基线") ─────────────────────────
FLAG_PATTERNS: dict[str, list[str]] = {
    "no_selfpromo": [r"self[\s-]?promo", r"\bno promotion", r"\badvertis", r"\bno ads?\b",
                     r"\bspam\b", r"solicit"],
    "no_links": [r"no links?", r"\blink posts?\b", r"external links?", r"\bno url",
                 r"referral", r"affiliate"],
    "no_selling": [r"no selling", r"no buying", r"no transactions", r"marketplace",
                   r"no giveaway", r"no begging"],
    "no_dm": [r"\bno dms?\b", r"do not dm", r"don'?t dm", r"direct message",
              r"private message"],
    "nsfw_18": [r"\b18\+", r"\bnsfw\b", r"over 18"],
    "megathread": [r"stick(?:y|ied)", r"megathread", r"daily thread", r"weekly thread",
                   r"pinned"],
    "points_to_wiki": [r"\bwiki\b", r"/about/rules", r"\brule ?s\b", r"\bguidelines?\b"],
    "flair_required": [r"\bflair\b"],
    # 只收"禁止调研"的**明确**说法 —— 单词 survey/research 实测是噪声
    # (r/petsitting 的 "research local pet sitters" 被误命中), 故不单独收。
    "survey_banned": [r"\bno surveys?", r"surveys? (?:are|is) not", r"\bno (?:research|questionnaires?)\b"],
}
# 简介兜底只允许产出这一个信号(它常常是"规则在 wiki, 自己去看")
WEAK_SOURCE_FLAGS = {"points_to_wiki"}

# ══ canonical 归一 (2026-09-18 任务A: rule_flags / rule_evidence 与 structured 同码) ══
# 真源 = sub_rules_map.CANONICAL_ALIASES / can_code() —— 本模块**不另写一份映射**。
# 为什么: 本模块写的是**检测器老名**(nsfw_18 / megathread / points_to_wiki / no_selling),
#   而 merge_sub_rules 写的 rules_json.structured 已是 canonical; 同一个概念两套名字时,
#   消费方按字面量比较必然有一边静默失效。归一放在**写入边界**, 检测器名不动
#   (--stats 的实测基线、_tools/test_sub_rules.py 用的都是检测器名)。
# evidence 里除下面三个**数值键**外全是 code, 一律过 can_code。
NUMERIC_EVIDENCE_KEYS = ("min_account_age_days", "min_karma", "selfpromo_ratio_pct")


def legacy_codes() -> list[str]:
    """FLAG_PATTERNS 里**已经不是 canonical** 的检测器名 (落库前必须归一的那批)。

    单一真源: FLAG_PATTERNS (检测器) × sub_rules_map.canon_code (闭集 + alias) ——
    **不另写名单**。新加一个检测器而忘了登记 alias, 它自动出现在这里, 由
    tests/test_rules_leg.py 的穷举腿直接判红 (fail-closed, 逼人来归类)。
    """
    return sorted(c for c in FLAG_PATTERNS if RM.canon_code(c) != c)


def canon_flags(flags) -> tuple[list[str], list[str]]:
    """检测器 flags -> (canonical codes, 越界名)。越界**不写脏码**, 由调用方计数。"""
    out: list[str] = []
    bad: list[str] = []
    for c in flags or []:
        k = RM.canon_code(c)
        if not k:
            bad.append(c)
        elif k not in out:
            out.append(k)      # 两个检测器可能落到同一个 canonical (no_selling -> no_soliciting)
    return out, bad


def canon_evidence(ev: dict) -> tuple[dict, list[str]]:
    """evidence 的键同码归一; 数值键(min_* / selfpromo_ratio_pct)原样保留。"""
    out: dict = {}
    bad: list[str] = []
    for k, v in (ev or {}).items():
        if k in NUMERIC_EVIDENCE_KEYS:
            out[k] = v
            continue
        ck = RM.canon_code(k)
        if not ck:
            bad.append(k)
            continue
        out.setdefault(ck, v)  # 归一后撞键: 先到的检测器胜 (与 flags 去重口径一致)
    return out, bad


def _legacy_predicate() -> str:
    """存量行反查谓词: rule_flags 命中旧名, 或 rule_evidence 的键是旧名。

    ⚠️ 经 PgConn (SQLite 到 PG 的桥) 执行, 遵守 db.py:178 的约定: 谓词里
    **不放问号占位符、不放百分号**(会被桥当占位符/格式化符处理)。
    """
    pat = "|".join(re.escape(c) for c in legacy_codes())
    q = chr(34)
    return ("(COALESCE(rule_flags,'') ~ '(^|,)(" + pat + ")(,|$)') "
            "OR (COALESCE(rule_evidence,'') ~ '" + q + "(" + pat + ")" + q + "')")

# 账号时长: 单一正则太脆 (实测 "account MUST be **over** 30 days old" —— "must be" 与
# "over" 是两段词, 一个 alternation 接不上)。改成**两段式**: 先在 account 附近找
# "数字+单位", 再要求这 60 字窗口里出现门槛动词, 否则不算。
_AGE_NEAR = re.compile(r"accounts?[^.\n]{0,60}?(\d{1,4})\s*(day|week|month|year)s?", re.I)
_AGE_ALT = re.compile(r"(\d{1,4})\s*(day|week|month|year)s?\s+old\s+account", re.I)
_AGE_VERB = re.compile(r"must|need|requir|at least|minimum|over|above|older|younger|under|"
                       r"less than|aged", re.I)
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
# 2026-09-15 (P4-②): **`N/M karma` 比值形式** (link/comment 分开要求)。
# 实测 r/fashionreps 的 submit_text 写着 "have at least **10/10 karma**" ——
# 而下面三条正则都要求**单个数字紧邻 karma**, 10 后面是 /10 karma → **静默漏抽**
# (min_karma 恒 None, 不报错)。这是 Reddit 的**常见写法**, 且 schema 里本来就有
# min_link_karma / min_comment_karma 两个字段, 说明设计上就该支持。
_KARMA_RATIO = re.compile(
    r"(?:at least|minimum(?: of)?|need(?:s)?|require(?:s)?|have)\s+"
    r"(\d{1,6})\s*/\s*(\d{1,6})\s*karma", re.I)
# "negative karma" / "zero karma" 不是门槛 → 前置否定词必须排除
_KARMA_PATTERNS = [
    r"(?:at least|minimum(?: of)?|need(?:s)?|require(?:s)?|have)\s+(\d{1,6})\s*(?:link |comment )?karma",
    r"karma\s*(?:>=|of at least|above|over)\s*(\d{1,6})",
    r"(\d{1,6})\s*(?:link |comment )?karma\s*(?:or more|minimum|to post)",
]
_KARMA_NEG_GUARD = re.compile(r"(?:negative|zero|no)\s+karma", re.I)
_RATIO_PATTERNS = [
    r"(?:less than|under|below|no more than|max(?:imum)?(?: of)?)\s*(\d{1,3})\s*%",
    r"(\d{1,3})\s*%\s*(?:self[\s-]?promo|self[\s-]?promotion|your (?:own )?(?:content|posts))",
    r"\b9\s*:\s*1\b",
]


def _snippet(text: str, m: re.Match, span: int = 60) -> str:
    a = max(0, m.start() - span)
    b = min(len(text), m.end() + span)
    return re.sub(r"\s+", " ", text[a:b]).strip()[:160]


def _first(text: str, patterns: list[str]) -> re.Match | None:
    for p in patterns:
        m = re.search(p, text, re.I)
        if m:
            return m
    return None


def analyze(text: str, source: str = "submit_text") -> dict:
    """把规则文本抽成结构化字段。

    source: `submit_text`(可产出全部信号) | `public_description`(只产出 points_to_wiki)。
    返回: {source, flags[], evidence{code: 原文片段}, min_account_age_days,
           min_karma, flair_required, selfpromo_ratio_pct, text_len}
    """
    t = (text or "").strip()
    out: dict = {"source": source, "flags": [], "evidence": {}, "text_len": len(t),
                 "min_account_age_days": None, "min_karma": None,
                 "flair_required": None, "selfpromo_ratio_pct": None}
    if not t:
        out["source"] = "none"
        return out
    allowed = None if source == "submit_text" else WEAK_SOURCE_FLAGS

    for code, pats in FLAG_PATTERNS.items():
        if allowed is not None and code not in allowed:
            continue
        m = _first(t, pats)
        if m:
            out["flags"].append(code)
            out["evidence"][code] = _snippet(t, m)
    if "flair_required" in out["flags"]:
        out["flair_required"] = True

    # 数值只从真规则里抽(简介里的数字多半不是门槛)
    if source == "submit_text":
        for _pat in (_AGE_NEAR, _AGE_ALT):
            _hit = None
            for m in _pat.finditer(t):
                if _AGE_VERB.search(m.group(0)):     # 窗口里必须出现门槛动词
                    _hit = m
                    break
            if _hit:
                try:
                    n = int(_hit.group(1))
                    unit = (_hit.group(2) or "day").lower()
                    out["min_account_age_days"] = n * _UNIT_DAYS.get(unit, 1)
                    out["evidence"]["min_account_age_days"] = _snippet(t, _hit)
                except Exception:  # noqa: BLE001
                    pass
                break
        # 2026-09-15 (P4-②): **先试比值形式** `N/M karma`。
        # 单一 min_karma 取两者**较大**(约束更紧的那个) —— 与模块"冲突取严"一致;
        # 关键词原文完整进 evidence, 便于事后核对 link/comment 各要多少。
        _mr = _KARMA_RATIO.search(t)
        if _mr:
            _pre_r = t[max(0, _mr.start() - 10):_mr.start()]
            if not (_KARMA_NEG_GUARD.search(_pre_r)
                    or _KARMA_NEG_GUARD.search(_mr.group(0))):
                try:
                    out["min_karma"] = max(int(_mr.group(1)), int(_mr.group(2)))
                    out["evidence"]["min_karma"] = _snippet(t, _mr)
                except Exception:  # noqa: BLE001
                    pass
        for p in _KARMA_PATTERNS:
            if out["min_karma"] is not None:   # 比值已命中 → 不再被单值形式覆盖
                break
            m = re.search(p, t, re.I)
            if not m:
                continue
            # 排除"negative/zero karma"这种**不是门槛**的说法 —— 但窗口要窄:
            # 只看匹配本身 + 紧邻 10 字符, 否则会把
            # "Accounts with negative karma need 10 karma" 里真门槛也误杀(实测踩过)。
            pre = t[max(0, m.start() - 10):m.start()]
            if _KARMA_NEG_GUARD.search(pre) or _KARMA_NEG_GUARD.search(m.group(0)):
                continue
            try:
                out["min_karma"] = int(m.group(1))
                out["evidence"]["min_karma"] = _snippet(t, m)
            except Exception:  # noqa: BLE001
                pass
            break
        for p in _RATIO_PATTERNS:
            m = re.search(p, t, re.I)
            if not m:
                continue
            if m.re.pattern.startswith(r"\b9"):
                out["selfpromo_ratio_pct"] = 10          # 9:1 rule
            else:
                try:
                    v = int(m.group(1))
                    if 1 <= v <= 50:                     # 防"100%"这类噪声
                        out["selfpromo_ratio_pct"] = v
                except Exception:  # noqa: BLE001
                    out["selfpromo_ratio_pct"] = None
            if out["selfpromo_ratio_pct"]:
                out["evidence"]["selfpromo_ratio_pct"] = _snippet(t, m)
                break
    return out


# ── 扫描 sub_catalog: 分析 + 回写 ────────────────────────────────────────────

def analyze_all(limit: int = 0, dry: bool = False, only_missing: bool = False,
               only_stale: bool = False) -> dict:
    """扫描 sub_catalog 的 submit_text/description → 结构化字段回写。

    only_missing=True: 只处理"没分析过"或"**文本比分析更新**"的行 —— 后者是关键:
    全量重扫是分批落文本的, 若只判 `rules_analyzed_at IS NULL`, 先到的空行会被标记成
    已分析, 之后真规则落库就再也不会被分析(2026-09-14 实测踩到)。
    only_stale=True: 只处理 `rule_flags` / `rule_evidence` 里**还留着旧 code** 的行 ——
    存量归一用 (判据由 legacy_codes() 从闭集反推, 不另写名单)。
    """
    from vibedollar_v2.pipeline import post_store
    c = post_store._conn()
    stats = {"scanned": 0, "with_submit_text": 0, "with_desc_only": 0, "no_text": 0,
             "flagged": 0, "min_account_age_days": 0, "min_karma": 0,
             "selfpromo_ratio_pct": 0, "samples": [], "canon_renamed": 0,
             "canon_off_enum": 0, "canon_off_enum_kinds": {}}
    try:
        sql = ("SELECT display_name, COALESCE(submit_text,''), "
               "COALESCE(description,''), COALESCE(public_description,'') FROM sub_catalog ")
        if only_missing:
            sql += ("WHERE rules_analyzed_at IS NULL "
                    "OR COALESCE(rules_fetched_at, TIMESTAMP '1970-01-01') "
                    "   > rules_analyzed_at ")
        elif only_stale:
            sql += "WHERE " + _legacy_predicate() + " "
        sql += "ORDER BY subscribers DESC"
        if limit:
            sql += " LIMIT %d" % int(limit)
        rows = c.execute(sql).fetchall()
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        updates = []
        for name, st, desc, pub in rows:
            stats["scanned"] += 1
            st = (st or "").strip()
            if st:
                stats["with_submit_text"] += 1
                r = analyze(st, "submit_text")
            elif (desc or pub or "").strip():
                stats["with_desc_only"] += 1
                r = analyze(desc or pub, "public_description")
            else:
                stats["no_text"] += 1
                r = analyze("", "none")
            # ── 落库前唯一一次 canonical 归一 (检测器名只活在内存里) ──
            _det_flags = list(r["flags"])
            _canon, _bad = canon_flags(_det_flags)
            _ev, _evbad = canon_evidence(r["evidence"])
            for _b in _bad + _evbad:
                stats["canon_off_enum"] += 1
                stats["canon_off_enum_kinds"][_b] = stats["canon_off_enum_kinds"].get(_b, 0) + 1
            if _canon != _det_flags or _ev != r["evidence"]:
                stats["canon_renamed"] += 1
            r = dict(r, flags=_canon, evidence=_ev)
            if r["flags"]:
                stats["flagged"] += 1
            for k in ("min_account_age_days", "min_karma", "selfpromo_ratio_pct"):
                if r[k] is not None:
                    stats[k] += 1
            if len(stats["samples"]) < 5 and r["flags"]:
                stats["samples"].append("r/%s [%s] %s" % (name, r["source"],
                                                          ",".join(r["flags"][:5])))
            updates.append((r["min_account_age_days"], r["min_karma"],
                            r["flair_required"], r["selfpromo_ratio_pct"],
                            ",".join(r["flags"]),
                            json.dumps(r["evidence"], ensure_ascii=False)[:4000],
                            r["source"], now, name))
        if not dry and updates:
            c.executemany(
                "UPDATE sub_catalog SET min_account_age_days=?, min_karma=?, "
                "flair_required=?, selfpromo_ratio_pct=?, rule_flags=?, rule_evidence=?, "
                "rules_analysis_source=?, rules_analyzed_at=? WHERE display_name=?",
                updates)
            c.commit()
        stats["written"] = 0 if dry else len(updates)
        return stats
    finally:
        c.close()


def stats_baseline() -> dict:
    """复现实测基线: 在 `rules_source='submit_text'` 的语料上重算命中率。

    用途 = 验收断言(改正则必须复现模块头那组数), 也是"分析确实生效"的独立证据。
    """
    from vibedollar_v2.pipeline import post_store
    c = post_store._conn()
    out: dict = {"rows": 0, "hits": {}}
    try:
        rows = c.execute(
            "SELECT COALESCE(submit_text,'') FROM sub_catalog "
            "WHERE COALESCE(submit_text,'')<>''").fetchall()
        out["rows"] = len(rows)
        codes = list(FLAG_PATTERNS) + ["min_account_age_days", "min_karma",
                                       "selfpromo_ratio_pct"]
        for code in codes:
            out["hits"][code] = 0
        for (txt,) in rows:
            r = analyze(txt, "submit_text")
            for code in r["flags"]:
                out["hits"][code] = out["hits"].get(code, 0) + 1
            for k in ("min_account_age_days", "min_karma", "selfpromo_ratio_pct"):
                if r[k] is not None:
                    out["hits"][k] += 1
        return out
    finally:
        c.close()


def main() -> int:
    import argparse
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="sub 规则结构化分析 (确定性, 零 LLM)")
    ap.add_argument("--all", action="store_true", help="扫描 sub_catalog 并回写结构化字段")
    ap.add_argument("--missing", action="store_true", help="只处理未分析过的行")
    ap.add_argument("--stale-codes", action="store_true",
                    help="只处理 rule_flags/rule_evidence 里还留着旧 code 的行 (存量 canonical 归一)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--text", default="", help="只对给定文本试跑 (调试; 同时打印检测器名与 canonical)")
    ap.add_argument("--stats", action="store_true", help="复现实测命中率基线")
    a = ap.parse_args()
    if a.text:
        _r = analyze(a.text, "submit_text")
        _c, _bad = canon_flags(_r["flags"])
        _e, _ebad = canon_evidence(_r["evidence"])
        print("检测器 flags : %s" % _r["flags"])
        print("canonical    : %s%s" % (_c, ("  [越界 %s]" % (_bad + _ebad)) if (_bad or _ebad) else ""))
        print(json.dumps(dict(_r, flags=_c, evidence=_e), ensure_ascii=False, indent=1))
        return 0
    if a.stats:
        s = stats_baseline()
        print("真 submit_text 语料 %d 条" % s["rows"])
        for k, v in s["hits"].items():
            print("  %-24s %d" % (k, v))
        return 0
    if a.all or a.missing or a.stale_codes:
        st = analyze_all(limit=a.limit, dry=a.dry, only_missing=a.missing,
                         only_stale=a.stale_codes)
        print("legacy_codes (从闭集反推) = %s" % legacy_codes())
        print(json.dumps(st, ensure_ascii=False, indent=1))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
