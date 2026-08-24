"""startup_pipeline 数据层 (2026-08-24 管线 v3)。"""
import sqlite3, os, time

DB = os.environ.get("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS startup_pipeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, domain TEXT, source TEXT DEFAULT '',
  source_url TEXT DEFAULT '', founder TEXT DEFAULT '',
  email TEXT DEFAULT '', email_status TEXT DEFAULT 'pending',
  email_source TEXT DEFAULT '', sub_id INTEGER DEFAULT 0,
  sub_status TEXT DEFAULT 'pending', candidates INTEGER DEFAULT 0,
  email_sent_at TEXT DEFAULT '', reply_status TEXT DEFAULT '',
  created_at TEXT DEFAULT '')
"""

def conn():
    c = sqlite3.connect(DB)
    c.execute(SCHEMA)
    return c

def upsert_startup(name, domain, source, source_url, founder=""):
    """按 (name+domain) 去重插入。"""
    c = conn()
    ex = c.execute("SELECT id FROM startup_pipeline WHERE name=? AND domain=?",
                   (name, domain)).fetchone()
    if ex:
        c.close()
        return ex[0]
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cur = c.execute(
        "INSERT INTO startup_pipeline (name, domain, source, source_url, founder, created_at) "
        "VALUES (?,?,?,?,?,?)", (name, domain, source, source_url, founder, now))
    c.commit()
    sid = cur.lastrowid
    c.close()
    return sid
