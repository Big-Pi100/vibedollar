#!/bin/bash
# 2026-09-13: 为什么物化这么慢 — 计划形态 + 内存参数 + 落盘临时量 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- 物化还在跑吗 (elapsed)"
Q "SELECT pid, now()-query_start AS dur FROM pg_stat_activity
   WHERE query ILIKE 'INSERT INTO _expired_ids%' AND pid <> pg_backend_pid()"
echo "--- 关键参数"
Q "SELECT name||'='||setting||coalesce(' '||unit,'') FROM pg_settings
   WHERE name IN ('work_mem','shared_buffers','effective_cache_size','max_parallel_workers_per_gather',
                  'maintenance_work_mem','autovacuum_analyze_scale_factor','autovacuum_vacuum_scale_factor',
                  'default_statistics_target')"
echo "--- 库级累计临时文件 (排序落盘证据)"
Q "SELECT 'temp_bytes='||temp_bytes||'  temp_files='||temp_files FROM pg_stat_database WHERE datname='vibedollar'"
echo "--- 表大小 / 统计新鲜度 (autoanalyze 是否跑过)"
Q "SELECT relname, n_live_tup, n_mod_since_analyze,
          coalesce(to_char(last_autoanalyze,'MM-DD HH24:MI'),'-') AS last_autoanalyze,
          coalesce(to_char(last_analyze,'MM-DD HH24:MI'),'-') AS last_analyze
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
echo "--- EXPLAIN (不执行) 非 deep 物化 SELECT 的计划形态"
psql "$DSN" -c "EXPLAIN (COSTS true, VERBOSE false)
SELECT post_id FROM post_store
WHERE created_utc < extract(epoch from now()) - 7*86400
  AND LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND post_id NOT IN (SELECT post_id FROM (
        SELECT post_id, row_number() OVER (PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn
        FROM post_store WHERE LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
      ) t WHERE t.rn <= 3000)
  AND post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')" 2>&1 | head -40
echo "=== done $(date '+%F %T')"
