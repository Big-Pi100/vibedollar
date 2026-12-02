"""主流程 —— 把一句产品描述变成一批带分数的线索。

    产品描述
      → 英文化（Reddit 是英文社区）
      → 供需分析（你的供给 vs 他们要的东西）
      → 扩展搜索词 + 定位版块
      → 在 ArcticShift 上检索
      → 去掉已经看过的
      → LLM 逐条打分：这个人是不是正在要你卖的东西
      → 入池

每一步都复用引擎里现成的实现，这里只负责串起来。
"""
import time

from vibelocal import collect as _collect
from vibelocal import store as _store
from vibelocal.config import (
    KEYWORD_QUERIES, MAX_SCORE_BATCH, MAX_SUBS, MIN_SCORE, MEDIUM_SCORE,
    STRONG_SCORE, PER_QUERY_LIMIT, SCORE_TIMEOUT, SEARCH_DEADLINE,
    SWEEP_DAYS, SWEEP_LIMIT, engine_config,
)


def _intent(score: int) -> str:
    if score >= STRONG_SCORE:
        return "strong"
    if score >= MEDIUM_SCORE:
        return "medium"
    return "weak"


def run(product: str, settings, conn, sub_id: int | None = None,
        deadline_sec: float = SEARCH_DEADLINE, log=print) -> dict:
    """跑一轮。返回统计 dict。"""
    t0 = time.time()
    cfg = engine_config(settings)

    from pipeline.modules.hypothesis_generator import (
        analyze_supply_demand, generate_search_keywords_with_angles, translate_product,
    )
    from pipeline.domain_subs import match_subreddits
    from pipeline.llm_scorer import batch_score

    stats = {"product": product, "posts": 0, "fresh": 0, "scored": 0,
             "kept": 0, "inserted": 0, "keywords": 0, "subreddits": 0,
             "meta": {}, "skipped": ""}

    # [1] 英文化
    product_en = product
    try:
        product_en = translate_product(product, cfg) or product
    except Exception as e:
        log(f"  · 翻译跳过（{type(e).__name__}），按原文处理")
    if product_en != product:
        log(f"  · 英文表述: {product_en}")

    # [2] 供需分析 —— 让扩词瞄准"需求侧"的人，而不是同行在讲方法论
    supply_demand = None
    try:
        supply_demand = analyze_supply_demand(product_en, cfg)
    except Exception as e:
        log(f"  · 供需分析跳过（{type(e).__name__}）")

    # [3] 扩词
    keywords: list[str] = []
    try:
        kw_angles = generate_search_keywords_with_angles(
            product_en, cfg, supply_demand=supply_demand) or []
        keywords = [x["kw"] for x in kw_angles if x.get("kw")]
    except Exception as e:
        log(f"  · 扩词失败（{type(e).__name__}）: {e}")
        stats["skipped"] = "keyword expansion failed"
        return stats

    if not keywords:
        stats["skipped"] = "no keywords"
        return stats
    stats["keywords"] = len(keywords)
    log(f"  · 扩展词 {len(keywords)} 个: {', '.join(keywords[:6])}{'…' if len(keywords) > 6 else ''}")

    # [4] 版块
    subs = match_subreddits(keywords, top_n=MAX_SUBS) or []
    stats["subreddits"] = len(subs)
    if not subs:
        stats["skipped"] = "no subreddits matched"
        return stats
    log(f"  · 版块 {len(subs)} 个: r/{', r/'.join(subs)}")

    # [5] 检索
    posts, meta = _collect.collect(
        subs, keywords=keywords, deadline_sec=deadline_sec,
        sweep_limit=SWEEP_LIMIT, sweep_days=SWEEP_DAYS,
        max_subs=MAX_SUBS, max_keywords=KEYWORD_QUERIES, per_query=PER_QUERY_LIMIT)
    stats["posts"] = len(posts)
    stats["meta"] = meta
    log(f"  · 扫了 {meta['sweeps']} 个版块 + {meta['kw_queries']} 次定向查询，"
        f"拿到 {len(posts)} 条候选"
        + (f"（{meta['stopped']} 提前收工）" if meta.get("stopped") else ""))
    if meta.get("failed_subs"):
        log(f"  · 这些版块没取到（多为版块太大，ArcticShift 会超时）: "
            f"r/{', r/'.join(meta['failed_subs'])}")

    if not posts:
        return stats

    # [6] 去重 —— 看过的帖子不再重复打分（省 token）
    seen = _store.seen_hashes(conn)
    fresh = [p for p in posts if _store.url_hash(p["url"]) not in seen]

    # 按互动量取前 N 条送打分：热帖更可能有真人回应
    if len(fresh) > MAX_SCORE_BATCH:
        fresh.sort(key=lambda p: (p.get("score") or 0) + (p.get("comments_count") or 0),
                   reverse=True)
        fresh = fresh[:MAX_SCORE_BATCH]

    stats["fresh"] = len(fresh)
    if not fresh:
        log("  · 候选全都是看过的，本轮没有新东西")
        return stats

    # [7] 打分
    items = [
        {"id": i, "text": f"{p.get('title','')}\n{p.get('body','')}"[:4000],
         "comments": ""}
        for i, p in enumerate(fresh)
    ]
    scores = batch_score(items, product_en, cfg,
                         timeout=SCORE_TIMEOUT, supply_demand=supply_demand) or {}
    stats["scored"] = len(scores)
    log(f"  · 打分完成 {len(scores)}/{len(fresh)} 条")

    # [8] 过阈入池
    keep = []
    for i, s in scores.items():
        sc = int(s.get("score") or 0)
        if sc < MIN_SCORE:
            continue
        p = fresh[i]
        keep.append({
            "url": p["url"],
            "title": p.get("title", ""),
            "subreddit": p.get("subreddit", ""),
            "author": p.get("author", ""),
            "score": sc,
            "intent": _intent(sc),
            "reason": s.get("reason", ""),
        })
    keep.sort(key=lambda r: -r["score"])
    stats["kept"] = len(keep)

    if sub_id is not None and keep:
        stats["inserted"] = _store.save_leads(conn, sub_id, keep)

    # [9] 所有看过的都记账（包括被淘汰的，否则下轮重复打分）
    _store.mark_seen(conn, [_store.url_hash(p["url"]) for p in fresh])

    stats["elapsed"] = round(time.time() - t0, 1)
    return stats
