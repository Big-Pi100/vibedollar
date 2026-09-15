#!/bin/bash
# 2026-09-13: ① 评论刷新补跑监控 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- 补跑进程"
ps -eo pid,etime,cmd | grep refresh-comments | grep -v grep | head -2
echo "--- comment_store"
Q "SELECT 'rows='||count(*) FROM comment_store"
Q "SELECT 'subs='||count(DISTINCT lower(sub)) FROM comment_store"
Q "SELECT 'last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT '近1小时新增='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '1 hour'"
echo "--- 锚点陈旧度现状 (207 锚点内)"
Q "WITH anchor AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   last AS (SELECT lower(sub) AS s, max(fetched_at) AS f FROM comment_store GROUP BY 1)
   SELECT '从未有评论='||count(*) FROM anchor a LEFT JOIN last l ON l.s=a.s WHERE l.s IS NULL"
Q "WITH anchor AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   last AS (SELECT lower(sub) AS s, max(fetched_at) AS f FROM comment_store GROUP BY 1)
   SELECT '陈旧>3天='||count(*) FROM anchor a JOIN last l ON l.s=a.s
     WHERE l.f::timestamp < now() - interval '3 day'"
echo "--- 补跑日志尾部"
tail -6 /tmp/comref_batch.out 2>/dev/null || echo "(空 — 结束时才输出 JSON)"
