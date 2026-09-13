#!/bin/bash
# Cleanup: delivered_log.outcome/marked_at/last_revisit polluted with a literal two-quote string.
# Owner approved the cleanup 2026-09-13. Backup first, UPDATE in one transaction, then verify.
# ASCII only. Uses chr(39) to avoid all quote-escaping ambiguity.
PG="sudo -u postgres psql -d vibedollar"
BK=/opt/vibedollar/backup
TMP=/tmp/delivered_log_quote_pollution.csv
TS=$(date +%Y%m%d_%H%M%S)
DEST="$BK/delivered_log_quote_pollution_$TS.csv"

poll() {
  $PG -tA -c "SELECT 'outcome=' || count(*) FILTER (WHERE outcome = chr(39)||chr(39))
    || '  marked_at=' || count(*) FILTER (WHERE marked_at = chr(39)||chr(39))
    || '  last_revisit=' || count(*) FILTER (WHERE last_revisit = chr(39)||chr(39))
    || '  total_rows=' || count(*) FROM delivered_log"
}

echo "=== [0] BEFORE ==="
poll

echo
echo "=== [0b] current DB defaults (unambiguous, quote_literal) ==="
$PG -tA -c "SELECT column_name || ' -> ' || quote_literal(column_default) FROM information_schema.columns
  WHERE table_schema='public' AND table_name='delivered_log'
    AND column_name IN ('outcome','marked_at','last_revisit','title','subreddit','body','post_id','url_hash')
  ORDER BY column_name"

echo
echo "=== [1] backup -> $DEST ==="
$PG -tA -c "COPY (SELECT id, api_key, url, ts, outcome, marked_at, last_revisit FROM delivered_log
  WHERE outcome = chr(39)||chr(39) OR marked_at = chr(39)||chr(39) OR last_revisit = chr(39)||chr(39))
  TO STDOUT WITH CSV HEADER" > "$TMP" || { echo "BACKUP FAILED"; exit 1; }
echo "  tmp lines=$(wc -l < $TMP)  md5=$(md5sum < $TMP | cut -d' ' -f1)"
sudo mkdir -p "$BK" && sudo cp "$TMP" "$DEST" || { echo "COPY TO BACKUP DIR FAILED"; exit 1; }
echo "  backup lines=$(sudo wc -l < $DEST)  md5=$(sudo md5sum < $DEST | cut -d' ' -f1)"
echo "  (md5 must match the tmp line above -- double-end verify)"

echo
echo "=== [2] UPDATE in one transaction (-1) ==="
$PG -tA -1 -c "
  UPDATE delivered_log SET outcome = ''      WHERE outcome = chr(39)||chr(39);
  UPDATE delivered_log SET marked_at = ''    WHERE marked_at = chr(39)||chr(39);
  UPDATE delivered_log SET last_revisit = '' WHERE last_revisit = chr(39)||chr(39);
" || { echo "UPDATE FAILED (transaction rolled back)"; exit 1; }

echo
echo "=== [3] AFTER ==="
poll

echo
echo "=== [4] value histogram (legit values must survive) ==="
$PG -tA -c "SELECT coalesce(quote_literal(outcome),'NULL') || '  n=' || count(*) FROM delivered_log GROUP BY outcome ORDER BY 2 DESC"
echo "  -- row total unchanged check --"
$PG -tA -c "SELECT 'total=' || count(*) || '  nonempty_outcome=' || count(*) FILTER (WHERE outcome <> '') FROM delivered_log"
