#!/bin/bash
# Probe 4: (A) Arctic author-query pagination/limits  (B) schema of tables the plan would touch
# Read-only. ASCII only.
B=https://arctic-shift.photon-reddit.com/api
PG="sudo -u postgres psql -d vibedollar -tA"

jlen() { python3 -c "import sys,json;d=json.load(sys.stdin).get('data') or [];print(len(d))" 2>/dev/null; }

echo "=== [A1] author query: how high can limit go? ==="
for L in 100 500 1000 5000; do
  n=$(curl -s -m 45 "$B/comments/search?author=spez&limit=$L&sort=desc" | jlen)
  echo "  limit=$L -> n=$n"
done

echo
echo "=== [A2] time-window paging: after / before ==="
for Q in "after=2026-01-01" "before=2026-01-01" "after=2025-01-01&before=2026-01-01"; do
  out=$(curl -s -m 45 "$B/comments/search?author=spez&limit=100&sort=desc&$Q" | python3 -c "
import sys,json,time
d=json.load(sys.stdin).get('data') or []
ts=[int(c['created_utc']) for c in d]
print('n=%d newest=%s oldest=%s' % (len(d), time.strftime('%Y-%m-%d',time.gmtime(max(ts))) if ts else '-', time.strftime('%Y-%m-%d',time.gmtime(min(ts))) if ts else '-'))" 2>/dev/null)
  echo "  $Q -> $out"
done

echo
echo "=== [A3] sort=asc + after (page forward through history) ==="
curl -s -m 45 "$B/comments/search?author=spez&limit=5&sort=asc&after=2025-01-01" | python3 -c "
import sys,json,time
d=json.load(sys.stdin).get('data') or []
print('  n=%d' % len(d))
for c in d[:5]:
    print('   ', time.strftime('%Y-%m-%d %H:%M', time.gmtime(int(c['created_utc']))), c['id'], c.get('subreddit'))" 2>/dev/null

echo
echo "=== [A4] do offset / page params exist? ==="
echo -n "  offset=5 -> "; curl -s -m 30 "$B/comments/search?author=spez&limit=3&offset=5" | head -c 150; echo

echo
echo "=== [B1] columns of tables the outreach plan might touch ==="
for t in sub_catalog sub_monitor sub_reserve lead_pool delivered_log api_keys; do
  echo "--- $t ---"
  $PG -c "SELECT string_agg(column_name || ':' || data_type, ', ' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema='public' AND table_name='$t'"
  $PG -c "SELECT 'rows = ' || count(*) FROM public.\"$t\""
done

echo
echo "=== [B2] indexes on delivered_log / lead_pool ==="
$PG -c "SELECT tablename || ' :: ' || indexname || ' :: ' || indexdef FROM pg_indexes WHERE schemaname='public' AND tablename IN ('delivered_log','lead_pool','api_keys') ORDER BY tablename, indexname"

echo
echo "=== [B3] any existing per-sub rate/stat columns (would duplicate sub_safety)? ==="
$PG -c "SELECT table_name || '.' || column_name FROM information_schema.columns WHERE table_schema='public' AND (column_name ILIKE '%rate%' OR column_name ILIKE '%remov%' OR column_name ILIKE '%sample%' OR column_name ILIKE '%confidence%' OR column_name ILIKE '%ttl%' OR column_name ILIKE '%fetched%') ORDER BY 1"
