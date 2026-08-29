#!/usr/bin/env python3
"""tagline 半截检测 — 公共判定 (clean_cases 与 quality_gate 共用)。

2026-08-29 收官 review 修复: 原黑名单 (TRUNC_TAILS 11 词) 无法穷举
半截尾词 (fr/to/st/ref 等) — 改为「黑名单 + 完整词白名单 + 边界」判定:
  ① 长度落在截断边界 (40/45/50/60/80/120/200) + 结尾词 2-10 字母
  ② 结尾词 ∈ TRUNC_TAILS (已知截断尾词 — 扩充自全库实测) → 半截
  ③ 结尾词 ∉ COMMON_WORDS (完整英文短词) 且为辅音簇/截断形态 → 半截
  ④ 其余 → 完整
"""
from __future__ import annotations

import re

BOUNDARY = {40, 45, 50, 60, 80, 120, 200}

# 已知截断尾词 (扩充自 2026-08-29 全库实测 — 104 条边界 tagline 尾词):
# alte(ernative)/automaticall(y)/boo(king)/brow(ser)/bus(iness)/
# codi(ng)/configu(ration)/cre(ate)/enab(le)/exa(mple)/fr(om)/
# hel(p)/identi(fy)/opt(imize)/plat(form)/pr(oduct?)/qu(est?)/
# rat(e?)/rea(ched?)/ref(erral)/rev(enue)/se(arch?)/skil(ls?)/
# st(ress?)/stora(ge)/studen(t)/sub(scription)/tab(le?)/th(e)/
# trai(n)/trans(act?)/und(er?)/webs(ite)/collaboratio(n)/cur(rency?)
TRUNC_TAILS = {
    # 原 #8 清洗黑名单 (11 词 — 2026-08-29 早)
    "founde", "ema", "tio", "platfor", "managemen", "marketin",
    "automatio", "solutio", "applicatio", "busi", "produc",
    # 扩充自全库实测 (104 条边界 tagline 尾词 — 2026-08-29 收官 review)
    "alte", "automaticall", "boo", "brow", "bus", "busin", "codi",
    "collaboratio", "configu", "cre", "cur", "enab", "exa", "fr", "hel",
    "identi", "inf", "opt", "plat", "pr", "prof", "qu", "rat", "reac",
    "ref", "rev", "se", "skil", "so", "st", "stora", "studen", "sub",
    "tab", "th", "trai", "trans", "und", "webs",
}

# 完整英文短词 (边界 tagline 合法结尾 — 白名单):
COMMON_WORDS = {
    "a", "an", "as", "at", "by", "for", "in", "is", "of", "on", "or",
    "the", "to", "too", "we", "me", "so", "up", "us", "do", "go", "be",
    "alarm", "based", "businesses", "content", "deep", "effective",
    "effects", "engagement", "evolving", "help", "manage", "meal",
    "mongo", "needs", "notion", "optim", "prim", "prayers", "products",
    "providing", "python", "regulator", "referrals", "repl", "salespeople",
    "software", "startups", "subscription", "that", "they", "ui", "user",
    "way", "with", "workers", "users", "platform", "founder", "growth",
    "marketing", "management", "automation", "solution", "application",
}


def is_truncated(t: str) -> bool:
    """tagline 是否半截截断 (True=半截 — 应清空待补)。

    ① 黑名单尾词 (TRUNC_TAILS) — 任意长度恒判 (founde 等明确截断)
    ② 边界长度 + 短辅音簇结尾 — 启发式
    """
    if not t:
        return False
    m = re.search(r"([a-zA-Z']{2,10})$", t)
    if not m:
        return False  # 无字母结尾 (标点) — 不算截断
    w = m.group(1).lower()
    if w in COMMON_WORDS:
        return False
    if w in TRUNC_TAILS:
        return True  # 黑名单 — 任意长度
    if len(t) not in BOUNDARY:
        return False
    # 边界启发式: 短辅音簇结尾 (fr/st/br/pl 等) → 半截
    if len(w) <= 4 and re.match(r"^[bcdfghjklmnpqrstvwxz]+$", w):
        return True
    return False
