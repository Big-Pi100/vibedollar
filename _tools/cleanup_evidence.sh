#!/bin/bash
# 2026-09-13: 分批清理运行期取证 — 关键: 物化阶段 post_store 只被 ACCESS SHARE
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- 清理相关 backend"
Q "SELECT pid, state, coalesce(wait_event_type,'-') AS wait, now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),62)
   FROM pg_stat_activity
   WHERE (query ILIKE '%_expired_%' OR query ILIKE '%post_store%' OR query ILIKE '%comment_store%')
     AND pid <> pg_backend_pid() ORDER BY query_start"
echo "--- 这些 backend 持的锁 (relation|mode|granted) — post_store 应为 AccessShareLock"
Q "SELECT l.pid, coalesce(c.relname,'(not a relation)') AS rel, l.mode, l.granted
   FROM pg_locks l LEFT JOIN pg_class c ON c.oid = l.relation
   WHERE l.pid IN (SELECT pid FROM pg_stat_activity
                   WHERE (query ILIKE '%_expired_%' OR query ILIKE '%post_store%')
                     AND pid <> pg_backend_pid())
   ORDER BY l.pid, l.granted, rel"
echo "--- 行数 / 锁等待 / 长事务"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn_60s='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
echo "--- 分批清理日志 (v3-backend)"
journalctl -u v3-backend --since "20 min ago" --no-pager | grep -E "post_store\]|清理|待删集" | tail -14
echo "=== done $(date '+%F %T')"
