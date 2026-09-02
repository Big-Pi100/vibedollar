import sys, datetime
sys.path.insert(0, "/opt/vibedollar")
env = {}
for line in open("/opt/vibedollar/.env"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")
dsn = env.get("VIBEDOLLAR_PG_DSN")
import psycopg2
conn = psycopg2.connect(dsn)
cur = conn.cursor()

print("=== RUN_LOG 40min ===")
cur.execute("""SELECT event, to_char(MAX(ts)::timestamp,'MM-DD HH24:MI:SS'), COUNT(*) FILTER (WHERE ok=0), COUNT(*)
FROM run_log WHERE ts::timestamp >= now() - interval '40 minutes' GROUP BY event ORDER BY event""")
for r in cur.fetchall():
    print(r)
print("--- latest detail per event ---")
cur.execute("""SELECT DISTINCT ON (event) event, to_char(ts::timestamp,'MM-DD HH24:MI:SS'), ok, left(coalesce(detail,''),60)
FROM run_log WHERE ts::timestamp >= now() - interval '40 minutes' ORDER BY event, ts DESC""")
for r in cur.fetchall():
    print(r)

print("=== RUN_LOG 24h ok=0 ===")
cur.execute("""SELECT event, COUNT(*) FROM run_log WHERE ts::timestamp >= now() - interval '24 hours' AND ok=0 GROUP BY event ORDER BY COUNT(*) DESC""")
for r in cur.fetchall():
    print(r)

print("=== pull 60s rhythm (last 10 pull events) ===")
cur.execute("""SELECT to_char(ts::timestamp,'HH24:MI:SS'), ok, left(coalesce(detail,''),60) FROM run_log
WHERE event='pull' AND ts::timestamp >= now() - interval '15 minutes' ORDER BY ts DESC LIMIT 10""")
for r in cur.fetchall():
    print(r)

print("=== sub_pull_state interval dist ===")
cur.execute("""SELECT current_interval, COUNT(*) FROM sub_pull_state GROUP BY current_interval ORDER BY COUNT(*) DESC""")
for r in cur.fetchall():
    print(r)

print("=== lead_pool status dist ===")
cur.execute("SELECT status, COUNT(*) FROM lead_pool GROUP BY status ORDER BY COUNT(*) DESC")
for r in cur.fetchall():
    print(r)
cur.execute("SELECT COUNT(*) FROM lead_pool")
print("total:", cur.fetchone()[0])

print("=== post_store ===")
cur.execute("SELECT COUNT(*) FROM post_store")
print("count:", cur.fetchone()[0])

print("=== word_queue ===")
cur.execute("SELECT status, COUNT(*) FROM word_queue GROUP BY status ORDER BY COUNT(*) DESC")
for r in cur.fetchall():
    print(r)
cur.execute("SELECT COUNT(*) FROM word_queue WHERE status='failed' AND ref_count>0")
failed_ref = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM word_queue WHERE status='pending'")
pending = cur.fetchone()[0]
print(f"active-failed(ref>0)={failed_ref} pending={pending} ratio={failed_ref/(pending+failed_ref)*100:.2f}%")

print("=== product_keywords ===")
cur.execute("SELECT status, COUNT(*) FROM product_keywords GROUP BY status")
for r in cur.fetchall():
    print(r)

print("=== empty keyword subs (active) ===")
cur.execute("""
SELECT ps.id, ps.product, ps.status FROM product_subs ps
WHERE ps.status='active'
AND NOT EXISTS (SELECT 1 FROM product_keywords pk WHERE pk.product_id=ps.product_id AND pk.status='active')
""")
for r in cur.fetchall():
    print(r)
print("empty_count:", cur.rowcount if cur.description else 0)

print("=== product_subs status ===")
cur.execute("SELECT status, COUNT(*) FROM product_subs GROUP BY status")
for r in cur.fetchall():
    print(r)

print("=== llm_usage today ===")
cur.execute("""SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0), COALESCE(SUM(completion_tokens),0),
COALESCE(SUM(cache_hit_tokens),0), COALESCE(SUM(cache_miss_tokens),0),
COUNT(*) FILTER (WHERE ok=0), to_char(MAX(ts)::timestamp,'HH24:MI:SS')
FROM llm_usage WHERE ts::timestamp >= date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai'""")
r = cur.fetchone()
print("count/prompt/comp/cache_hit/cache_miss/fail/last:", r)
cur.execute("""SELECT caller, COUNT(*) FROM llm_usage
WHERE ts::timestamp >= date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai'
GROUP BY caller ORDER BY COUNT(*) DESC LIMIT 5""")
for r in cur.fetchall():
    print("caller:", r)
cur.execute("""SELECT COUNT(*) FROM llm_usage WHERE ts::timestamp >= now() - interval '24 hours' AND ok=0""")
print("24h fail:", cur.fetchone()[0])

print("=== verification_codes recent 3 ===")
cur.execute("""SELECT email, to_char(created_at::timestamp,'MM-DD HH24:MI'), verified FROM verification_codes
ORDER BY created_at DESC LIMIT 3""")
for r in cur.fetchall():
    print(r)

print("=== pg health ===")
cur.execute("""SELECT COUNT(*) FILTER (WHERE state='idle in transaction'), COUNT(*) FILTER (WHERE wait_event_type='Lock')
FROM pg_stat_activity WHERE datname=current_database()""")
print("idle_in_txn/waiting:", cur.fetchone())

conn.close()
