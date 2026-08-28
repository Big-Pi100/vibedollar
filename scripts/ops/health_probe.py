# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检 - 数据探测脚本（VPS 端执行）
只读操作：查 PG run_log/lead_pool/post_store/word_queue/product_keywords/
product_subs/sub_pull_state/llm_usage 等。
"""
import sys, json, os
sys.path.insert(0, "/opt/vibedollar")
import psycopg2

# 2026-08-28 脱敏: DSN 从环境读 (不再硬编码密码 — 密码曾明文入库风险)
# VPS 端 .env 或 systemd Environment 提供 VIBEDOLLAR_PG_DSN
DSN = os.environ.get(
    "VIBEDOLLAR_PG_DSN",
    os.environ.get("PG_DSN",
                   "postgresql://vibedollar@127.0.0.1:5432/vibedollar"))

def q(cur, sql, args=None):
    cur.execute(sql, args or ())
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]

def main():
    out = {}
    conn = psycopg2.connect(DSN)
    conn.set_client_encoding("UTF8")
    cur = conn.cursor()

    # 1. run_log 最近 40 分钟
    out["run_log_40min"] = q(cur, """
        SELECT event, ts, ok, left(coalesce(detail,''),60) AS detail
        FROM run_log
        WHERE ts >= to_char(now() - interval '40 minutes', 'YYYY-MM-DD HH24:MI:SS')
        ORDER BY ts DESC LIMIT 60
    """)
    # 24h ok=0 事件
    out["run_log_ok0_24h"] = q(cur, """
        SELECT event, count(*) AS n, max(ts) AS last_ts
        FROM run_log
        WHERE ts >= to_char(now() - interval '24 hours', 'YYYY-MM-DD HH24:MI:SS') AND ok=0
        GROUP BY event ORDER BY n DESC
    """)

    # 2. lead_pool 状态分布
    out["lead_pool"] = q(cur, """
        SELECT status, count(*) AS n FROM lead_pool GROUP BY status ORDER BY n DESC
    """)
    out["lead_pool_total_unique"] = q(cur, """
        SELECT count(*) AS total, count(DISTINCT url) AS unique_url FROM lead_pool
    """)

    # 3. post_store 规模
    out["post_store"] = q(cur, "SELECT count(*) AS n FROM post_store")
    out["post_store_fetched"] = q(cur, """
        SELECT max(ts) AS last_ts FROM run_log WHERE event='pull' AND ok=1
    """)

    # 4. word_queue 状态分布 + 活跃词 failed 占比（2026-08-21 口径：ref_count>0）
    out["word_queue"] = q(cur, """
        SELECT status, count(*) AS n FROM word_queue GROUP BY status ORDER BY n DESC
    """)
    out["word_queue_active"] = q(cur, """
        SELECT
          count(*) FILTER (WHERE status='pending') AS pending,
          count(*) FILTER (WHERE status='failed' AND ref_count>0) AS failed_active,
          count(*) FILTER (WHERE status='failed' AND (ref_count=0 OR ref_count IS NULL)) AS failed_sleep,
          count(*) FILTER (WHERE status='delivered') AS delivered,
          count(*) FILTER (WHERE status='sent') AS sent
        FROM word_queue
    """)

    # 5. 词表空订阅（product_keywords active 词数=0 且订阅 active）
    out["empty_kw_subs"] = q(cur, """
        SELECT s.product, count(k.kw) AS kw_cnt
        FROM product_subs s
        LEFT JOIN product_keywords k ON k.product_id = s.product_id AND k.status='active'
        WHERE s.status='active'
        GROUP BY s.product
        HAVING count(k.kw) = 0
        ORDER BY s.product
    """)
    out["active_subs_total"] = q(cur, """
        SELECT count(*) AS n FROM product_subs WHERE status='active'
    """)

    # 6. sub_pull_state 间隔分布
    out["sub_pull_state"] = q(cur, """
        SELECT
          count(*) AS total,
          count(*) FILTER (WHERE current_interval <= 300) AS dense_le300
        FROM sub_pull_state
    """)
    out["sub_pull_state_iv"] = q(cur, """
        SELECT current_interval, count(*) AS n FROM sub_pull_state
        GROUP BY current_interval ORDER BY n DESC LIMIT 12
    """)

    # 7. llm_usage 当日
    out["llm_today"] = q(cur, """
        SELECT
          count(*) AS calls,
          count(*) FILTER (WHERE ok=0) AS fails,
          sum(prompt_tokens) AS prompt_tokens,
          sum(completion_tokens) AS completion_tokens,
          sum(cache_hit_tokens) AS cache_hit,
          sum(cache_miss_tokens) AS cache_miss,
          max(ts) AS last_ts
        FROM llm_usage WHERE substr(ts,1,10) = to_char(now(), 'YYYY-MM-DD')
    """)
    out["llm_caller_top"] = q(cur, """
        SELECT caller, count(*) AS n
        FROM llm_usage WHERE substr(ts,1,10) = to_char(now(), 'YYYY-MM-DD')
        GROUP BY caller ORDER BY n DESC LIMIT 5
    """)
    out["llm_last_call"] = q(cur, """
        SELECT ts, caller, model FROM llm_usage
        ORDER BY ts DESC LIMIT 1
    """)

    cur.close(); conn.close()
    print(json.dumps(out, ensure_ascii=False, default=str))

if __name__ == "__main__":
    main()
