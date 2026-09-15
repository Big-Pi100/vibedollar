#!/bin/bash
# 2026-09-13 排查交付快照 (留档用)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 排查后快照 $(date '+%F %T')"
echo "--- 资源"; free -m | head -2; cat /proc/loadavg
echo "--- 进程数"; ps -eo cmd | grep -c '[p]ython'
echo "--- 语料库"; Q "SELECT 'post='||count(*) FROM post_store"; Q "SELECT 'comment='||count(*) FROM comment_store"
Q "SELECT 'comment_last='||max(fetched_at) FROM comment_store"
echo "--- 索引"; Q "SELECT i.relname||' '||pg_size_pretty(pg_relation_size(i.oid))||' valid='||x.indisvalid
  FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid
  WHERE i.relname LIKE '%sub_lower%' ORDER BY 1"
echo "--- 锚点刷新节奏 (tick 内接续)"; Q "SELECT ts||' '||detail FROM run_log WHERE event='comment_refresh' ORDER BY id DESC LIMIT 4"
echo "--- 锁/长事务"; Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn_30s='||count(*) FROM pg_stat_activity WHERE xact_start IS NOT NULL AND now()-xact_start > interval '30 second'"
echo "--- 服务"; for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem; do printf '%s=%s ' "$s" "$(systemctl is-active $s 2>&1)"; done; echo
echo "=== done $(date '+%F %T')"
