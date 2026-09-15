#!/bin/bash
# 2026-09-13: ① 评论刷新 — 锚点集合规模与陈旧度分布 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== 锚点规模"
Q "SELECT 'A_订阅清单distinct_subs(active)='||count(DISTINCT LOWER(psl.sub))
   FROM product_sub_list psl JOIN product_subs ps ON ps.id = psl.sub_id
   WHERE ps.status='active'"
Q "SELECT 'A_订阅清单条数='||count(*) FROM product_sub_list psl
   JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'"
Q "SELECT 'B_池内sub(sub_monitor active)='||count(*) FROM sub_monitor WHERE status='active'"
Q "SELECT 'C_sub_reserve='||count(*) FROM sub_reserve"
Q "SELECT 'D_comment_store已有sub='||count(DISTINCT LOWER(sub)) FROM comment_store"
Q "SELECT 'E_锚点并集(应刷新总数)='||count(*) FROM (
     SELECT DISTINCT LOWER(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT LOWER(sub) FROM sub_monitor WHERE status='active') u"

echo
echo "=== 陈旧度分布 (锚点并集内, 按 comment_store 最新 fetched_at)"
Q "WITH anchor AS (
     SELECT DISTINCT LOWER(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT LOWER(sub) FROM sub_monitor WHERE status='active'),
   last AS (SELECT LOWER(sub) AS s, max(fetched_at) AS f, count(*) AS n
            FROM comment_store GROUP BY 1)
   SELECT '无任何评论='||count(*) FROM anchor a LEFT JOIN last l ON l.s = a.s WHERE l.s IS NULL"
Q "WITH anchor AS (
     SELECT DISTINCT LOWER(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT LOWER(sub) FROM sub_monitor WHERE status='active'),
   last AS (SELECT LOWER(sub) AS s, max(fetched_at) AS f FROM comment_store GROUP BY 1)
   SELECT '陈旧>3天='||count(*) FROM anchor a JOIN last l ON l.s = a.s
     WHERE l.f::timestamp < now() - interval '3 day'"
Q "WITH anchor AS (
     SELECT DISTINCT LOWER(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT LOWER(sub) FROM sub_monitor WHERE status='active'),
   last AS (SELECT LOWER(sub) AS s, max(fetched_at) AS f FROM comment_store GROUP BY 1)
   SELECT '新鲜<=3天='||count(*) FROM anchor a JOIN last l ON l.s = a.s
     WHERE l.f::timestamp >= now() - interval '3 day'"

echo
echo "=== 订阅清单前 10 个 sub 的评论存量/陈旧度"
Q "WITH anchor AS (
     SELECT DISTINCT LOWER(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active')
   SELECT a.s, coalesce(l.n,0) AS comments,
          coalesce(to_char(max(l.f::timestamp),'MM-DD HH24:MI'),'从未') AS last_fetch
   FROM anchor a LEFT JOIN (SELECT LOWER(sub) s, count(*) n, max(fetched_at) f
                            FROM comment_store GROUP BY 1) l ON l.s = a.s
   GROUP BY a.s, l.n ORDER BY comments DESC LIMIT 10"

echo
echo "=== 最近的评论拉取节奏 (comment_store 按天)"
Q "SELECT to_char(fetched_at::timestamp,'MM-DD') AS d, count(*) FROM comment_store
   GROUP BY 1 ORDER BY 1 DESC LIMIT 8"
echo
echo "=== 参考: 帖子侧池内拉取节奏 (sub_pull_state 最近)"
Q "SELECT 'sub_monitor_total='||count(*) FROM sub_monitor"
Q "SELECT status||'='||count(*) FROM sub_monitor GROUP BY 1"
echo "=== done $(date '+%F %T')"
