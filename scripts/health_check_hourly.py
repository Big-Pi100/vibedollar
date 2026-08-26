# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检脚本（只读，VPS 上执行）"""
import sys, json, datetime
sys.path.insert(0, "/opt/vibedollar")
import psycopg2

conn = psycopg2.connect(host="127.0.0.1", dbname="vibedollar", user="vibedollar", password="")
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = 8000")
now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
print("=== TS ===", now)

print("=== RUN_LOG 40min ===")
cur.execute("""SELECT event, ts, ok, left(detail,60) FROM run_log
               WHERE ts >= datetime('now','-40 minutes') ORDER BY ts DESC LIMIT 20""")
rows = cur.fetchall()
for r in rows:
    print(r)
if not rows:
    print("(40min 内 0 事件)")

print("=== LAST BY EVENT ===")
cur.execute("SELECT event, MAX(ts) FROM run_log GROUP BY event ORDER BY event")
for r in cur.fetchall():
    print(r)

print("=== PULL 最近 15 条 ===")
cur.execute("""SELECT ts, ok, left(detail,80) FROM run_log WHERE event='pull'
               ORDER BY ts DESC LIMIT 15""")
for r in cur.fetchall():
    print(r)

print("=== DB LOCKS ===")
cur.execute("""
SELECT pid, state, age(clock_timestamp(), xact_start) AS xact_age,
       left(query, 100) AS q
FROM pg_stat_activity
WHERE datname = 'vibedollar' AND pid <> pg_backend_pid()
ORDER BY CASE WHEN state='idle in transaction' THEN 0 ELSE 1 END, xact_start
LIMIT 20""")
for r in cur.fetchall():
    print(r)

print("=== BLOCKED QUERIES ===")
cur.execute("""
SELECT w.pid AS blocked_pid, left(w.query,80) AS blocked_q,
       b.pid AS blocker_pid, left(b.query,80) AS blocker_q,
       age(clock_timestamp(), w.query_start) AS wait_age
FROM pg_stat_activity w
JOIN pg_stat_activity b ON w.pid = ANY(pg_blocking_pids(w.pid))
WHERE w.datname = 'vibedollar'
ORDER BY wait_age DESC LIMIT 10""")
rows = cur.fetchall()
for r in rows:
    print(r)
if not rows:
    print("(无阻塞)")

print("=== LEAD_POOL DIST ===")
cur.execute("""SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC""")
for r in cur.fetchall():
    print(r)
cur.execute("SELECT count(*) FROM lead_pool")
print("lead_pool total:", cur.fetchone()[0])

print("=== POST_STORE COUNT ===")
try:
    cur.execute("SELECT count(*) FROM post_store")
    print("post_store:", cur.fetchone()[0])
except Exception as e:
    print("post_store count FAILED (locked?):", e)

print("=== WORD_QUEUE DIST ===")
try:
    cur.execute("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
    for r in cur.fetchall():
        print(r)
    # 活跃词 failed 占比: ref_count > 0
    cur.execute("SELECT count(*) FROM word_queue WHERE status='pending'")
    pend = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM word_queue WHERE status='failed' AND ref_count > 0")
    failed_active = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM word_queue WHERE status='failed' AND ref_count = 0")
    failed_sleep = cur.fetchone()[0]
    denom = pend + failed_active
    ratio = (failed_active / denom * 100.0) if denom else 0.0
    print("active-failed-ratio: pend=%d failed_active=%d failed_sleep=%d ratio=%.2f%%" % (pend, failed_active, failed_sleep, ratio))
except Exception as e:
    print("word_queue FAILED:", e)

print("=== EMPTY WORD SUBSCRIPTIONS ===")
try:
    cur.execute("""SELECT s.id, s.email FROM subscriptions s
                   WHERE s.status='active' AND NOT EXISTS (
                     SELECT 1 FROM product_keywords pk
                     WHERE pk.subscription_id = s.id AND pk.active = 1)
                   LIMIT 10""")
    rows = cur.fetchall()
    print("empty_active_subs:", len(rows))
    for r in rows:
        print(r)
except Exception as e:
    print("empty subs check FAILED:", e)

print("=== SUB_PULL_STATE ===")
try:
    cur.execute("""SELECT COUNT(*),
                   MIN(CASE WHEN last_pull_at NOT LIKE '____-__-__%' THEN 'bad' END) AS has_bad
                   FROM sub_pull_state""")
    print(cur.fetchone())
    cur.execute("""SELECT last_pull_at, COUNT(*) FROM sub_pull_state
                   WHERE last_pull_at LIKE '____-__-__%'
                   GROUP BY last_pull_at ORDER BY last_pull_at DESC LIMIT 5""")
    for r in cur.fetchall():
        print(r)
except Exception as e:
    print("sub_pull_state FAILED:", e)

print("=== LLM USAGE TODAY ===")
cur.execute("""SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
               FROM llm_usage WHERE date(ts,'localtime') = date('now','localtime')""")
cnt, pt, ct = cur.fetchone()
cost = pt/1e6*1.94 + ct/1e6*5.81
print("calls=%d prompt_tokens=%d completion_tokens=%d cost=%.4f" % (cnt, pt, ct, cost))
cur.execute("""SELECT caller, count(*) FROM llm_usage
               WHERE date(ts,'localtime') = date('now','localtime')
               GROUP BY caller ORDER BY count(*) DESC LIMIT 5""")
for r in cur.fetchall():
    print(r)
cur.execute("SELECT MAX(ts) FROM llm_usage")
print("llm last:", cur.fetchone()[0])
cur.execute("SELECT count(*) FROM llm_usage WHERE date(ts,'localtime') = date('now','localtime') AND ok = 0")
print("today fail:", cur.fetchone()[0])
cur.execute("""SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
               FROM llm_usage WHERE date(ts,'localtime') = date('now','localtime','-1 day')""")
cnt2, pt2, ct2 = cur.fetchone()
print("yesterday calls=%d cost=%.4f" % (cnt2, (pt2/1e6*1.94 + ct2/1e6*5.81)))

print("=== VERIFICATION_CODES ===")
try:
    cur.execute("SELECT created_at FROM verification_codes ORDER BY created_at DESC LIMIT 3")
    rows = cur.fetchall()
    for r in rows:
        print(r)
    if not rows:
        print("(空表)")
except Exception as e:
    print("verification_codes FAILED:", e)

conn.close()
print("=== DONE ===")
