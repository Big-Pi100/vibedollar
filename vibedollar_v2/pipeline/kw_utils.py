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
    """词核心短语 (兼容旧调用 — 保位置截断语义: 前 max_words 个非停用词)。

    v2.1 (2026-09-08): 位置截断撞句首修饰语 ("expensive nail salon" →
    "expensive nail", 语义核心是 "nail salon")。新调用方应改用
    kw_query_windows() 滑动取语义窗口 + FTS 验证; 本函数保留供词搜
    (ArcticShift title 搜) 等无验证条件的旧路径。
    """
    words = [w.lower() for w in kw.split()
             if w.lower() not in _STOPWORDS and len(w) >= 3]
    return " ".join(words[:max_words]) or kw


def kw_query_windows(kw: str, max_words: int = 4) -> list[str]:
    """语义核心窗口候选 (v2.1 — 修复位置截断): 从长尾词滑动取 2-4 词窗口。

    问题 (345 实证): kw_query 取"前 2 个非停用词"是位置截断 — 需求词里修饰语
    (expensive/home/non) 常在句首, 名词核心 (nail salon/gel nail) 在中后 →
    截出 "expensive nail" 无意义前缀 → loose AND 全语料拉噪声。
    方案: 返回按"语义可能性"排序的窗口候选列表, 调用方 (product_match) 逐
    窗口试 FTS phrase 命中, 取第一个有真命中者。纯函数 (不查库)。
    候选策略 (语义核心 = 名词短语, 常见结构):
      1. 完整短语 (去停用后 ≤4 词 或 含介词三元组) — 完整优先
      2. 含介词的三元组 ("press on nails" 类 — on/in/at/for 连接复合概念,
         停用词在中间不该拆)
      3. 去停用后的滑动 2 词窗口 (名词核心相邻对)
      4. 首 2 非停用词 (旧语义兜底)
    """
    _PREP = {"on", "in", "at", "for", "of", "to", "vs", "with", "without", "up"}
    raw = [w.lower() for w in kw.split()]
    words = [w for w in raw if w not in _STOPWORDS and len(w) >= 3]
    cands: list[str] = []

    def _add(s: str) -> None:
        parts = s.split()
        if s and s not in cands and len(parts) >= 2 and all(
                len(p) >= 3 or p in _PREP for p in parts):
            cands.append(s)

    # 1. 完整短语 (去停用后 ≤4 词 — "press on nails" 去停用 2 词但原始含介词)
    if words and len(words) <= max_words:
        _add(" ".join(words))
    # 1b. 原始含介词三元组 (press on nails / dip manicure at home 等)
    for i in range(len(raw) - 2):
        if raw[i + 1] in _PREP and len(raw[i]) >= 3 and len(raw[i + 2]) >= 3:
            _add(" ".join(raw[i:i + 3]))
    # 2. 去停用后的滑动 2 词窗口 (名词核心相邻对)
    for i in range(len(words) - 1):
        _add(" ".join(words[i:i + 2]))
    # 2b. 原词序 2 词窗口 (补 "beta users" 已覆盖; 也兜漏网的)
    for i in range(len(raw) - 1):
        _add(" ".join(raw[i:i + 2]))
    # 3. 首 2 非停用词 (旧 kw_query 语义兜底)
    if words:
        _add(" ".join(words[:2]))
    return cands or [kw]


def kw_core(kw: str) -> str:
    """词核心词 (首个非停用词) — fallback 前缀搜 sub 用。"""
    for w in kw.split():
        w2 = w.lower()
        if w2 not in _STOPWORDS and len(w2) >= 3:
            return w2
    return (kw.split() or [""])[0]
