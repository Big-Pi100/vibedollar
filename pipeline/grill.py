"""Phase 2: Solution generation + grill-me iterative loop with convergence check"""

import json
from pathlib import Path

from pipeline.config import Config
from pipeline.llm import call_llm, load_all_prompts
from pipeline.models import NeedClue, GrillRound, SolutionCard, BenchmarkReport, bayesian_update

WORK_DIR = Path(__file__).parent.parent

def _load_kb(kb_name: str) -> str:
    """Load enriched KB with case names and MRR"""
    kb_dir = WORK_DIR / "knowledge" / kb_name
    if not kb_dir.exists():
        return ""
    parts = [f"\n\nKnowledge Base: {kb_name}"]
    for f in sorted(kb_dir.glob("*.yaml")):
        if f.name == "index.yaml":
            continue
        try:
            text = f.read_text(encoding="utf-8")
            cases = []
            for line in text.split("\n"):
                if line.strip().startswith("- "):
                    cases.append(line.strip()[2:].split(" | ")[0][:100])
            if cases:
                parts.append(f"- {f.stem}: {'; '.join(cases[:3])}")
            else:
                parts.append(f"- {f.stem}")
        except:
            parts.append(f"- {f.stem}")
    return "\n".join(parts)


def generate_solutions(clue: NeedClue, config: Config, benchmark: BenchmarkReport = None) -> dict:
    """Step 1 (Phase 3): Generate 2-3 solution directions from NeedClue + benchmark"""
    prompts = load_all_prompts(config)
    inp = (
        f"need: {clue.need}\n"
        f"constraint: {clue.constraint}\n"
        f"persona: {clue.persona}\n"
        f"angle: {clue.angle}\n"
        f"audience_size: {clue.audience_estimate} related Reddit posts\n"
        f"confidence: {clue.confidence:.1f}%\n"
        f"sample_users: {', '.join(clue.user_ids[:5])}"
    )
    if benchmark and benchmark.products:
        prod_summary = "\n".join(
            f"- {p.name} ({p.category}, {p.status}): {p.brief}" for p in benchmark.products[:15]
        )
        success = "\n".join(f"  ✅ {s}" for s in benchmark.success_patterns[:5])
        failures = "\n".join(f"  ⚠️ {f}" for f in benchmark.failure_patterns[:5])
        inp += (
            f"\n\n--- Existing Products in This Space ---\n{prod_summary}\n"
            f"\nSuccess patterns:\n{success}\n"
            f"\nFailure patterns:\n{failures}\n"
            f"\nKey insight: {benchmark.summary}"
        )
    # Knowledge base references
    kb_biz = _load_kb("business-models")
    kb_acq = _load_kb("acquisition")
    kb_tool = _load_kb("toolchains")
    if kb_biz:
        inp += f"\n{kb_biz}"
    if kb_acq:
        inp += f"\n{kb_acq}"
    if kb_tool:
        inp += f"\n{kb_tool}"
    v = call_llm(prompts["solution"], inp, config)
    return v


def run_grill_loop(clue: NeedClue, selected_solution: dict, config: Config) -> list[GrillRound]:
    """Iterative grill loop: ask → revise → check convergence. Max 10 rounds.
    
    Rotates through angles: Technical → Behavioral → Market → User Willingness → Acquisition → (repeat)
    """
    prompts = load_all_prompts(config)
    ctx = (
        f"need: {clue.need}\n"
        f"constraint: {clue.constraint}\n"
        f"persona: {clue.persona}\n"
        f"audience: {clue.audience_estimate} related Reddit posts\n"
    )

    grill_rounds: list[GrillRound] = []
    current = {"solution": selected_solution.get("core_idea", ""), "name": selected_solution.get("name", "Selected")}
    angle_cycle = ["Technical", "Behavioral", "Market", "User Willingness", "Acquisition", "Resolution"]

    print(f"\n  🔥 Grill loop (max 10 rounds)")

    for round_num in range(1, 11):
        angle = angle_cycle[(round_num - 1) % 5]

        # Rounds 1-5 use dedicated prompts, rounds 6+ use resolution
        prompt_key = "grill_resolve" if round_num > 5 else round_num

        # Build previous context to avoid repetition
        prev_context = ""
        if grill_rounds:
            prev_qs = []
            for gr in grill_rounds:
                for q in gr.questions:
                    prev_qs.append(q.get("question", "")[:60])
            prev_context = "\n\nAlready asked (do NOT repeat):\n" + "\n".join(f"  - {q}" for q in prev_qs[-6:])

            last_rev = grill_rounds[-1].revised.get("what_changed", "")
            if last_rev:
                prev_context += f"\nLatest revision: {last_rev[:120]}"

        prompt = prompts["grill"].get(prompt_key, prompts["grill_resolve"]) if isinstance(prompt_key, int) else prompts["grill_resolve"]

        g = call_llm(
            prompt,
            f"Context:\n{ctx}\n\nSolution:\n{json.dumps(current, ensure_ascii=False)}{prev_context}",
            config,
        )
        questions = g.get("questions", [])
        print(f"    R{round_num}({angle}): {len(questions)} questions")
        for q in questions:
            print(f"      ❓ {q.get('question','')[:80]}")

        # Revise
        rv = call_llm(
            prompts["revise"],
            f"Context:\n{ctx}\n\nSolution:\n{json.dumps(current, ensure_ascii=False)}\n\nGrill questions:\n{json.dumps(g, ensure_ascii=False)}{prev_context}",
            config,
        )
        round_rec = GrillRound(round=round_num, layer=angle, questions=questions, revised=rv)
        grill_rounds.append(round_rec)
        current = rv

        # Convergence check (from round 6 onward — after all 5 core angles + 1 resolution covered)
        if round_num >= 6:
            check_inp = (
                f"need: {clue.need}\n"
                f"constraint: {clue.constraint}\n"
                f"persona: {clue.persona}\n\n"
                f"Current solution:\n{current.get('solution', '')[:400]}\n\n"
                f"Is this solution viable as an MVP?"
            )
            check = call_llm(prompts["convergence"], check_inp, config)
            mvp = str(check.get("mvp_viable", False)).lower() == "true"

            if mvp:
                print(f"    ✅ MVP viable after R{round_num} — good enough to test")
                break
            else:
                print(f"    ⚠️ Not MVP-ready: {check.get('rationale', '')[:80]}")

        if round_num == 10:
            print(f"    🛑 Max 10 rounds reached")

    return grill_rounds


def finalize_solution(grill_rounds: list[GrillRound], config: Config, clue: NeedClue) -> SolutionCard:
    """Generate final solution card from grill output"""
    prompts = load_all_prompts(config)

    ctx = (
        f"need: {clue.need}\n"
        f"constraint: {clue.constraint}\n"
        f"persona: {clue.persona}\n"
    )
    grill_summary = json.dumps(
        [{"round": r.round, "layer": r.layer, "revised": {"what_changed": (r.revised.get("what_changed", "") or "")[:120], "solution": (r.revised.get("solution", "") or "")[:100]}} for r in grill_rounds],
        ensure_ascii=False,
    )

    h3f = call_llm(
        prompts["h3_final"],
        f"Context:\n{ctx}\n\nGrill iterations:\n{grill_summary}",
        config,
    )

    card = SolutionCard(
        solution=h3f.get("solution", ""),
        analogy=h3f.get("analogy", ""),
        zero_cost_verify=h3f.get("zero_cost_verify", ""),
        target_audience=h3f.get("target_audience", ""),
        key_risk=h3f.get("key_risk", ""),
        grill_rounds=grill_rounds,
        confidence=clue.confidence,
    )

    # Bayesian update: each grill round that survived is evidence
    updated_conf = clue.confidence
    for gr in grill_rounds:
        # Each round the solution survived and was revised (not killed) = supporting evidence
        lr = 1.2  # base: each round adds modest evidence
        if gr.revised and gr.revised.get("solution", ""):
            lr = 1.3  # meaningful revision = stronger evidence
        updated_conf = bayesian_update(updated_conf, lr)
    card.confidence = round(updated_conf, 1)

    print(f"\n  ✅ Final solution ({len(grill_rounds)} rounds)")
    print(f"     {card.solution[:80]}...")
    print(f"     Bayesian update: {clue.confidence}% → {card.confidence}%")

    return card
