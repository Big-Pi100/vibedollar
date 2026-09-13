-- Audit: how widespread is the polluted column default? (read-only; temp table only, auto-dropped)
\pset footer off
CREATE TEMP TABLE _ref_empty (c text DEFAULT '');
SELECT 'reference: a correct empty-string default has column_default=' || quote_literal(column_default)
    || '  length=' || length(column_default)
  FROM information_schema.columns WHERE table_name = '_ref_empty';

SELECT '--- length distribution of all ::text defaults in public ---';
SELECT 'len=' || length(column_default) || '  n=' || count(*)
  FROM information_schema.columns WHERE table_schema='public' AND column_default LIKE '%::text'
  GROUP BY 1 ORDER BY 1;

SELECT '--- columns whose ::text default length DIFFERS from the correct one (polluted suspects) ---';
SELECT table_name || '.' || column_name || '  len=' || length(column_default) || '  ' || quote_literal(column_default)
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text'
    AND length(column_default) <> (SELECT length(column_default) FROM information_schema.columns WHERE table_name='_ref_empty')
  ORDER BY 1;

SELECT '--- SUMMARY: suspects per table ---';
SELECT table_name || ' = ' || count(*)
  FROM information_schema.columns
  WHERE table_schema='public' AND column_default LIKE '%::text'
    AND length(column_default) <> (SELECT length(column_default) FROM information_schema.columns WHERE table_name='_ref_empty')
  GROUP BY table_name ORDER BY table_name;
