#!/usr/bin/env python3
"""取货漏帖回归测试 (2026-10-18 晚)。

## 复现的 bug

tick 腿原来用 `sort=desc` + `after=水位`：取窗口内**最新**的 limit 条，水位推进到
"本批最新那条"。只要取货延后过（429/调度延迟/重启），累积窗口超过 limit 条时，
**只拿到最新那批，水位直跳最新，中间成片永久丢失**（after 已越过它们）。

生产实证 r/sideproject：67-72h 前整段 6 小时覆盖率 0-8%，12 小时窗口漏 60%
（removed 只占 3.5%，是真没入库）。

## 修法

`sort=asc`：取窗口内**最老**的 limit 条 → 水位只推进到"已连续覆盖的上界"，
单调前进、永不跳跃。

## 本测试

1. 用假 provider 模拟「窗口里积了 300 条、每轮只能吃 100 条」
2. desc 路径 → 断言**漏掉中间段**（把 bug 钉死，防回归时悄悄改回 desc）
3. asc 路径 → 断言**多轮之后一条不漏**
4. URL 层断言 `sort=asc` 真的传到了上游
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline import post_store as ps  # noqa: E402

FAILS = []


def ck(cond, label, extra=None):
    print(("  [PASS] " if cond else "  [FAIL] ") + label + ("" if cond else "  -> %r" % (extra,)))
    if not cond:
        FAILS.append(label)


def _mk_posts(n=300, start=1_700_000_000, step=60):
    return [{"post_id": "p%03d" % i,
             "sub": "SaaS", "title": "t%d" % i, "body": "b",
             "author": "u", "url": "", "score": i, "comments_count": 0,
             "created_utc": start + i * step}
            for i in range(n)]


class FakeProvider:
    """模拟 ArcticShift：窗口 [after, ∞)，asc 取最老 limit 条 / desc 取最新 limit 条。"""

    def __init__(self, posts):
        self.posts = sorted(posts, key=lambda p: p["created_utc"])
        self.urls = []

    def fetch_subreddit_posts(self, subreddit, limit=50, days=30, before=None,
                              after_override=None, order="desc"):
        self.urls.append({"after": after_override, "limit": limit, "order": order})
        pool = [p for p in self.posts
                if after_override is None or p["created_utc"] >= after_override]
        got = pool[:limit] if order == "asc" else pool[-limit:]
        return list(got)


def _drain(provider, order, rounds=5, limit=100):
    """模拟 tick 腿连续跑 rounds 轮：每轮用上一轮推进后的水位。"""
    got, watermark = [], None
    for _ in range(rounds):
        r = ps.pull_sub("SaaS", provider, days=7, after=watermark,
                        order=order, limit=limit)
        got.extend(r["ids"])
        if r.get("max_utc"):
            watermark = r["max_utc"]
    return got, watermark


def test_desc_loses_the_middle():
    """把旧 bug 钉死：desc 只拿最新，中间段永久丢失。"""
    posts = _mk_posts(300)
    prov = FakeProvider(posts)
    got, wm = _drain(prov, "desc", rounds=5, limit=100)
    uniq = set(got)
    ck(len(uniq) < 300, "desc: 5 轮之后仍有帖没拿到 (证明 bug 存在)", len(uniq))
    # desc 每轮都取「窗口内最新 100」，水位一路冲到最新 → 老的那批永远轮不到
    ck(len(uniq) == 100, "desc: 5 轮只覆盖 100 条 (每轮都在重复拿最新那批)", len(uniq))


def test_asc_covers_everything():
    """修复断言：asc 多轮之后一条不漏。"""
    posts = _mk_posts(300)
    prov = FakeProvider(posts)
    # 注: 水位是 `>=` 语义(同秒多帖不能跳), 所以每轮边界那条会重取一次 →
    # 净推进 99 条/轮, 300 条需要 4 轮。这是刻意的(宁可重取一条, 不能漏同秒的帖)。
    got, wm = _drain(prov, "asc", rounds=4, limit=100)
    uniq = set(got)
    ck(len(uniq) == 300, "asc: 4 轮 (净 99 条/轮) 覆盖全部 300 条, 一条不漏", len(uniq))
    expect = {"p%03d" % i for i in range(300)}
    ck(uniq == expect, "asc: 覆盖的 id 集合完全等于全量", len(expect - uniq))
    ck(wm == max(p["created_utc"] for p in posts),
       "asc: 水位最终推进到窗口最新 (已连续覆盖的上界)", wm)


def test_asc_watermark_never_jumps():
    """水位单调前进、且每轮只前进「本批最新」那么多 —— 不跳跃。"""
    posts = _mk_posts(300)
    prov = FakeProvider(posts)
    wm, prev, steps = None, -1, []
    for _ in range(3):
        r = ps.pull_sub("SaaS", prov, days=7, after=wm, order="asc", limit=100)
        wm = r["max_utc"]
        if prev > 0:
            steps.append(wm - prev)
        prev = wm
    # 100 条 = 99 个 60s 间隔
    ck(all(s == 99 * 60 for s in steps),
       "asc: 每轮水位只前进 99 个间隔 (100 条), 不跳跃", steps)


def test_url_carries_sort_asc():
    """URL 层：order 真的传成 sort=asc（不是被丢掉或写死 desc）。"""
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    seen = []

    def fake_get(url, **kw):
        seen.append(url)
        return {"data": [{"id": "a1", "title": "t", "author": "u",
                          "created_utc": 1_700_000_000, "score": 1,
                          "num_comments": 0, "permalink": "", "subreddit": "SaaS"}]}

    orig = asmod._get
    asmod._get = fake_get
    try:
        p = asmod.ArcticShiftProvider()
        p.fetch_subreddit_posts("SaaS", limit=50, after_override=1_700_000_000, order="asc")
        p.fetch_subreddit_posts("SaaS", limit=50, after_override=1_700_000_000)
        ck("sort=asc" in seen[0], "order=asc -> URL 里 sort=asc", seen[0][-60:])
        ck("sort=desc" in seen[1], "不传 order -> 默认 sort=desc (既有调用方语义不变)",
           seen[1][-60:])
    finally:
        asmod._get = orig


def test_pull_sub_passthrough():
    """pull_sub 把 order 透给 provider（否则上游永远 desc）。"""
    posts = _mk_posts(30)
    prov = FakeProvider(posts)
    ps.pull_sub("SaaS", prov, days=7, after=None, order="asc", limit=10)
    ck(prov.urls[-1]["order"] == "asc", "pull_sub(order='asc') 透传到 provider",
       prov.urls[-1])
    ps.pull_sub("SaaS", prov, days=7, after=None, limit=10)
    ck(prov.urls[-1]["order"] == "desc", "pull_sub 默认仍是 desc (回填腿不受影响)",
       prov.urls[-1])


# ── 评论腿 (2026-10-18 晚, 同一个 bug 的第二个战场) ─────────────────────────
class FakeCommentProvider:
    """模拟评论单页接口: 窗口 [after, ∞), asc 取最老 limit 条 / desc 取最新 limit 条。"""

    def __init__(self, comments):
        self.comments = sorted(comments, key=lambda c: c["created_utc"])
        self.urls = []

    def fetch_subreddit_comments(self, subreddit, limit=50, days=30,
                                 after_override=None, order="desc"):
        self.urls.append({"after": after_override, "limit": limit, "order": order})
        pool = [c for c in self.comments
                if after_override is None or c["created_utc"] >= after_override]
        return list(pool[:limit] if order == "asc" else pool[-limit:])


def _mk_comments(n=300, start=1_700_000_000, step=60):
    return [{"comment_id": "c%03d" % i, "post_id": "p1", "subreddit": "SaaS",
             "body": "b", "author": "u", "score": 1,
             "created_utc": start + i * step, "permalink": "", "parent_id": ""}
            for i in range(n)]


def _drain_comments(provider, order, bootstrap, rounds=4, limit=100):
    """模拟评论 tick 腿：每轮用上一轮推进后的内容时间水位。"""
    got, wm = [], bootstrap
    for _ in range(rounds):
        r = ps.pull_comments_sub("SaaS", provider, limit=limit, days=30,
                                 after=wm, order=order)
        got.extend(r["ids"])
        if r.get("max_utc"):
            wm = max(wm, int(r["max_utc"]))
    return got, wm


def test_comment_desc_loses_the_middle():
    """评论腿旧 bug：desc + 水位前进 = 中间成片丢。"""
    cs = _mk_comments(300)
    prov = FakeCommentProvider(cs)
    got, _ = _drain_comments(prov, "desc", bootstrap=cs[0]["created_utc"], rounds=4)
    ck(len(set(got)) == 100,
       "评论 desc: 4 轮只覆盖 100 条 (每轮重复拿最新那批)", len(set(got)))


def test_comment_asc_covers_everything():
    """评论腿修复：asc + 内容时间水位 → 一条不漏。"""
    cs = _mk_comments(300)
    prov = FakeCommentProvider(cs)
    got, wm = _drain_comments(prov, "asc", bootstrap=cs[0]["created_utc"], rounds=4)
    uniq = set(got)
    ck(len(uniq) == 300, "评论 asc: 4 轮覆盖全部 300 条, 一条不漏", len(uniq))
    ck(uniq == {"c%03d" % i for i in range(300)},
       "评论 asc: 覆盖的 id 集合完全等于全量", len(uniq))
    ck(wm == cs[-1]["created_utc"],
       "评论 asc: 水位推进到窗口最新 (连续覆盖上界)", wm)


def test_comment_pull_passthrough():
    """pull_comments_sub 把 order 透给 provider（否则上游永远 desc）。"""
    cs = _mk_comments(30)
    prov = FakeCommentProvider(cs)
    ps.pull_comments_sub("SaaS", prov, limit=10, days=30, after=None, order="asc")
    ck(prov.urls[-1]["order"] == "asc", "pull_comments_sub(order='asc') 透传",
       prov.urls[-1])
    ps.pull_comments_sub("SaaS", prov, limit=10, days=30, after=None)
    ck(prov.urls[-1]["order"] == "desc", "pull_comments_sub 默认仍是 desc",
       prov.urls[-1])


def test_comment_url_carries_sort_asc():
    """URL 层：评论 order 真的传成 sort=asc。"""
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    seen = []

    def fake_get(url, **kw):
        seen.append(url)
        return {"data": [{"id": "c1", "body": "hi", "author": "u", "subreddit": "SaaS",
                          "link_id": "t3_p1", "created_utc": 1_700_000_000,
                          "score": 1, "parent_id": "t3_p1"}]}

    orig = asmod._get
    asmod._get = fake_get
    try:
        pv = asmod.ArcticShiftProvider()
        pv.fetch_subreddit_comments("SaaS", limit=50, after_override=1_700_000_000,
                                    order="asc")
        pv.fetch_subreddit_comments("SaaS", limit=50, after_override=1_700_000_000)
        ck("sort=asc" in seen[0], "评论 order=asc -> URL 里 sort=asc", seen[0][-50:])
        ck("sort=desc" in seen[1], "评论不传 order -> 默认 sort=desc", seen[1][-50:])
    finally:
        asmod._get = orig


if __name__ == "__main__":
    # upsert 要写库 → 桩掉，只关心"拿到了哪些 id"
    _ingested = []
    ps.upsert_posts = lambda posts: (_ingested.extend(p["post_id"] for p in posts) or len(posts))
    ps.upsert_comments = lambda cmts: (_ingested.extend(c["comment_id"] for c in cmts) or len(cmts))
    for fn in (test_desc_loses_the_middle, test_asc_covers_everything,
               test_asc_watermark_never_jumps, test_url_carries_sort_asc,
               test_pull_sub_passthrough, test_comment_desc_loses_the_middle,
               test_comment_asc_covers_everything, test_comment_pull_passthrough,
               test_comment_url_carries_sort_asc):
        print("==", fn.__name__)
        fn()
    print("\n" + ("ALL OK" if not FAILS else "FAILED %d: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
