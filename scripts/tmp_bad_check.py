# -*- coding: utf-8 -*-
import sys; sys.path.insert(0,"/opt/vibedollar")
import psycopg2
conn = psycopg2.connect(host="127.0.0.1", user="vibedollar", password="vibedollar_pg_2026", dbname="vibedollar")
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = 8000")
cur.execute("SELECT COUNT(*) FROM sub_pull_state WHERE last_pull_at NOT LIKE '____-__-__%'")
print("bad last_pull_at count:", cur.fetchone()[0])
cur.execute("SELECT COUNT(*) FROM sub_pull_state WHERE last_pull_at LIKE '____-__-__%'")
print("good last_pull_at count:", cur.fetchone()[0])
conn.close()
print("DONE")
