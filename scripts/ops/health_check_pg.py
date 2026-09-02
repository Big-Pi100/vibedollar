# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 - PG 数据查询（只读）"""
import os, sys, json
from datetime import datetime, timedelta

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar")

try:
    import psycopg2
except ImportError:
    print("NO_PSYCOPG2")
    sys.exit(1)

def q(conn, sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params or ())
    rows = cur.fetchall()
    cols = [d[0] for d in cur.description] if cur.description else []
    cur.close()
    return cols, rows

conn = psycopg2.connect(DSN)
out = {}

# ---- 1. 调度心跳：最近 40 分钟各事件 ----
cols, rows = q(conn, """
    SELECT event, max(ts) as last_ts,
           count(*) FILTER (WHERE ok=0) as fail_cnt,
           count(*) as total
    FROM run_log
    WHERE ts::timestamp > now() - interval '40 minutes'
    GROUP BY event ORDER BY event""")
out["runlog_40min"] = [dict(zip(cols, r)) for r in rows]

# 最近事件明细（每事件最新一条 + 最近失败）
cols, rows = q(conn, """
    SELECT event, ts, ok, left(detail, 60) AS detail
    FROM (
        SELECT event, ts, ok, detail,
               row_number() OVER (PARTITION BY event ORDER BY ts DESC) AS rn
        FROM run_log WHERE ts::timestamp > now() - interval '40 minutes'
    ) t WHERE rn <= 1 ORDER BY event""")
out["runlog_latest"] = [dict(zip(cols, r)) for r in rows]

cols, rows = q(conn, """
    SELECT event, ts, ok, left(detail, 80) AS detail
    FROM run_log
    WHERE ts::timestamp > now() - interval '40 minutes' AND ok = 0
    ORDER BY ts DESC LIMIT 10""")
out["runlog_fails"] = [dict(zip(cols, r)) for r in rows]

# pull 节奏：最近 20 条 pull 的 ts
cols, rows = q(conn, """
    SELECT ts FROM run_log WHERE event='pull'
    AND ts::timestamp > now() - interval '40 minutes'
    ORDER BY ts DESC LIMIT 20""")
out["pull_recent_ts"] = [r[0] for r in rows]

# ---- 2. 数据健康 ----
cols, rows = q(conn, "SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY count(*) DESC")
out["lead_pool"] = [dict(zip(cols, r)) for r in rows]

cols, rows = q(conn, "SELECT count(*) FROM post_store")
out["post_store_count"] = rows[0][0]

cols, rows = q(conn, "SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY count(*) DESC")
out["word_queue"] = [dict(zip(cols, r)) for r in rows]

# 活跃词 failed 占比（ref_count>0）
cols, rows = q(conn, """
    SELECT
      count(*) FILTER (WHERE status='failed' AND ref_count>0) AS act_failed,
      count(*) FILTER (WHERE status='pending' AND ref_count>0) AS act_pending,
      count(*) FILTER (WHERE status='failed') AS all_failed,
      count(*) FILTER (WHERE status='pending') AS all_pending
    FROM word_queue""")
out["word_failed"] = dict(zip(cols, rows[0]))

# 词表空订阅（product_keywords status='active' 词数=0 且订阅 active）
cols, rows = q(conn, """
    SELECT ps.id, ps.product_id, ps.status AS sub_status,
           COALESCE(k.active_cnt, 0) AS active_keywords
    FROM product_subs ps
    LEFT JOIN (
        SELECT product_id, count(*) AS active_cnt FROM product_keywords WHERE status='active' GROUP BY product_id
    ) k ON k.product_id = ps.product_id
    WHERE ps.status = 'active'
    ORDER BY active_keywords ASC""")
out["sub_keywords"] = [dict(zip(cols, r)) for r in rows]

# product_keywords status 取值分布（确认口径）
cols, rows = q(conn, "SELECT status, count(*) FROM product_keywords GROUP BY status")
out["kw_status"] = [dict(zip(cols, r)) for r in rows]

# sub_pull_state 间隔分布（最近 20 条间隔，last_pull_at 为 text 需转 timestamp）
cols, rows = q(conn, """
    SELECT sub, last_pull_at,
           EXTRACT(EPOCH FROM (last_pull_at::timestamp - LAG(last_pull_at::timestamp) OVER (ORDER BY last_pull_at::timestamp))) AS gap_sec
    FROM sub_pull_state
    WHERE last_pull_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
    ORDER BY last_pull_at::timestamp DESC LIMIT 20""")
out["sub_pull_gaps"] = [dict(zip(cols, r)) for r in rows]

# sub_pull_state 最近拉取时间（确认各 sub 最后活动）
cols, rows = q(conn, """
    SELECT sub, last_pull_at, current_interval, empty_streak
    FROM sub_pull_state WHERE last_pull_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
    ORDER BY last_pull_at::timestamp DESC LIMIT 10""")
out["sub_pull_recent"] = [dict(zip(cols, r)) for r in rows]

# ---- 3. LLM 成本（当日，PG 用 CURRENT_DATE）----
cols, rows = q(conn, """
    SELECT count(*) AS n, COALESCE(sum(prompt_tokens),0) AS pt, COALESCE(sum(completion_tokens),0) AS ct
    FROM llm_usage WHERE ts::timestamp >= CURRENT_DATE""")
out["llm_today"] = dict(zip(cols, rows[0]))

cols, rows = q(conn, """
    SELECT caller, count(*) AS n, COALESCE(sum(prompt_tokens),0) AS pt, COALESCE(sum(completion_tokens),0) AS ct
    FROM llm_usage WHERE ts::timestamp >= CURRENT_DATE
    GROUP BY caller ORDER BY n DESC LIMIT 5""")
out["llm_callers"] = [dict(zip(cols, r)) for r in rows]

# ---- 4. 邮件注册链路 ----
cols, rows = q(conn, """
    SELECT email, created_at FROM verification_codes ORDER BY created_at::timestamp DESC LIMIT 3""")
out["recent_codes"] = [dict(zip(cols, r)) for r in rows]

print(json.dumps(out, ensure_ascii=False, default=str))
conn.close()
