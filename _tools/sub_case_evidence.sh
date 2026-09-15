#!/bin/bash
# 2026-09-13: ① sub 大小写漂移的误删证据 (轻量查询) ② 重启仍持旧代码的长命服务
set -u
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=300000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }

echo "=== A. sub 大小写漂移证据"
Q "SELECT 'deep_subs='||count(*) FROM sub_reserve WHERE tier='deep'"
Q "SELECT 'deep_精确命中='||count(*) FROM sub_reserve sr WHERE tier='deep'
   AND EXISTS (SELECT 1 FROM post_store p WHERE p.sub = sr.sub)"
Q "SELECT 'deep_LOWER命中='||count(*) FROM sub_reserve sr WHERE tier='deep'
   AND EXISTS (SELECT 1 FROM post_store p WHERE LOWER(p.sub) = LOWER(sr.sub))"
echo "--- deep sub 在 sub_reserve 里的拼写 vs 在 post_store 里的拼写 (前 12)"
Q "SELECT sr.sub AS reserve_spelling,
          coalesce((SELECT string_agg(DISTINCT p.sub, ', ') FROM post_store p
                    WHERE LOWER(p.sub)=LOWER(sr.sub)), '(无帖)') AS store_spellings
   FROM sub_reserve sr WHERE tier='deep'
   ORDER BY sr.sub LIMIT 12"
echo "--- 误删上界: >7 天 且 LOWER(sub)属于 deep 但精确拼写不在 deep 清单 (旧口径会按浅层删)"
Q "SELECT 'deep_treated_as_shallow='||count(*) FROM post_store p
   WHERE p.created_utc < extract(epoch from now()) - 7*86400
     AND LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
     AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')"
echo "--- 这些行按 sub 分布 (前 8)"
Q "SELECT p.sub, count(*) FROM post_store p
   WHERE p.created_utc < extract(epoch from now()) - 7*86400
     AND LOWER(p.sub) IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
     AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
   GROUP BY 1 ORDER BY 2 DESC LIMIT 8"
echo "--- 大小写被拆成多个拼写的 sub 数 / 涉及行数"
Q "SELECT 'split_subs='||count(*) FROM (SELECT LOWER(sub) FROM post_store
   GROUP BY 1 HAVING count(DISTINCT sub) > 1) t"
Q "SELECT 'split_rows='||coalesce(sum(c),0) FROM (SELECT count(*) c FROM post_store
   GROUP BY LOWER(sub) HAVING count(DISTINCT sub) > 1) t"
echo "--- comment_store 同项"
Q "SELECT 'cmt_split_subs='||count(*) FROM (SELECT LOWER(sub) FROM comment_store
   GROUP BY 1 HAVING count(DISTINCT sub) > 1) t"

echo
echo "=== B. 重启仍持旧 post_store 代码的长命服务"
echo "--- 重启前 (启动时间 = 旧代码证据)"
ps -eo pid,lstart,etime,cmd | grep -E 'internal_api|ops_server|creem_payment' | grep -v grep
for s in internal_api ops-server vibedollar-creem; do
  sudo -n systemctl restart "$s" 2>/dev/null || systemctl restart "$s"
  sleep 4
  printf '  %-18s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done
echo "--- 重启后"
ps -eo pid,etime,cmd | grep -E 'internal_api|ops_server|creem_payment' | grep -v grep

echo
echo "=== C. 清理进度 (journal + 行数)"
journalctl -u v3-backend -n 200 --no-pager | grep -E "post_store\]|清理进度|待删集|daily: 清理" | tail -12
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
echo "--- 当前 post_store 活动"
Q "SELECT pid, coalesce(wait_event_type,'-') AS wait, now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),60)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"
echo "=== done $(date '+%F %T')"
