# -*- coding: utf-8 -*-
"""vibedollar 巡检 - 探测 PG 表结构（只读）"""
import sys, os

dsn = None
with open("/opt/vibedollar/.env", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line.startswith("VIBEDOLLAR_PG_DSN="):
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
if not dsn:
    print("VIBEDOLLAR_PG_DSN 未配置"); sys.exit(1)

import psycopg2
conn = psycopg2.connect(dsn, connect_timeout=10)
cur = conn.cursor()

tables = ["run_log", "lead_pool", "post_store", "word_queue", "product_keywords",
          "product_subs", "sub_pull_state", "llm_usage", "verification_codes"]
for t in tables:
    cur.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name=%s ORDER BY ordinal_position
    """, (t,))
    cols = [r[0] for r in cur.fetchall()]
    print(f"[{t}] ({len(cols)}): {', '.join(cols)}")

conn.close()
