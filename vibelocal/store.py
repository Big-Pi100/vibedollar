"""本地库 —— 一个 sqlite 文件，没有服务端。

三张表:
    subs    你盯着哪些产品
    leads   找到的线索（带分数和等级）
    seen    已经看过的帖子（跨轮去重，避免重复打分烧 token）
"""
import hashlib
import sqlite3
import time
from pathlib import Path


def url_hash(url: str) -> str:
    return hashlib.md5((url or "").encode("utf-8")).hexdigest()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    _create(conn)
    return conn


def _create(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS subs (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        product      TEXT NOT NULL,
        product_en   TEXT DEFAULT '',
        created_at   TEXT,
        last_run_at  TEXT DEFAULT '',
        last_run_n   INTEGER DEFAULT 0,
        total_leads  INTEGER DEFAULT 0,
        UNIQUE(product)
    );

    CREATE TABLE IF NOT EXISTS leads (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id      INTEGER NOT NULL,
        url         TEXT NOT NULL,
        url_hash    TEXT NOT NULL,
        title       TEXT DEFAULT '',
        subreddit   TEXT DEFAULT '',
        author      TEXT DEFAULT '',
        score       INTEGER DEFAULT 0,
        intent      TEXT DEFAULT '',
        reason      TEXT DEFAULT '',
        created_at  TEXT,
        UNIQUE(sub_id, url_hash)
    );

    CREATE TABLE IF NOT EXISTS seen (
        url_hash  TEXT PRIMARY KEY,
        ts        TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_leads_sub ON leads(sub_id, score DESC);
    """)
    conn.commit()


def add_sub(conn, product: str) -> int:
    cur = conn.execute(
        "INSERT OR IGNORE INTO subs (product, created_at) VALUES (?, ?)",
        (product.strip(), time.strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    if cur.rowcount:
        return cur.lastrowid
    row = conn.execute("SELECT id FROM subs WHERE product=?", (product.strip(),)).fetchone()
    return row["id"]


def list_subs(conn) -> list:
    return conn.execute("SELECT * FROM subs ORDER BY id").fetchall()


def seen_hashes(conn) -> set:
    return {r["url_hash"] for r in conn.execute("SELECT url_hash FROM seen")}


def mark_seen(conn, hashes) -> None:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn.executemany(
        "INSERT OR IGNORE INTO seen (url_hash, ts) VALUES (?, ?)",
        [(h, now) for h in hashes],
    )
    conn.commit()


def save_leads(conn, sub_id: int, rows: list) -> int:
    """rows: [{url, title, subreddit, author, score, intent, reason}]"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    before = conn.execute("SELECT COUNT(*) c FROM leads WHERE sub_id=?", (sub_id,)).fetchone()["c"]
    conn.executemany(
        "INSERT OR IGNORE INTO leads "
        "(sub_id, url, url_hash, title, subreddit, author, score, intent, reason, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (sub_id, r["url"], url_hash(r["url"]), r.get("title", ""),
             r.get("subreddit", ""), r.get("author", ""), r["score"],
             r.get("intent", ""), r.get("reason", ""), now)
            for r in rows
        ],
    )
    conn.commit()
    after = conn.execute("SELECT COUNT(*) c FROM leads WHERE sub_id=?", (sub_id,)).fetchone()["c"]
    n = after - before
    total = conn.execute("SELECT COUNT(*) c FROM leads WHERE sub_id=?", (sub_id,)).fetchone()["c"]
    conn.execute(
        "UPDATE subs SET last_run_at=?, last_run_n=?, total_leads=? WHERE id=?",
        (now, n, total, sub_id),
    )
    conn.commit()
    return n


def leads_of(conn, sub_id: int | None = None, min_score: int = 0, limit: int = 50) -> list:
    if sub_id:
        return conn.execute(
            "SELECT * FROM leads WHERE sub_id=? AND score>=? ORDER BY score DESC, id DESC LIMIT ?",
            (sub_id, min_score, limit)).fetchall()
    return conn.execute(
        "SELECT * FROM leads WHERE score>=? ORDER BY score DESC, id DESC LIMIT ?",
        (min_score, limit)).fetchall()
