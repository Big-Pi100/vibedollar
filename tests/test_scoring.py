"""线索分档与阈值测试。

断言**以 vibelocal/config.py 的真实常量为准**，同时用具体边界值
（19/20/29/30/59/60/61）锁住分档语义，防止阈值被静默漂移。

分档规则（见 vibelocal/pipeline.py::_intent）：
    score >= STRONG_SCORE(60) → "strong"
    score >= MEDIUM_SCORE(30) → "medium"
    否则                      → "weak"
    score <  MIN_SCORE(20)    → 不入池（在 run() 里被过滤，不进 _intent）
"""
import pytest

from vibelocal import config
from vibelocal.pipeline import _intent


def test_threshold_constants_are_ordered():
    # 三个阈值的相对关系必须成立，否则分档无意义
    assert config.MIN_SCORE <= config.MEDIUM_SCORE <= config.STRONG_SCORE


def test_thresholds_match_documented_values():
    # 锁定当前公开值（README/代码注释都按此描述）
    assert config.MIN_SCORE == 20
    assert config.MEDIUM_SCORE == 30
    assert config.STRONG_SCORE == 60


@pytest.mark.parametrize(
    "score, expected",
    [
        (19, "weak"),    # 低于 MIN_SCORE，run() 会丢弃；_intent 仍按 weak 归
        (20, "weak"),    # 恰好等于 MIN_SCORE，入池但 weakest 档
        (29, "weak"),
        (30, "medium"),  # 恰好等于 MEDIUM_SCORE
        (59, "medium"),
        (60, "strong"),  # 恰好等于 STRONG_SCORE
        (61, "strong"),
        (100, "strong"),
        (0, "weak"),
    ],
)
def test_intent_boundaries_explicit_values(score, expected):
    assert _intent(score) == expected


@pytest.mark.parametrize(
    "score, expected",
    [
        (config.STRONG_SCORE - 1, "medium"),
        (config.STRONG_SCORE, "strong"),
        (config.MEDIUM_SCORE - 1, "weak"),
        (config.MEDIUM_SCORE, "medium"),
    ],
)
def test_intent_boundaries_relative_to_constants(score, expected):
    # 若有人改了常量，上面的显式值测试会红，这条描述"正确语义"
    assert _intent(score) == expected


def test_score_below_min_is_dropped_semantics():
    # 复刻 run() 的过阈条件：score < MIN_SCORE → 不入池
    def kept(score: int) -> bool:
        return int(score) >= config.MIN_SCORE

    assert kept(config.MIN_SCORE - 1) is False
    assert kept(config.MIN_SCORE) is True
