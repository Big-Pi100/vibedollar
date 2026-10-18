#!/usr/bin/env python3
"""post_store.top_posts (2026-10-18) 的纯逻辑单测 —— 不需要 PG。

由来: 客户实测"vibedollar 拉不到某个 sub 的热帖榜"。赞数一直在 `post_store.score`
(首次抓取快照), 缺的是"按 sub 排榜"的读面。本测试用 sqlite 桩替掉 PG 连接,
证明排序 / 时间窗 / 上限 / 归一化 / 口径字段都是对的。

跑法: python tests/test_top_posts.py   (pytest 下也是 6 个函数)
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import post_store as ps  # noqa: E402

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


NOW = int(time.time())
D = 86400


def _seed():
    """一个临时 sqlite 库: 5 条帖, 覆盖 赞多/评论多/旧帖/无时间戳。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE post_store (
        post_id TEXT PRIMARY KEY, sub TEXT, title TEXT DEFAULT '',
        body TEXT DEFAULT '', author TEXT DEFAULT '', url TEXT DEFAULT '',
        score INTEGER DEFAULT 0, comments_count INTEGER DEFAULT 0,
        created_utc INTEGER DEFAULT 0, fetched_at TEXT)""")
    rows = [
        # post_id, sub,       score, comments, created_utc
        ("p1", "SaaS",        500,  10,        NOW - 2 * D),
        ("p2", "SaaS",        120,  300,       NOW - 10 * D),
        ("p3", "SaaS",        30,   5,         NOW - 40 * D),
        ("p4", "SaaS",        5,    50,        NOW - 200 * D),
        ("p5", "SaaS",        900,  1,         0),             # 老数据无时间戳
        ("x1", "other",       9999, 999,       NOW - D),       # 别的 sub, 不该出现
    ]
    for pid, sub, sc, cc, cu in rows:
        conn.execute(
            "INSERT INTO post_store (post_id, sub, title, body, author, url, "
            "score, comments_count, created_utc, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, sub, f"title {pid}", "", "u", f"https://reddit.com/{pid}",
             sc, cc, cu, "2026-10-18 00:00:00"))
    conn.commit()
    conn.close()

    # 桩: _conn() 走 sqlite; is_pg()=False 让 SQL 用 ? 占位符
    ps.db_conn = lambda: sqlite3.connect(path)          # type: ignore[assignment]
    ps.is_pg = lambda: False                             # type: ignore[assignment]
    return path


def test_sort_by_score_in_window():
    _seed()
    d = ps.top_posts("SaaS", window_days=90, limit=20, sort="score")
    ck([i["post_id"] for i in d["items"]] == ["p1", "p2", "p3"],
       "sort=score: 90 天窗内按赞数降序 (无时间戳老帖不混进来)",
       [i["post_id"] for i in d["items"]])
    ck(d["corpus_posts"] == 5 and d["undated_posts"] == 1,
       "corpus_posts=5 / undated_posts=1 (榜的'底'与无时间戳行都如实报)",
       (d["corpus_posts"], d["undated_posts"]))


def test_sort_by_comments():
    _seed()
    d = ps.top_posts("SaaS", window_days=0, limit=20, sort="comments")
    ck([i["post_id"] for i in d["items"]] == ["p2", "p4", "p1", "p3", "p5"],
       "sort=comments + window_days=0: 全量按评论数降序", [i["post_id"] for i in d["items"]])


def test_sort_by_new():
    _seed()
    d = ps.top_posts("SaaS", window_days=0, limit=20, sort="new")
    ck([i["post_id"] for i in d["items"]] == ["p1", "p2", "p3", "p4", "p5"],
       "sort=new: 时间倒序 (created_utc=0 排最后)", [i["post_id"] for i in d["items"]])


def test_window_and_normalization():
    _seed()
    d = ps.top_posts("r/SaaS", window_days=0, limit=20)
    ck(d["sub"] == "SaaS" and d["returned"] == 5,
       "sub 归一化: 传 r/SaaS 也命中 (返回 sub 不带前缀)", (d["sub"], d["returned"]))
    d2 = ps.top_posts("SaaS", window_days=30, limit=20)
    ck([i["post_id"] for i in d2["items"]] == ["p1", "p2"],
       "window_days=30 只留 30 天内的 (p1 2d / p2 10d; p3 40d 被排除)",
       [i["post_id"] for i in d2["items"]])


def test_limit_clamp_and_bad_sort():
    _seed()
    d = ps.top_posts("SaaS", window_days=0, limit=9999)
    ck(d["returned"] == 5, "limit 超上限被夹到 100 (库里只有 5 条)", d["returned"])
    bad = ps.top_posts("SaaS", sort="ups")
    ck(bool(bad.get("error")), "非法 sort 明确报错 (不静默回落)", bad)
    empty = ps.top_posts("", window_days=90)
    ck(bool(empty.get("error")), "空 sub 明确报错", empty)


def test_rows_contract():
    _seed()
    it = ps.top_posts("SaaS", window_days=90, limit=1)["items"][0]
    need = {"post_id", "title", "author", "url", "score", "comments",
            "created_utc", "age_h", "seen_at"}
    ck(need <= set(it), "行字段契约齐 (含 age_h / seen_at 便于判快照新旧)", sorted(it))
    ck(isinstance(it["age_h"], float) and it["age_h"] > 0, "age_h 是小时数", it["age_h"])
    ck("首次抓到" in ps.top_posts("SaaS")["note"],
       "note 随结果说明'赞数=首次抓取快照' (口径不可静默)")


if __name__ == "__main__":
    for fn in (test_sort_by_score_in_window, test_sort_by_comments, test_sort_by_new,
               test_window_and_normalization, test_limit_clamp_and_bad_sort,
               test_rows_contract):
        print("==", fn.__name__)
        fn()
    print("\n" + ("ALL OK" if not FAILS else "FAILED %d: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
