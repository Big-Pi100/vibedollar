"""P0-3: 量体一次出四个量纲 (posts_7d/posts_90d/comments_7d/comments_90d) —— 纯函数逆测。

背景 (2026-09-17 owner "直接做 P0-3"):
  C2 量体那一次 fetch_subreddit_posts(limit<=100, days=90) 返回的每帖**本来就带
  num_comments** (provider 映射为 comments_count) → 求和即得评论量纲, 零额外请求。
  量纲是评论目标的**唯一依据** (unified 文档 §3.2: 没有 comments_90d 时评论目标只能
  退化成"纯帽"→ 空转)。

本测试覆盖 (纯函数, 无 DB / 无网络):
  F1  未触页上限 → 不外推 (实际计数)
  F2  触页上限 + 样本覆盖整窗 → 实际计数
  F3  触页上限 + 样本只覆盖 1 天 → 按 90/7 天外推
  F4  **span 下限 0.5 天 → 18,000 天花板** (100 帖挤在 1 小时内)
  F5  空样本 / 全在窗外 → 0, 不炸
  F6  comments_count 缺失/None → 当 0
  F7  ★向后兼容: estimate_90d 与**冻结的旧实现**逐例相同
  F8  7 天窗"被样本覆盖"时不放大 (≠ 简单外推)
  F9  评论量与帖量用**同一比例**外推 (可手算校验)

运行: python tests/test_sub_dimensions.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.backfill_sub_catalog import estimate_90d, estimate_dimensions  # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


NOW = 1_800_000_000          # 固定时间戳: 纯函数测试不依赖真实时钟


def mk_posts(n, span_days, comments=1, end_offset_days=0.0):
    """n 条帖, 最新一条在 NOW-end_offset_days, 从它往前均匀铺 span_days 天。"""
    out = []
    for i in range(n):
        frac = i / max(n - 1, 1)
        t = NOW - int(end_offset_days * 86400) - int(frac * span_days * 86400)
        out.append({"created_utc": t, "comments_count": comments})
    return out


def _old_estimate_90d(posts, days, now_utc):
    """**冻结的旧实现** (2026-09-17 P0-3 之前的 estimate_90d) —— 向后兼容的对照。"""
    lo = now_utc - days * 86400
    in_win = [int(p.get("created_utc") or 0) for p in posts
              if int(p.get("created_utc") or 0) >= lo]
    n = len(in_win)
    if len(posts) < 100:
        return n, False
    if not in_win:
        return 0, True
    newest, oldest = max(in_win), max(min(in_win), lo)
    span_days = max((newest - oldest) / 86400.0, 0.5)
    est = n if span_days >= days else int(round(n * (days / span_days)))
    return max(est, n), True


print("== F1 未触页上限 → 不外推 ==")
_d = estimate_dimensions(mk_posts(30, 30, comments=2), 90, NOW)
check("F1.1 posts_90d = 实际 30", _d["posts_90d"] == 30, str(_d))
check("F1.2 posts_7d = 近 7 天实际条数 (7)", _d["posts_7d"] == 7, str(_d["posts_7d"]))
check("F1.3 comments_90d = 30 帖 x 2 = 60", _d["comments_90d"] == 60, str(_d["comments_90d"]))
check("F1.4 comments_7d = 7 帖 x 2 = 14", _d["comments_7d"] == 14, str(_d["comments_7d"]))
check("F1.5 truncated=False / covered 都是真",
      _d["truncated"] is False and _d["covered_7d"] and _d["covered_90d"])

print("== F2 触页上限 + 样本覆盖整窗 → 实际计数 ==")
_d = estimate_dimensions(mk_posts(100, 90, comments=3), 90, NOW)
check("F2.1 posts_90d = 100 (span=90 ⇒ 已覆盖, 不外推)", _d["posts_90d"] == 100, str(_d["posts_90d"]))
check("F2.2 comments_90d = 300", _d["comments_90d"] == 300, str(_d["comments_90d"]))
check("F2.3 truncated=True", _d["truncated"] is True)

print("== F3 触页上限 + 样本只覆盖 1 天 → 外推 ==")
_d = estimate_dimensions(mk_posts(100, 1, comments=1), 90, NOW)
check("F3.1 posts_90d = 100 x 90/1 = 9000", _d["posts_90d"] == 9000, str(_d["posts_90d"]))
check("F3.2 posts_7d = 100 x 7/1 = 700", _d["posts_7d"] == 700, str(_d["posts_7d"]))
check("F3.3 comments_90d = 100 x 1 x 90 = 9000 (与帖同比例)",
      _d["comments_90d"] == 9000, str(_d["comments_90d"]))

print("== F4 span 下限 0.5 天 → 18,000 天花板 (doc 里的已知上偏) ==")
_d = estimate_dimensions(mk_posts(100, 1 / 24.0, comments=0), 90, NOW)
check("F4.1 span 被抬到 0.5 天", abs(_d["span_days"] - 0.5) < 1e-6, str(_d["span_days"]))
check("F4.2 posts_90d 顶到 18,000 (= 100 x 90/0.5)", _d["posts_90d"] == 18000, str(_d["posts_90d"]))
check("F4.3 posts_7d = 100 x 7/0.5 = 1400", _d["posts_7d"] == 1400, str(_d["posts_7d"]))

print("== F5 边界: 空样本 / 全在窗外 ==")
_d0 = estimate_dimensions([], 90, NOW)
check("F5.1 空样本 → 四个量纲全 0 且不炸",
      (_d0["posts_7d"], _d0["posts_90d"], _d0["comments_7d"], _d0["comments_90d"]) == (0, 0, 0, 0)
      and _d0["truncated"] is False, str(_d0))
_dold = estimate_dimensions(mk_posts(100, 10, end_offset_days=200.0), 90, NOW)
check("F5.2 帖全在 90 天窗外 → 0 (不把窗外算进来)",
      _dold["posts_90d"] == 0 and _dold["comments_90d"] == 0, str(_dold))

print("== F6 comments_count 缺失/None → 当 0 ==")
_mix = mk_posts(10, 10, comments=0)
_mix[0]["comments_count"] = None
_mix[1].pop("comments_count")
_d = estimate_dimensions(_mix, 90, NOW)
check("F6.1 缺失字段不抛且按 0 计", _d["comments_90d"] == 0, str(_d["comments_90d"]))

print("== F7 ★向后兼容: estimate_90d 与冻结旧实现逐例相同 ==")
_fx = [mk_posts(30, 30), mk_posts(100, 90), mk_posts(100, 1), mk_posts(100, 1 / 24.0),
       mk_posts(100, 10, end_offset_days=200.0), [], mk_posts(1, 0.0), mk_posts(100, 45)]
_bad = [i for i, p in enumerate(_fx)
        if estimate_90d(p, 90, NOW) != _old_estimate_90d(p, 90, NOW)]
check("F7.1 8 组样本全部一致 (posts_90d + truncated)", not _bad, str(_bad))

print("== F8 7 天窗被样本覆盖时不放大 ==")
_d = estimate_dimensions(mk_posts(100, 30, comments=2), 90, NOW)
check("F8.1 posts_7d = 近 7 天**实际** 24 条 (不是 100 x 7/30 = 23.3)",
      _d["posts_7d"] == 24, str(_d["posts_7d"]))
check("F8.2 同一份样本的 90 天量仍按 30 天外推 (x3) → 300",
      _d["posts_90d"] == 300, str(_d["posts_90d"]))

print("== F9 二参数 days 生效 (7 天窗口量体) ==")
_d = estimate_dimensions(mk_posts(100, 1, comments=1), 7, NOW)
check("F9.1 days=7 时 posts_90d 字段实际是 7 天外推 = 700",
      _d["posts_7d"] == 700 and _d["posts_90d"] == 700, str(_d))

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
