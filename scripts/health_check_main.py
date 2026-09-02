# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 - 主检查脚本 v2（只读，text 时间列用字符串比较）"""
import sys, json

dsn = None
with open("/opt/vibedollar/.env", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line.startswith("VIBEDOLLAR_PG_DSN="):
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
if not dsn:
    print(json.dumps({"fatal": "VIBEDOLLAR_PG_DSN 未配置"})); sys.exit(1)

import psycopg2
conn = psycopg2.connect(dsn, connect_timeout=10)
conn.autocommit = True
cur = conn.cursor()
out = {}

def q(sql, args=None):
    cur.execute(sql, args)
    return cur.fetchall()

FMT = "YYYY-MM-DD HH24:MI:SS"
M40 = f"to_char(now() - interval '40 minutes', '{FMT}')"
H24 = f"to_char(now() - interval '24 hours', '{FMT}')"
TODAY = "to_char(current_date, 'YYYY-MM-DD')"
M5 = f"to_char(now() - interval '5 minutes', '{FMT}')"
H1 = f"to_char(now() - interval '1 hour', '{FMT}')"

# ---------- 1. 调度心跳 run_log ----------
out["runlog_40min"] = q(f"""
    SELECT event, ts, ok, left(detail,60)
    FROM run_log WHERE ts >= {M40}
    ORDER BY ts DESC
""")
out["runlog_ok0_24h"] = q(f"""
    SELECT event, count(*), max(ts)
    FROM run_log WHERE ok=0 AND ts >= {H24}
    GROUP BY event ORDER BY count(*) DESC
""")

# ---------- 2. 数据健康 ----------
out["lead_pool"] = q("SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
out["lead_pool_total"] = q("SELECT count(*) FROM lead_pool")[0][0]
out["post_store"] = q(f"""
    SELECT count(*),
           count(*) FILTER (WHERE COALESCE(fetched_at,'') >= {H1}),
           count(*) FILTER (WHERE COALESCE(fetched_at,'') >= {H24})
    FROM post_store
""")
out["word_queue"] = q("SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
out["word_queue_active_failed"] = q("""
    SELECT count(*) FILTER (WHERE status='failed' AND ref_count>0),
           count(*) FILTER (WHERE status='pending'),
           count(*) FILTER (WHERE status='failed' AND ref_count=0)
    FROM word_queue
""")[0]
out["kw_active"] = q("SELECT count(*) FROM product_keywords WHERE status='active'")[0][0]

out["prod_subs_sample"] = q("""
    SELECT id, product_id, product, status FROM product_subs
    WHERE status='active' ORDER BY id LIMIT 3
""")
out["kw_sample"] = q("""
    SELECT product_id, kw, status FROM product_keywords
    WHERE status='active' ORDER BY last_observed DESC NULLS LAST LIMIT 3
""")
out["empty_kw_by_id"] = q("""
    SELECT count(*) FROM (
        SELECT s.id FROM product_subs s
        LEFT JOIN product_keywords k ON k.product_id = s.id AND k.status='active'
        WHERE s.status='active'
        GROUP BY s.id HAVING count(k.kw)=0
    ) t
""")[0][0]
out["empty_kw_by_pid"] = q("""
    SELECT count(*) FROM (
        SELECT s.id FROM product_subs s
        LEFT JOIN product_keywords k ON k.product_id = s.product_id AND k.status='active'
        WHERE s.status='active'
        GROUP BY s.id HAVING count(k.kw)=0
    ) t
""")[0][0]
out["subs_status"] = q("SELECT status, count(*) FROM product_subs GROUP BY status ORDER BY count(*) DESC")

out["sub_pull_state_interval"] = q("""
    SELECT current_interval, count(*) FROM sub_pull_state
    GROUP BY current_interval ORDER BY count(*) DESC
""")
out["sub_pull_5min"] = q(f"""
    SELECT current_interval, count(*) FROM sub_pull_state
    WHERE last_pull_at >= {M5}
    GROUP BY current_interval ORDER BY count(*) DESC
""")

# ---------- 3. LLM 成本（当日） ----------
out["llm_today"] = q(f"""
    SELECT count(*),
           COALESCE(sum(prompt_tokens),0),
           COALESCE(sum(completion_tokens),0),
           COALESCE(sum(cache_hit_tokens),0),
           COALESCE(sum(cache_miss_tokens),0)
    FROM llm_usage WHERE ts >= {TODAY}
""")[0]
out["llm_fail_today"] = q(f"SELECT count(*) FROM llm_usage WHERE ok=0 AND ts >= {TODAY}")[0][0]
out["llm_fail_24h"] = q(f"SELECT count(*) FROM llm_usage WHERE ok=0 AND ts >= {H24}")[0][0]
out["llm_caller_top"] = q(f"""
    SELECT caller, count(*) FROM llm_usage
    WHERE ts >= {TODAY}
    GROUP BY caller ORDER BY count(*) DESC LIMIT 5
""")
out["llm_last"] = q("SELECT max(ts) FROM llm_usage")[0][0]

# ---------- 4. 邮件注册链路 ----------
out["vc_recent3"] = q("""
    SELECT email, created_at, verified
    FROM verification_codes ORDER BY created_at DESC LIMIT 3
""")
out["vc_24h"] = q(f"SELECT count(*) FROM verification_codes WHERE created_at >= {H24}")[0][0]

# ---------- 5. PG 连接健康（上次巡检重点：idle_in_txn 是否累积） ----------
out["pg_idle"] = q("""
    SELECT count(*) FILTER (WHERE state='idle in transaction') AS idle_in_txn,
           count(*) FILTER (WHERE wait_event_type IS NOT NULL) AS waiting
    FROM pg_stat_activity WHERE datname = current_database()
""")[0]
out["pg_idle_detail"] = q("""
    SELECT pid, left(coalesce(query,''),70), to_char(now()-state_change,'MI:SS')
    FROM pg_stat_activity
    WHERE state='idle in transaction' AND datname=current_database()
    ORDER BY state_change
""")

conn.close()
print(json.dumps(out, ensure_ascii=False, default=str))
