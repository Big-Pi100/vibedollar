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
        created_utc INTEGER DEFAULT 0, fetched_at TEXT,
        heat_refreshed_at INTEGER DEFAULT 0, heat_refresh_n INTEGER DEFAULT 0)""")
    rows = [
        # post_id, sub,  score, comments, created_utc,          body,                author, url
        ("p1", "SaaS",  500,  10,  NOW - 2 * D,
         "Hello <p>world</p> &amp; more text here",
         "u/alice", "https://www.reddit.com/r/SaaS/comments/p1/x/"),
        ("p2", "SaaS",  120,  300, NOW - 10 * D, "[removed]",
         "u/bob", "https://www.reddit.com/r/SaaS/comments/p2/x/"),
        ("p3", "SaaS",  30,   5,   NOW - 40 * D, "",
         "u/carol", "https://example.com/some-link"),          # 纯链接帖
        ("p4", "SaaS",  5,    50,  NOW - 200 * D, "",
         "u/dave", "https://www.reddit.com/r/SaaS/comments/p4/x/"),   # 无正文
        ("p5", "SaaS",  900,  1,   0, "[deleted]",
         "u/erin", "https://www.reddit.com/r/SaaS/comments/p5/x/"),   # 无时间戳 + 已删
        # 别的 sub, 不该出现在 SaaS 榜里; author 带历史污染
        ("x1", "other", 9999, 999, NOW - D, "body x",
         "u/HopefulBread5119 Score: 803", "https://www.reddit.com/r/other/comments/x1/x/"),
    ]
    for pid, sub, sc, cc, cu, bd, au, url in rows:
        conn.execute(
            "INSERT INTO post_store (post_id, sub, title, body, author, url, "
            "score, comments_count, created_utc, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, sub, f"title {pid}", bd, au, url,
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
    ck("刷新" in ps.top_posts("SaaS")["note"],
       "note 随结果说明'赞数会被有限次刷新 / 老帖不刷' (口径不可静默)")


def test_heat_candidates_rotation():
    """B (2026-10-18): 只刷该刷的 —— 窗口内 / 未刷满 / 过了间隔, 且按次数轮转。"""
    path = _seed()
    conn = sqlite3.connect(path)
    now = int(time.time())
    conn.execute("INSERT INTO post_store (post_id, sub, title, body, author, url, "
                 "score, comments_count, created_utc, fetched_at) "
                 "VALUES ('p6','SaaS','t6','','u','',77,3,?,'')", (now - 5 * D,))
    # p2: 刷过 1 次但 60 秒前刚刷 (间隔不足); p3: 40 天前 (窗外); p6: 刷过 2 次但 3h 前 (可刷)
    conn.execute("UPDATE post_store SET heat_refresh_n=1, heat_refreshed_at=? "
                 "WHERE post_id='p2'", (now - 60,))
    conn.execute("UPDATE post_store SET heat_refresh_n=2, heat_refreshed_at=? "
                 "WHERE post_id='p6'", (now - 3 * 3600,))
    conn.commit()
    conn.close()
    ids = ps.heat_candidates(limit=10, window_days=14, max_refresh=4, min_gap=1800,
                             subs=["saas"])
    ck(ids == ["p1", "p6"],
       "heat_candidates: 排除(间隔不足/窗外), 按刷新次数升序轮转", ids)
    ck(ps.heat_candidates(limit=10, window_days=14, max_refresh=1, subs=["saas"]) == ["p1"],
       "max_refresh 生效 (已刷 1 次的 p2 不再入选; 作用域外的 x1 不参与)",
       ps.heat_candidates(limit=10, window_days=14, max_refresh=1, subs=["saas"]))


def test_apply_heat_refresh():
    path = _seed()
    n = ps.apply_heat_refresh([("p1", 523, 42), ("p4", None, None)])
    conn = sqlite3.connect(path)
    row = conn.execute("SELECT score, comments_count, heat_refresh_n, heat_refreshed_at "
                       "FROM post_store WHERE post_id='p1'").fetchone()
    miss = conn.execute("SELECT score, heat_refresh_n FROM post_store "
                        "WHERE post_id='p4'").fetchone()
    conn.close()
    ck(n == 2, "apply_heat_refresh 返回处理条数 (含缺失)", n)
    ck(row[0] == 523 and row[1] == 42 and row[2] == 1 and row[3] > 0,
       "命中: score/comments 回写 + 次数/时刻记账", row)
    ck(miss[1] == 1, "缺失: 只推计数 (score 不动)", miss)


def test_tick_once_with_fake_provider():
    """B 的端到端 (无网络): 选帖 → 假 provider 回捞 → 回写 score。"""
    from vibedollar_v2.pipeline import heat_refresh as hr
    path = _seed()
    hr.active_subs = lambda: ["saas"]          # 作用域: 只刷订阅清单里的 sub

    class Fake:
        def __init__(self):
            self.calls = []

        def fetch_posts_by_ids(self, ids, chunk=50):
            self.calls.append(list(ids))
            return {i: {"score": 900, "comments_count": 7, "removed": False}
                    for i in ids if i == "p1"}

    f = Fake()
    r = hr.tick_once(limit=10, provider=f)
    ck(r["candidates"] == 2 and r["fetched"] == 1 and r["missing"] == 1,
       "tick: 2 条候选, 1 条回捞到, 1 条档案缺失", r)
    ck(r["updated"] == 2, "tick: 缺失的那条也计一次刷新 (否则每轮重复选中)", r.get("updated"))
    conn = sqlite3.connect(path)
    row = conn.execute("SELECT score, comments_count, heat_refresh_n, heat_refreshed_at "
                       "FROM post_store WHERE post_id='p1'").fetchone()
    miss = conn.execute("SELECT heat_refresh_n, heat_refreshed_at FROM post_store "
                        "WHERE post_id='p2'").fetchone()
    conn.close()
    ck(row[0] == 900 and row[1] == 7 and row[2] == 1 and row[3] > 0,
       "tick: 命中帖的 score/comments 已回写 + 次数/时刻记账", row)
    ck(miss[0] == 1 and miss[1] > 0, "tick: 缺失帖也记账 (不再被反复选中)", miss)


def test_schema_migration_adds_columns():
    """老库 (无 heat_* 列) 调 init_tables 必须自动补列 —— 部署时不需要手工 DDL。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE post_store (
        post_id TEXT PRIMARY KEY, sub TEXT, title TEXT DEFAULT '',
        body TEXT DEFAULT '', author TEXT DEFAULT '', url TEXT DEFAULT '',
        score INTEGER DEFAULT 0, comments_count INTEGER DEFAULT 0,
        created_utc INTEGER DEFAULT 0, fetched_at TEXT)""")
    conn.commit()
    ps.is_pg = lambda: False                             # type: ignore[assignment]
    ps.init_tables(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(post_store)").fetchall()}
    ps.init_tables(conn)                                 # 幂等: 再跑一次不报错
    conn.close()
    ck({"heat_refreshed_at", "heat_refresh_n"} <= cols,
       "老库自动补 heat_refreshed_at / heat_refresh_n 两列 (幂等)", sorted(cols))


def test_fetch_posts_by_ids_mapping():
    """provider 的 id 批量映射 (不联网: 桩掉 _get)。分块 + 缺失 id 不出现。"""
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    seen = []

    def fake_get(url, **kw):
        seen.append(url)
        return {"data": [
            {"id": "aaa", "score": 123, "num_comments": 9,
             "_meta": {"removal_type": None}},
            {"id": "bbb", "score": 7, "num_comments": 0,
             "_meta": {"removal_type": "deleted"}},
        ]}

    orig = asmod._get
    asmod._get = fake_get
    try:
        out = asmod.ArcticShiftProvider().fetch_posts_by_ids(
            ["aaa", "bbb", "ccc", "ddd"], chunk=2)
    finally:
        asmod._get = orig
    ck(len(seen) == 2, "按 chunk=2 分两次请求 (4 个 id)", seen)
    ck(out.get("aaa") == {"score": 123, "comments_count": 9, "removed": False},
       "映射 score/num_comments/removed", out.get("aaa"))
    ck(out.get("bbb", {}).get("removed") is True, "被删帖标记 removed=True", out.get("bbb"))
    ck("ccc" not in out and "ddd" not in out, "档案里没有的 id 不出现在结果里", sorted(out))


def test_include_body_and_status():
    """客户验收标准 1-4: 字段必在 / 状态可判 / 去 HTML 与转义 / 截断自洽。"""
    _seed()
    d = ps.top_posts("SaaS", window_days=0, limit=10, include_body=True, body_max_chars=10)
    by = {i["post_id"]: i for i in d["items"]}
    need = {"body", "body_len", "body_truncated", "body_status"}
    ck(all(need <= set(v) for v in by.values()), "每条都带 4 个正文字段 (值可为 null)")
    ck(by["p1"]["body_status"] == "ok"
       and "<p>" not in by["p1"]["body"] and "&amp;" not in by["p1"]["body"],
       "ok: 去掉了 HTML 标签与 &amp; 实体", by["p1"]["body"])
    ck(by["p1"]["body_truncated"] is True and by["p1"]["body_len"] > 10,
       "截断自洽: body_truncated=true 时 body_len > body_max_chars",
       (by["p1"]["body_len"], by["p1"]["body"]))
    ck(by["p2"]["body_status"] == "removed" and by["p2"]["body"] is None,
       "removed: body=null (不用空串冒充)", by["p2"])
    ck(by["p3"]["body_status"] == "link_only", "link_only: 空正文 + 外链", by["p3"])
    ck(by["p4"]["body_status"] == "missing", "missing: 空正文 + reddit 内链", by["p4"])
    ck(by["p5"]["body_status"] == "deleted", "deleted: 作者已删", by["p5"])
    d2 = ps.top_posts("SaaS", window_days=0, limit=1)
    ck("body" not in d2["items"][0], "include_body=false 时响应不多字段 (零影响)")


def test_limit_offset_and_total():
    """owner 定调: 服务端只排序, 取多少由调用方决定 (limit 生效 + offset 翻页)。"""
    _seed()
    d1 = ps.top_posts("SaaS", window_days=0, limit=2, sort="new")
    d2 = ps.top_posts("SaaS", window_days=0, limit=2, sort="new", offset=2)
    ids1 = [i["post_id"] for i in d1["items"]]
    ids2 = [i["post_id"] for i in d2["items"]]
    ck(len(ids1) == 2 and len(ids2) == 2 and not (set(ids1) & set(ids2)),
       "offset 翻页不重叠 (2 + 2)", (ids1, ids2))
    ck(d1["total_in_window"] == 5 and d1["has_more"] is True,
       "total_in_window=5 / has_more=true (调用方自己决定读多少)", d1["total_in_window"])
    d3 = ps.top_posts("SaaS", window_days=0, limit=10000)
    ck(d3["limit_applied"] == 1000 and d3["limit_clamped"] is True,
       "超上限只回显限制 (1000), 不静默改语义", (d3["limit_applied"], d3["limit_clamped"]))
    d4 = ps.top_posts("SaaS", window_days=0, limit=500)
    ck(d4["limit_applied"] == 500 and d4["limit_clamped"] is False,
       "500 条直接生效 (旧版上限 100 会砍掉)", d4["limit_applied"])


def test_post_body_and_author():
    _seed()
    d = ps.post_body("p1", max_chars=5)
    ck(d["post_id"] == "p1" and d["body_status"] == "ok" and d["body_truncated"] is True,
       "post_body: 按 id 精确取 + 截断", {k: d.get(k) for k in ("post_id", "body_status")})
    ck(ps.post_body("p1", sub="other").get("error"), "post_body: sub 不符要报错 (防 id 用错社区)")
    ck(ps.post_body("nope").get("error"), "post_body: 不存在的 id 明确报错")
    ck(ps.clean_author("u/HopefulBread5119 Score: 803") == "u/HopefulBread5119",
       "author 清洗: 去掉 Score: N 污染")
    x = ps.top_posts("other", window_days=0, limit=1)["items"][0]
    ck(x["author"] == "u/HopefulBread5119", "榜单里的 author 已清洗", x["author"])


if __name__ == "__main__":
    for fn in (test_sort_by_score_in_window, test_sort_by_comments, test_sort_by_new,
               test_window_and_normalization, test_limit_clamp_and_bad_sort,
               test_rows_contract, test_heat_candidates_rotation,
               test_apply_heat_refresh, test_tick_once_with_fake_provider,
               test_schema_migration_adds_columns, test_fetch_posts_by_ids_mapping,
               test_include_body_and_status, test_limit_offset_and_total,
               test_post_body_and_author):
        print("==", fn.__name__)
        fn()
    print("\n" + ("ALL OK" if not FAILS else "FAILED %d: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
