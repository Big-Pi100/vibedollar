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


# 领域锚判定 (2026-09-08 修复): 窗口必须含原始 kw 的领域词 (去掉功能词后的
# 词) — 防 "at home"(at/home 全功能) / "look real"/"give away"(泛词非领域)
# 这类无语义锚窗口。领域词 = kw 里非 _STOPWORDS 非 _FUNC_WORDS 的词 (如
# nails/gel/salon/furniture/couch/declutter/curb/beta/tester)。窗口若不含
# 任何领域词 → 无语义指向, 丢弃 (避免 loose 全拉几万行)。
_FUNC_WORDS = {
    # 代词/指示/存在
    "that", "this", "these", "those", "it", "there", "here", "they", "them",
    "what", "which", "who", "whose", "anyone", "someone", "everyone", "nobody",
    # 情态/系词/助动
    "can", "could", "would", "should", "will", "shall", "may", "might", "must",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did",
    "have", "has", "had", "get", "got", "make", "made", "look", "looks",
    "looking", "seem", "seems", "feel", "feels", "like", "want", "wants",
    "need", "needs", "know", "knows", "think", "thinks", "say", "says",
    # 时态/程度/方式/评价泛词
    "still", "just", "very", "really", "quite", "too", "much", "many", "more",
    "most", "only", "even", "also", "then", "now", "here", "how", "why", "when",
    "real", "really", "actually", "pretty", "kinda", "kind", "sort", "bit",
    # 方位/家居泛词 (无语义锚)
    "at", "home", "in", "on", "up", "down", "out", "off", "over", "under",
    "here", "there", "near", "far", "top", "bottom", "side", "first", "last",
    "next", "new", "old", "big", "small", "good", "bad", "great", "best",
    "easy", "hard", "simple", "fast", "slow", "high", "low", "long", "short",
    "away", "back", "again", "around", "about",
}


def _domain_words(kw: str) -> set[str]:
    """原始 kw 的领域词 (非停用词非功能词) — 语义锚候选。"""
    return {w.lower() for w in kw.split()
            if w.lower() not in _STOPWORDS
            and w.lower() not in _FUNC_WORDS and len(w) >= 3}


def kw_query_windows(kw: str, max_words: int = 4) -> list[str]:
    """语义核心窗口候选 (v2.1 — 修复位置截断 + 2026-09-08 领域锚修复)。

    问题 (345 实证): kw_query 取"前 2 个非停用词"是位置截断 — 需求词里修饰语
    (expensive/home/non) 常在句首, 名词核心 (nail salon/gel nail) 在中后 →
    截出 "expensive nail" 无意义前缀。
    2026-09-08 (用户指正): 原实现产出纯功能词窗口 ("at home"/"that look"/
    "look real"/"give away" — 无语义锚) → loose 全拉爆炸 (7 万+ 行/轮)。
    修复: 候选窗口必须含**原始 kw 的领域词** (如 nails/gel/salon/furniture);
    不含领域词的窗口 (全功能词/泛词) 丢弃。完整短语优先, 再介词三元组
    ("press on nails"), 再领域词相邻窗口。
    """
    _PREP = {"on", "in", "at", "for", "of", "to", "vs", "with", "without", "up"}
    raw = [w.lower() for w in kw.split()]
    domain = _domain_words(kw)
    words = [w for w in raw if w not in _STOPWORDS and len(w) >= 3]
    cands: list[str] = []

    def _add(s: str) -> None:
        parts = s.split()
        if s and s not in cands and len(parts) >= 2 and all(
                len(p) >= 3 or p in _PREP for p in parts):
            # 语义锚: 窗口至少含一个领域词 (kw 的非功能词)
            if any(p in domain for p in parts):
                cands.append(s)

    # 1. 完整短语 (去停用后 ≤4 词 — 含领域锚才加)
    if words and len(words) <= max_words:
        _add(" ".join(words))
    # 1b. 原始含介词三元组 (press on nails / dip manicure at home 等)
    for i in range(len(raw) - 2):
        if raw[i + 1] in _PREP and len(raw[i]) >= 3 and len(raw[i + 2]) >= 3:
            _add(" ".join(raw[i:i + 3]))
    # 2. 去停用后的滑动 2 词窗口 (名词核心相邻对, 含领域锚)
    for i in range(len(words) - 1):
        _add(" ".join(words[i:i + 2]))
    # 3. 若全被领域过滤 (理论: 词全功能词无领域) → 兜底返回原 kw
    return cands or [kw]


def kw_core(kw: str) -> str:
    """词核心词 (首个非停用词) — fallback 前缀搜 sub 用。"""
    for w in kw.split():
        w2 = w.lower()
        if w2 not in _STOPWORDS and len(w2) >= 3:
            return w2
    return (kw.split() or [""])[0]
