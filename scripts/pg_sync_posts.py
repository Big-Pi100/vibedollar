"""PG 同步工具 (2026-08-25): SQLite 拉取增量 → PG + tsvector + 帖驱动匹配。

用法: python scripts/pg_sync_posts.py [--match]
生产 daemon 拉取写 PG (PG 模式) — 手动/运维拉取写 SQLite 后执行本脚本统一
"""
import os, sys, time, sqlite3
sys.path.insert(0, "/opt/vibedollar")
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.pipeline import post_driven_match

def sync(match=True):
    src = sqlite3.connect("/opt/vibedollar/data/mcp_store.db")
    pg = db_conn()
    t0 = time.time()
    pg.execute("ALTER TABLE post_store ADD COLUMN IF NOT EXISTS tsv tsvector")
    pg.commit()
    pg_ids = set(r[0] for r in pg.execute("SELECT post_id FROM post_store").fetchall())
    rows = src.execute("SELECT post_id, sub, title, body, author, score, comments_count, created_utc, url FROM post_store").fetchall()
    new_rows = [r for r in rows if r[0] not in pg_ids]
    print(f"同步: SQLite {len(rows)} | PG {len(pg_ids)} | 新增 {len(new_rows)}")
    for i in range(0, len(new_rows), 800):
        for r in new_rows[i:i+800]:
            try:
                pg.execute("INSERT INTO post_store (post_id, sub, title, body, author, score, comments_count, created_utc, url) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", list(r))
            except Exception:
                pass
        pg.commit()
    pg.execute("UPDATE post_store SET tsv = to_tsvector('english', coalesce(title,'')||' '||coalesce(body,'')) WHERE tsv IS NULL")
    pg.commit()
    pg.execute("CREATE INDEX IF NOT EXISTS idx_post_tsv ON post_store USING GIN (tsv)")
    pg.commit()
    pg.execute("""UPDATE post_store p SET pid = s.seq FROM (
        SELECT ctid, row_number() OVER (ORDER BY ctid) AS seq
        FROM post_store WHERE pid IS NULL) s WHERE p.ctid = s.ctid""")
    pg.commit()
    n = pg.execute("SELECT COUNT(*) FROM post_store").fetchone()[0]
    print(f"PG post_store: {n} ({time.time()-t0:.0f}s)")
    if match:
        m = post_driven_match.backfill(limit=100000)
        print(f"帖驱动匹配: {m} 新候选")
    src.close()
    pg.close()

if __name__ == "__main__":
    sync(match="--no-match" not in sys.argv)
