#!/usr/bin/env python3
"""关键词工具 (2026-08-22: 词搜/匹配共用 — 词表词长短语 sub 内搜+匹配都 0)。

词表词是 5-8 词长尾描述 ("excel formula from text description"):
- ArcticShift title 搜索: 长短语精确匹配 0 → 用核心短语 (2 词)
- FTS5 匹配: 完整短语 MATCH 要求帖含完整短语 → 也用核心短语
两处共用 _kw_query, 保证词搜入库的帖能被 product_match 匹配到。
"""

_STOPWORDS = {"a", "an", "the", "to", "for", "from", "with", "without", "and",
              "or", "of", "in", "on", "how", "what", "where", "why", "reddit",
              "people", "someone", "anyone", "make", "get", "find", "best",
              "free", "online", "tool", "software", "app", "into", "your", "my",
              # 意图动词 (非核心名词, 跳过取核心名词短语)
              "write", "turn", "create", "convert", "explain", "use", "learn",
              "need", "want", "build", "start", "grow", "help", "without",
              "knowing", "anything", "plain", "english", "sentence", "words"}


def kw_query(kw: str, max_words: int = 2) -> str:
    """词核心短语 (长短语 sub 内 title 搜索/FTS 精确匹配命中率低)。

    "excel formula from text description" → "excel formula" (2 词)
    实测: 2 词短语 r/excel 有结果, 3 词精确短语基本无命中。
    """
    words = [w.lower() for w in kw.split()
             if w.lower() not in _STOPWORDS and len(w) >= 3]
    return " ".join(words[:max_words]) or kw


def kw_core(kw: str) -> str:
    """词核心词 (首个非停用词) — fallback 前缀搜 sub 用。"""
    for w in kw.split():
        w2 = w.lower()
        if w2 not in _STOPWORDS and len(w2) >= 3:
            return w2
    return (kw.split() or [""])[0]
