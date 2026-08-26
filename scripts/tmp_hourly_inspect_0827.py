# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检综合脚本 (只读, VPS 上执行) 2026-08-27"""
import psycopg2, json
from datetime import datetime

DSN = "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar"
conn = psycopg2.connect(DSN)
conn.autocommit = True
cur = conn.cursor()
cur.execute("SET statement_timeout = 8000")
out = {}
now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
out['ts'] = now

def q(sql, args=None):
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    except Exception as e:
        return [("__ERR__", str(e)[:120])]

# ---------- 1. run_log 40min 按事件摘要 ----------
out['runlog_40min'] = q("""
    SELECT event, count(*) AS cnt, max(ts) AS last_ts,
           (array_agg(ok ORDER BY ts DESC))[1] AS last_ok,
           left((array_agg(COALESCE(detail,'') ORDER BY ts DESC))[1], 70) AS last_detail
    FROM run_log
    WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
    GROUP BY event ORDER BY event
""")
out['runlog_ok0_40min'] = q("""
    SELECT event, count(*) FROM run_log
    WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS') AND ok = 0
    GROUP BY event
""")
# 各事件最近一次(看停摆)
out['last_by_event'] = q("SELECT event, max(ts) FROM run_log GROUP BY event ORDER BY event")
# pull 最近时间线
out['pull_recent'] = q("SELECT ts, ok, left(COALESCE(detail,''),70) FROM run_log WHERE event='pull' ORDER BY ts DESC LIMIT 12")
# words 最近
out['words_recent'] = q("SELECT ts, ok, left(COALESCE(detail,''),70) FROM run_log WHERE event LIKE '%word%' ORDER BY ts DESC LIMIT 4")
# pipeline/guard 最近
out['pipeline_guard_recent'] = q("SELECT ts, ok, left(COALESCE(detail,''),70) FROM run_log WHERE event IN ('pipeline','guard') ORDER BY ts DESC LIMIT 4")
# daily 最近
out['daily_recent'] = q("SELECT ts, ok, left(COALESCE(detail,''),70) FROM run_log WHERE event LIKE '%daily%' ORDER BY ts DESC LIMIT 3")

# ---------- 2. DB 锁 ----------
out['db_activity'] = q("""
    SELECT pid, state, to_char(age(clock_timestamp(), xact_start),'HH24:MI:SS') AS xact_age,
           left(query, 90) AS q
    FROM pg_stat_activity
    WHERE datname = 'vibedollar' AND pid <> pg_backend_pid()
    ORDER BY CASE WHEN state='idle in transaction' THEN 0 ELSE 1 END, xact_start
    LIMIT 15
""")
out['blocked'] = q("""
    SELECT w.pid AS blocked_pid, left(w.query,70) AS blocked_q,
           b.pid AS blocker_pid, to_char(age(clock_timestamp(), w.query_start),'HH24:MI:SS') AS wait_age
    FROM pg_stat_activity w
    JOIN pg_stat_activity b ON w.pid = ANY(pg_blocking_pids(w.pid))
    WHERE w.datname = 'vibedollar'
    ORDER BY wait_age DESC LIMIT 8
""")

# ---------- 3. lead_pool ----------
out['lead_pool_status'] = q("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
out['lead_pool_total'] = q("SELECT count(*), count(DISTINCT url), max(created_at) FROM lead_pool")
out['lead_pool_1h_new'] = q("""
    SELECT count(*) FROM lead_pool
    WHERE status='new' AND created_at >= to_char(now() - interval '1 hour', 'YYYY-MM-DD HH24:MI:SS')
""")

# ---------- 4. post_store ----------
out['post_store_total'] = q("SELECT count(*) FROM post_store")
out['post_store_40min'] = q("""
    SELECT count(*) FROM post_store
    WHERE created_at >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
""")
out['post_store_max'] = q("SELECT max(created_at) FROM post_store")

# ---------- 5. word_queue ----------
out['word_queue_status'] = q("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
out['word_queue_counts'] = q("""
    SELECT
      count(*) FILTER (WHERE status='pending') AS pending,
      count(*) FILTER (WHERE status='failed' AND ref_count>0) AS failed_active,
      count(*) FILTER (WHERE status='failed') AS failed_all,
      count(*) FILTER (WHERE ref_count>0) AS ref_gt0
    FROM word_queue
""")

# ---------- 6. 词表空订阅 (product_subs 主表) ----------
out['product_subs_dist'] = q("SELECT status, count(*) FROM product_subs GROUP BY status ORDER BY count(*) DESC")
out['empty_kw_subs'] = q("""
    SELECT s.id, s.email FROM product_subs s
    WHERE s.status='active' AND NOT EXISTS (
      SELECT 1 FROM product_keywords pk WHERE pk.subscription_id = s.id AND pk.active = 1)
    LIMIT 10
""")

# ---------- 7. sub_pull_state ----------
out['sub_pull_total'] = q("SELECT count(*) FROM sub_pull_state")
out['sub_pull_bad'] = q("SELECT count(*) FROM sub_pull_state WHERE last_pull_at NOT LIKE '____-__-__%'")
out['sub_pull_10min'] = q("""
    SELECT count(*) FROM sub_pull_state
    WHERE last_pull_at >= to_char(now() - interval '10 minutes', 'YYYY-MM-DD HH24:MI:SS')
""")
out['sub_pull_interval'] = q("""
    SELECT round(diff_min,1) AS gap_min, count(*) FROM (
      SELECT EXTRACT(EPOCH FROM (last_pull_at::timestamp -
             lag(last_pull_at::timestamp) OVER (ORDER BY last_pull_at)))/60.0 AS diff_min
      FROM sub_pull_state WHERE last_pull_at LIKE '____-__-__%'
    ) t WHERE diff_min IS NOT NULL GROUP BY round(diff_min,1)
    ORDER BY count(*) DESC LIMIT 8
""")
out['sub_pull_last5'] = q("SELECT last_pull_at FROM sub_pull_state WHERE last_pull_at LIKE '____-__-__%' ORDER BY last_pull_at DESC LIMIT 3")

# ---------- 8. llm_usage ----------
out['llm_today'] = q("""
    SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage WHERE ts >= to_char(now(), 'YYYY-MM-DD')
""")
out['llm_today_caller'] = q("""
    SELECT caller, count(*) FROM llm_usage WHERE ts >= to_char(now(), 'YYYY-MM-DD')
    GROUP BY caller ORDER BY count(*) DESC LIMIT 5
""")
out['llm_max_ts'] = q("SELECT max(ts) FROM llm_usage")
out['llm_fail_24h'] = q("""
    SELECT count(*) FROM llm_usage
    WHERE ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') AND ok = 0
""")
out['llm_yesterday'] = q("""
    SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage
    WHERE ts >= to_char(now() - interval '1 day', 'YYYY-MM-DD') AND ts < to_char(now(), 'YYYY-MM-DD')
""")

# ---------- 9. 邮件注册 ----------
out['verif_latest'] = q("SELECT created_at FROM verification_codes ORDER BY created_at DESC LIMIT 3")

print("===HEALTH_JSON_0827===")
print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
print("===DONE===")
