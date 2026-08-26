# -*- coding: utf-8 -*-
import sys; sys.path.insert(0,"/opt/vibedollar")
import psycopg2
conn = psycopg2.connect(host="127.0.0.1", user="vibedollar", password="vibedollar_pg_2026", dbname="vibedollar")
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = 8000")
print("=== PULL 时间线 (最近 30 条) ===")
cur.execute("SELECT ts, ok, left(detail,60) FROM run_log WHERE event='pull' ORDER BY ts DESC LIMIT 30")
for r in cur.fetchall(): print(r)
print("=== LAST BY EVENT (含失败计数) ===")
cur.execute("SELECT event, MAX(ts), SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) FROM run_log GROUP BY event ORDER BY event")
for r in cur.fetchall(): print(r)
print("=== DB ACTIVITY (top) ===")
cur.execute("""SELECT pid, state, age(clock_timestamp(), xact_start) AS xact_age, left(query,90) AS q
FROM pg_stat_activity WHERE datname='vibedollar' AND pid <> pg_backend_pid()
ORDER BY CASE WHEN state='idle in transaction' THEN 0 ELSE 1 END, xact_start LIMIT 15""")
for r in cur.fetchall(): print(r)
print("=== BLOCKED QUERIES ===")
cur.execute("""SELECT w.pid, left(w.query,70) AS wq, b.pid, age(clock_timestamp(), w.query_start) AS age
FROM pg_stat_activity w JOIN pg_stat_activity b ON w.pid = ANY(pg_blocking_pids(w.pid))
WHERE w.datname='vibedollar' ORDER BY age DESC LIMIT 8""")
rows = cur.fetchall()
for r in rows: print(r)
if not rows: print("(无阻塞)")
conn.close()
print("DONE")
