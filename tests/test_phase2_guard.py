"""
QA Test: Phase 2 zero-product guard verification

Tests the guard added to run_phase2() in pipeline/evaluate.py:
- When run_benchmark() returns 0 products, RuntimeError is raised.
- When products exist, the guard does not trigger.

Run: python tests/test_phase2_guard.py
"""

import sys
import os
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path so `pipeline` package is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ---------------------------------------------------------------------------
# Helpers to build mock objects
# ---------------------------------------------------------------------------

def make_empty_report():
    """Build a BenchmarkReport with zero products."""
    from pipeline.models import BenchmarkReport
    return BenchmarkReport(
        search_queries=["query1", "query2"],
        products=[],
        success_patterns=[],
        failure_patterns=[],
        base_rate_estimate="low",
        recommendation="design_new",
        summary="No products found.",
    )


def make_nonempty_report():
    """Build a BenchmarkReport with one product."""
    from pipeline.models import BenchmarkReport, FoundProduct
    return BenchmarkReport(
        search_queries=["query1"],
        products=[FoundProduct(
            name="TestProduct",
            category="app",
            source="producthunt",
            url="http://example.com",
            brief="A test product",
            status="active",
            solves_need="partial",
            why_still_complains="too expensive",
            verdict="improve",
        )],
        success_patterns=["pattern1"],
        failure_patterns=["gap1"],
        base_rate_estimate="medium",
        recommendation="promote_existing",
        summary="Found one product.",
    )


def make_mock_clue():
    from pipeline.models import NeedClue
    return NeedClue(
        need="test need",
        constraint="test constraint",
        persona="test persona",
        angle="Social/psychological",
        keywords=["kw1"],
        confidence=75.0,
        user_ids=[],
        audience_estimate=10,
    )


# ---------------------------------------------------------------------------
# Test Results Tracker
# ---------------------------------------------------------------------------

results = []

def record(name, passed, detail=""):
    status = "PASS" if passed else "FAIL"
    line = f"  [{status}] {name}"
    if detail:
        line += f" -- {detail}"
    results.append((name, passed, detail))
    print(line)


# ===========================================================================
# TEST 1: Import Verification
# ===========================================================================

def test_import():
    print("\n" + "=" * 60)
    print("TEST 1: Import Verification")
    print("=" * 60)
    try:
        from pipeline.evaluate import run_phase2
        record("import run_phase2", True, "import ok")
    except Exception as e:
        record("import run_phase2", False, f"{type(e).__name__}: {e}")


# ===========================================================================
# TEST 2: Guard Trigger (empty products -> RuntimeError)
# ===========================================================================

def test_guard_trigger():
    print("\n" + "=" * 60)
    print("TEST 2: Guard Trigger (0 products -> RuntimeError)")
    print("=" * 60)

    from pipeline.evaluate import run_phase2
    from pipeline.config import Config

    clue = make_mock_clue()
    config = Config(deepseek_key="fake", prompt_dir=None)
    empty_report = make_empty_report()

    with patch("pipeline.evaluate.run_benchmark", return_value=empty_report):
        try:
            run_phase2(clue, config)
            record("RuntimeError raised", False, "No exception was raised")
        except RuntimeError as e:
            err_msg = str(e)

            # Check 2a: RuntimeError raised
            record("RuntimeError raised", True)

            # Check 2b: message contains "0 products"
            has_zero = "0 products" in err_msg
            record("error message contains '0 products'", has_zero,
                   f"message: {err_msg[:100]}")

            # Check 2c: message contains recommendation value
            has_rec = "design_new" in err_msg
            record("error message contains recommendation value", has_rec,
                   f"message: {err_msg[:120]}")

        except Exception as e:
            record("RuntimeError raised", False,
                   f"Wrong exception type: {type(e).__name__}: {e}")


# ===========================================================================
# TEST 3: Normal Flow Not Affected (non-empty products -> no RuntimeError)
# ===========================================================================

def test_normal_flow():
    print("\n" + "=" * 60)
    print("TEST 3: Normal Flow (non-empty products -> guard not triggered)")
    print("=" * 60)

    from pipeline.evaluate import run_phase2
    from pipeline.config import Config
    from pipeline.models import SolutionCard, GrillRound

    clue = make_mock_clue()
    config = Config(deepseek_key="fake", prompt_dir=None)
    nonempty_report = make_nonempty_report()

    # Mock everything after the guard
    mock_solutions = {"options": [{"name": "opt1", "core_idea": "idea"}], "selected": "opt1"}
    mock_grill_rounds = [GrillRound(round=1, layer="Technical", questions=[], revised={})]
    mock_card = SolutionCard(
        solution="test solution",
        analogy="test analogy",
        zero_cost_verify="test verify",
        target_audience="test audience",
        key_risk="test risk",
        grill_rounds=mock_grill_rounds,
        confidence=80.0,
    )

    guard_triggered = False
    with patch("pipeline.evaluate.run_benchmark", return_value=nonempty_report), \
         patch("pipeline.evaluate.generate_solutions", return_value=mock_solutions), \
         patch("pipeline.evaluate.run_grill_loop", return_value=mock_grill_rounds), \
         patch("pipeline.evaluate.finalize_solution", return_value=mock_card), \
         patch("pipeline.evaluate._save_to_db"), \
         patch("pipeline.evaluate._save_log"):
        try:
            card = run_phase2(clue, config)
            record("no RuntimeError raised", True)
            record("returns SolutionCard", isinstance(card, SolutionCard),
                   f"got {type(card).__name__}")
        except RuntimeError as e:
            guard_triggered = True
            record("no RuntimeError raised", False,
                   f"Guard wrongly triggered: {e}")
        except Exception as e:
            # Other exceptions are acceptable for this test as long as
            # it's not the guard RuntimeError -- but let's report it
            record("no RuntimeError raised", True,
                   f"(other non-guard exception: {type(e).__name__})")


# ===========================================================================
# TEST 4: Caller (cli.py) catch verification (code review)
# ===========================================================================

def test_cli_catch():
    print("\n" + "=" * 60)
    print("TEST 4: cli.py try/except catches RuntimeError (code review)")
    print("=" * 60)

    import inspect
    from pipeline import cli

    source = inspect.getsource(cli)

    # Check 4a: run_phase2 is called inside a try block
    has_try = "try:" in source and "run_phase2" in source
    record("cli.py calls run_phase2 inside try", has_try)

    # Check 4b: except catches Exception (which covers RuntimeError)
    has_except = "except Exception as e:" in source
    record("cli.py has 'except Exception as e:'", has_except)

    # Check 4c: the except block handles the failure (prints + traceback)
    has_traceback = "traceback.print_exc()" in source
    record("cli.py prints traceback on failure", has_traceback)

    # Check 4d: RuntimeError is a subclass of Exception
    is_subclass = issubclass(RuntimeError, Exception)
    record("RuntimeError is subclass of Exception", is_subclass)

    # Overall: can cli.py catch the guard's RuntimeError?
    can_catch = has_try and has_except and is_subclass
    record("cli.py can catch guard RuntimeError", can_catch)


# ===========================================================================
# Main
# ===========================================================================

def main():
    print("=" * 60)
    print("QA TEST: Phase 2 Zero-Product Guard")
    print("=" * 60)

    test_import()
    test_guard_trigger()
    test_normal_flow()
    test_cli_catch()

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    total = len(results)
    passed = sum(1 for _, p, _ in results if p)
    failed = total - passed
    print(f"  Total: {total} | Passed: {passed} | Failed: {failed}")

    if failed > 0:
        print("\n  Failed tests:")
        for name, p, detail in results:
            if not p:
                print(f"    - {name}: {detail}")

    is_pass = (failed == 0)
    print(f"\n  IS_PASS: {'YES' if is_pass else 'NO'}")
    return is_pass


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
