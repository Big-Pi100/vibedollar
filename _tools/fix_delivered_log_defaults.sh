#!/bin/bash
# Fix the polluted column defaults on delivered_log. Owner approved 2026-09-14 (option C).
# Metadata-only, no rewrite, no restart. Behavioral proof via insert + ROLLBACK (no residue).
# ASCII only.
PG="sudo -u postgres psql -d vibedollar"
COLS="'outcome','marked_at','last_revisit','title','subreddit'"

defaults() {
  $PG -tA -c "SELECT column_name || ' -> ' || quote_literal(column_default) FROM information_schema.columns
    WHERE table_schema='public' AND table_name='delivered_log' AND column_name IN ($COLS) ORDER BY column_name"
}

echo "=== [0] BEFORE: defaults ==="
defaults

echo
echo "=== [1] ALTER x5 (one batch, lock_timeout 3s) ==="
$PG -tA -c "SET lock_timeout = '3s';
  ALTER TABLE delivered_log ALTER COLUMN outcome       SET DEFAULT '';
  ALTER TABLE delivered_log ALTER COLUMN marked_at     SET DEFAULT '';
  ALTER TABLE delivered_log ALTER COLUMN last_revisit  SET DEFAULT '';
  ALTER TABLE delivered_log ALTER COLUMN title         SET DEFAULT '';
  ALTER TABLE delivered_log ALTER COLUMN subreddit     SET DEFAULT '';" || { echo "ALTER FAILED"; exit 1; }
echo "  ALTER ok"

echo
echo "=== [2] AFTER: defaults ==="
defaults

echo
echo "=== [3] behavioral proof: INSERT omitting the 3 cols, then ROLLBACK ==="
$PG -tA -c "BEGIN;
  INSERT INTO delivered_log (api_key, url, url_hash, title, subreddit, ts, sub_id, body, post_id)
    VALUES ('__ddl_probe_20260914__', 'https://example.invalid/probe', 'probehash', '', '', '2026-09-14 00:00:00', 0, '', '');
  SELECT 'probe values: outcome=[' || outcome || '] len=' || length(outcome)
      || '  marked_at len=' || length(marked_at)
      || '  last_revisit len=' || length(last_revisit)
    FROM delivered_log WHERE api_key = '__ddl_probe_20260914__';
  ROLLBACK;"

echo
echo "=== [4] residue + integrity check ==="
$PG -tA -c "SELECT 'probe_rows_left=' || count(*) FROM delivered_log WHERE api_key = '__ddl_probe_20260914__'"
$PG -tA -c "SELECT 'total_rows=' || count(*) || '  outcome_2byte=' || count(*) FILTER (WHERE outcome = chr(39)||chr(39)) || '  nonempty_outcome=' || count(*) FILTER (WHERE outcome <> '') FROM delivered_log"

echo
echo "=== [5] other tables still carrying the polluted default? ==="
$PG -tA -c "SELECT table_name || '.' || column_name || ' -> ' || quote_literal(column_default) FROM information_schema.columns
  WHERE table_schema='public' AND column_default IN (quote_literal(chr(39)||chr(39)) || '::text') ORDER BY 1"
