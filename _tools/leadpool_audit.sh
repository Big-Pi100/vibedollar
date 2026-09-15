#!/bin/bash
# 2026-09-13 lead_pool 调度规则**有效性**核查 (规则存在 ≠ 跟得上) + 体积构成
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"

echo "########## ① 状态分布 + 各状态最老行 (规则跟不跟得上) ##########"
Q "SELECT 'status='||status||' 行='||count(*)
        ||' 最老='||coalesce(to_char(min(created_at::timestamp),'MM-DD HH24:MI'),'-')
        ||' 最新='||coalesce(to_char(max(created_at::timestamp),'MM-DD HH24:MI'),'-')
   FROM lead_pool GROUP BY status ORDER BY count(*) DESC"

echo
echo "########## ② 逐条规则的有效性 (存在违规行 = 规则被限流/落后) ##########"
echo "--- 规则② rejected 保留 90 天 → 违规行 (应 0)"
Q "SELECT 'rejected_older_90d='||count(*) FROM lead_pool
   WHERE status='rejected' AND delivered_at != ''
     AND delivered_at < to_char(now()-interval '90 day','YYYY-MM-DD HH24:MI:SS')"
echo "--- 规则③ new 保留 30 天 (每轮上限 2 万) → 超龄残留"
Q "SELECT 'new_older_30d='||count(*) FROM lead_pool
   WHERE status='new' AND created_at != ''
     AND created_at < to_char(now()-interval '30 day','YYYY-MM-DD HH24:MI:SS')"
Q "SELECT 'oldest_new_age_days='||round(extract(epoch from (now()-min(created_at::timestamp)))/86400,1)
   FROM lead_pool WHERE status='new'"
echo "--- 规则④ 单订阅 new 上限 5000 (每 sub 每轮最多删 5000) → 超限 sub 数/超出量"
Q "SELECT 'over_cap_subs='||count(*) FROM (SELECT sub_id FROM lead_pool WHERE status='new'
   GROUP BY sub_id HAVING count(1) > 5000) t"
Q "SELECT 'over_cap_rows='||coalesce(sum(c-5000),0) FROM (SELECT count(1) c FROM lead_pool
   WHERE status='new' GROUP BY sub_id HAVING count(1) > 5000) t"
echo "--- 规则① sent 7 天未评 → expired (web 领走豁免) → 超龄仍 sent"
Q "SELECT 'sent_older_7d_nonweb='||count(*) FROM lead_pool
   WHERE status='sent' AND sent_at != ''
     AND sent_at < to_char(now()-interval '7 day','YYYY-MM-DD HH24:MI:SS')
     AND COALESCE(claimed_by,'') <> 'web'"
Q "SELECT 'sent_web_held='||count(*) FROM lead_pool WHERE status='sent' AND COALESCE(claimed_by,'')='web'"

echo
echo "########## ③ 体积构成 (105 MB 里 body 占多少) ##########"
Q "SELECT 'total='||pg_size_pretty(pg_total_relation_size('lead_pool'))
        ||' table='||pg_size_pretty(pg_relation_size('lead_pool'))
        ||' 索引='||pg_size_pretty(pg_total_relation_size('lead_pool')-pg_relation_size('lead_pool'))"
Q "SELECT '有body行='||count(*)||' body总字节='||pg_size_pretty(sum(octet_length(body))::bigint)
        ||' 平均='||coalesce(round(avg(octet_length(body))),0)||'B'
   FROM lead_pool WHERE COALESCE(body,'') <> ''"
Q "SELECT 'status='||status||' 有body='||count(*)||' 字节='||pg_size_pretty(coalesce(sum(octet_length(body)),0)::bigint)
   FROM lead_pool WHERE COALESCE(body,'') <> '' GROUP BY status ORDER BY 2 DESC"
echo "--- 清理脚本的 body 规则"
grep -nE "phase|body|BODY|days|DAYS" /opt/vibedollar/scripts/cleanup_lead_pool.py | head -22
echo
echo "########## ④ 是否有人调度 cleanup_lead_pool.py ##########"
crontab -l | grep -c "cleanup_lead_pool" || true
grep -rn "cleanup_lead_pool" /opt/vibedollar/vibedollar_v2 --include=*.py | head -3
echo "=== done $(date '+%F %T')"
