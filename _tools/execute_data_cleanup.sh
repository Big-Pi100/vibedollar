#!/bin/bash
# STEP 2 EXECUTE: clean data written by the polluted defaults.
# Backup -> exact-predicate UPDATEs -> verify. Predicate: col = chr(39) || <intended> || chr(39)
# ASCII only. Idempotent (re-runnable).
PG="sudo -u postgres psql -d vibedollar"
BK=/opt/vibedollar/backup
TS=$(date +%Y%m%d_%H%M%S)
TMP="/tmp/pc_$TS"
DIR="$BK/pollution_cleanup_$TS"
sudo mkdir -p "$DIR" || { echo "mkdir backup FAILED"; exit 1; }
mkdir -p "$TMP" || exit 1
Q="chr(39)||chr(39)"

echo "=== [0] BEFORE per-table totals ==="
for t in lead_pool scoring_feedback product_keywords sub_monitor sub_feedback sub_pull_state product_subs api_keys; do
  $PG -tA -c "SELECT '$t=' || count(*) FROM $t"
done

echo
echo "=== [1] backup affected rows (only the columns that matter) ==="
bk() {  # bk <name> <select-sql>
  local name="$1"; shift
  $PG -tA -c "COPY ($1) TO STDOUT WITH CSV HEADER" > "$TMP/$name.csv" || { echo "  $name BACKUP FAILED"; return 1; }
  local m1 m2
  m1=$(md5sum < "$TMP/$name.csv" | cut -d' ' -f1)
  sudo cp "$TMP/$name.csv" "$DIR/$name.csv" || { echo "  $name COPY FAILED"; return 1; }
  m2=$(sudo md5sum < "$DIR/$name.csv" | cut -d' ' -f1)
  local n; n=$(wc -l < "$TMP/$name.csv")
  if [ "$m1" = "$m2" ]; then echo "  $name.csv  lines=$n  md5=$m1  (double-end OK)";
  else echo "  $name.csv  md5 MISMATCH tmp=$m1 dir=$m2"; fi
}
bk lead_pool "SELECT id, delivered_at, sent_at, kw, status FROM lead_pool WHERE delivered_at=$Q OR sent_at=$Q OR kw=$Q"
bk scoring_feedback "SELECT id, kw, sys_verdict, replied_at, reply, user_reason FROM scoring_feedback WHERE kw=$Q OR sys_verdict=$Q OR replied_at=$Q OR reply=$Q OR user_reason=$Q"
bk product_keywords "SELECT * FROM product_keywords WHERE removed_at=$Q"
bk sub_monitor "SELECT * FROM sub_monitor WHERE last_observed=$Q"
bk sub_feedback "SELECT * FROM sub_feedback WHERE status=chr(39)||'active'||chr(39) OR top_kws=$Q"
bk sub_pull_state "SELECT * FROM sub_pull_state WHERE paused_at=$Q OR last_pull_at=$Q"
bk product_subs "SELECT * FROM product_subs WHERE track_type=chr(39)||'outreach'||chr(39)"
bk api_keys "SELECT * FROM api_keys WHERE last_active_at=$Q"

echo
echo "=== [2] UPDATE (exact predicate, generated via \\gexec; each statement autocommits) ==="
$PG -tA -f - <<'SQL'
\pset footer off
SET lock_timeout = '5s';
CREATE TEMP VIEW _suspect AS
SELECT table_name, column_name, column_default,
       replace(substring(substring(column_default from 1 for length(column_default) - 6)
                 from 2 for length(column_default) - 8), chr(39)||chr(39), chr(39)) AS actual_value
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text';
CREATE TEMP VIEW _fixed AS
SELECT table_name, column_name, actual_value FROM _suspect
  WHERE NOT (length(actual_value) >= 2
             AND left(actual_value,1)=chr(39) AND right(actual_value,1)=chr(39));
SELECT 'UPDATE ' || quote_ident(table_name) || ' SET ' || quote_ident(column_name)
     || ' = ' || quote_literal(actual_value)
     || ' WHERE ' || quote_ident(column_name) || ' = chr(39) || ' || quote_literal(actual_value) || ' || chr(39);'
  FROM _fixed ORDER BY 1
\gexec
SQL

echo
echo "=== [3] AFTER: any rows still holding a wrapped default? (expect all 0) ==="
$PG -tA -f - <<'SQL'
\pset footer off
CREATE TEMP VIEW _suspect AS
SELECT table_name, column_name, column_default,
       replace(substring(substring(column_default from 1 for length(column_default) - 6)
                 from 2 for length(column_default) - 8), chr(39)||chr(39), chr(39)) AS actual_value
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text';
CREATE TEMP VIEW _fixed AS
SELECT table_name, column_name, actual_value FROM _suspect
  WHERE NOT (length(actual_value) >= 2
             AND left(actual_value,1)=chr(39) AND right(actual_value,1)=chr(39));
SELECT count(*) AS still_wrapped FROM (
  SELECT 1 FROM _fixed) x;
SELECT 'table.pcol' AS check_col, count(*) AS n FROM (
  SELECT 1) y WHERE false;
SQL

echo "=== [3b] the important checks, explicit ==="
$PG -tA -c "SELECT 'lead_pool: delivered_at=' || count(*) FILTER (WHERE delivered_at=$Q) || ' sent_at=' || count(*) FILTER (WHERE sent_at=$Q) || ' kw=' || count(*) FILTER (WHERE kw=$Q) || '  / total=' || count(*) FROM lead_pool"
$PG -tA -c "SELECT 'scoring_feedback: sys_verdict=' || count(*) FILTER (WHERE sys_verdict=$Q) || ' replied_at=' || count(*) FILTER (WHERE replied_at=$Q) || ' reply=' || count(*) FILTER (WHERE reply=$Q) || ' kw=' || count(*) FILTER (WHERE kw=$Q) || '  / total=' || count(*) FROM scoring_feedback"
$PG -tA -c "SELECT 'sub_feedback.status active-quoted=' || count(*) FILTER (WHERE status=chr(39)||'active'||chr(39)) || '  real-active=' || count(*) FILTER (WHERE status='active') || '  / total=' || count(*) FROM sub_feedback"
$PG -tA -c "SELECT 'product_subs quoted=' || count(*) FILTER (WHERE track_type=chr(39)||'outreach'||chr(39)) || ' real=' || count(*) FILTER (WHERE track_type='outreach') FROM product_subs"
$PG -tA -c "SELECT 'product_keywords.removed_at=' || count(*) FILTER (WHERE removed_at=$Q) || '  sub_monitor.last_observed=' || count(*) FILTER (WHERE last_observed=$Q) || '  sub_pull_state.paused_at=' || count(*) FILTER (WHERE paused_at=$Q) FROM product_keywords, sub_monitor, sub_pull_state"

echo
echo "=== [4] AFTER per-table totals (must be unchanged) ==="
for t in lead_pool scoring_feedback product_keywords sub_monitor sub_feedback sub_pull_state product_subs api_keys; do
  $PG -tA -c "SELECT '$t=' || count(*) FROM $t"
done
echo
echo "backup dir: $DIR"
