#!/usr/bin/env python3
"""白盒: shallow_pool_sweep.plan() 的评论「深度口径 / 条数口径」分流
(2026-09-13 owner: "P2② 改成深度口径")。

背景: 原评论缺口是**条数**口径, 但取货是从最新往回翻的**原始行** →
对"最新 N 条已在库"的 sub, 只拉缺口行 = 全落在已存前缀内 → upsert 新增 0,
每轮重复永不推进 (实测 bjj have=2953 / 缺口 47)。

断言:
  A) deep tier + 覆盖未到 days 窗 → mode=depth, raw=DEEP_PAGES*100 (翻得动前缀)
  B) deep tier + 覆盖已到窗边界 (最老 created_utc <= cutoff) → 不拉评论
  C) 非 deep + 已有 2953/3000 → mode=count, raw = have+缺口 (翻过前缀), req>1
  D) 非 deep + 从零开始 → raw=缺口, 行为与旧版一致 (3000 → 30 页)
  E) 非 deep 已满 (have>=cap) → 不拉评论
  F) created_utc 全 0 (存量未落库) 的 deep sub → 视为未覆盖 → 会重拉建立深度

用法: python _tools/test_p2_depth_plan.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "sqlite")

from scripts import shallow_pool_sweep as sps  # noqa: E402

FAILS = []


def check(cond, label):
    print(("  OK   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS.append(label)


NOW = int(time.time())


class Cur:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class Conn:
    """按 SQL 片段应答 plan() 的查询。"""

    def __init__(self, posts, comments, deep, oldest, catalog):
        self.posts, self.comments = posts, comments
        self.deep, self.oldest, self.catalog = deep, oldest, catalog

    def execute(self, sql, args=None):
        s = " ".join(sql.split())
        if "FROM post_store GROUP BY sub" in s:
            return Cur([(k, v) for k, v in self.posts.items()])
        if "FROM comment_store GROUP BY sub" in s:
            return Cur([(k, v) for k, v in self.comments.items()])
        if "MIN(created_utc) FROM comment_store" in s:
            return Cur([(k, v) for k, v in self.oldest.items()])
        if "FROM sub_reserve WHERE tier='deep'" in s:
            return Cur([(k,) for k in self.deep])
        if "DISTINCT lower(sub) FROM product_sub_list" in s:
            return Cur([(k,) for k in self.catalog])          # 全部算 hot
        if "FROM lead_pool" in s:
            return Cur([])
        if "FROM sub_catalog WHERE" in s:
            return Cur([(k, 0, 100) for k in self.catalog])   # display_name, subs, posts_90d
        return Cur([])


def run(posts, comments, deep, oldest, catalog):
    pl = sps.plan(Conn(posts, comments, deep, oldest, catalog),
                  override_cap=3000, comment_cap=3000, days=90)
    return {p["sub"]: p for p in pl}


DEEP_PAGES = sps.DEEP_COMMENT_PAGES

print("\n[A] deep + 覆盖未到窗 (最老评论 1 天前) → depth 口径, raw=%d" % (DEEP_PAGES * 100))
r = run({"a": 0}, {"a": 0}, {"a"}, {"a": NOW - 86400}, ["a"])
check(r["a"]["comment_mode"] == "depth", "mode=depth (实 %s)" % r["a"]["comment_mode"])
check(r["a"]["comment_raw"] == DEEP_PAGES * 100,
      "raw=%d (实 %s)" % (DEEP_PAGES * 100, r["a"]["comment_raw"]))
check(r["a"]["comment_requests"] == DEEP_PAGES, "req=%d" % DEEP_PAGES)

print("\n[B] deep + 覆盖已到窗边界 (最老评论 100 天前) → 不拉评论")
r = run({"b": 0}, {"b": 900}, {"b"}, {"b": NOW - 100 * 86400}, ["b"])
check(r["b"].get("comment_raw", 0) == 0, "评论 raw=0 (实 %s)" % r["b"].get("comment_raw"))
check(r["b"]["comment_mode"] == "", "mode 空")

print("\n[C] 非 deep + have=2953/3000 → count 口径, raw=have+缺口 (翻过前缀)")
r = run({"c": 0}, {"c": 2953}, set(), {}, ["c"])
check(r["c"]["comment_mode"] == "count", "mode=count")
check(r["c"]["comment_deficit"] == 47, "缺口 47 (实 %s)" % r["c"]["comment_deficit"])
check(r["c"]["comment_raw"] == 3000, "raw=3000 (>have 前缀, 才拿得到更老的 47) 实 %s"
      % r["c"]["comment_raw"])
check(r["c"]["comment_requests"] > 1, "req>1 (实 %s) — 旧版这里是 1 页全 dupes"
      % r["c"]["comment_requests"])

print("\n[D] 非 deep + 从零开始 → raw=缺口=3000, req=30 (与旧版等价)")
r = run({"d": 0}, {}, set(), {}, ["d"])
check(r["d"]["comment_raw"] == 3000 and r["d"]["comment_requests"] == 30,
      "raw=%s req=%s" % (r["d"]["comment_raw"], r["d"]["comment_requests"]))

print("\n[E] 非 deep 已满 (have=3000) → 不拉评论")
r = run({"e": 0}, {"e": 3000}, set(), {}, ["e"])
check(r["e"].get("comment_raw", 0) == 0, "评论 raw=0 (实 %s)" % r["e"].get("comment_raw"))

print("\n[F] deep + created_utc 全 0 (存量未落库) → 视为未覆盖 → 重拉建立深度")
r = run({"f": 0}, {"f": 2869}, {"f"}, {}, ["f"])
check(r["f"]["comment_mode"] == "depth", "mode=depth (实 %s)" % r["f"]["comment_mode"])

print("\n[G] 帖子缺口仍独立: deep sub 帖已足 3000 且评论覆盖到位 → 整体不入计划")
r = run({"g": 3000}, {"g": 900}, {"g"}, {"g": NOW - 200 * 86400}, ["g"])
check("g" not in r, "已全部达标 → 不在计划内")

print("\n%s (%d 项失败)" % ("全部通过" if not FAILS else "失败: " + "; ".join(FAILS), len(FAILS)))
sys.exit(1 if FAILS else 0)
