-- STEP 2 PLAN (read-only): for every column whose default we just fixed, count how many
-- rows currently hold exactly "the intended default wrapped in one extra pair of quotes".
-- Predicate is EXACT: col = chr(39) || intended_value || chr(39)   (for intended '' this is '').
\pset footer off
CREATE TEMP VIEW _suspect AS
SELECT table_name, column_name, column_default,
       replace(
         substring(
           substring(column_default from 1 for length(column_default) - 6)
           from 2 for length(column_default) - 8),
         chr(39)||chr(39), chr(39)) AS actual_value
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text';

-- The intended value is the ACTUAL value after the fix (the polluted form is gone now).
CREATE TEMP VIEW _fixed AS
SELECT table_name, column_name, actual_value
  FROM _suspect
  WHERE NOT (length(actual_value) >= 2
             AND left(actual_value,1) = chr(39) AND right(actual_value,1) = chr(39));

SELECT '=== (A) cleanup plan: rows matching "wrapped default" ===';
SELECT 'SELECT ' || quote_literal(table_name || '.' || column_name)
     || ' || ''  rows='' || count(*) FROM ' || quote_ident(table_name)
     || ' WHERE ' || quote_ident(column_name) || ' = chr(39) || ' || quote_literal(column_name_default_placeholder) || ' || chr(39);'
  FROM (SELECT table_name, column_name, actual_value AS column_name_default_placeholder FROM _fixed) x
  ORDER BY 1
\gexec

SELECT '=== (B) sanity: post_store/comment_store content columns must show 0 (real quotes, not pollution) ===';
SELECT 'post_store.title=' || count(*) FROM post_store WHERE title = chr(39)||chr(39);
SELECT 'post_store.body=' || count(*) FROM post_store WHERE body = chr(39)||chr(39);
SELECT 'comment_store.body=' || count(*) FROM comment_store WHERE body = chr(39)||chr(39);
SELECT 'comment_store.author=' || count(*) FROM comment_store WHERE author = chr(39)||chr(39);
