# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 PG 数据查询脚本 (只读)"""
import psycopg2, json, sys
from datetime import datetime, timedelta

DSN = "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar"
conn = psycopg2.connect(DSN)
conn.autocommit = True
cur = conn.cursor()

out = {}

# ---------- 1. 服务重启统计 (最近24h, journalctl 方式另行) ----------

# ---------- 2. 调度心跳: run_log 最近40min ----------
try:
    cur.execute("""
        SELECT event, ts, ok, left(COALESCE(detail,''),60)
        FROM run_log
        WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
        ORDER BY ts
    """)
    rows = cur.fetchall()
    out['run_log_40min'] = [{'event': r[0], 'ts': r[1], 'ok': r[2], 'detail': r[3]} for r in rows]
except Exception as e:
    out['run_log_40min_err'] = str(e)
    # 若 to_char 比较有问题，尝试降级: 文本比较
    try:
        cur.execute("""
            SELECT event, ts, ok, left(COALESCE(detail,''),60)
            FROM run_log
            ORDER BY ts DESC LIMIT 200
        """)
        rows = cur.fetchall()
        out['run_log_recent200'] = [{'event': r[0], 'ts': r[1], 'ok': r[2], 'detail': r[3]} for r in rows]
    except Exception as e2:
        out['run_log_err2'] = str(e2)

# ---------- 3. lead_pool 状态分布 ----------
try:
    cur.execute("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
    out['lead_pool_status'] = cur.fetchall()
    cur.execute("SELECT count(*), count(DISTINCT url), max(created_at) FROM lead_pool")
    out['lead_pool_total'] = cur.fetchall()
    cur.execute("SELECT count(*) FROM lead_pool WHERE created_at >= to_char(now() - interval '1 hour', 'YYYY-MM-DD HH24:MI:SS')")
    out['lead_pool_1h'] = cur.fetchall()
except Exception as e:
    out['lead_pool_err'] = str(e)
    try:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='lead_pool'")
        out['lead_pool_cols'] = [r[0] for r in cur.fetchall()]
    except Exception as e2:
        out['lead_pool_err2'] = str(e2)

# ---------- 4. post_store ----------
try:
    cur.execute("SELECT count(*) FROM post_store")
    out['post_store_total'] = cur.fetchall()
    cur.execute("SELECT count(*) FROM post_store WHERE created_at >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')")
    out['post_store_40min'] = cur.fetchall()
except Exception as e:
    out['post_store_err'] = str(e)

# ---------- 5. word_queue 状态分布 + 活跃词 failed 占比 ----------
try:
    cur.execute("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
    out['word_queue_status'] = cur.fetchall()
    cur.execute("""
        SELECT
          count(*) FILTER (WHERE status='pending') AS pending,
          count(*) FILTER (WHERE status='failed' AND ref_count>0) AS failed_active,
          count(*) FILTER (WHERE status='failed') AS failed_all,
          count(*) FILTER (WHERE ref_count>0) AS ref_gt0
        FROM word_queue
    """)
    out['word_queue_counts'] = cur.fetchall()
except Exception as e:
    out['word_queue_err'] = str(e)
    try:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='word_queue'")
        out['word_queue_cols'] = [r[0] for r in cur.fetchall()]
    except Exception as e2:
        out['word_queue_err2'] = str(e2)

# ---------- 6. 词表空订阅 (products active 且 product_keywords active 词数=0) ----------
try:
    cur.execute("""
        SELECT p.id, p.name, p.subscription_id,
               (SELECT count(*) FROM product_keywords pk WHERE pk.product_id=p.id AND pk.active=1) AS kw_active
        FROM products p
        WHERE p.status='active' OR p.active=1
        ORDER BY kw_active ASC
    """)
    out['empty_kw_products'] = [r for r in cur.fetchall()]
except Exception as e:
    out['empty_kw_err'] = str(e)
    try:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='products'")
        out['products_cols'] = [r[0] for r in cur.fetchall()]
    except Exception as e2:
        out['empty_kw_err2'] = str(e2)

# ---------- 7. sub_pull_state 间隔分布 (异常 5min 密集 = D1 复发) ----------
try:
    cur.execute("SELECT count(*) FROM sub_pull_state")
    out['sub_pull_state_total'] = cur.fetchall()
    cur.execute("""
        SELECT count(*) FROM sub_pull_state
        WHERE last_pull_at >= to_char(now() - interval '10 minutes', 'YYYY-MM-DD HH24:MI:SS')
    """)
    out['sub_pull_state_10min'] = cur.fetchall()
    # last_pull_at 空值行
    cur.execute("""
        SELECT sub, last_pull_at FROM sub_pull_state
        WHERE last_pull_at IS NULL OR last_pull_at = '' OR last_pull_at LIKE '%"%'
    """)
    out['sub_pull_state_empty'] = cur.fetchall()
except Exception as e:
    out['sub_pull_state_err'] = str(e)

# ---------- 8. LLM 成本: llm_usage 当日 ----------
try:
    cur.execute("""
        SELECT count(*),
               COALESCE(sum(prompt_tokens),0),
               COALESCE(sum(completion_tokens),0),
               COALESCE(sum(total_tokens),0)
        FROM llm_usage
        WHERE ts >= to_char(now(), 'YYYY-MM-DD')
    """)
    out['llm_today'] = cur.fetchall()
    cur.execute("""
        SELECT caller, count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0)
        FROM llm_usage
        WHERE ts >= to_char(now(), 'YYYY-MM-DD')
        GROUP BY caller ORDER BY count(*) DESC LIMIT 5
    """)
    out['llm_today_caller_top5'] = cur.fetchall()
    cur.execute("SELECT count(*) FROM llm_usage WHERE ts >= to_char(now() - interval '1 day','YYYY-MM-DD HH24:MI:SS')")
    out['llm_24h_count'] = cur.fetchall()
    cur.execute("SELECT max(ts) FROM llm_usage")
    out['llm_max_ts'] = cur.fetchall()
except Exception as e:
    out['llm_err'] = str(e)
    try:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='llm_usage'")
        out['llm_cols'] = [r[0] for r in cur.fetchall()]
    except Exception as e2:
        out['llm_err2'] = str(e2)

# ---------- 9. 邮件注册: verification_codes 最近注册 ----------
try:
    cur.execute("SELECT created_at FROM verification_codes ORDER BY created_at DESC LIMIT 3")
    out['verif_latest'] = cur.fetchall()
except Exception as e:
    out['verif_err'] = str(e)
    try:
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_name LIKE '%verif%' OR table_name LIKE '%email%'")
        out['verif_tables'] = [r[0] for r in cur.fetchall()]
    except Exception as e2:
        out['verif_err2'] = str(e2)

# ---------- 10. 空词表: sub 维度 (sub_pull_state 中 active sub 且 product_keywords 无词) ----------
try:
    cur.execute("""
        SELECT s.sub, s.product_id
        FROM sub_pull_state s
        LEFT JOIN product_keywords pk ON pk.product_id = s.product_id AND pk.active=1
        WHERE pk.id IS NULL
    """)
    out['sub_no_kw'] = cur.fetchall()
except Exception as e:
    out['sub_no_kw_err'] = str(e)

print("===HEALTH_JSON===")
print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
