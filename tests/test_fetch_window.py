"""B2-a: 取货窗"只拉更老那段缺口" (fetch_window) —— 纯函数 + 静态守卫 + sqlite 计划。

背景 (2026-09-17 实测, owner "开始"): 原实现对帖是"从最新往回翻 deficit 行", 但缺的恰在**更老**一侧
  → 历史 5,380 次帖取货里 **91% 的行是重复的、41% 的取货入库 0 行**; 评论把 raw = have+缺口 刻意
  翻过前缀, 也白拉 54% 的行 (实测 have=2953/缺 47 → 要 31 页)。
现在: 传 before = 自己已存的最老时间 → 只拉更老那段; 整窗已覆盖 → **直接跳过** (0 请求)。

覆盖:
  W1 无存量 (0/负) → 老行为 (从最新拉)
  W2 ★整窗已覆盖 → "covered" (调用方跳过 = 省掉那 41% 零入库请求)
  W3 只覆盖最近 10 天 → "older", before=已存最老, days=剩的 80 天
  W4 边界: 已存最老 == 窗口下界 → covered (<=, 不是 <)
  W5 days 被原窗口封顶 (已存最老只差 1 小时 → 仍 90 天)
  W6 静态: 执行段把 before 传给两个 roll 调用 + covered 时 continue + 计划里带 post_oldest/comment_oldest
  W7 sqlite: plan() 的 post_oldest = MIN(created_utc) (真读 post_store)
运行: python tests/test_fetch_window.py
"""
import os
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts import shallow_pool_sweep as S  # noqa: E402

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


NOW = 1789620000            # 2026-09-17 的真实 epoch (别用 1e6 —— 会把窗口算到负数)
DAY = 86400
START = NOW - 90 * DAY

print("== W. fetch_window ==")
_w = S.fetch_window(0, NOW, 90)
check("W1 无存量 → newest (从最新拉, days 原样) %s" % (_w,),
      _w == {"mode": "newest", "before": None, "days": 90})
_w = S.fetch_window(-5, NOW, 90)
check("W1b 负数(脏值)也当无存量", _w["mode"] == "newest")
_w = S.fetch_window(NOW - 91 * DAY, NOW, 90)
check("W2 ★整窗已覆盖 → covered (调用方跳过, 不再烧请求) %s" % (_w,),
      _w["mode"] == "covered")
_w = S.fetch_window(NOW - 10 * DAY, NOW, 90)
check("W3 只覆盖最近 10 天 → older: before=已存最老, days=剩的 80 天 %s" % (_w,),
      _w == {"mode": "older", "before": NOW - 10 * DAY, "days": 80})
_w = S.fetch_window(START, NOW, 90)
check("W4 边界: 已存最老 == 窗口下界 → covered (用 <=)", _w["mode"] == "covered")
_w = S.fetch_window(NOW - 3600, NOW, 90)
check("W5 days 被原窗口封顶 (只差 1 小时 → 仍 90 天) %s" % (_w.get("days"),),
      _w["mode"] == "older" and _w["days"] == 90 and _w["before"] == NOW - 3600)

print("== 静态接线 ==")
_SW = open(os.path.join(_ROOT, "scripts", "shallow_pool_sweep.py"), encoding="utf-8").read()
check("W6a 两个 roll 调用都传 before", _SW.count("before=_w[\"before\"]") == 2)
check("W6b covered 时 continue (跳过 = 省请求)",
      'if _w["mode"] == "covered":' in _SW and "gap_skipped += 1" in _SW)
check("W6c 计划里带 post_oldest/comment_oldest",
      '"post_oldest": int(have_oldest.get(key) or 0)' in _SW
      and '"comment_oldest": int(oldest_utc.get(key) or 0)' in _SW)
check("W6d 老计划结构仍在 (have 计数没丢)", 'have[_k] = int(_r[1] or 0)' in _SW)

print("== W7. plan() 的 post_oldest (sqlite 端到端) ==")
db = sqlite3.connect(":memory:")
for t, ddl in (("post_store", "post_id TEXT, sub TEXT, created_utc INT"),
               # P2: fetched_at 是评论时间兜底列 (comment_ts_expr 要读它) —— 测试库必须有,
               # 否则 plan() 的兜底查询会静默失败 → 兜底形同虚设 (G 段守卫也测不出来)
               ("comment_store", "comment_id TEXT, sub TEXT, created_utc INT, fetched_at TEXT"),
               ("product_sub_list", "sub TEXT"),
               ("lead_pool", "subreddit TEXT, status TEXT, delivered_at TEXT, created_at TEXT"),
               ("sub_reserve", "sub TEXT, tier TEXT")):
    db.execute("CREATE TABLE %s (%s)" % (t, ddl))
db.execute("CREATE TABLE sub_catalog (display_name TEXT, subscribers INT, posts_90d INT, "
           "posts_7d INT, comments_90d INT, comments_7d INT)")
db.execute("INSERT INTO sub_catalog VALUES ('old_sub', 1000, 500, 50, -1, -1)")
for i in range(3):
    db.execute("INSERT INTO post_store VALUES (?,?,?)", ("p%d" % i, "old_sub", NOW - (i + 1) * DAY))
db.commit()
_pl = {r["sub"]: r for r in S.plan(db, small_cap=300, tier="all", comments=True, days=90)}
_r = _pl.get("old_sub") or {}
check("W7 plan() 带 post_oldest = MIN(created_utc) = %s" % _r.get("post_oldest"),
      _r.get("post_oldest") == NOW - 3 * DAY)
check("W7b 该 sub 的窗口判定 = older (只覆盖最近 3 天, before=最老那条)",
      S.fetch_window(_r.get("post_oldest") or 0, NOW, 90)["mode"] == "older")

print("== A3-b. 跨 sub 预取接线 (同一个 sweep 脚本) ==")
check("B1 sweep 用 ThreadPoolExecutor 预取, 且只重叠 HTTP (upsert 仍在主线程)",
      "ThreadPoolExecutor" in _SW and "def _prefetch(k: int) -> None:" in _SW
      and "_ex.submit(_fn, _p[\"sub\"]" in _SW)
check("B2 ★受在途数管辖: 默认 (1) → _ex=None → 逐字节退回串行 (零回归)",
      "if _inh > 1:" in _SW and "_inh = arctic_max_inflight()" in _SW)
check("B3 消费预取结果 (两条通道都走 _fu.result())",
      _SW.count("r = _fu.result()") == 2)
check("B4 预取槽用完即丢 + 收尾 shutdown",
      "_pf.pop(_idx, None)" in _SW and "_ex.shutdown(wait=False)" in _SW)
check("B5 预取也会跳过 covered 缺口 (与主循环同口径) 且不碰 deep 深度口径",
      '_w0["mode"] != "covered"' in _SW and '_p.get("comment_mode") != "depth"' in _SW)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
