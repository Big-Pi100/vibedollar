# -*- coding: utf-8 -*-
"""vibedollar 每小时巡检探测脚本（在 VPS 上运行，只读）"""
import psycopg2, os, sys, json

conn = psycopg2.connect(os.environ["VIBEDOLLAR_PG_DSN"])
cur = conn.cursor()

def q(sql):
    cur.execute(sql)
    return cur.fetchall()

print("===RUNLOG_RECENT===")
rows = q("""SELECT event, ts, ok, left(detail,60) FROM run_log
            WHERE ts >= (SELECT to_char(now() - interval '40 minutes','YYYY-MM-DD HH24:MI:SS'))
            ORDER BY ts DESC LIMIT 30""")
for r in rows:
    print(r[0], "|", r[1], "| ok=", r[2], "|", (r[3] or "")[:60])

print("===RUNLOG_LAST_EACH===")
seen = set()
rows = q("""SELECT event, ts, ok, left(detail,60) FROM run_log
            WHERE event IN ('pull','pipeline','words','guard','daily','pull_sub')
            AND ts >= '2026-08-30' ORDER BY event, ts DESC""")
for r in rows:
    if r[0] not in seen:
        seen.add(r[0])
        print(r[0], "|", r[1], "| ok=", r[2], "|", (r[3] or "")[:60])

print("===OK0_40MIN===")
rows = q("""SELECT event, ts, ok, left(detail,80) FROM run_log
            WHERE ts >= (SELECT to_char(now() - interval '40 minutes','YYYY-MM-DD HH24:MI:SS'))
            AND ok=0 ORDER BY ts DESC""")
print(len(rows), "rows" if rows else "none")
for r in rows:
    print(r[0], r[1], r[2], (r[3] or "")[:80])

print("===OK0_24H===")
rows = q("""SELECT event, count(*) FROM run_log
            WHERE ts >= (SELECT to_char(now() - interval '24 hours','YYYY-MM-DD HH24:MI:SS'))
            AND ok=0 GROUP BY event ORDER BY 2 DESC""")
for r in rows:
    print(r[0], r[1])

print("===SUB_PULL_STATE===")
rows = q("""SELECT current_interval, count(*) FROM sub_pull_state GROUP BY current_interval ORDER BY 2 DESC""")
for r in rows:
    print("interval", r[0], "count", r[1])
rows = q("""SELECT count(*) FROM sub_pull_state
            WHERE current_interval=300 AND last_pull_at >= (SELECT to_char(now() - interval '40 minutes','YYYY-MM-DD HH24:MI:SS'))""")
print("5min_dense_40min:", rows[0][0])

print("===LEAD_POOL===")
rows = q("""SELECT status, count(*) FROM lead_pool GROUP BY status ORDER BY 2 DESC""")
for r in rows:
    print(r[0], r[1])
print("total:", q("SELECT count(*) FROM lead_pool")[0][0])

print("===POST_STORE===")
print("post_store:", q("SELECT count(*) FROM post_store")[0][0])

print("===WORD_QUEUE===")
rows = q("""SELECT status, count(*) FROM word_queue GROUP BY status ORDER BY 2 DESC""")
for r in rows:
    print(r[0], r[1])
rows = q("""SELECT
  count(*) FILTER (WHERE status='failed' AND ref_count>0) AS failed_ref,
  count(*) FILTER (WHERE status='pending') AS pending
FROM word_queue""")
fr, pe = rows[0]
print("failed_ref_gt0:", fr, "pending:", pe)
if (pe + fr) > 0:
    print("failed_ratio_pct: %.2f" % (100.0 * fr / (pe + fr)))
else:
    print("failed_ratio_pct: n/a")

print("===PRODUCT_KEYWORDS===")
print("kw_active:", q("SELECT count(*) FROM product_keywords WHERE status='active'")[0][0])
rows = q("""SELECT p.id, p.product, count(k.kw) AS kw
            FROM product_subs p LEFT JOIN product_keywords k
              ON k.product_id=p.id AND k.status='active'
            WHERE p.status='active'
            GROUP BY p.id, p.product HAVING count(k.kw)=0""")
print("empty_kw_active_subs:", len(rows))
for r in rows[:10]:
    print(r)
rows = q("""SELECT status, count(*) FROM product_subs GROUP BY status ORDER BY 2 DESC""")
for r in rows:
    print("subs", r[0], r[1])

print("===LLM_USAGE===")
TODAY = "to_char(CURRENT_DATE,'YYYY-MM-DD') || ' 00:00:00'"
rows = q("""SELECT count(*), COALESCE(sum(prompt_tokens),0), COALESCE(sum(completion_tokens),0),
            COALESCE(sum(cache_hit_tokens),0), COALESCE(sum(cache_miss_tokens),0)
            FROM llm_usage WHERE ts >= (SELECT %s)""" % TODAY)
n, pt, ct, ch, cm = rows[0]
cost = (pt * 1.94 + ct * 5.81) / 1e6
print("calls:", n, "prompt:", pt, "comp:", ct, "cache_hit:", ch, "cache_miss:", cm)
print("cost_cny: %.2f" % cost)
rows = q("""SELECT caller, count(*) FROM llm_usage
            WHERE ts >= (SELECT %s)
            GROUP BY caller ORDER BY 2 DESC LIMIT 5""" % TODAY)
for r in rows:
    print("caller", r[0], r[1])
rows = q("""SELECT max(ts) FROM llm_usage""")
print("last_llm:", rows[0][0])
rows = q("""SELECT count(*) FROM llm_usage WHERE ok=0 AND ts >= (SELECT to_char(now() - interval '24 hours','YYYY-MM-DD HH24:MI:SS'))""")
print("llm_fail_24h:", rows[0][0])
rows = q("""SELECT count(*) FROM llm_usage WHERE ok=0 AND ts >= (SELECT %s)""" % TODAY)
print("llm_fail_today:", rows[0][0])

print("===EMAIL===")
rows = q("""SELECT created_at, email, verified FROM verification_codes ORDER BY created_at DESC LIMIT 3""")
for r in rows:
    print("vc:", r[0], r[1], "verified=", r[2])
rows = q("""SELECT created_at FROM email_verifications ORDER BY created_at DESC LIMIT 1""")
print("email_verifications_last:", rows[0][0] if rows else None)

print("===PG_STATS===")
rows = q("SELECT count(*) FROM pg_stat_activity WHERE state='idle in transaction'")
print("idle_in_txn:", rows[0][0])
rows = q("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type IS NOT NULL AND state='active'")
print("waiting:", rows[0][0])

conn.close()
print("===DONE===")
