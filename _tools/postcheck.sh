#!/bin/bash
# 2026-09-13: 锁修复后的收尾核查 (只读 + 杀我自己的遗留探针)
export PGPASSWORD=vibedollar_pg_2026
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGOPTIONS="-c statement_timeout=15000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== 杀我的遗留探针 (ckw_final_verify)"
kill 3580488 3580487 2>/dev/null
sleep 1
ps -o pid,etime,cmd -p 3580488 2>/dev/null | tail -n +2 || true
echo "(空 = 已清)"

echo "=== 锁等待 / 队列"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'post_store_touch='||count(*) FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()"

echo "=== 数据面"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'tsv_null='||count(*) FROM post_store WHERE tsv IS NULL"

echo "=== 长命进程 (重启前就在跑 = 内存里仍是旧代码)"
ps -eo pid,lstart,etime,cmd | grep -E 'internal_api|ops_server|creem_payment|pool_phase|backfill_sub_catalog|v3_scheduler|mcp_server' | grep -v grep

echo "=== 服务"
for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem; do
  printf '%-18s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done

echo "=== 线上代码 md5"
md5sum /opt/vibedollar/vibedollar_v2/pipeline/post_store.py
echo "=== done $(date '+%F %T')"
