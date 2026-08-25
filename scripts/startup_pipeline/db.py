"""startup_pipeline 数据层 (2026-08-24 管线 v3)。

2026-08-25 O1 修复: 原 sqlite3.connect 写 SQLite (与主系统 PG 分裂 —
  sub_id 关联跨库断裂) → 改 db_conn() 双后端: PG 模式写 PG 与主系统
  同库; SQLite 模式保持原样 (VIBEDOLLAR_DB_MODE 控制)。
"""
import os, time, sys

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
    # 项目根入 path (脚本可从任意 cwd 运行)
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if _root not in sys.path:
        sys.path.insert(0, _root)
    from vibedollar_v2.pipeline.db import db_conn
    c = db_conn()
    c.execute(SCHEMA)  # 幂等建表 (兼容桥转换 — PG: AUTOINCREMENT→BIGSERIAL)
    c.commit()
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
