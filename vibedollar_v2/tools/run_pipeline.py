#!/usr/bin/env python3
"""v2 完整链路验证 (阶段 1 步骤 8): M3→M-sub→多源→排除→LLM打分→输出。

用法: cd vibedollar_v2 && python tools/run_pipeline.py "photography studio booking software"
"""
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run_pipeline(product: str, max_results: int = 8, keywords: list[str] | None = None):
    from pipeline.config import Config
    from pipeline.llm_scorer import batch_score
    from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
    from vibedollar_v2.pipeline.modules.reddit_collector import (
        collect_multi_source, exclude_delivered,
    )
    from vibedollar_v2.pipeline.providers.anysearch_provider import AnySearchProvider
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from vibedollar_v2.pipeline.providers.prowlo_provider import ProwloProvider

    t0 = time.time()
    from pathlib import Path
    cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
                 prompt_dir=Path(_ROOT) / "prompts")

    # [1] M3 扩词 (keywords 模式跳过)
    kw_angles = None
    if not keywords:
        from pipeline.modules.hypothesis_generator import generate_search_keywords_with_angles
        kw_angles = generate_search_keywords_with_angles(product, cfg)
        keywords = [x["kw"] for x in kw_angles][:10]
    print(f"[1] M3 扩词: {len(keywords)} 词 ({time.time()-t0:.0f}s)")

    # [1.5] M-sub 扩 sub
    subs = expand_subreddits(product, keywords, cfg)
    print(f"[1.5] M-sub: {len(subs)} subs ({time.time()-t0:.0f}s)")
    for s in subs[:5]:
        print(f"      r/{s['sub']:18} {s['size']:8} {s['subscribers'] or '-'}")

    # [2] 多源搜索 (配置驱动)
    providers = []
    if os.getenv("PROWLO_KEY"):
        providers.append(ProwloProvider())
    providers.append(AnySearchProvider())
    providers.append(ArcticShiftProvider())
    posts, meta = collect_multi_source(
        keywords, providers, max_results=max_results, sub_anchors=subs)
    print(f"[2] 多源搜索: {len(posts)} 候选 ({time.time()-t0:.0f}s) | {meta['source_stats']}")

    # [2.5] 排除已交付 (本地 DB 或空)
    delivered = set()  # v2: 接入 mcp_store delivered_log
    remaining = exclude_delivered(posts, delivered)
    print(f"[2.5] 排除已交付: {len(remaining)} 剩余 ({time.time()-t0:.0f}s)")
    if not remaining:
        print("      → 剩余池空, 直接返回 (省 LLM 成本)")
        return []

    # [3] LLM 打分 (动态条数)
    items = [{"id": i, "text": f"{p.title}\n{p.body}"} for i, p in enumerate(remaining)]
    scores = batch_score(items, product, cfg, timeout=60)
    print(f"[3] LLM 打分: {len(scores) if scores else 0} 条 ({time.time()-t0:.0f}s)")

    # [4] 排序/过滤 → 输出
    if scores:
        keep = [(i, s) for i, s in scores.items() if s.get("score", 0) >= 20]
        keep.sort(key=lambda x: -x[1]["score"])
        print(f"[4] 输出: {len(keep)} 条 (score≥20, {time.time()-t0:.0f}s 总耗时)")
        for i, s in keep:
            p = remaining[i]
            print(f"    [{s['score']:3}] {p.subreddit:16} {p.title[:40]}")
            print(f"        → {s.get('reason', '')[:50]}")
        return [remaining[i] for i, _ in keep]
    print("[4] 输出: 0 (打分全失败)")
    return []


if __name__ == "__main__":
    prod = sys.argv[1] if len(sys.argv) > 1 else "photography studio booking software"
    run_pipeline(prod)
