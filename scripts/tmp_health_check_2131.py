# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 21:31 版（只读，全部查询带 statement_timeout 防止锁卡）"""
import psycopg2, json, sys

DSN = "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar"
conn = psycopg2.connect(DSN)
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = '10s'")
out = {}

def q(sql, args=None):
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    except Exception as e:
        return [("__ERR__", str(e)[:120])]

# 1. run_log 40min 摘要（TEXT ts 用 to_char 比较）
cut40 = "to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')"
out['runlog_summary'] = q(f"""
    SELECT event, count(*) AS cnt, max(ts) AS last_ts,
           (array_agg(ok ORDER BY ts DESC))[1] AS last_ok,
           left((array_agg(detail ORDER BY ts DESC))[1], 70) AS last_detail
    FROM run_log WHERE ts >= {cut40}
    GROUP BY event ORDER BY event
""")
out['runlog_ok0'] = q(f"SELECT event, count(*) FROM run_log WHERE ts >= {cut40} AND ok = 0 GROUP BY event")
out['pull_recent'] = q("SELECT ts, ok, left(detail,80) FROM run_log WHERE event='pull' ORDER BY ts DESC LIMIT 5")
out['words_recent'] = q("SELECT ts, ok, left(detail,80) FROM run_log WHERE event LIKE '%word%' ORDER BY ts DESC LIMIT 3")
out['daily_recent'] = q("SELECT ts, ok, left(detail,80) FROM run_log WHERE event LIKE '%daily%' ORDER BY ts DESC LIMIT 3")
out['pipeline_recent'] = q("SELECT ts, ok, left(detail,80) FROM run_log WHERE event='pipeline' ORDER BY ts DESC LIMIT 3")
out['guard_recent'] = q("SELECT ts, ok, left(detail,80) FROM run_log WHERE event='guard' ORDER BY ts DESC LIMIT 3")

# 2. lead_pool
out['lead_pool_status'] = q("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
out['lead_pool_total'] = q("SELECT count(*), count(DISTINCT url), max(created_at) FROM lead_pool")
out['lead_pool_1h'] = q(f"""
    SELECT count(*) FROM lead_pool WHERE created_at >= to_char(now() - interval '1 hour', 'YYYY-MM-DD HH24:MI:SS')
""")

# 3. post_store（先查锁，再估计行数；count 单独加超时）
out['post_store_locks'] = q("""
    SELECT pid, state, now()-xact_start AS xact_age, now()-query_start AS query_age,
           left(query, 90) AS query, pg_blocking_pids(pid) AS blockers
    FROM pg_stat_activity
    WHERE pid <> pg_backend_pid() AND state <> 'idle'
      AND (query ILIKE '%post_store%' OR query ILIKE '%ALTER%' OR xact_start IS NOT NULL AND state = 'idle in transaction')
    ORDER BY query_start NULLS LAST LIMIT 15
""")
out['post_store_total'] = q("SELECT count(*) FROM post_store")
out['post_store_40min'] = q(f"""
    SELECT count(*) FROM post_store WHERE created_utc >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
""")
out['post_store_max'] = q("SELECT max(created_utc) FROM post_store")

# 4. word_queue
out['word_queue_status'] = q("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
out['word_queue_counts'] = q("""
    SELECT
      count(*) FILTER (WHERE status='pending') AS pending,
      count(*) FILTER (WHERE status='failed' AND ref_count>0) AS failed_active,
      count(*) FILTER (WHERE status='failed') AS failed_all,
      count(*) FILTER (WHERE ref_count>0) AS ref_gt0
    FROM word_queue
""")

# 5. 空词订阅（join product_subs.id）
out['empty_subs'] = q("""
    SELECT ps.id, ps.product, ps.status,
           (SELECT count(*) FROM product_keywords pk WHERE pk.product_id = ps.product_id AND pk.status='active') AS active_kws
    FROM product_subs ps WHERE ps.status='active' ORDER BY ps.id
""")

# 6. sub_pull_state
out['sub_pull_total'] = q("SELECT count(*) FROM sub_pull_state")
out['sub_pull_10min'] = q(f"""
    SELECT count(*) FROM sub_pull_state WHERE last_pull_at >= to_char(now() - interval '10 minutes', 'YYYY-MM-DD HH24:MI:SS')
""")
out['sub_pull_bad'] = q("""
    SELECT sub, last_pull_at FROM sub_pull_state
    WHERE last_pull_at IS NULL OR last_pull_at = '' OR last_pull_at = "''" OR last_pull_at LIKE '%"%'
""")

# 7. llm_usage
for dlabel, cond in [("TODAY", "date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date"),
                     ("YESTERDAY", "date(ts) = ((now() AT TIME ZONE 'Asia/Shanghai') - interval '1 day')::date")]:
    out['llm_' + dlabel] = q(f"""
      SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0),
             coalesce(sum(CASE WHEN ok = 0 THEN 1 ELSE 0 END),0)
      FROM llm_usage WHERE {cond}
    """)
out['llm_caller_top'] = q("""
    SELECT caller, count(*) FROM llm_usage WHERE date(ts) = (now() AT TIME ZONE 'Asia/Shanghai')::date
    GROUP BY caller ORDER BY count(*) DESC LIMIT 5
""")
out['llm_last'] = q("SELECT max(ts) FROM llm_usage")

# 8. verification_codes 最近 3 条
out['verif_cols'] = q("SELECT column_name FROM information_schema.columns WHERE table_name='verification_codes'")
out['verif_latest'] = q("SELECT email, created_at, verified FROM verification_codes ORDER BY created_at DESC LIMIT 3")

print("===HEALTH_JSON_2131===")
print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
