import sys
sys.path.insert(0, "/opt/vibedollar")
env = {}
for line in open("/opt/vibedollar/.env"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")
dsn = env.get("VIBEDOLLAR_PG_DSN")
print("DSN_FOUND:", bool(dsn))
import psycopg2
conn = psycopg2.connect(dsn)
cur = conn.cursor()
cur.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s ORDER BY tablename", ("public",))
tables = [r[0] for r in cur.fetchall()]
print("TABLES:", tables)
for t in ["run_log", "lead_pool", "word_queue", "llm_usage", "verification_codes", "sub_pull_state", "product_keywords", "product_subs", "post_store"]:
    if t in tables:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name=%s ORDER BY ordinal_position", (t,))
        print(t, "=>", [r[0] for r in cur.fetchall()])
conn.close()
