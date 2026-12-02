"""本地库 store.py 的单元测试。

覆盖：url_hash 稳定性、subs 唯一性、seen 跨轮去重、leads 去重与计数、leads_of 过滤排序。
所有 DB 都建在 tmp_path 下，不碰真实 ~/.vibelocal。
"""
from vibelocal import store


# ── url_hash ─────────────────────────────────────────────────
def test_url_hash_stable_for_same_url():
    url = "https://www.reddit.com/r/SaaS/comments/abc/need_a_tool/"
    assert store.url_hash(url) == store.url_hash(url)


def test_url_hash_differs_for_different_url():
    assert store.url_hash("https://reddit.com/a") != store.url_hash("https://reddit.com/b")


def test_url_hash_handles_empty_and_none():
    # 空串与 None 都归一到同一 hash（不抛异常）
    assert store.url_hash("") == store.url_hash(None)


def test_url_hash_is_hex_md5():
    h = store.url_hash("https://x.test/1")
    assert isinstance(h, str)
    assert len(h) == 32
    assert all(c in "0123456789abcdef" for c in h)


# ── store.connect：建表幂等 ───────────────────────────────────
def test_connect_creates_tables_idempotently(tmp_path):
    db = tmp_path / "t.db"
    c1 = store.connect(db)
    tables = {r["name"] for r in c1.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"subs", "leads", "seen"}.issubset(tables)
    c1.close()
    # 再次 connect 不报错（CREATE IF NOT EXISTS）
    c2 = store.connect(db)
    assert store.list_subs(c2) == []
    c2.close()


# ── subs ─────────────────────────────────────────────────────
def test_add_sub_is_unique(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    id1 = store.add_sub(conn, "产品 A")
    id2 = store.add_sub(conn, "产品 A")
    assert id1 == id2, "同一产品重复 add 应返回同一个 id（UNIQUE 约束）"
    id3 = store.add_sub(conn, "产品 B")
    assert id3 != id1
    assert len(store.list_subs(conn)) == 2
    conn.close()


def test_add_sub_strips_whitespace(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    id1 = store.add_sub(conn, "  产品 A  ")
    id2 = store.add_sub(conn, "产品 A")
    assert id1 == id2
    conn.close()


# ── seen 跨轮去重 ────────────────────────────────────────────
def test_mark_seen_dedups_same_hash(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    h = store.url_hash("https://reddit.com/x")
    store.mark_seen(conn, [h])
    store.mark_seen(conn, [h])  # 同一条二次写入
    assert store.seen_hashes(conn) == {h}
    # 表里也只有一行
    n = conn.execute("SELECT COUNT(*) c FROM seen").fetchone()["c"]
    assert n == 1
    conn.close()


def test_mark_seen_accumulates_distinct(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    ha = store.url_hash("https://reddit.com/a")
    hb = store.url_hash("https://reddit.com/b")
    store.mark_seen(conn, [ha, hb])
    assert store.seen_hashes(conn) == {ha, hb}
    conn.close()


# ── leads：去重 + 计数 ───────────────────────────────────────
def _lead_row(url, score=50, **kw):
    base = {"url": url, "title": "t", "subreddit": "r/SaaS",
            "author": "u/a", "score": score, "intent": "medium", "reason": "r"}
    base.update(kw)
    return base


def test_save_leads_dedups_same_url_per_sub(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    sid = store.add_sub(conn, "产品 A")
    n1 = store.save_leads(conn, sid, [_lead_row("https://reddit.com/1")])
    n2 = store.save_leads(conn, sid, [_lead_row("https://reddit.com/1")])
    assert n1 == 1
    assert n2 == 0, "同一 url 二次入库不应新增（UNIQUE(sub_id,url_hash)）"
    total = conn.execute("SELECT COUNT(*) c FROM leads WHERE sub_id=?", (sid,)).fetchone()["c"]
    assert total == 1
    conn.close()


def test_save_leads_updates_subs_counters(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    sid = store.add_sub(conn, "产品 A")
    store.save_leads(conn, sid, [
        _lead_row("https://reddit.com/1"),
        _lead_row("https://reddit.com/2"),
    ])
    row = conn.execute(
        "SELECT total_leads, last_run_n, last_run_at FROM subs WHERE id=?", (sid,)
    ).fetchone()
    assert row["total_leads"] == 2
    assert row["last_run_n"] == 2
    assert row["last_run_at"]  # 非空时间戳
    conn.close()


def test_leads_of_filters_by_min_score_and_orders_desc(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    sid = store.add_sub(conn, "产品 A")
    store.save_leads(conn, sid, [
        _lead_row("https://reddit.com/low", score=10),
        _lead_row("https://reddit.com/mid", score=40),
        _lead_row("https://reddit.com/high", score=80),
    ])
    rows = store.leads_of(conn, sub_id=sid, min_score=20)
    scores = [r["score"] for r in rows]
    assert scores == [80, 40], "应按分数降序且过滤掉 <20 的"
    conn.close()


def test_leads_of_without_sub_returns_all(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    sid1 = store.add_sub(conn, "产品 A")
    sid2 = store.add_sub(conn, "产品 B")
    store.save_leads(conn, sid1, [_lead_row("https://reddit.com/1")])
    store.save_leads(conn, sid2, [_lead_row("https://reddit.com/2")])
    rows = store.leads_of(conn)
    assert len(rows) == 2
    conn.close()
