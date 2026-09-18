"""Phase 2: Success Pattern Research — benchmark existing products against user need"""

import json
import re
import sqlite3
import time

import requests

from pipeline.config import Config
from pipeline.llm import call_llm, load_all_prompts, load_prompt
from pipeline.models import NeedClue, BenchmarkReport, FoundProduct
from pipeline.search import anysearch


def _extract_products(sr: str, query_text: str, config: Config) -> list[dict]:
    """Given full search results for ONE query, extract products with full context."""
    prompt = load_prompt("extract_products.md", config)
    context = f"Search query: {query_text}\n\nSearch results:\n{sr}"
    v = call_llm(prompt, context, config)
    # Handle multiple return formats: list, {"products":[...]}, or single dict
    if isinstance(v, list):
        products = v
    elif isinstance(v, dict):
        if "products" in v:
            products = v["products"]
        elif "name" in v:
            products = [v]
        else:
            products = list(v.values()) if v else []
    else:
        products = []
    if not isinstance(products, list):
        products = [products]
    return products


_DEDUP_KEYWORDS = ["review", "podcast", "wikipedia", "forum", "discussion", "reddit", "blog post", "article"]


def _is_product(p: dict) -> bool:
    """Filter out non-products like reviews, articles, forum threads."""
    if not isinstance(p, dict):
        return False
    name = (p.get("name", "") or "").lower()
    brief = (p.get("brief", "") or "").lower()
    text = name + " " + brief
    for kw in _DEDUP_KEYWORDS:
        if kw in text:
            return False
    return True


def _search_app_store(query: str, limit: int = 8) -> str:
    """Search iOS App Store via iTunes Search API, return formatted text for _extract_products."""
    try:
        url = "https://itunes.apple.com/search"
        params = {"term": query, "entity": "software", "limit": limit, "country": "US"}
        r = requests.get(url, params=params, timeout=15)
        data = r.json()
        results = data.get("results", [])
        if not results:
            return ""
        
        lines = [f"### App Store results for: {query}"]
        for app in results:
            name = app.get("trackName", "")
            seller = app.get("sellerName", "")
            desc = (app.get("description", "") or "")[:300]
            price = app.get("formattedPrice", "Free")
            rating = app.get("averageUserRating", 0)
            url = app.get("trackViewUrl", "")
            genres = ", ".join(app.get("genres", []))
            lines.append(
                f"\n--- {name} ---\n"
                f"Developer: {seller}\n"
                f"Price: {price}\n"
                f"Rating: {rating:.1f}/5\n"
                f"Category: {genres}\n"
                f"Description: {desc}\n"
                f"URL: {url}"
            )
        return "\n".join(lines)
    except Exception as e:
        print(f"    ⚠️ App Store search failed: {e}")
        return ""


def run_benchmark(clue: NeedClue, config: Config) -> BenchmarkReport:
    """Search for existing products/solutions matching this need, then classify."""
    prompts = load_all_prompts(config)
    ctx = (
        f"need: {clue.need}\n"
        f"constraint: {clue.constraint}\n"
        f"persona: {clue.persona}\n"
        f"angle: {clue.angle}\n"
    )

    print(f"\n  📊 Phase 2: Success Pattern Research")

    # Step 1: LLM generates search queries
    v = call_llm(prompts["benchmark"], ctx, config)
    queries = v.get("search_queries", [])
    
    # Append App Store specific queries (benchmark.md asks for App Store search but anysearch general doesn't cover it well)
    app_store_queries = [
        {"query": f"{clue.need[:60]} app", "target_source": ["appstore"], "rationale": "App Store search for this need"},
        {"query": f"{clue.angle.lower().replace(' ', '')} app free", "target_source": ["appstore"], "rationale": "App Store angle-specific search"},
    ]
    queries.extend(app_store_queries)
    print(f"    Generated {len(queries)} search queries ({len(queries) - 2} LLM + 2 App Store)")

    # Step 2: For each query, search + extract products independently
    # App Store queries use iTunes Search API; others use anysearch
    all_products_raw = []
    for i, q in enumerate(queries):
        query_text = q.get("query", "")
        if not query_text:
            continue
        target = q.get("target_source", [])
        is_app_store = isinstance(target, list) and "appstore" in target
        
        if is_app_store:
            sr = _search_app_store(query_text)
            if not sr:
                continue
            print(f"    [{i+1}/{len(queries)}] 📱 {query_text[:35]}... (App Store, {sr.count('---')} apps)")
        else:
            sr = anysearch(query_text, config, reddit_only=False) or ""
            if not sr:
                continue
            print(f"    [{i+1}/{len(queries)}] {query_text[:35]}... ({len(sr)} chars)")
        
        products = _extract_products(sr, query_text, config)
        for p in products:
            if isinstance(p, dict):
                p["_query"] = query_text
        all_products_raw.extend(p for p in products if isinstance(p, dict))

    # Step 3: Filter + deduplicate by name (case-insensitive)
    seen_names = set()
    unique_products = []
    for p in all_products_raw:
        if not _is_product(p):
            continue
        name = (p.get("name", "") or "").strip().lower()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        unique_products.append(p)

    print(f"    Raw products extracted: {len(all_products_raw)}, unique: {len(unique_products)}")

    # Step 4: For each unique product, judge independently
    verdict_prompt_tpl = load_prompt("verdict_product.md", config)

    for p in unique_products:
        vp = verdict_prompt_tpl.format(
            product_name=p.get("name", ""),
            category=p.get("category", "?"),
            brief=p.get("brief", "")[:200],
            ctx=ctx,
        )
        v = call_llm(vp, "", config)
        p["solves_need"] = v.get("solves_need", p.get("solves_need", ""))
        p["why_still_complains"] = v.get("why_still_complains", "")
        p["verdict"] = v.get("verdict", "unclear")
        print(f"      → {p.get('name','')[:30]:30s} | {p['verdict']:10s} | {p['solves_need']}")

    # Step 5: One final LLM call for patterns + summary only
    product_list = "\n".join(
        f"- {p.get('name','')} ({p.get('verdict','?')}, {p.get('category','?')}): {p.get('brief','')[:100]}"
        for p in unique_products
    )
    pattern_prompt = load_prompt("pattern_analysis.md", config)
    context = f"User need:\n{ctx}\n\nProducts and their verdicts:\n{product_list}"
    analysis = call_llm(pattern_prompt, context, config)

    # Step 6: Build products (verdicts already assigned in Step 4)
    products = []
    for p in unique_products:
        products.append(FoundProduct(
            name=p.get("name", ""),
            category=p.get("category", "other"),
            source=p.get("source", "unknown"),
            url="",
            brief=p.get("brief", ""),
            status=p.get("status", "unknown"),
            solves_need=p.get("solves_need", ""),
            why_still_complains=p.get("why_still_complains", ""),
            verdict=p.get("verdict", "unclear"),
        ))

    report = BenchmarkReport(
        search_queries=[q.get("query", "") for q in queries],
        products=products,
        success_patterns=analysis.get("success_patterns", []),
        failure_patterns=analysis.get("failure_patterns", []),
        recommendation=analysis.get("recommendation", "design_new"),
        summary=analysis.get("summary", ""),
    )

    print(f"    ✅ {len(products)} products after verdict assignment")
    for sp in report.success_patterns:
        print(f"    ✅ Pattern: {sp[:80]}")
    for fp in report.failure_patterns:
        print(f"    ⚠️ Gap: {fp[:80]}")
    verdicts = set(p.verdict for p in products)
    print(f"    🎯 Verdicts: {', '.join(sorted(verdicts))} | Rec: {report.recommendation}")
    print(f"    {report.summary[:120]}")

    # Persist to need_store.db
    try:
        from pipeline.store import NeedStore
        store = NeedStore()
        with sqlite3.connect(str(store.db_path)) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS benchmark_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                need_id INTEGER, product_name TEXT, category TEXT, source TEXT,
                brief TEXT, status TEXT, solves_need TEXT,
                why_still_complains TEXT, verdict TEXT, recommendation TEXT,
                created_at REAL
            )""")
            now = time.time()
            for p in report.products:
                conn.execute(
                    "INSERT INTO benchmark_results (need_id, product_name, category, source, brief, status, solves_need, why_still_complains, verdict, recommendation, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (0, p.name, p.category, p.source, p.brief, p.status, p.solves_need, p.why_still_complains, p.verdict, report.recommendation, now)
                )
        print(f"    💾 Saved {len(report.products)} products to need_store.db")
    except Exception as e:
        print(f"    ⚠️ DB persist failed: {e}")

    # AnySearch 调用统计
    from pipeline.search import print_search_summary
    print()
    print_search_summary(reset=True)

    return report
