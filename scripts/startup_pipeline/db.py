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
    """按 domain 判重 (2026-08-24: name 变体不再重复行); name 清洗 (去 markdown **)。"""
    name = (name or "").replace("*", "").strip()[:60]
    domain = (domain or "").lower().replace("www.", "")
    c = conn()
    if domain:
        ex = c.execute("SELECT id FROM startup_pipeline WHERE domain=?",
                       (domain,)).fetchone()
        if ex:
            c.execute("UPDATE startup_pipeline SET name=?, source=?, founder=? WHERE id=?",
                      (name, source, founder, ex[0]))
            c.commit()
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
