# -*- coding: utf-8 -*-
"""探测时间列类型与样例值"""
import sys

dsn = None
with open("/opt/vibedollar/.env", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line.startswith("VIBEDOLLAR_PG_DSN="):
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
            break

import psycopg2
conn = psycopg2.connect(dsn, connect_timeout=10)
conn.autocommit = True
cur = conn.cursor()

for t, col in [("run_log","ts"), ("llm_usage","ts"), ("verification_codes","created_at"),
               ("post_store","fetched_at"), ("lead_pool","created_at"), ("sub_pull_state","last_pull_at")]:
    cur.execute("SELECT data_type FROM information_schema.columns WHERE table_name=%s AND column_name=%s", (t,col))
    dt = cur.fetchone()
    try:
        cur.execute(f"SELECT {col} FROM {t} ORDER BY 1 DESC LIMIT 2")
        samples = cur.fetchall()
    except Exception as e:
        samples = [("ERR", str(e))]
    print(f"[{t}.{col}] type={dt} samples={samples}")

conn.close()
