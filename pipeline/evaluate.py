"""Phase 2-3: Success Pattern Research → Solution Design → Grill → Final Card"""

import json
from pathlib import Path

from pipeline.config import Config
from pipeline.models import NeedClue, SolutionCard, BenchmarkReport
from pipeline.grill import generate_solutions, run_grill_loop, finalize_solution
from pipeline.benchmark import run_benchmark


def _save_log(clue: NeedClue, report: BenchmarkReport, solutions: dict, card: SolutionCard):
    """Auto-save execution log to docs/phase2_log.md"""
    lines = []
    def out(s=""): lines.append(s)

    out("# Phase 2-3 Execution Log")
    out()
    out("## Phase 1 Input (NeedClue)")
    out()
    out(f"| Field | Value |")
    out(f"|:-----|:------|")
    out(f"| need | {clue.need} |")
    out(f"| constraint | {clue.constraint} |")
    out(f"| persona | {clue.persona} |")
    out(f"| angle | {clue.angle} |")
    out(f"| audience_estimate | {clue.audience_estimate} |")
    out(f"| confidence | {clue.confidence}% |")
    if clue.user_ids:
        out(f"| sample_users | {', '.join(clue.user_ids[:5])} |")
    out()

    out("## Phase 2: Success Pattern Research")
    out()
    out(f"Search queries: {len(report.search_queries)}")
    out()
    out(f"### Products Found ({len(report.products)})")
    out()
    for p in report.products:
        verdict_icon = {"promote": "📣", "improve": "🔧", "replace": "🆕", "cost_down": "💰", "unclear": "❓"}.get(p.verdict, "❓")
        out(f"- {verdict_icon} **{p.name}** ({p.category}, {p.status})")
        out(f"  - {p.brief}")
        out(f"  - Solves need: {p.solves_need} | Verdict: {p.verdict}")
        if p.why_still_complains:
            out(f"  - Why still complains: {p.why_still_complains}")
    out()
    out(f"**Recommendation: {report.recommendation}**")
    out()
    out("### Success Patterns")
    for sp in report.success_patterns:
        out(f"- ✅ {sp}")
    out()
    out("### Failure Patterns / Gaps")
    for fp in report.failure_patterns:
        out(f"- ⚠️ {fp}")
    out()
    out(f"### Base Rate")
    out(f"{report.base_rate_estimate}")
    out()
    out(f"### Summary")
    out(f"{report.summary}")
    out()

    options = solutions.get("options", [])
    selected_name = solutions.get("selected", "")
    out("## Phase 3 Step 1: Solution Directions")
    out()
    out(f"Generated {len(options)} directions, selected: **{selected_name}**")
    out()
    for o in options:
        mark = "✅" if o.get("name") == selected_name else "  "
        out(f"{mark} **{o.get('name', '?')}**")
        out(f"  - Core: {o.get('core_idea', '')[:120]}")
        out()
    out()

    out("## Phase 3 Step 2: Grill Loop")
    out()
    for gr in card.grill_rounds:
        out(f"### R{gr.round} — {gr.layer}")
        out()
        for q in gr.questions:
            out(f"- ❓ {q.get('question', '')}")
        revised = gr.revised
        if revised:
            out()
            out(f"  Revision: {revised.get('what_changed', '')[:200]}")
        out()

    out("## Phase 3 Step 3: Final Solution Card")
    out()
    out(f"### Solution\n")
    out(f"{card.solution}\n")
    out(f"### Analogy\n")
    out(f"{card.analogy}\n")
    out(f"### Zero-Cost Verify\n")
    v = card.zero_cost_verify
    if isinstance(v, list):
        for i, step in enumerate(v, 1):
            out(f"{i}. {step}")
    else:
        out(f"{v}")
    out()
    out(f"### Target Audience\n")
    out(f"{card.target_audience}\n")
    out(f"### Key Risk\n")
    out(f"{card.key_risk}\n")
    out("---")
    out(f"*Grill rounds: {len(card.grill_rounds)} | Confidence: {card.confidence}%*")

    import time
    log_path = Path(__file__).parent.parent / "docs" / f"phase2_log_{int(time.time())}.md"
    log_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"    📝 Log saved: docs/{log_path.name}")


def run_phase2(clue: NeedClue, config: Config) -> SolutionCard:
    """Run Phase 2 (benchmark) + Phase 3 (solution → grill → finalize)"""
    print(f"\n{'='*50}")
    print(f"🚀 Phase 2: Success Pattern Research → Phase 3: Solution & Grill")
    print(f"{'='*50}")

    # Phase 2: Success Pattern Research
    report = run_benchmark(clue, config)

    # Guard: abort pipeline if benchmark returned zero products
    if not report.products:
        print(f"\n  ⛔ Phase 2 aborted: benchmark returned 0 products")
        print(f"     recommendation={report.recommendation}, "
              f"search_queries={len(report.search_queries)}")
        raise RuntimeError(
            f"Phase 2 benchmark returned 0 products "
            f"(recommendation={report.recommendation}, "
            f"search_queries={len(report.search_queries)}). "
            f"Cannot proceed to solution generation without competitor data."
        )

    # Phase 3 Step 1: Generate solution directions (now with benchmark context)
    print(f"\n  Phase 3 Step 1: Generating solution directions")
    solutions = generate_solutions(clue, config, benchmark=report)
    options = solutions.get("options", [])
    selected_name = solutions.get("selected", "")
    selected = next((o for o in options if o.get("name") == selected_name), options[0] if options else {})
    print(f"     Generated {len(options)} solution directions")
    print(f"     Selected: {selected_name}")

    # Phase 3 Step 2: Grill loop
    grill_rounds = run_grill_loop(clue, selected, config)

    # Phase 3 Step 3: Finalize
    card = finalize_solution(grill_rounds, config, clue)

    # Persist to DB
    _save_to_db(clue, report, card)

    _save_log(clue, report, solutions, card)
    print(f"\n✅ Phase 2-3 complete")
    return card


def _save_to_db(clue: NeedClue, report, card):
    """Persist Phase 3 results to need_store.db"""
    try:
        from pipeline.store import NeedStore
        # Find the need_id matching this clue (by need_text)
        import sqlite3
        store = NeedStore()
        with sqlite3.connect(str(store.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id FROM needs WHERE need_text=? ORDER BY analyzed_at DESC LIMIT 1",
                (clue.need[:100],)
            ).fetchone()
        need_id = row[0] if row else 0
        if need_id:
            sid = store.record_solution(
                need_id=need_id,
                solution=card.solution,
                analogy=card.analogy,
                zero_cost_verify=str(card.zero_cost_verify),
                target_audience=card.target_audience,
                key_risk=card.key_risk,
                grill_rounds=[{"round": g.round, "layer": g.layer, "questions": g.questions, "revised": g.revised} for g in card.grill_rounds],
                confidence=card.confidence,
            )
            print(f"    💾 Solution saved to DB (id={sid}, need_id={need_id})")
    except Exception as e:
        print(f"    ⚠️ Failed to save solution to DB: {e}")
