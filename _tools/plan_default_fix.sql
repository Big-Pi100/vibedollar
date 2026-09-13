-- STEP 1 PLAN (read-only): derive the correct default for every polluted column,
-- print a human-readable plan AND ready-to-run ALTER statements.
-- Derivation: column_default is the SQL literal text minus '::text'.
--   strip outer quotes -> un-double internal quotes -> that is the ACTUAL value.
--   if that value is itself wrapped in quotes, the intended value is one layer in.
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

CREATE TEMP VIEW _fix AS
SELECT table_name, column_name, column_default,
       actual_value,
       substring(actual_value from 2 for length(actual_value) - 2) AS new_value
  FROM _suspect
  WHERE length(actual_value) >= 2
    AND left(actual_value,1) = chr(39) AND right(actual_value,1) = chr(39);

SELECT '=== (A) PLAN: ' || count(*) || ' columns in ' || count(DISTINCT table_name) || ' tables ===' FROM _fix;

SELECT 'PLAN  ' || table_name || '.' || column_name
     || '   actual_value=' || quote_literal(actual_value)
     || '  ->  new_default=' || quote_literal(new_value)
  FROM _fix ORDER BY 1;

SELECT '=== (B) ready-to-run ALTER statements ===';
SELECT 'ALTER TABLE ' || table_name || ' ALTER COLUMN ' || column_name
     || ' SET DEFAULT ' || quote_literal(new_value) || ';'
  FROM _fix ORDER BY 1;

SELECT '=== (C) per-table summary ===';
SELECT table_name || ' = ' || count(*) FROM _fix GROUP BY table_name ORDER BY table_name;
