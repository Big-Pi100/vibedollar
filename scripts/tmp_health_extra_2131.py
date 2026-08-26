# -*- coding: utf-8 -*-
import psycopg2, json
conn = psycopg2.connect('postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar')
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = '10s'")
out = {}

# sub_pull_state 异常值（NULL/空串/双引号对/过短）
cur.execute("""SELECT sub, last_pull_at FROM sub_pull_state
    WHERE last_pull_at IS NULL OR last_pull_at NOT LIKE '____-__-__%'""")
out['sub_pull_bad'] = cur.fetchall()

# 空词订阅计数
cur.execute("""SELECT count(*) FROM (SELECT ps.id, ps.product,
    (SELECT count(*) FROM product_keywords pk WHERE pk.product_id = ps.product_id AND pk.status='active') AS c
    FROM product_subs ps WHERE ps.status='active') t WHERE t.c = 0""")
out['empty_subs_count'] = cur.fetchone()[0]
out['active_subs_total'] = cur.execute("SELECT count(*) FROM product_subs WHERE status='active'") or cur.fetchone()[0]

# run_log 最近 10 条
cur.execute("SELECT event, ts, ok, left(detail,50) FROM run_log ORDER BY ts DESC LIMIT 10")
out['runlog_last10'] = cur.fetchall()

# 今日 llm fail 明细（确认 4 个 fail 时间）
cur.execute("""SELECT ts, caller FROM llm_usage
    WHERE date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date AND ok=0 ORDER BY ts DESC""")
out['llm_today_fails'] = cur.fetchall()

print("===EXTRA_JSON===")
print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
