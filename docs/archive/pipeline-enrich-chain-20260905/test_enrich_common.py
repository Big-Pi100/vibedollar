"""T01 基础设施测试 — EnrichCheckpoint / 原子写 / Grounding._norm_number。

直接运行：python tests/test_enrich_common.py
也可被 pytest 收集（test_* 函数）。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config
from pipeline.enrich_common import (
    EnrichCheckpoint,
    Grounding,
    _atomic_write_json,
    _atomic_write_text,
)

_tmp_dirs: list = []


def _tmp() -> Path:
    d = Path(tempfile.mkdtemp(prefix="enrich_common_"))
    _tmp_dirs.append(d)
    return d


def _config(tmp: Path) -> Config:
    return Config(
        deepseek_key="test-key",
        prompt_dir=ROOT / "prompts",
        enrich_log_path=str(tmp / "data" / "enrich.log"),
        enrich_checkpoint_path=str(tmp / "data" / "enrich_progress.json"),
    )


def test_atomic_write_text_and_json():
    tmp = _tmp()
    p = tmp / "sub" / "a.txt"
    _atomic_write_text(p, "hello world")
    assert p.read_text(encoding="utf-8") == "hello world"

    pj = tmp / "sub" / "a.json"
    _atomic_write_json(pj, {"a": 1, "b": [2, 3]})
    assert json.loads(pj.read_text(encoding="utf-8")) == {"a": 1, "b": [2, 3]}
    print("[PASS] _atomic_write_text / _atomic_write_json 原子写 roundtrip")


def test_checkpoint_roundtrip_and_idempotent():
    tmp = _tmp()
    cp = EnrichCheckpoint(_config(tmp))
    assert not cp.is_done("snag", "fields")
    assert not cp.is_done("snag", "story")

    cp.mark_done("snag", "fields", statuses={"description": "verified", "url": "ai_generated"})
    cp.mark_done("snag", "story")

    # 重新加载（模拟中断后重跑）：从磁盘读回
    cp2 = EnrichCheckpoint(_config(tmp))
    assert cp2.is_done("snag", "fields")
    assert cp2.is_done("snag", "story")
    assert cp2._state["fields"]["snag"]["statuses"]["description"] == "verified"

    # 重复 mark 幂等
    cp2.mark_done("snag", "story")
    cp3 = EnrichCheckpoint(_config(tmp))
    assert cp3.is_done("snag", "story")
    print("[PASS] checkpoint roundtrip + 幂等")


def test_unresolvable_dedup():
    tmp = _tmp()
    cp = EnrichCheckpoint(_config(tmp))
    cp.mark_unresolvable("snag", "url")
    cp.mark_unresolvable("snag", "url")  # 去重
    assert cp.is_unresolvable("snag", "url")
    assert not cp.is_unresolvable("snag", "description")
    assert len(cp._state["fields"]["snag"]["unresolvable"]) == 1
    # reload 后仍生效
    cp2 = EnrichCheckpoint(_config(tmp))
    assert cp2.is_unresolvable("snag", "url")
    print("[PASS] mark_unresolvable 去重 + reload")


def test_mark_story_failed():
    tmp = _tmp()
    cp = EnrichCheckpoint(_config(tmp))
    cp.mark_story("snag", "story_ngram_fail")
    assert not cp.is_done("snag", "story")  # 失败不置 done，可重试
    cp.mark_done("snag", "story")
    assert cp.is_done("snag", "story")
    print("[PASS] mark_story failed 不置 done")


def test_norm_number():
    g = Grounding()
    assert g._norm_number("$30K") == "30000"
    assert g._norm_number("30,000") == "30000"
    assert g._norm_number("$30,000/mo") == "30000"
    assert g._norm_number("30k") == "30000"
    assert g._norm_number("1.2M") == "1200000"
    assert g._norm_number("$2B") == "2000000000"
    assert g._norm_number("") == ""
    assert g._norm_number("abc") == ""
    assert g._norm_number("~5,000") == "5000"
    print("[PASS] Grounding._norm_number ($30K vs 30,000 统一)")


def test_norm_number_units_not_eating_words():
    """P5/P5b 回归：单字符 K/M/B 后缀必须带词边界；单词后缀正确换算。"""
    g = Grounding()
    # N months 的 m 不能被当 million（P5b HIGH 缺陷）
    assert g._norm_number("18 months") == "18"
    assert g._norm_number("4 months") == "4"
    assert g._norm_number("3 days") == "3"
    assert g._norm_number("2 weeks") == "2"
    # 单词后缀正确换算
    assert g._norm_number("$25 million") == "25000000"
    assert g._norm_number("$25M") == "25000000"
    assert g._norm_number("$25m") == "25000000"
    assert g._norm_number("2 billion") == "2000000000"
    assert g._norm_number("1.2 thousand") == "1200"
    # 既有单字符缩写不回归
    assert g._norm_number("30k") == "30000"
    assert g._norm_number("1.2M") == "1200000"
    assert g._norm_number("$2B") == "2000000000"
    # _norm_source_text 不污染文本（"18 months" 保留原样）
    assert g._norm_source_text("he spent 18 months testing it") == "he spent 18 months testing it"
    assert g._norm_source_text("Revenue is 25 million. Grew to 1.2 thousand users. Hit $30K per month.") \
        == "revenue is 25000000. grew to 1200 users. hit 30000 per month."
    print("[PASS] P5/P5b 回归：N months 不误判 million；单词后缀正常")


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
