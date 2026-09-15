#!/bin/bash
# 2026-09-13: sub_catalog 缺口体检 — 为什么有缺口 / 缺了多少 / 影响谁
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== ① 目录自身健康"
Q "SELECT 'catalog_total='||count(*)||' fetched1='||count(*) FILTER (WHERE COALESCE(fetched,0)=1)
        ||' fetched0='||count(*) FILTER (WHERE COALESCE(fetched,0)=0)
        ||' num_posts>0='||count(*) FILTER (WHERE COALESCE(num_posts,0)>0)
        ||' over18='||count(*) FILTER (WHERE COALESCE(over18,0)=1)
        ||' subs<5000='||count(*) FILTER (WHERE COALESCE(subscribers,0)>0 AND subscribers<5000)
        ||' subs=0='||count(*) FILTER (WHERE COALESCE(subscribers,0)=0)
   FROM sub_catalog"
Q "SELECT 'listed_at 区间: '||min(listed_at)||' → '||max(listed_at) FROM sub_catalog"
Q "SELECT 'updated_at 最新: '||max(updated_at) FROM sub_catalog"
Q "SELECT 'created_utc 游标水位: '||to_char(to_timestamp(max(created_utc)),'YYYY-MM-DD') FROM sub_catalog"

echo
echo "=== ② 覆盖矩阵: 我们在用的 sub 有多少不在目录里"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   P AS (SELECT DISTINCT lower(sub) AS s FROM sub_monitor WHERE status='active'),
   CS AS (SELECT DISTINCT lower(sub) AS s FROM comment_store),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '锚点A='||(SELECT count(*) FROM A)
        ||' 其中在目录='||(SELECT count(*) FROM A a JOIN C c ON c.s=a.s)
        ||' **不在目录='||(SELECT count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s))"
Q "WITH P AS (SELECT DISTINCT lower(sub) AS s FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '池内P='||(SELECT count(*) FROM P)
        ||' 其中在目录='||(SELECT count(*) FROM P p JOIN C c ON c.s=p.s)
        ||' **不在目录='||(SELECT count(*) FROM P p WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=p.s))"
Q "WITH CS AS (SELECT DISTINCT lower(sub) AS s FROM comment_store),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '有评论的sub='||(SELECT count(*) FROM CS)
        ||' **不在目录='||(SELECT count(*) FROM CS cs WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=cs.s))"
Q "WITH B AS (SELECT DISTINCT lower(subreddit) AS s FROM lead_pool),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '出过线索的sub='||(SELECT count(*) FROM B)
        ||' **不在目录='||(SELECT count(*) FROM B b WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=b.s))"

echo
echo "=== ③ 不在目录的锚点名单 + 我们手上的语料体量 (值不值得登记)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT a.s||' | 帖='||coalesce((SELECT count(*) FROM post_store p WHERE lower(p.sub)=a.s),0)
        ||' 评论='||coalesce((SELECT count(*) FROM comment_store cm WHERE lower(cm.sub)=a.s),0)
        ||' 线索='||coalesce((SELECT count(*) FROM lead_pool l WHERE lower(l.subreddit)=a.s),0)
        ||' 池内='||coalesce((SELECT 'Y' FROM sub_monitor m WHERE lower(m.sub)=a.s LIMIT 1),'-')
   FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s)
   ORDER BY 2 DESC LIMIT 20"

echo
echo "=== ④ 这些 sub 当初是怎么进来的 (订阅清单? 池?)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT a.s||' | 在订阅清单='||CASE WHEN EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=a.s) THEN 'Y' ELSE '-' END
        ||' 在池='||CASE WHEN EXISTS (SELECT 1 FROM sub_monitor m WHERE lower(m.sub)=a.s) THEN 'Y' ELSE '-' END
        ||' 池状态='||coalesce((SELECT string_agg(DISTINCT m.status,',') FROM sub_monitor m WHERE lower(m.sub)=a.s),'-')
   FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s) LIMIT 12"

echo
echo "=== ⑤ C2 回填的选靶条件 (不在目录 = 永远不会被回填)"
Q "SELECT 'C2_USABLE_PENDING='||count(*) FROM sub_catalog
   WHERE COALESCE(display_name,'')<>'' AND COALESCE(subscribers,0)>=100 AND COALESCE(fetched,0)=0"
echo "=== done $(date '+%F %T')"
