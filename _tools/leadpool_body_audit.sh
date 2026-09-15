#!/bin/bash
# 2026-09-13 lead_pool body 归属核查 (按 C5 per-status body 策略解读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"

echo "########## ① body 按状态归属 (C5 策略: new='' / sent 领取时附着 / delivered 永久保留) ##########"
Q "SELECT status||' | 有body行='||count(*)||' | 字节='||pg_size_pretty(coalesce(sum(octet_length(body)),0)::bigint)
        ||' | 平均='||coalesce(round(avg(octet_length(body))),0)||'B'
        ||' | 最老='||coalesce(to_char(min(created_at::timestamp),'MM-DD'),'-')
        ||' 最新='||coalesce(to_char(max(created_at::timestamp),'MM-DD'),'-')
   FROM lead_pool WHERE COALESCE(body,'') <> '' GROUP BY status ORDER BY sum(octet_length(body)) DESC NULLS LAST"

echo
echo "########## ② new 行有 body 的时间分布 (判断"C5 后是否还有写入方") ##########"
Q "SELECT 'new有body: '||count(*)||' 行; created_at 早于 2026-09-11(C5)='||
        count(*) FILTER (WHERE created_at < '2026-09-11')||
        ' 晚于 C5='||count(*) FILTER (WHERE created_at >= '2026-09-11')
   FROM lead_pool WHERE COALESCE(body,'')<>'' AND status='new'"
Q "SELECT coalesce(to_char(created_at::date,'MM-DD')||' n='||count(*),'-')
   FROM lead_pool WHERE COALESCE(body,'')<>'' AND status='new'
   GROUP BY created_at::date ORDER BY created_at::date DESC LIMIT 8"

echo
echo "########## ③ 无正文候选的交付后果 (C5: 池中无正文 → closed 不计费) ##########"
Q "SELECT 'closed='||count(*)||' (其中 delivered_at 非空='||count(*) FILTER (WHERE delivered_at<>'')||')'
   FROM lead_pool WHERE status='closed'"
Q "SELECT 'new 且正文不可附着风险行 (post_id 不在 post_store 且 comment_id 不在 comment_store): '||count(*)
   FROM lead_pool l
   WHERE l.status='new' AND COALESCE(l.body,'')=''
     AND NOT EXISTS (SELECT 1 FROM post_store p WHERE p.post_id=l.post_id)
     AND NOT EXISTS (SELECT 1 FROM comment_store c WHERE c.comment_id=l.comment_id)"

echo
echo "########## ④ 当前策略下的稳态体积 (C5 之后 body 只该来自 sent/delivered) ##########"
Q "SELECT 'lead_pool 总='||pg_size_pretty(pg_total_relation_size('lead_pool'))
        ||' | sent+delivered 的 body 字节='||
        pg_size_pretty(coalesce((SELECT sum(octet_length(body)) FROM lead_pool
          WHERE status IN ('sent','delivered') AND COALESCE(body,'')<>''),0)::bigint)
        ||' | 其余状态 body 字节='||
        pg_size_pretty(coalesce((SELECT sum(octet_length(body)) FROM lead_pool
          WHERE status NOT IN ('sent','delivered') AND COALESCE(body,'')<>''),0)::bigint)"
echo "=== done $(date '+%F %T')"
