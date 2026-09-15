#!/bin/bash
# 2026-09-13: 用新代码补做今日被中断的例行清理 (分批 + NOT EXISTS) 并复核
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=5000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== 杀掉对照用的旧形态查询 (已证明 >10 分钟未完)"
Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE query ILIKE 'SELECT count(*) AS old_form_to_delete%' AND pid <> pg_backend_pid()"

echo "=== 手动执行今日例行清理 (新代码)"
cd /opt/vibedollar
timeout 900 ./venv/bin/python -c "
import time
from vibedollar_v2.pipeline import post_store
t = time.time(); n = post_store.cleanup_expired()
print('cleanup_expired -> 删除 %d 行 / %.1fs' % (n, time.time() - t))
t = time.time(); m = post_store.cleanup_comments(90)
print('cleanup_comments -> 删除 %d 行 / %.1fs' % (m, time.time() - t))
"

echo "=== 复核"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT relname||' live='||n_live_tup||' dead='||n_dead_tup
        ||' last_analyze='||coalesce(to_char(last_analyze,'HH24:MI'),'-')
        ||' last_autoanlz='||coalesce(to_char(last_autoanalyze,'HH24:MI'),'-')
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn_30s='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '30 second'"
Q "SELECT 'tsv_null='||count(*) FROM post_store WHERE tsv IS NULL"
Q "SELECT 'comment_matched='||count(*) FROM comment_store WHERE coalesce(matched_at,'')<>''"
echo "=== done $(date '+%F %T')"
