# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 PG 摘要查询 v2 (只读)"""
import psycopg2, json

DSN = "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar"
conn = psycopg2.connect(DSN)
conn.autocommit = True
cur = conn.cursor()
out = {}

def q(sql, args=None):
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    except Exception as e:
        return [("__ERR__", str(e))]

# 0. 表清单
out['tables'] = [r[0] for r in q("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name")]

# 1. run_log 各事件 40min 摘要
out['runlog_summary'] = q("""
    SELECT event, count(*) AS cnt,
           max(ts) AS last_ts,
           (array_agg(ok ORDER BY ts DESC))[1] AS last_ok,
           left((array_agg(detail ORDER BY ts DESC))[1], 70) AS last_detail
    FROM run_log
    WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
    GROUP BY event ORDER BY event
""")
out['runlog_ok0_40min'] = q("""
    SELECT event, count(*) FROM run_log
    WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS') AND ok = 0
    GROUP BY event
""")
# pull 最近若干条(看节奏)
out['pull_recent'] = q("""
    SELECT ts, ok, detail FROM run_log WHERE event='pull'
    ORDER BY ts DESC LIMIT 6
""")
# words 最近
out['words_recent'] = q("""
    SELECT ts, ok, detail FROM run_log WHERE event LIKE '%word%'
    ORDER BY ts DESC LIMIT 4
""")
# daily 最近
out['daily_recent'] = q("""
    SELECT ts, ok, detail FROM run_log WHERE event LIKE '%daily%'
    ORDER BY ts DESC LIMIT 3
""")

# 2. lead_pool
out['lead_pool_status'] = q("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
out['lead_pool_total'] = q("SELECT count(*), count(DISTINCT url), max(created_at) FROM lead_pool")
out['lead_pool_1h'] = q("""
    SELECT count(*) FROM lead_pool
    WHERE created_at >= to_char(now() - interval '1 hour', 'YYYY-MM-DD HH24:MI:SS')
""")
out['lead_pool_1h_new'] = q("""
    SELECT count(*) FROM lead_pool
    WHERE status='new' AND created_at >= to_char(now() - interval '1 hour', 'YYYY-MM-DD HH24:MI:SS')
""")

# 3. post_store
out['post_store_cols'] = [r[0] for r in q("SELECT column_name FROM information_schema.columns WHERE table_name='post_store'")]
out['post_store_total'] = q("SELECT count(*) FROM post_store")
out['post_store_40min'] = q("""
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

# 5. 词表空产品 (products 全量对照 product_keywords active)
out['kw_check_cols_pk'] = [r[0] for r in q("SELECT column_name FROM information_schema.columns WHERE table_name='product_keywords'")]
out['kw_check_cols_p'] = [r[0] for r in q("SELECT column_name FROM information_schema.columns WHERE table_name='products'")]
out['products_total'] = q("SELECT count(*) FROM products")
out['empty_kw_products'] = q("""
    SELECT p.product_id, p.name,
           (SELECT count(*) FROM product_keywords pk WHERE pk.product_id = p.product_id AND pk.active = 1) AS kw_active
    FROM products p
    ORDER BY kw_active ASC
""")

# 6. sub_pull_state
out['sub_pull_state_total'] = q("SELECT count(*) FROM sub_pull_state")
out['sub_pull_state_10min'] = q("""
    SELECT count(*) FROM sub_pull_state
    WHERE last_pull_at >= to_char(now() - interval '10 minutes', 'YYYY-MM-DD HH24:MI:SS')
""")
out['sub_pull_state_empty'] = q("""
    SELECT sub, last_pull_at FROM sub_pull_state
    WHERE last_pull_at IS NULL OR last_pull_at = '' OR last_pull_at LIKE '%"%'
""")
out['sub_pull_state_cols'] = [r[0] for r in q("SELECT column_name FROM information_schema.columns WHERE table_name='sub_pull_state'")]

# 7. llm_usage 当日
out['llm_today'] = q("""
    SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage WHERE ts >= to_char(now(), 'YYYY-MM-DD')
""")
out['llm_today_caller'] = q("""
    SELECT caller, count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage WHERE ts >= to_char(now(), 'YYYY-MM-DD')
    GROUP BY caller ORDER BY count(*) DESC LIMIT 5
""")
out['llm_24h'] = q("""
    SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage WHERE ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS')
""")
out['llm_max_ts'] = q("SELECT max(ts) FROM llm_usage")
out['llm_fail_24h'] = q("""
    SELECT count(*) FROM llm_usage WHERE ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') AND ok = 0
""")
out['llm_yesterday'] = q("""
    SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
    FROM llm_usage WHERE ts >= to_char(now() - interval '1 day', 'YYYY-MM-DD') AND ts < to_char(now(), 'YYYY-MM-DD')
""")

# 8. 邮件注册表
out['verif_tables'] = [r[0] for r in q("SELECT table_name FROM information_schema.tables WHERE table_name LIKE '%verif%' OR table_name LIKE '%email%' OR table_name LIKE '%code%'")]
out['verif_latest'] = q("SELECT created_at FROM email_verifications ORDER BY created_at DESC LIMIT 3")

print("===HEALTH_JSON2===")
print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
