"""T05 每日集成测试 — batch _write_case 成功后增量 enrich 回调。

直接运行：python tests/test_enrich_batch_callback.py
也可被 pytest 收集（test_* 函数）。

全部隔离运行（monkeypatch 网络/LLM/_write_case/enrich_case），
不触碰真实 knowledge/、不调用真实 LLM。
"""
import logging
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config
import pipeline.vibe_product_demo as vpd
import pipeline.enrich_cases as ec

_tmp_dirs: list = []


def _tmp() -> Path:
    d = Path(tempfile.mkdtemp(prefix="enrich_batch_"))
    _tmp_dirs.append(d)
    return d


def _fake_page() -> dict:
    """假官方页：desc/founder 有信号。"""
    return {
        "desc": "TestProd is a productivity tool for teams.",
        "founder_names": ["Jane Doe"],
        "revenue_line": "$10K/mo",
        "monetization": "subscription",
        "growth": "",
        "tools_note": "",
        "signals": "TestProd is a productivity tool for teams. subscription",
        "page_text": "TestProd is a productivity tool for teams. Jane Doe $10K/mo subscription",
    }


def _fake_llm(prompt, ctx, config, max_tokens=None):
    """假 LLM：返回合法 candidate。"""
    return {
        "candidates": [{
            "tagline": "TestProd helps teams track work",
            "founder": "Jane Doe",
            "build_time": "2 months",
            "tools": ["React"],
            "pattern": "fast iteration",
            "confidence": "high",
            "pain_points": [],
            "product_insight": "",
        }]
    }


def _patch_base():
    """monkeypatch 网络/LLM/grounding，保留 _write_case 与 enrich_case 由各用例自控。"""
    vpd.fetch_business_page = lambda slug, name="", timeout=8: _fake_page()
    vpd.anysearch = lambda query, config=None, reddit_only=True: (
        "TestProd is a productivity tool for teams built by Jane Doe."
    )
    vpd.call_llm = _fake_llm
    vpd._grounding_check_v2 = lambda *a, **k: (True, "")


def _make_candidate() -> dict:
    return {
        "id": "testprod",
        "name": "TestProd",
        "revenue": "$10K/mo",
        "slug": "testprod",
        "_rev": 10000,
    }


def _logger() -> logging.Logger:
    log = logging.getLogger("test_enrich_callback")
    log.setLevel(logging.CRITICAL)  # 静音，只看返回值
    return log


def _spy_enrich_case(calls: list):
    """替换 pipeline.enrich_cases.enrich_case 为 spy（记录调用参数并返回 ok）。"""
    def _enrich_case(cid, include_story=True):
        calls.append((cid, include_story))
        return {"status": "ok", "reason": "", "fields": {"updated": ["description"]}, "story": None}
    ec.enrich_case = _enrich_case


def test_write_case_true_triggers_enrich_once():
    tmp = _tmp()
    _patch_base()
    vpd._write_case = lambda case: True  # 新入库
    calls: list = []
    _spy_enrich_case(calls)

    config = Config(deepseek_key="test-key", prompt_dir=ROOT / "prompts")
    outcome, reason = vpd._process_one(config, _make_candidate(), _logger(), "prompt")
    assert outcome == "imported", (outcome, reason)
    # enrich_case 恰好调用一次，参数正确（cid + include_story=True）
    assert calls == [("testprod", True)], calls
    print("[PASS] _write_case=True → enrich_case 调用 1 次且参数 (testprod, include_story=True)")


def test_write_case_false_skips_enrich():
    tmp = _tmp()
    _patch_base()
    vpd._write_case = lambda case: False  # 已存在，重复写入
    calls: list = []
    _spy_enrich_case(calls)

    config = Config(deepseek_key="test-key", prompt_dir=ROOT / "prompts")
    outcome, reason = vpd._process_one(config, _make_candidate(), _logger(), "prompt")
    assert outcome == "skipped", (outcome, reason)
    assert calls == [], f"重复写入不应触发 enrich: {calls}"
    print("[PASS] _write_case=False → 不触发 enrich（避免重复烧 LLM）")


def test_enrich_case_exception_does_not_crash_batch():
    tmp = _tmp()
    _patch_base()
    vpd._write_case = lambda case: True

    def _boom(cid, include_story=True):
        raise RuntimeError("LLM timeout")

    ec.enrich_case = _boom

    config = Config(deepseek_key="test-key", prompt_dir=ROOT / "prompts")
    # 不应抛异常
    outcome, reason = vpd._process_one(config, _make_candidate(), _logger(), "prompt")
    assert outcome == "imported", (outcome, reason)
    print("[PASS] enrich_case 抛异常 → batch 不崩，仍返回 imported")


def _cleanup():
    for d in _tmp_dirs:
        shutil.rmtree(d, ignore_errors=True)
    _tmp_dirs.clear()


def main() -> int:
    tests = [
        func
        for name, func in sorted(globals().items())
        if name.startswith("test_") and callable(func)
    ]
    failed = 0
    for func in tests:
        try:
            func()
        except AssertionError as exc:
            failed += 1
            print(f"[FAIL] {func.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 测试 runner 兜底
            failed += 1
            print(f"[ERROR] {func.__name__}: {exc!r}")
    _cleanup()
    passed = len(tests) - failed
    print(f"\n{passed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
