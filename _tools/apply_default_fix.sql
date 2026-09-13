-- STEP 1 APPLY: fix all polluted column defaults. Each ALTER autocommits via \gexec
-- (locks are held for microseconds, not across all 74 statements). lock_timeout guards queueing.
\pset footer off
SET lock_timeout = '3s';

CREATE TEMP VIEW _suspect AS
SELECT table_name, column_name, column_default,
       replace(
         substring(
           substring(column_default from 1 for length(column_default) - 6)
           from 2 for length(column_default) - 8),
         chr(39)||chr(39), chr(39)) AS actual_value
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text';

CREATE TEMP VIEW _fix AS
SELECT table_name, column_name, actual_value,
       substring(actual_value from 2 for length(actual_value) - 2) AS new_value
  FROM _suspect
  WHERE length(actual_value) >= 2
    AND left(actual_value,1) = chr(39) AND right(actual_value,1) = chr(39);

SELECT '=== BEFORE: ' || count(*) || ' polluted columns in ' || count(DISTINCT table_name) || ' tables ===' FROM _fix;

SELECT 'ALTER TABLE ' || table_name || ' ALTER COLUMN ' || column_name
     || ' SET DEFAULT ' || quote_literal(new_value) || ';'
  FROM _fix ORDER BY 1
\gexec

SELECT '=== AFTER: remaining polluted columns (expect 0) ===';
SELECT 'remaining=' || count(*) FROM _fix;
SELECT 'names: ' || coalesce(string_agg(table_name || '.' || column_name, ', '), '(none)') FROM _fix;

-- Behavioral proof: insert a lead_pool row that omits the 8 fixed columns, then ROLLBACK.
SELECT '=== behavioral probe (insert + ROLLBACK, no residue) ===';
BEGIN;
INSERT INTO lead_pool (sub_id, api_key, url, score, created_at, comment_id, kw_type, body,
                       claimed_by, first_claimed_at, url_hash)
  VALUES (-999999, '__probe__', 'https://example.invalid/p', 0, '2026-09-14 00:00:00',
          '', 'tail', '', '', '', '__probe_hash__');
SELECT 'probe: status=[' || status || ']  delivered_at_len=' || length(delivered_at)
    || '  sent_at_len=' || length(sent_at) || '  kw_len=' || length(kw)
    || '  title_len=' || length(title) || '  reason_len=' || length(reason)
    || '  intent_len=' || length(intent) || '  subreddit_len=' || length(subreddit)
  FROM lead_pool WHERE url_hash = '__probe_hash__';
ROLLBACK;

SELECT '=== residue check (expect 0) ===';
SELECT 'probe_rows_left=' || count(*) FROM lead_pool WHERE url_hash = '__probe_hash__';
SELECT 'lead_pool_total=' || count(*) FROM lead_pool;
