#!/usr/bin/env python3
"""关键词工具 (2026-08-22: 词搜共用 — 取词核心短语)。

2026-09-08 (PG 原生收敛 — 用户裁决): **匹配层不再手搓拆词** —
删除 kw_query_windows / 领域锚黑名单 (那是搜索相关性工程, PG 原生
websearch_to_tsquery 已覆盖; 词表由 agent 管, kw_init 约束短名词短语)。
匹配层直接用词原文做 FTS; 本文件保留 kw_query (词搜 ArcticShift title 搜
用 — 长短语 title 搜 0 时截核心) 与 kw_core (fallback)。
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
    """词核心短语 (词搜用 — ArcticShift title 搜索长短语命中 0 → 取核心)。

    "excel formula from text description" → "excel formula" (前 2 非停用词)。
    2026-09-08: 匹配层已不用本函数 (直接用词原文 websearch); 词搜
    (v3_scheduler run_word_searches) 保留 — title 搜索确实需要短短语。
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
