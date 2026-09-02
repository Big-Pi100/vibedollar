# -*- coding: utf-8 -*-
"""vibedollar 巡检 - 补充检查"""
import sys, json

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
out = {}

def q(sql):
    cur.execute(sql)
    return cur.fetchall()

FMT = "YYYY-MM-DD HH24:MI:SS"
M40 = f"to_char(now() - interval '40 minutes', '{FMT}')"
H24 = f"to_char(now() - interval '24 hours', '{FMT}')"
H6 = f"to_char(now() - interval '6 hours', '{FMT}')"

# pull 事件最近 10 条（确认 60s 节奏）
out["pull_recent"] = q(f"""
    SELECT ts, ok, left(detail,60) FROM run_log
    WHERE event='pull' AND ts >= {M40} ORDER BY ts DESC LIMIT 10
""")
# words 事件最近时间
out["words_recent"] = q(f"""
    SELECT ts, ok, left(detail,60) FROM run_log
    WHERE event='words' AND ts >= {H6} ORDER BY ts DESC LIMIT 5
""")
# guard/daily/pipeline 各事件最近时间
out["evt_recent"] = q(f"""
    SELECT event, max(ts), sum(case when ok=0 then 1 else 0 end) AS ok0
    FROM run_log WHERE ts >= {M40}
    GROUP BY event ORDER BY max(ts) DESC
""")
# 40min 内 ok=0 总计数
out["ok0_40min_total"] = q(f"SELECT count(*) FROM run_log WHERE ok=0 AND ts >= {M40}")[0][0]

# 空词表关联键确认：product_keywords 中存在的 product_id 是否都能在 product_subs.product_id 找到
out["kw_pid_in_subs"] = q("""
    SELECT count(DISTINCT product_id) FROM product_keywords
    WHERE product_id NOT IN (SELECT DISTINCT product_id FROM product_subs)
""")[0][0]
out["subs_with_kw_by_pid"] = q("""
    SELECT count(DISTINCT s.id) FROM product_subs s
    JOIN product_keywords k ON k.product_id = s.product_id AND k.status='active'
    WHERE s.status='active'
""")[0][0]
out["subs_active_total"] = q("SELECT count(*) FROM product_subs WHERE status='active'")[0][0]

# PG waiting 详情
out["pg_wait_detail"] = q("""
    SELECT pid, state, wait_event_type, wait_event, left(coalesce(query,''),50),
           to_char(now()-query_start,'MI:SS')
    FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type IS NOT NULL
    ORDER BY query_start
""")

# 最近一次 guard_account 详情（确认无 pool exhausted）
out["guard_account_recent"] = q(f"""
    SELECT ts, left(detail,100) FROM run_log
    WHERE event='guard_account' AND ts >= {H6} ORDER BY ts DESC LIMIT 3
""")

conn.close()
print(json.dumps(out, ensure_ascii=False, default=str))
