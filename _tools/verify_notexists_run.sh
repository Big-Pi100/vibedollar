#!/bin/bash
# 2026-09-13: 终止旧形态孤儿物化 + 等新形态 (NOT EXISTS) 跑出实测耗时
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=30000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== 终止旧形态 (NOT IN) 孤儿物化 (客户端已被上一步重启杀掉 → 跑完也无法提交)"
Q "SELECT 'orphan|'||pid||'|'||(now()-query_start) FROM pg_stat_activity
   WHERE query ILIKE 'INSERT INTO _expired_ids%' AND pid <> pg_backend_pid()"
Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE query ILIKE 'INSERT INTO _expired_ids%' AND pid <> pg_backend_pid()"

echo "=== 等新形态清理 (最多 12 分钟; 每 30s 打一次)"
DONE=0
for i in $(seq 1 24); do
  sleep 30
  ACT=$(Q "SELECT coalesce(string_agg(pid||':'||round(extract(epoch from now()-query_start))||'s', ' '),'-')
           FROM pg_stat_activity WHERE query ILIKE '%_expired%' AND pid <> pg_backend_pid()")
  NEW=$(journalctl -u v3-backend --since "20 min ago" --no-pager | grep -E "待删集物化|清理进度|daily: 清理" | tail -6)
  echo "--- [$i] $(date '+%H:%M:%S') 活动: $ACT"
  [ -n "$NEW" ] && echo "$NEW"
  if echo "$NEW" | grep -q "daily: 清理"; then DONE=1; echo ">>> 清理已完成"; break; fi
done
echo "=== 结束 (DONE=$DONE) $(date '+%F %T')"
echo "--- 最终状态"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn_60s='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
Q "SELECT relname, n_live_tup, n_dead_tup, coalesce(to_char(last_analyze,'HH24:MI'),'-') AS last_analyze,
          coalesce(to_char(last_autoanalyze,'HH24:MI'),'-') AS last_autoanlz
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
journalctl -u v3-backend --since "20 min ago" --no-pager | grep -E "post_store\]|待删集|清理" | tail -12
