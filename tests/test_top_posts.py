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
        heat_refreshed_at INTEGER DEFAULT 0, heat_refresh_n INTEGER DEFAULT 0,
        heat_ok_at INTEGER DEFAULT 0)""")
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
    st = ps.apply_heat_refresh([("p1", 523, 42), ("p4", None, None)])
    conn = sqlite3.connect(path)
    row = conn.execute("SELECT score, comments_count, heat_refresh_n, heat_refreshed_at, "
                       "heat_ok_at FROM post_store WHERE post_id='p1'").fetchone()
    miss = conn.execute("SELECT score, heat_refresh_n, heat_ok_at FROM post_store "
                        "WHERE post_id='p4'").fetchone()
    conn.close()
    ck(st == {"ok": 1, "miss": 1, "updated": 2},
       "apply_heat_refresh 分开报 成功读数/缺失/总数", st)
    ck(row[0] == 523 and row[1] == 42 and row[2] == 1 and row[3] > 0,
       "命中: score/comments 回写 + 次数/时刻记账", row)
    ck(row[4] > 0, "命中: 写 heat_ok_at (真的读到过)", row)
    ck(miss[1] == 1, "缺失: 只推计数 (score 不动)", miss)
    ck(miss[2] == 0,
       "缺失: **不写 heat_ok_at** —— 否则读面会声称一次不存在的读数 (客户 §5.2 的坑)", miss)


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
    # 池是 90 天（榜的默认窗口）→ SaaS 的 p1(2d)/p2(10d)/p3(40d) 都在池内。
    # p3 帖龄 40 天 > RECENT_DAYS(14) → 上限 1 次，但它本来就没刷过，所以这一轮仍入选。
    ck(r["candidates"] == 3 and r["fetched"] == 1 and r["missing"] == 2,
       "tick: 3 条候选 (90 天池), 1 条回捞到, 2 条档案缺失", r)
    ck(r["ok"] == 1 and r["updated"] == 3,
       "tick: 缺失也计一次尝试, 但 ok 只数真读到的", r)
    conn = sqlite3.connect(path)
    row = conn.execute("SELECT score, comments_count, heat_refresh_n, heat_refreshed_at, "
                       "heat_ok_at FROM post_store WHERE post_id='p1'").fetchone()
    miss = conn.execute("SELECT heat_refresh_n, heat_refreshed_at, heat_ok_at FROM post_store "
                        "WHERE post_id='p2'").fetchone()
    conn.close()
    ck(row[0] == 900 and row[1] == 7 and row[2] == 1 and row[3] > 0,
       "tick: 命中帖的 score/comments 已回写 + 次数/时刻记账", row)
    ck(row[4] > 0, "tick: 命中帖写了 heat_ok_at", row)
    ck(miss[0] == 1 and miss[1] > 0, "tick: 缺失帖也记账 (不再被反复选中)", miss)
    ck(miss[2] == 0, "tick: 缺失帖没有 heat_ok_at (读数不存在就是不存在)", miss)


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
    ck({"heat_refreshed_at", "heat_refresh_n", "heat_ok_at"} <= cols,
       "老库自动补 heat_refreshed_at / heat_refresh_n / heat_ok_at 三列 (幂等)",
       sorted(cols))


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


def test_heat_visibility_first():
    """A (2026-10-18 晚): 选帖按**榜上名次**挑, 不按时间挑。

    旧口径实测把 400 条全打在帖龄 0-2 小时的帖上、只覆盖 77/215 个 sub, 与用户看的
    `sort=score` 榜头几乎不重叠。这里用一个"最新帖分数很低"的构造证明新口径会先挑
    榜头那条, 而不是最新那条。
    """
    path = _seed()
    conn = sqlite3.connect(path)
    now = int(time.time())
    # 最新帖 (1 小时前) 但只有 3 赞 —— 旧口径会第一个选它
    conn.execute("INSERT INTO post_store (post_id, sub, title, body, author, url, "
                 "score, comments_count, created_utc, fetched_at) "
                 "VALUES ('fresh','SaaS','t','','u','',3,0,?,'')", (now - 3600,))
    conn.commit()
    conn.close()
    ps.db_conn = lambda: sqlite3.connect(path)          # type: ignore[assignment]
    ps.is_pg = lambda: False                             # type: ignore[assignment]

    ids = ps.heat_candidates(limit=1, window_days=90, subs=["saas"])
    ck(ids == ["p1"],
       "按名次挑: 先刷榜首 p1(500 赞), 不是最新的 fresh(3 赞)", ids)

    # 名次横扫: 前 2 条应是 p1(500) → p2(120), 而不是"最新的两条"
    ids2 = ps.heat_candidates(limit=2, window_days=90, subs=["saas"])
    ck(ids2 == ["p1", "p2"], "按名次横扫: 前 2 条 = 榜上前 2 名", ids2)

    # top_k 生效: 只允许看前 1 名时, p2/p3 不该入选
    ids3 = ps.heat_candidates(limit=10, window_days=90, subs=["saas"], top_k=1)
    ck(ids3 == ["p1"], "top_k=1 只覆盖每个 sub 的 #1", ids3)


def test_heat_old_cap():
    """A: 老帖只刷一次（一次读数就能永久修正幼年快照），近期帖可刷多次。"""
    path = _seed()
    conn = sqlite3.connect(path)
    now = int(time.time())
    # p3 是 40 天前的老帖 → 上限 1；把它标成已刷 1 次 → 本轮不该再入选
    conn.execute("UPDATE post_store SET heat_refresh_n=1 WHERE post_id='p3'")
    conn.commit()
    conn.close()
    ps.db_conn = lambda: sqlite3.connect(path)          # type: ignore[assignment]
    ps.is_pg = lambda: False                             # type: ignore[assignment]
    ids = ps.heat_candidates(limit=10, window_days=90, subs=["saas"],
                             recent_days=14, max_refresh=4, old_cap=1)
    ck("p3" not in ids,
       "老帖 (40 天) 刷过 1 次就退出 (上限 old_cap=1, 不按 4 次算)", ids)
    # 反过来: 把 recent_days 放大到 60 天, p3 就算"还在动" → 上限 4, 应重新入选
    ids2 = ps.heat_candidates(limit=10, window_days=90, subs=["saas"],
                              recent_days=60, max_refresh=4, old_cap=1)
    ck("p3" in ids2,
       "recent_days 覆盖到 p3 时它按近期帖算 (上限 4), 重新入选", ids2)


def test_heat_age_only_counts_real_reads():
    """读面: heat_age_h 只认成功读数 (heat_ok_at), 不认尝试 (heat_refreshed_at)。

    这是客户 §5.2 误判的直接成因 —— 查不到的帖曾经也显示"刚刷过"。
    """
    path = _seed()
    conn = sqlite3.connect(path)
    now = int(time.time())
    # p2: 试过 2 次但一次都没真读到 (heat_ok_at 留在 0)
    conn.execute("UPDATE post_store SET heat_refresh_n=2, heat_refreshed_at=? "
                 "WHERE post_id='p2'", (now - 1200,))
    # p1: 30 分钟前真的读到过
    conn.execute("UPDATE post_store SET heat_refresh_n=1, heat_refreshed_at=?, heat_ok_at=? "
                 "WHERE post_id='p1'", (now - 1800, now - 1800))
    conn.commit()
    conn.close()
    ps.db_conn = lambda: sqlite3.connect(path)          # type: ignore[assignment]
    ps.is_pg = lambda: False                             # ^
    d = ps.top_posts("SaaS", window_days=90, limit=10)
    by = {i["post_id"]: i for i in d["items"]}
    ck(by["p1"]["heat_age_h"] is not None and by["p1"]["heat_age_h"] > 0,
       "真读到过的帖: heat_age_h 有值", by["p1"].get("heat_age_h"))
    ck(by["p2"]["heat_age_h"] is None,
       "只尝试过、没真读到的帖: heat_age_h=null (不冒充刷新)", by["p2"].get("heat_age_h"))
    ck(by["p2"]["heat_attempts"] == 2,
       "但 heat_attempts 如实报 2 (看得出'试过但读不到')", by["p2"].get("heat_attempts"))


def test_refresh_on_demand_helper():
    """C (2026-10-18 晚): refresh=true 的同步刷新 —— 只刷这次要看的那几条。"""
    path = _seed()
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as asmod
    from vibedollar_v2 import mcp_server as ms
    called = {}

    class FakeProv:
        def fetch_posts_by_ids(self, ids, chunk=50):
            called["ids"] = list(ids)
            return {i: {"score": 7777, "comments_count": 11, "removed": False}
                    for i in ids}

    orig_rl, orig_prov = asmod.rate_limited_recently, asmod.ArcticShiftProvider
    asmod.rate_limited_recently = lambda *a, **k: False
    asmod.ArcticShiftProvider = FakeProv
    try:
        r = ms._refresh_board_heat("SaaS", window_days=90, limit=2, sort="score",
                                   offset=0, refresh_max=50)
        ck(called.get("ids") == ["p1", "p2"],
           "只刷这次要返回的前 2 条 (不是全库乱刷)", called.get("ids"))
        ck(r["refreshed_n"] == 2 and r["missing"] == 0,
           "回执报 refreshed_n / missing", {k: r.get(k) for k in ("refreshed_n", "missing")})
        # 刷新后重新读榜, 分数应已变成 7777
        d = ps.top_posts("SaaS", window_days=90, limit=2)
        ck([i["score"] for i in d["items"]] == [7777, 7777],
           "刷新已落库 (重读即新值)", [i["score"] for i in d["items"]])
        # 撞 429 → 让路, 不阻塞
        asmod.rate_limited_recently = lambda *a, **k: True
        r2 = ms._refresh_board_heat("SaaS", limit=2)
        ck(r2.get("skipped") == "rate_limited" and r2["refreshed_n"] == 0,
           "撞 429 时让路, 返回 skipped=rate_limited", r2)
    finally:
        asmod.rate_limited_recently, asmod.ArcticShiftProvider = orig_rl, orig_prov


def test_pg_placeholder_consistency():
    """PG 分支的 `%s` 个数必须等于参数个数 —— 这类错误只在部署后才会炸。

    本地一律跑 sqlite（`?`），所以 `is_pg()=True` 的那条分支平时一行都没执行过。
    这里桩掉 `_conn`，把 PG 版 SQL 与参数抓出来数一遍。
    """
    _seed()
    seen = {}

    class FakeCur:
        def __init__(self):
            self.sql, self.args = "", ()

        def execute(self, sql, args=None):
            self.sql, self.args = sql, tuple(args or ())
            return self

        def fetchall(self):
            return []

        def close(self):
            pass

    orig_conn, orig_pg = ps._conn, ps.is_pg
    ps.is_pg = lambda: True                              # type: ignore[assignment]
    ps._conn = lambda: FakeCur()                         # type: ignore[assignment]
    try:
        cur = ps._conn()
        ps._conn = lambda: cur                           # type: ignore[assignment]
        ps.heat_candidates(limit=7, window_days=90, subs=["saas", "webdev"])
        n_ph = cur.sql.count("%s")
        ck(n_ph == len(cur.args),
           "PG: heat_candidates 的 %s 个数必须等于参数个数", (n_ph, len(cur.args)))
        ck("ROW_NUMBER() OVER (PARTITION BY LOWER(sub)" in cur.sql,
           "PG: 有按 sub 的排名窗口函数 (按可见度挑)", cur.sql[:80])
        ck(cur.args[-1] == 7, "PG: 最后一个参数是 limit (占位符顺序不能错)", cur.args[-1])
    finally:
        ps._conn, ps.is_pg = orig_conn, orig_pg      # type: ignore[assignment]


if __name__ == "__main__":
    for fn in (test_sort_by_score_in_window, test_sort_by_comments, test_sort_by_new,
               test_window_and_normalization, test_limit_clamp_and_bad_sort,
               test_rows_contract, test_heat_candidates_rotation,
               test_heat_visibility_first, test_heat_old_cap,
               test_heat_age_only_counts_real_reads,
               test_apply_heat_refresh, test_tick_once_with_fake_provider,
               test_schema_migration_adds_columns, test_fetch_posts_by_ids_mapping,
               test_include_body_and_status, test_limit_offset_and_total,
               test_post_body_and_author, test_refresh_on_demand_helper,
               test_pg_placeholder_consistency):
        print("==", fn.__name__)
        fn()
    print("\n" + ("ALL OK" if not FAILS else "FAILED %d: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
