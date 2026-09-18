"""P4-2: sub_catalog 分带扫描的**时间窗自适应** (2026-09-18) —— 静态 + 动态守卫。

背景 (为什么必须有这个测试):
  2026-09-15 给"深游标 → 上游 Timeout (伪装 HTTP 422)"配的是**降页阶梯**
  (limit 25→10→5)。2026-09-18 业务机探针 (零写入, 每请求 1~3s) 把这条方向**推翻**:
    同一时间窗下 **limit=5 反而 422, limit=25 却 OK** —— 页越小, 上游要向前凑满
    一页就得跨更长的稀疏区 → 搜索距离更长 → 更容易 Timeout。真正有效的是给
    after 加一个**时间窗上界 before** (实测 after=2017-12-04&before=2018-06-01
    → OK 1.4~2.1s, 25 行); 且可过的窗宽/位置**随带而异** (100-500 带在
    2017-12→2018-06 窗仍 422, 2019-01→2019-07 窗 OK) → 必须**二分自适应**。

覆盖:
  S1-S8 静态: _url 里的 before={win_end} 及位置; DEGRADE_LADDER **不再被调用**;
              窗初始化/二分/复位/兜底逻辑存在; 2026-09-18 的两条修复 (带末端识别 /
              CATALOG_RETRY_SLEEPS 封顶) 未被这次改动覆盖。
  D1-D4 动态 (**真跑 scan()**; stub _get 记录 URL + stub time.sleep):
              D1 首次失败后 URL 出现 before=, 且窗外仍是 before= (窗保持);
              D2 成功页跨过窗前上界后 → 复位为无界, 下一请求 before= 消失;
              D3 连续失败 → 二分收窄到 _WIN_MIN 后**停下** (请求数有限、窗不再变窄);
              D4 默认 180 天窗下 → 由 _fails > 8 兜底停住 (不无限循环)。

运行: python tests/test_band_time_window.py
"""
import contextlib
import io
import os
import sys
import time

try:                                    # Windows 控制台是 GBK: 中文 print 需要 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)               # 与其它 tests 一致: 让 scripts.* 可导入

from scripts import sub_catalog as SC  # noqa: E402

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


with open(os.path.join(_ROOT, "scripts", "sub_catalog.py"), encoding="utf-8") as f:
    _SC = f.read()
# 去掉**注释行**后的代码 (docstring 不算注释 —— 它故意保留"降页"二字的实测叙述)
_CODE = chr(10).join(ln for ln in _SC.splitlines() if not ln.lstrip().startswith("#"))

print("== S. 静态守卫 ==")
check("S1 _url 会拼时间窗上界 before={win_end}",
      "&before={win_end}" in _SC, "URL 里没有 before= 上界")
_i_after = _SC.index("&after={after}")
_i_before = _SC.index("&before={win_end}")
_i_max = _SC.index("&max_subscribers={max_subs}")
check("S1b ★before 位置: after 之后、max_subscribers 之前 (与探针验证过的顺序一致)",
      _i_after < _i_before < _i_max, "顺序 %d/%d/%d" % (_i_after, _i_before, _i_max))
check("S1c 只在有窗且窗 > 游标时才加 (无窗快路径不发 before, 不改变旧行为)",
      "if win_end and win_end > after:" in _SC)

check("S2 ★DEGRADE_LADDER 只剩定义、**不再被任何代码调用** (降页实测有害)",
      _CODE.count("DEGRADE_LADDER") == 1 and "for _lim in" not in _SC,
      "出现 %d 次 / 仍有 _lim 循环" % _CODE.count("DEGRADE_LADDER"))
check("S2b 降页阶梯的失败分支文案已消失 (不再有『降页重试』)",
      "降页重试 (limit" not in _SC and "降页成功 → 本轮后续沿用" not in _SC)

check("S3 窗状态初始化: win_end=0 / CATALOG_WINDOW_SECONDS 默认 180 天 / _WIN_MIN=3600 / _fails=0",
      "win_end = 0" in _SC and "_WIN_MIN = 3600" in _SC and "_fails = 0" in _SC
      and '"CATALOG_WINDOW_SECONDS", 15552000' in _SC,
      "缺初始化之一")
check("S4 ★窗口**二分**收窄 (跨度折半但不低于 _WIN_MIN)",
      "max(_WIN_MIN, _span // 2)" in _SC and "_span > _WIN_MIN" in _SC)
check("S5 ★游标跨过窗前上界 → 复位为无界 (win_end=0) 并打印",
      "after >= win_end" in _SC and "复位为无界" in _SC)
check("S6 ★窗收到最小仍失败 → 打印并停 (不退化成无限重试)",
      "时间窗已收到最小" in _SC and "仍失败 — 停" in _SC)
check("S6b 每次重试前 sleep(2) 并 continue (时间窗自适应路径)",
      "time.sleep(2)" in _SC and "continue" in _SC)
check("S6c ★连续失败 > 8 次兜底停 (病态上游也不空转)",
      "_fails > 8" in _SC and "时间窗自适应连续失败" in _SC)

print("== S. 2026-09-18 的两条既有修复不得被覆盖 ==")
check("S7 ★上游应答无行(data 空且无 error) → 视为带末端 (带末端识别)",
      'not d.get("error")' in _SC and "视为该带末端" in _SC)
check("S8 ★页级退避仍**封顶 10s** 且可 CATALOG_RETRY_SLEEPS 覆盖 (退避只作最终兜底)",
      '"CATALOG_RETRY_SLEEPS", "10 10 10"' in _SC
      and "_sleeps = [10, 10, 10]" in _SC
      and "for _attempt in (20, 40, 60)" not in _SC)

# ── 动态: 真跑 scan() ────────────────────────────────────────────────────────
print("== D. 动态: 真跑 scan() (stub _get / time.sleep) ==")

_AFTER0 = 1512381950        # 10k-50k 卡死带游标 (2017-12-04)
_WIN0_DEFAULT = 15552000    # 代码里的 180 天默认


class _FakeTime:
    """只拦 sleep (测试要瞬完), 其余照旧 (scan 里要用 strftime/localtime)。"""

    def __init__(self):
        self.slept = []

    def sleep(self, s):
        self.slept.append(s)

    def time(self):
        return time.time()

    def strftime(self, *a, **k):
        return time.strftime(*a, **k)

    def localtime(self, *a, **k):
        return time.localtime(*a, **k)


def _num(url, key):
    """从 URL 里取 ?key=123 的值 (无则 0) —— 不用 re, 免得转义噪声。"""
    for tok in url.replace("?", "&").split("&"):
        if tok.startswith(key + "="):
            return int(tok.split("=", 1)[1] or 0)
    return 0


def _run(fail, win0=None, max_pages=10, step=10, rows_n=3, after0=_AFTER0):
    """真跑 scan(dry=True) —— stub _get 记录每个 URL, stub sleep 让它瞬完。

    fail(i, url) -> True 表示第 i 次请求"失败" (返回实测那条 422 体)。
    成功时按 URL 里的 after 造 rows_n 行, 每行间隔 step → 游标每页前进 rows_n*step。
    """
    seen = []
    state = {"i": 0}
    real_get, real_time = SC._get, SC.time

    def fake_get(url):
        i = state["i"]
        state["i"] += 1
        seen.append(url)
        if fail(i, url):
            return {"data": None, "error": "Timeout. Maybe slow down a bit"}
        base = _num(url, "after")
        return {"data": [
            {"display_name": "probe_%d_%d" % (i, k), "subscribers": 1000,
             "created_utc": base + (k + 1) * step} for k in range(rows_n)]}

    SC._get = fake_get
    _ft = _FakeTime()
    SC.time = _ft
    _old = os.environ.get("CATALOG_WINDOW_SECONDS")
    if win0 is None:
        os.environ.pop("CATALOG_WINDOW_SECONDS", None)
    else:
        os.environ["CATALOG_WINDOW_SECONDS"] = str(win0)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            SC.scan(10000, 50000, dry=True, page_limit=25, max_pages=max_pages,
                    interval=0.0, after_start=after0, band="")
    finally:
        SC._get, SC.time = real_get, real_time
        if _old is None:
            os.environ.pop("CATALOG_WINDOW_SECONDS", None)
        else:
            os.environ["CATALOG_WINDOW_SECONDS"] = _old
    return seen, buf.getvalue(), _ft


def _before_of(url):
    return _num(url, "before")


# D1: 第 1 次失败 → 加 180 天窗; 之后成功且游标仍在窗内 → before= 保持
_D1_SEEK, _D1_LOG, _ = _run(lambda i, u: i == 0, max_pages=3, step=10)
# 1 次失败 + max_pages 次成功分页 —— 失败**不推进** page, 所以总请求 = 1 + max_pages
_d1_ok = (len(_D1_SEEK) == 4
          and "before=" not in _D1_SEEK[0]
          and "before=%d" % (_AFTER0 + _WIN0_DEFAULT) in _D1_SEEK[1]
          and "before=" in _D1_SEEK[2])
check("D1 ★首次失败后 URL 出现 before= (180 天窗), 且窗外仍是 before= (请求数 %d)"
      % len(_D1_SEEK), _d1_ok, str([_before_of(u) for u in _D1_SEEK]))
check("D1b 日志能看出**加了多大的窗** (『加时间窗 180 天』)",
      "加时间窗 180 天" in _D1_LOG)

# D2: 窗 = 1 天, 成功页的最后一行恰好跨过窗上界 → 复位为无界 → 下一请求 before= 消失
_D2_SEEK, _D2_LOG, _ = _run(lambda i, u: i == 0, win0=86400, max_pages=3, step=28800)
_d2_ok = (len(_D2_SEEK) == 4
          and _before_of(_D2_SEEK[1]) == _AFTER0 + 86400
          and _before_of(_D2_SEEK[2]) == 0)
check("D2 ★成功页跨过窗前上界 → before= 消失 (复位为无界) (请求数 %d, befores=%s)"
      % (len(_D2_SEEK), [_before_of(u) for u in _D2_SEEK]), _d2_ok, str(_D2_SEEK))
check("D2b 复位有一行可归因的日志", "复位为无界" in _D2_LOG)

# D3: 一直失败 + 小窗 (4h) → 二分 14400→7200→3600, 到 _WIN_MIN 仍失败 → 停
_D3_SEEK, _D3_LOG, _D3_FT = _run(lambda i, u: True, win0=14400, max_pages=50)
_d3_spans = [(_before_of(u) - _AFTER0) for u in _D3_SEEK if _before_of(u)]
check("D3 ★连续失败二分到 _WIN_MIN 后**停下** (请求 %d 次, 窗跨度 %s)"
      % (len(_D3_SEEK), _d3_spans),
      len(_D3_SEEK) <= 12 and bool(_d3_spans) and min(_d3_spans) == 3600
      and max(_d3_spans) <= 14400 and _d3_spans == sorted(_d3_spans, reverse=True),
      "d3=%s" % (_d3_spans,))
check("D3b 收窄过程可见 (『时间窗收窄到』) 且收不动时明说 (『时间窗已收到最小』)",
      "时间窗收窄到" in _D3_LOG and "时间窗已收到最小" in _D3_LOG)
check("D3c 窗**不会**窄过 _WIN_MIN (3600s) —— 重试前 sleep(2) 而非死循环",
      all(s >= 3600 for s in _d3_spans) and _D3_FT.slept.count(2) >= 1)

# D4: 默认 180 天窗 + 一直失败 → 走 _fails > 8 兜底, 也停 (不无限循环)
_D4_SEEK, _D4_LOG, _ = _run(lambda i, u: True, max_pages=100)
check("D4 ★默认窗下一直失败 → _fails > 8 兜底停 (请求 %d 次, 远小于 max_pages=100)"
      % len(_D4_SEEK),
      len(_D4_SEEK) <= 12 and "时间窗自适应连续失败" in _D4_LOG
      and "未到末尾" in _D4_LOG,
      "d4 seeks=%d log_tail=%r" % (len(_D4_SEEK), _D4_LOG[-200:]))

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
