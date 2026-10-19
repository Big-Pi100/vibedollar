#!/usr/bin/env python3
"""全量评论轮转腿 (2026-10-18 晚, owner: "修复要全量 sub 覆盖")。

## 为什么有这条腿

tick 评论腿 + 评论锚点的名单只有 ~284 个 sub(订阅面)。实测 7 天内:
  · 帖面 15,686 / 41,837 sub 有入库 (37%)
  · 评论面 **738 / 55,709 (1.3%)**
其余 5.4 万 sub 的评论只在"低于分档帽"时被 P2 补一次, 补满即停 —— 那不是保鲜。

本腿把「我们已有帖的 sub」灌进 `comment_pull_state` 当轮转名单, 按 `last_pull_at`
最久优先挑 N 个, 用与 tick 腿**同一套** asc + 内容时间水位拉一页。

## 本测试覆盖 (sqlite 桩, 无网络)
  S1-S3 seed: 建名单 / 幂等 / 只收有帖的 sub
  P1-P3 pick: 从未拉过的最优先 / 其次最久未拉 / limit 生效
  T1-T4 tick: 逐个拉取 + 水位单调推进 / last_pull_at 刷新 / 429 让路 / 关闭开关
"""
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import post_store as PS       # noqa: E402
from vibedollar_v2.pipeline import sub_pull as SP          # noqa: E402

FAILS = []


def ck(cond, label, extra=None):
    print(("  [PASS] " if cond else "  [FAIL] ") + label + ("" if cond else "  -> %r" % (extra,)))
    if not cond:
        FAILS.append(label)


def _mkdb(subs=("SaaS", "other", "third", "LearnKorean", "nocodesaas")):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE post_store (post_id TEXT PRIMARY KEY, sub TEXT, "
              "created_utc INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE comment_pull_state (sub TEXT PRIMARY KEY, "
              "last_max_utc INTEGER DEFAULT 0, last_pull_at TEXT DEFAULT '', "
              "created_at TEXT DEFAULT '')")
    for i, s in enumerate(subs):
        c.execute("INSERT INTO post_store (post_id, sub, created_utc) VALUES (?,?,?)",
                  ("p%d" % i, s, 1_700_000_000))
    c.commit()
    c.close()
    SP._conn = lambda: sqlite3.connect(path)     # type: ignore[assignment]
    return path


def _rows(path):
    c = sqlite3.connect(path)
    try:
        return {str(r[0]).lower(): (str(r[1] or ""), int(r[2] or 0))
                for r in c.execute("SELECT sub, last_pull_at, last_max_utc "
                                   "FROM comment_pull_state").fetchall()}
    finally:
        c.close()


def test_seed_builds_roster():
    path = _mkdb()
    n = SP.comment_sweep_seed(force=True)
    ck(n == 5, "S1 seed 灌入 5 个有帖的 sub", n)
    ck(set(_rows(path)) == {"saas", "other", "third", "learnkorean", "nocodesaas"},
       "S1b 名单 = post_store 里出现过的 sub (小写归一)", sorted(_rows(path)))
    n2 = SP.comment_sweep_seed(force=True)
    ck(n2 == 0, "S2 幂等: 再 seed 一次不重复插入", n2)


def test_seed_skips_empty():
    path = _mkdb(subs=())
    c = sqlite3.connect(path)
    c.execute("INSERT INTO post_store (post_id, sub, created_utc) VALUES ('x','',0)")
    c.commit()
    c.close()
    n = SP.comment_sweep_seed(force=True)
    ck(n == 0, "S3 空 sub 不收进名单", n)


def test_pick_order():
    path = _mkdb()
    SP.comment_sweep_seed(force=True)
    c = sqlite3.connect(path)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 86400))
    c.execute("UPDATE comment_pull_state SET last_pull_at=? WHERE lower(sub)='saas'", (now,))
    c.execute("UPDATE comment_pull_state SET last_pull_at=? WHERE lower(sub)='other'", (old,))
    c.commit()
    c.close()
    picked = SP.comment_sweep_pick(10)
    ck(picked[0] == "third" or picked[0] in ("learnkorean", "nocodesaas"),
       "P1 从未拉过 (last_pull_at='') 排最前", picked[:3])
    ck("other" in picked and "saas" in picked
       and picked.index("other") < picked.index("saas"),
       "P2 拉过的按 last_pull_at 升序 (更久未拉先)", picked)
    ck(len(SP.comment_sweep_pick(2)) == 2, "P3 limit 生效", SP.comment_sweep_pick(2))
    ck(SP.comment_sweep_pick(0) == [], "P4 limit=0 → 空 (可当关闭)")


def test_tick_advances_state():
    path = _mkdb()
    SP.comment_sweep_seed(force=True)
    calls = []

    def fake_pull(sub, provider, limit=50, days=30, after=None, order="desc"):
        calls.append({"sub": sub, "after": after, "order": order, "limit": limit})
        return {"sub": sub, "fetched": 3, "new": 3, "ids": [], "err": None,
                "max_utc": (after or 0) + 3600, "t": 0.1}

    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    orig_pull, orig_rl = PS.pull_comments_sub, asmod.rate_limited_recently
    PS.pull_comments_sub = fake_pull                       # type: ignore[assignment]
    asmod.rate_limited_recently = lambda *a, **k: False
    try:
        r = SP.comment_sweep_tick(3, provider=object(), now_ts=1_700_000_000)
        ck(r["picked"] == 3 and r["swept"] == 3, "T1 一轮拉 3 个 sub", r)
        ck(all(c["order"] == "asc" for c in calls),
           "T2 全部用 order='asc' (与 tick 腿同一套语义)",
           [c["order"] for c in calls])
        now = 1_700_000_000
        ck(all(c["after"] == now - SP.COMMENT_SWEEP_BOOTSTRAP_S for c in calls),
           "T3 从未拉过的 sub → after = now - bootstrap (不回填历史)",
           calls[0]["after"])
        rows = _rows(path)
        swept = {c["sub"].lower() for c in calls}
        ck(all(rows[s][0] != "" for s in swept), "T4 拉过的 sub 写了 last_pull_at", rows)
        ck(all(rows[s][1] > 0 for s in swept), "T5 水位被本批 max_utc 推进", rows)

        # 第二轮: 5 个里已拉 3 个, 剩 2 个 → 取 limit=2 时应恰好是那两个新的
        calls.clear()
        SP.comment_sweep_tick(2, provider=object(), now_ts=now + 300)
        ck({c["sub"].lower() for c in calls} & swept == set(),
           "T6 第二轮按 last_pull_at 轮转: limit=2 时正好挑到剩下的两个新 sub",
           [c["sub"] for c in calls])
    finally:
        PS.pull_comments_sub, asmod.rate_limited_recently = orig_pull, orig_rl


def test_tick_rate_limited_backs_off():
    _mkdb()
    SP.comment_sweep_seed(force=True)

    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    orig_rl = asmod.rate_limited_recently
    asmod.rate_limited_recently = lambda *a, **k: True
    try:
        r = SP.comment_sweep_tick(3, provider=object())
        ck(r.get("skipped") == "rate_limited" and r.get("swept", 0) == 0,
           "T7 近 10 分钟撞过 429 → 本轮让路", r)
    finally:
        asmod.rate_limited_recently = orig_rl
    ck(SP.comment_sweep_tick(0).get("skipped") == "disabled",
       "T8 limit=0 → skipped=disabled (整腿可关)")


def test_stale_refresh_uses_new_state():
    """回归 (2026-10-19): `refresh_stale_comments` 曾引用已删除的 `_comment_last_fetch`。

    2026-10-18 晚把水位函数换成 `_comment_state` 时漏了这个调用点, 导致该腿
    11 小时里静默失败 8 次 (`name '_comment_last_fetch' is not defined`)。
    `dry_run=True` 走的就是"取水位 → 判陈旧"这条路径, 能直接抓住 NameError。
    """
    _mkdb()
    SP.comment_sweep_seed(force=True)
    orig = SP.comment_anchor_subs
    SP.comment_anchor_subs = lambda: ["saas", "other", "third"]
    try:
        r = SP.refresh_stale_comments(max_subs=5, dry_run=True)
        ck(r["anchors"] == 3, "S4 stale 刷新能跑到取水位这一步 (不抛 NameError)",
           r.get("anchors"))
        ck(r["picked"] == 3, "S5 从未拉过的 3 个都判为陈旧", r.get("picked"))
    finally:
        SP.comment_anchor_subs = orig


def test_no_dangling_watermark_helper():
    """静态护栏: 源码里不许再出现 `_comment_last_fetch(` 的**调用**（定义已删）。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "vibedollar_v2", "pipeline", "sub_pull.py"),
               encoding="utf-8").read()
    calls = [ln for ln in src.splitlines()
             if "_comment_last_fetch(" in ln and not ln.lstrip().startswith("#")]
    ck(not calls, "S6 sub_pull.py 里没有 _comment_last_fetch( 的残留调用", calls[:3])


if __name__ == "__main__":
    for fn in (test_seed_builds_roster, test_seed_skips_empty, test_pick_order,
               test_tick_advances_state, test_tick_rate_limited_backs_off,
               test_stale_refresh_uses_new_state, test_no_dangling_watermark_helper):
        print("==", fn.__name__)
        fn()
    print("\n" + ("ALL OK" if not FAILS else "FAILED %d: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
