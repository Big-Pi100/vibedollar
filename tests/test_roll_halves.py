"""A3-c: _roll 的"半窗并行" (split=True) —— 假 _get, 不碰网络。

背景 (2026-09-17 画像): P2 一次 40 请求的小段里 **SSL read 79.15s** vs DB execute 2.62s
  → 取货 I/O 受限; 页与页不能并行 (下一页游标依赖上一页), 只有**半窗与半窗**能并行。
上一版 bug 与修法: 每半窗 cap 写成 cap//2+1 → 新半窗多翻一页把配额塞满 → 老半窗被 [:cap] 截掉
  (实测"最老行仍≈现在")。现在 = cap//2, 且 split 必须**调用方显式**要 (默认 False)。

覆盖:
  S1 split=True + 在途 2 → 结果**同时含新半窗与老半窗**的行 (min 落在 mid 之下)
  S2 无重复 id, 且 ≤cap
  S3 ★逆测: 在途 1 (或 split=False) → 只有最新那一段 (min > mid)
  S4 窗太窄 (<2 天) → 不拆也正常返回
  S5 静态: sweep 两处 roll 传 split=True; provider 默认 False 且每半窗用 cap//2
运行: python tests/test_roll_halves.py
"""
import os
import sys
import time
import urllib.parse

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from vibedollar_v2.pipeline.providers import arctic_shift_provider as ASP  # noqa: E402

PASSED = 0
FAILED = 0
NOW = int(time.time())
DAY = 86400
A = NOW - 90 * DAY
MID = A + (NOW - A) // 2


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def fake_get(url, **kw):
    """假上游 (真实翻页契约): 返回 (after, before) 窗内、before 之下最新的前 limit 行。"""
    p = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    after = int(p.get("after") or 0)
    before = int(p.get("before") or NOW)
    limit = int(p.get("limit") or 100)
    rows, t = [], before - 60
    while len(rows) < limit and t > after:
        rows.append({"id": "t%d" % t, "created_utc": t, "title": "x", "selftext": "",
                     "author": "a", "subreddit": "s", "permalink": "/r/s/x",
                     "num_comments": 0, "score": 1})
        t -= 60
    return {"data": rows}


_orig = ASP._get
ASP._get = fake_get
prov = ASP.ArcticShiftProvider()
try:
    print("== S. _roll 半窗并行 ==")
    os.environ["ARCTIC_MAX_INFLIGHT"] = "2"
    _r = prov._roll("posts", "x", days=90, cap=200, after=A, split=True)
    _ts = [int(x["created_utc"]) for x in _r]
    check("S1a split=True: 拿到行且 <=cap (%d)" % len(_r), 0 < len(_r) <= 200)
    check("S1b ★两个半窗都在: max>mid 且 min<mid (max=%d mid=%d min=%d)"
          % (max(_ts), MID, min(_ts)), max(_ts) > MID and min(_ts) < MID - 3600)
    check("S2 无重复 id", len(_ts) == len(set(_ts)))
    os.environ["ARCTIC_MAX_INFLIGHT"] = "1"
    _r1 = prov._roll("posts", "x", days=90, cap=200, after=A, split=True)
    _t1 = [int(x["created_utc"]) for x in _r1]
    check("S3 ★逆测: 在途 1 → 只有最新那一段 (min=%d)" % min(_t1), min(_t1) > MID)
    _r2 = prov._roll("posts", "x", days=90, cap=200, after=A, split=False)
    check("S3b split=False (老行为) → 同样只有最新段",
          min(int(x["created_utc"]) for x in _r2) > MID)
    os.environ["ARCTIC_MAX_INFLIGHT"] = "2"
    _r3 = prov._roll("posts", "x", days=2, cap=200, after=NOW - 2 * DAY, split=True)
    check("S4 窗太窄 (2 天) 不拆也正常", 0 < len(_r3) <= 200)
finally:
    ASP._get = _orig
    os.environ.pop("ARCTIC_MAX_INFLIGHT", None)

_SW = open(os.path.join(_ROOT, "scripts", "shallow_pool_sweep.py"), encoding="utf-8").read()
_PR = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "providers",
                        "arctic_shift_provider.py"), encoding="utf-8").read()
check("S5 静态: sweep 两处 roll 传 split=True; provider 默认 False 且每半窗 cap//2",
      _SW.count("split=True)") == 2 and "split: bool = False" in _PR
      and "_hc = max(1, cap // 2)" in _PR)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
