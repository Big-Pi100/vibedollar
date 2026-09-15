#!/bin/bash
# 2026-09-13 "207 锚点"精确口径 + 触达两种形态的线索分布 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== ① 锚点集合逐源拆解"
Q "SELECT 'A 订阅清单(active 订阅的搜索面) distinct sub = '||count(DISTINCT lower(psl.sub))
   FROM product_sub_list psl JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'"
Q "SELECT 'B 池内 active distinct sub = '||count(DISTINCT lower(sub))
   FROM sub_monitor WHERE status='active'"
Q "SELECT 'C 池内 全部行数(status 分布) = '||string_agg(status||':'||n, ', ')
   FROM (SELECT status, count(*) n FROM sub_monitor GROUP BY 1) t"
Q "SELECT 'A∪B 锚点并集 = '||count(*) FROM (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT DISTINCT lower(sub) FROM sub_monitor WHERE status='active') u"
Q "SELECT 'A∩B 交集 = '||count(*) FROM (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active') a
   JOIN (SELECT DISTINCT lower(sub) AS s FROM sub_monitor WHERE status='active') b ON a.s=b.s"
Q "SELECT 'sub_reserve 分层 = '||string_agg(tier||':'||n, ', ')
   FROM (SELECT tier, count(*) n FROM sub_reserve GROUP BY 1) t"

echo
echo "=== ② 触达两种形态的线索分布 (帖下评论 vs 评论下回复)"
Q "SELECT '线索总数='||count(*)||' | 帖级(comment_id 空)='||count(*) FILTER (WHERE COALESCE(comment_id,'')='')
        ||' | 评论级(comment_id 非空)='||count(*) FILTER (WHERE COALESCE(comment_id,'')<>'')
   FROM lead_pool"
Q "SELECT 'delivered 里: 总='||count(*)||' 帖级='||count(*) FILTER (WHERE COALESCE(comment_id,'')='')
        ||' 评论级='||count(*) FILTER (WHERE COALESCE(comment_id,'')<>'')
   FROM lead_pool WHERE status='delivered'"
echo "--- 评论级线索的父评论正文在不在库里 (回复评论需要用到)"
Q "SELECT '评论级线索='||count(*)||' 其中父评论正文可得='||count(*)
   FROM lead_pool l WHERE COALESCE(l.comment_id,'')<>''
     AND EXISTS (SELECT 1 FROM comment_store c WHERE c.comment_id=l.comment_id)"
echo "--- 帖级线索的帖正文在不在库里"
Q "SELECT '帖级线索='||count(*)||' 其中帖正文可得='||count(*)
   FROM lead_pool l WHERE COALESCE(l.comment_id,'')=''
     AND EXISTS (SELECT 1 FROM post_store p WHERE p.post_id = l.post_id OR p.url = l.url)"
echo "=== done $(date '+%F %T')"
