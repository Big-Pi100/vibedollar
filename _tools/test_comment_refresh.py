#!/usr/bin/env python3
"""白盒: sub_pull.refresh_stale_comments (① sub 锚点评论刷新)。

背景: 评论语料停增 (线上最后写入 2026-09-10) — enqueue_bulk_pull 跳过已在池
sub, 只有新加 sub 才有新评论。本测试用假 provider/假陈旧表验证:

  A) 陈旧判定 + 优先级: 从未拉过的最优先, 其次最久未拉
  B) 每轮上限 max_subs (锚点 207 → 分多轮)
  C) 429 守卫: 撞限流立即结束整轮 (不继续打 API)
  D) 熔断 open → 停止 (不打 API)
  E) 单 sub 异常隔离 (其余继续) + 错误留档
  F) dry-run 不打 API (只报下一批)
  G) 新鲜 sub 不重拉

用法: python _tools/test_comment_refresh.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "sqlite")

from vibedollar_v2.pipeline import sub_pull as sp  # noqa: E402
from vibedollar_v2.pipeline import post_store as ps  # noqa: E402
from vibedollar_v2.pipeline.providers import arctic_shift_provider as asp  # noqa: E402

FAILS = []


def check(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS.append(label)


NOW = time.strftime("%Y-%m-%d %H:%M:%S")
OLD = "2026-09-08 00:00:00"   # > 3 天前
FRESH = NOW                    # 新鲜

CALLS = []


class FakeProvider:
    def __init__(self, rate_limit_after=None, boom_on=None):
        self.rate_limit_after = rate_limit_after
        self.boom_on = boom_on or set()

    def fetch_subreddit_comments_roll(self, subreddit, days=7, cap=3000, after=None):
        CALLS.append(subreddit)
        if subreddit in self.boom_on:
            raise RuntimeError("boom-%s" % subreddit)
        if self.rate_limit_after is not None and len(CALLS) >= self.rate_limit_after:
            asp._RATE_LIMITED = time.time()   # 模拟 429
        return {"comments": [{"comment_id": "c-%s" % subreddit, "sub": subreddit}], "raw": 1}


def setup(last_map, provider, circuit_skip=False, up_fn=None):
    CALLS.clear()
    asp._RATE_LIMITED = 0.0
    asp.ArcticShiftProvider = lambda *a, **k: provider
    ps.upsert_comments = up_fn or (lambda comments: len(comments))
    import vibedollar_v2.pipeline.monitoring as mon
    mon.circuit_state = lambda src: {"skip": circuit_skip, "state": "open" if circuit_skip else "closed"}
    sp._comment_last_fetch = lambda subs: {s: last_map.get(s, "") for s in subs}
    sp.comment_anchor_subs = lambda: list(SUBS)


SUBS = ["alpha", "bravo", "charlie", "delta"]

print("\n[A] 陈旧判定 + 优先级 (从未拉过最先, 其次最久未拉) + [B] 每轮上限")
setup({"alpha": "", "bravo": OLD, "charlie": FRESH, "delta": ""}, FakeProvider())
r = sp.refresh_stale_comments(subs=SUBS, max_subs=2, stale_days=3)
check(r["anchors"] == 4 and r["stale"] == 3 and r["skipped_fresh"] == 1,
      "锚点 4 / 陈旧 3 / 新鲜跳过 1 (实 %s/%s/%s)" % (r["anchors"], r["stale"], r["skipped_fresh"]))
check(r["picked"] == 2, "每轮上限 max_subs=2 生效 (实 %s)" % r["picked"])
check(CALLS == ["alpha", "delta"], "优先从未拉过的 alpha/delta (实 %s)" % CALLS)
check("charlie" not in CALLS, "新鲜 sub 不重拉")
check(r["n_comments"] == 2, "入库计数 2 (实 %s)" % r["n_comments"])

print("\n[A2] 全部拉过 → 最久未拉的优先")
setup({"alpha": OLD, "bravo": "2026-09-01 00:00:00", "charlie": FRESH, "delta": FRESH},
      FakeProvider())
r = sp.refresh_stale_comments(subs=SUBS, max_subs=1, stale_days=3)
check(CALLS == ["bravo"], "最久未拉的 bravo 优先 (实 %s)" % CALLS)

print("\n[C] 429 守卫: 撞限流立即结束整轮")
setup({"alpha": "", "bravo": "", "charlie": "", "delta": ""},
      FakeProvider(rate_limit_after=1))
r = sp.refresh_stale_comments(subs=SUBS, max_subs=4, stale_days=3)
check(r["rl_hit"] == 1, "rl_hit=1")
check(len(CALLS) == 1, "只打了 1 个 sub 就停 (实 %d)" % len(CALLS))
check(any("429" in e["err"] for e in r["errs"]), "错误留档 429")

print("\n[D] 熔断 open → 不打 API")
setup({"alpha": "", "bravo": ""}, FakeProvider(), circuit_skip=True)
r = sp.refresh_stale_comments(subs=SUBS, max_subs=4, stale_days=3)
check(CALLS == [], "零 API 调用 (实 %s)" % CALLS)
check(any("circuit" in e["err"] for e in r["errs"]), "错误留档 circuit open")

print("\n[E] 单 sub 异常隔离")
setup({"alpha": "", "bravo": "", "charlie": ""}, FakeProvider(boom_on={"alpha"}))
r = sp.refresh_stale_comments(subs=SUBS, max_subs=3, stale_days=3)
check(CALLS == ["alpha", "bravo", "charlie"], "异常后继续其余 (实 %s)" % CALLS)
check([e["sub"] for e in r["errs"]] == ["alpha"], "只留档出错的那个")
check(sorted(r["refreshed"]) == ["bravo", "charlie"], "成功列表正确 (实 %s)" % r["refreshed"])

print("\n[F] dry-run 不打 API")
setup({"alpha": "", "bravo": OLD, "charlie": FRESH, "delta": FRESH}, FakeProvider())
r = sp.refresh_stale_comments(subs=SUBS, max_subs=4, stale_days=3, dry_run=True)
check(CALLS == [], "零 API 调用")
check(r["dry_run"] is True and r["stale"] == 2, "仍报陈旧数 (实 %s)" % r["stale"])
check(r["next"] == ["alpha", "bravo"], "报下一批 (实 %s)" % r["next"])

print("\n[G] 入库走 post_store.upsert_comments (幂等计数)")
_seen = {}


def _up(comments):
    _seen["n"] = len(comments)
    _seen["sample"] = comments[0] if comments else None
    return 0            # 已存在 → 新增 0


setup({"alpha": ""}, FakeProvider(), up_fn=_up)
r = sp.refresh_stale_comments(subs=["alpha"], max_subs=1, stale_days=3)
check(_seen["n"] == 1 and _seen["sample"]["sub"] == "alpha", "评论载荷送达 upsert_comments")
check(r["n_comments"] == 0 and r["refreshed"] == ["alpha"], "新增 0 也记 refreshed (幂等)")

print("\n[H] 锚点查询 SQL 形状 (订阅清单 ∪ 池内, 均 active)")
import inspect  # noqa: E402
# 注意: setup() 会 monkeypatch comment_anchor_subs → 这里从源码文件抽真实函数体
_txt = open(sp.__file__, encoding="utf-8").read()
_i = _txt.index("def comment_anchor_subs(")
src = _txt[_i:_txt.index("\ndef ", _i + 1)]
check("product_sub_list" in src and "product_subs" in src and "sub_monitor" in src,
      "锚点 = 订阅清单 ∪ 池内")
check(src.count("status='active'") == 2, "两边都限 active")

print("\n[I] tick 内接续步 (_comment_step): 节奏 / 让路 429 / 异常不外溢")
check(sp.comment_refresh_due(20) is True and sp.comment_refresh_due(19) is False,
      "每 %d 轮一次 (20→due, 19→not due)" % sp.REFRESH_COMMENTS_EVERY_TICKS)
setup({"alpha": ""}, FakeProvider())
sp._TICK_SEQ = 0
r1 = sp._comment_step(0)
check(r1.get("skipped") == "not_due", "未到点跳过 (实 %s)" % r1.get("skipped"))
check(CALLS == [], "未到点不调 API (不打扰 post 拉取)")
sp._TICK_SEQ = sp.REFRESH_COMMENTS_EVERY_TICKS - 1
r2 = sp._comment_step(0)
check(r2.get("refreshed") == ["alpha"], "到点刷 1 个 sub (实 %s)" % r2.get("refreshed"))
check(r2.get("n_comments") == 1, "入库计数带上 (实 %s)" % r2.get("n_comments"))
sp._TICK_SEQ = sp.REFRESH_COMMENTS_EVERY_TICKS - 1
CALLS.clear()
r3 = sp._comment_step(1)
check(r3.get("skipped") == "rate_limited" and CALLS == [],
      "本轮撞 429 → 让路给 post 拉取 (零 API 调用)")


def _boom(*a, **k):
    raise RuntimeError("db down")


sp.refresh_stale_comments = _boom
sp._TICK_SEQ = sp.REFRESH_COMMENTS_EVERY_TICKS - 1
try:
    r4 = sp._comment_step(0)
    check("err" in r4, "刷新异常被吞成 err (不冒泡进 tick): %s" % r4.get("err"))
except Exception as e:  # noqa: BLE001
    check(False, "不得抛出: %r" % e)

print("\n[J] 接续性: tick_once 里评论步在 post 拉取**之后** (同一函数)")
src_tick = inspect.getsource(sp.tick_once)
check("_comment_step(n_rl_hit)" in src_tick, "tick_once 调用了评论步")
check(src_tick.index("_comment_step(n_rl_hit)") > src_tick.index("retired = _finalize_paused()"),
      "评论步位于 post 拉取循环之后 (严格接续, 非并行)")
check("Thread" not in src_tick, "tick_once 内无线程 (不引入并行)")

print("\n[K] 分工定调 (owner 2026-09-13 方案 A): 本腿只管新鲜度, 深度归 P2")
check(sp.REFRESH_COMMENTS_CAP <= 500,
      "cap=%d 远低于 P2 的 3000 → 不遮蔽 P2 深挖缺口" % sp.REFRESH_COMMENTS_CAP)
check(sp.REFRESH_COMMENTS_DAYS <= 7,
      "窗口=%d 天 (新鲜度口径; P2 是 90 天深池)" % sp.REFRESH_COMMENTS_DAYS)
_sp_src = open(sp.__file__, encoding="utf-8").read()
check("勿调回 3000" in _sp_src, "常量注释里写明不要调回 3000 (防回归)")
check('"--cap"' in _sp_src, "CLI 支持 --cap 显式放大 (定向深挖用)")

print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
