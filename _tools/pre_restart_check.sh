#!/bin/bash
# 重启前状态检查 (只读)
PG="sudo -u postgres psql -d vibedollar -tA"

echo "=== services ==="
for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem cloudflared; do
  printf "  %-18s %s\n" "$s" "$(systemctl is-active $s 2>/dev/null)"
done

echo
echo "=== long-running scripts (in-flight jobs) ==="
pgrep -af 'pool_phase|shallow_pool_sweep|sub_catalog.py|backfill_sub_catalog|daily_collect' | head -10
echo "  (empty = none)"

echo
echo "=== port 8769 (mcp) ==="
ss -ltnp 2>/dev/null | grep -c 8769

echo
echo "=== db: lock waiters / long xacts ==="
$PG -c "SELECT 'lock_waiters=' || count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
$PG -c "SELECT 'long_xact=' || coalesce(string_agg(pid || '(age=' || round(extract(epoch from now()-xact_start))::int || 's,' || state || ',q=' || left(coalesce(query,''),30) || ')', ' | '), '(none)') FROM (SELECT pid, xact_start, state, query FROM pg_stat_activity WHERE datname='vibedollar' AND xact_start IS NOT NULL AND now()-xact_start > interval '30 seconds' LIMIT 5) t"
$PG -c "SELECT 'lead_pool=' || count(*) || ' post_store=' || (SELECT count(*) FROM post_store) FROM lead_pool"
$PG -c "SELECT 'scheduler_tick_age: ' || coalesce(max(ts), '(no run_log)') FROM run_log WHERE step LIKE '%tick%'"
