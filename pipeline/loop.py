"""Phase 1: Multi-angle root cause analysis — generates structured need clue card"""

import json
import re

from pipeline.config import Config
from pipeline.llm import call_llm, load_all_prompts
from pipeline.context import build_ctx
from pipeline.search import anysearch, extract_user_ids, extract_page, parse_search_results
from pipeline.models import LoopResult, LoopRound, NeedClue, bayesian_update
from pipeline.store import NeedStore
from pipeline.posts import PostStore


def classify_posts(search_text: str, config: Config) -> dict:
    """Classify Reddit search results by intent category"""
    prompt = load_all_prompts(config).get("classify_posts", "")
    if not prompt or len(search_text) < 500:
        return {"classification": [], "summary": {}}
    return call_llm(prompt, search_text[:config.input_chars], config)


def run_loop(post: dict, config: Config, post_db_id: int = None) -> LoopResult:
    prompts = load_all_prompts(config)
    ctx = build_ctx(post)
    result = LoopResult()
    store = NeedStore()
    conf = 0

    post_id = post.get("id", "")
    post_title = post.get("title", "")

    # 1. Register this post
    db_post_id = store.record_post(post_id, title=post_title)

    # 2. Root cause analysis
    print(f"\n{'='*50}")
    print(f"🔍 Root cause analysis")
    print(f"{post_title[:60]}")
    print(f"{'='*50}")

    # 1a. Keyword expansion (M2) — generate broad search keywords before analysis
    from pipeline.modules.keyword_expander import expand_keywords
    ke = expand_keywords(
        seed=post_title or "product",
        context=post.get("body", ""),
        config=config
    )
    # Flatten all keywords for passing to why_question prompt
    all_expanded_kw = []
    for kw_list in [ke.pain_signals, ke.demand_signals, ke.intent_signals,
                    ke.competitor_signals, ke.broad_keywords]:
        all_expanded_kw.extend(kw_list)
    if all_expanded_kw:
        print(f"    📋 M2 expanded {len(all_expanded_kw)} keywords across {len([l for l in [ke.pain_signals, ke.demand_signals, ke.intent_signals, ke.competitor_signals, ke.broad_keywords] if l])} categories")

    print(f"\n  Step 1: Generate hypotheses + search keywords")
    extra = f"\n\nExpanded keywords for reference (use these to inform your hypothesis-specific keywords):\n{chr(10).join(all_expanded_kw[:20])}" if all_expanded_kw else ""
    q1 = (
        f"level: 1\n"
        f"task: analyze this post from multiple angles and find potential root causes\n\n"
        f"post:\n{ctx}{extra}"
    )
    v1 = call_llm(prompts["why_question"], q1, config)

    hypotheses = v1.get("hypotheses", [])
    need = v1.get("need", "")
    constraint = v1.get("constraint", "")
    persona = v1.get("persona", "")

    print(f"    Hypotheses ({len(hypotheses)}):")
    for h in hypotheses:
        print(f"      {h.get('angle')}: {h.get('root_cause','')[:80]}")
    print(f"    Need: {need[:80]}...")
    print(f"    Constraint: {constraint[:80]}...")

    # 2. Search ALL hypotheses with merged keywords
    print(f"\n  Step 2: Search all hypotheses (merged keywords)")
    search_results = {}
    all_found_ids = set()
    all_found_urls = set()
    for h in hypotheses:
        h_kw = h.get("search_keywords", [])
        if not h_kw:
            h_kw = [h.get("angle", "cause").lower().replace("/", " ")]
        print(f"    [{h.get('angle')}]")
        angle_ids = set()
        angle_urls = set()
        angle_text = ""
        # Merge keywords: OR them into one search instead of N separate calls
        merged = " OR ".join(f'"{kw}"' for kw in h_kw[:3])
        sr = anysearch(merged, config) or ""
        parsed = parse_search_results(sr)
        if parsed:
            imported = PostStore().import_parsed_posts(parsed)
            if imported:
                print(f"      📥 Parsed & imported {imported} posts with body+comments")
        kw_ids = extract_user_ids(sr)
        kw_urls = re.findall(r"https?://[^\s\)]+", sr)
        print(f"      merged={merged[:60]} → {len(kw_urls)} posts")
        angle_ids.update(kw_ids)
        angle_urls.update(kw_urls)
        angle_text += f"\n--- {h.get('angle')} ---\n{sr[:config.input_chars // 3]}"
        all_found_ids.update(kw_ids)
        all_found_urls.update(kw_urls)
        store.record_search(merged, need_id=0, angle=h.get("angle", ""),
                            result_count=len(re.findall(r"### \d+\.", sr)))
        hit_count = len(angle_urls)
        search_results[h.get("angle", "")] = {
            "query": " | ".join(h_kw[:3]),
            "results": angle_text[:min(len(angle_text), config.input_chars // 2)],
            "hit_count": hit_count,
        }
        print(f"       total: {hit_count} posts, {len(angle_ids)} users")

    # 3. Evaluate search results — pick best angle based on actual data
    print(f"\n  Step 3: Evaluate search results — pick best angle")
    eval_prompt = (
        f"Based on the search results below, pick the most validated angle for this need.\n\n"
        f"Need: {need}\n"
        f"Constraint: {constraint}\n\n"
        f"Search results per angle:\n"
    )
    for angle_name, sr_data in search_results.items():
        eval_prompt += f"\n--- {angle_name} ({sr_data['hit_count']} posts) ---\n{sr_data['results'][:1500]}\n"
    eval_prompt += "\n\nOutput format:\n{\"selected_angle\": \"...\", \"reason\": \"...\", \"refined_need\": \"...\", \"refined_constraint\": \"...\"}"
    v2 = call_llm(prompts.get("why_evaluate", prompts["why_question"]), eval_prompt, config)
    angle = v2.get("selected_angle", "")
    reason = v2.get("reason", "")
    if v2.get("refined_need"):
        need = v2["refined_need"]
    if v2.get("refined_constraint"):
        constraint = v2["refined_constraint"]

    print(f"    Selected: {angle}")
    print(f"    Reason: {reason[:120]}")
    print(f"    Refined need: {need[:80]}...")
    print(f"    Refined constraint: {constraint[:80]}...")

    # 4. Classify search results by intent
    print(f"\n  Step 4: Classify posts by intent")
    all_search_text = "\n".join(
        sr["results"] for sr in search_results.values()
    )[:config.input_chars]
    classification = classify_posts(all_search_text, config)
    cats = classification.get("summary", {}).get("by_category", {})
    if cats:
        sig_order = {"pain_point": "🔴", "solution_request": "🔴", "purchase_intent": "🟢",
                     "comparison": "🟡", "feature_request": "🟡", "advice_seeking": "🟡",
                     "general_discussion": "⚪", "showcase": "⚪"}
        sorted_cats = sorted(cats.items(), key=lambda x: -x[1].get("count", 0))
        for cat, info in sorted_cats:
            sig = sig_order.get(cat, "⚪")
            print(f"      {sig} {cat}: {info.get('count', 0)} posts")
        top = classification.get("summary", {}).get("top_signals", [])
        for t in top[:3]:
            print(f"      → {t.get('verdict','')}")
    else:
        print(f"      (classification skipped — insufficient data)")
    result.classification = classification

    sr = search_results[angle]["results"]
    print(f"    Using: {angle}")

    # Derive keywords from the chosen hypothesis
    keywords = []
    for h in hypotheses:
        if h.get("angle") == angle:
            keywords = h.get("search_keywords", []) or [angle]
            break
    if not keywords:
        keywords = [angle]

    # 5. Evaluate evidence quality — per-post judgment
    # Prior: start at 10% — the post has real comments, need exists
    conf = 10.0
    
    # Count total unique posts in search evidence
    evidence_text = sr[:config.input_chars // 2]
    
    eval_input = (
        f"selected_root_cause: {constraint}\n"
        f"root_cause_angle: {angle}\n"
        f"current_confidence: {conf:.1f}%\n"
        f"search_evidence:\n{evidence_text}"
    )
    upd = call_llm(prompts["why_evaluate"], eval_input, config)

    judgments = upd.get("judgments", [])
    total_judged = int(upd.get("total_judged", 0))
    total_matched = int(upd.get("total_matched", 0))

    # Fallback if LLM didn't output proper counts
    if total_judged == 0 and judgments:
        total_judged = len(judgments)
        total_matched = sum(1 for j in judgments if j.get("matches"))

    if total_judged > 0:
        match_rate = total_matched / total_judged
        print(f"\n    Per-post judgment: {total_matched}/{total_judged} match ({match_rate*100:.0f}%)")
        
        # Derive consistency from match rate
        if match_rate >= 0.5:
            consistency = "high"
        elif match_rate >= 0.25:
            consistency = "medium"
        elif match_rate >= 0.1:
            consistency = "low"
        else:
            consistency = "very_low"
        
        # Derive evidence strength from absolute match count
        if total_matched >= 10:
            evidence_str = "strong"
        elif total_matched >= 5:
            evidence_str = "moderate"
        elif total_matched >= 2:
            evidence_str = "weak"
        else:
            evidence_str = "very_weak"
        
        # Derive bayes_factor from match rate
        if match_rate >= 0.5 and total_matched >= 5:
            lr = 1.8 + (match_rate - 0.5) * 1.4  # 1.8~2.5
        elif match_rate >= 0.25 and total_matched >= 2:
            lr = 1.3 + (match_rate - 0.25) * 1.6  # 1.3~1.7
        elif match_rate > 0:
            lr = 1.0 + match_rate * 0.2  # 1.0~1.2
        else:
            lr = 0.6
        
        lr = min(max(lr, 0.5), 2.5)
        
        # Print sample judgments
        show = min(5, len(judgments))
        for j in judgments[:show]:
            mark = "✅" if j.get("matches") else "  "
            print(f"      {mark} #{j.get('post_id','?')}: {j.get('reason','')[:70]}")
        if len(judgments) > show:
            print(f"      ... and {len(judgments) - show} more")
            
        print(f"    Consistency: {consistency} ({match_rate*100:.0f}% match rate)")
        print(f"    Evidence: {evidence_str} ({total_matched} matching posts)")
        
    else:
        # Fallback: LLM didn't produce per-post judgments, use old style
        consistency = upd.get("consistency", "unknown")
        evidence_str = upd.get("evidence_strength", "unknown")
        lr = float(upd.get("bayes_factor", 1.0))
        print(f"    ⚠️ No per-post judgments, falling back to overall assessment")
        print(f"    Consistency: {consistency}")
        print(f"    Evidence: {evidence_str}")

    if lr > 0 and conf > 0:
        conf_before = conf
        conf = bayesian_update(conf, lr)
        print(f"    Likelihood ratio: {lr:.2f} → {conf_before:.0f}% → {conf:.1f}%")

    # 6. Persist: need card
    reddit_urls = [url for url in all_found_urls if 'reddit.com' in url]
    need_id = store.record_need(
        post_id=db_post_id,
        need_text=need,
        constraint_text=constraint,
        persona=persona,
        angle=angle,
        confidence=conf,
        keywords=keywords[:25],
        consistency=consistency if consistency != "unknown" else "",
        evidence_strength=evidence_str if evidence_str != "unknown" else "",
        audience_estimate=len(reddit_urls),
    )

    # 7. Persist: comment authors → users + link to need
    comment_users = []
    for cmt in post.get("comments", []) or []:
        author = cmt.get("author", "")
        if author.startswith("u/") and "deleted" not in author:
            uid = store.record_user(author)
            if uid:
                store.link_user(need_id, uid, source="comment")
                comment_users.append(author)
    if comment_users:
        print(f"    Linked {len(comment_users)} comment users: {', '.join(comment_users[:3])}...")

    # 8. Persist: search-found usernames → users + link to need
    search_users = []
    for uid_name in all_found_ids:
        uid = store.record_user(f"u/{uid_name}")
        if uid:
            store.link_user(need_id, uid, source="search")
            search_users.append(uid_name)
    if search_users:
        print(f"    Linked {len(search_users)} search-found users")

    # 9. Persist: found URLs (not as users) — only keep Reddit URLs for relevance
    for url in reddit_urls:
        store.record_url(need_id, url)

    print(f"\n    Total posts found (Reddit only): {len(reddit_urls)}")
    print(f"    Total real users linked: {len(comment_users) + len(search_users)}")

    # 10. Build NeedClue
    all_linked_users = list(set(comment_users + [f"u/{u}" for u in search_users]))
    result.clue = NeedClue(
        need=need,
        constraint=constraint,
        persona=persona,
        angle=angle,
        keywords=keywords[:25],
        confidence=conf,
        user_ids=sorted(all_linked_users),
        audience_estimate=len(reddit_urls),
    )
    result.total_confidence = conf

    # Update the need record with accurate audience estimate
    store.update_need_audience(need_id, len(reddit_urls))

    result.rounds.append(LoopRound(
        level=1,
        question=f"root cause ({angle})",
        answer=constraint[:200],
        keywords=keywords[:5],
        evidence=json.dumps(hypotheses, ensure_ascii=False)[:500] if hypotheses else "",
        confidence=conf,
    ))

    print(f"\n  {'✅' if conf >= 10 else '⚠️'} Confidence: {conf}%")
    print(f"    Need: {need[:80]}...")
    print(f"    Constraint: {constraint[:80]}...")
    print(f"    Persona: {persona[:80]}...")

    # update post status
    if post_db_id:
        PostStore().update_status(post_db_id, "done")

    # import found URLs back to posts.db for future analysis
    imported = PostStore().import_found_urls()
    if imported:
        print(f"    📥 Imported {imported} new posts from search results into posts.db")

    # AnySearch 调用统计
    from pipeline.search import print_search_summary
    print()
    print_search_summary(reset=True)

    print(f"\n✅ Phase 1 complete: {conf}%")
    return result
