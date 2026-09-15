#!/bin/bash
# 2026-09-13 处置 ①: LOWER(sub) 函数索引 (消除 account_daily_ingest 的 919ms 全表扫)
# CONCURRENTLY — 不阻塞读写; 失败会留 INVALID 索引 → 必须查 indisvalid
set -u
LOG=/tmp/add_lower_index.log
exec > >(tee "$LOG") 2>&1
export PGPASSWORD=vibedollar_pg_2026
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -c \
  "SET statement_timeout='30min'" >/dev/null 2>&1
Q() { psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tA -F'|' -c "$1"; }
PSQL="psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}""

echo "=== 现在 $(date '+%F %T')"
echo "--- 磁盘可用"; df -h /opt | tail -1
echo "--- 建索引前: 目标查询代价 (app 中的真实形态)"
$PSQL -c "\timing on" -c "EXPLAIN (ANALYZE, COSTS off)
SELECT COUNT(*) FROM post_store WHERE LOWER(sub)='saas' AND fetched_at LIKE '2026-09-13%'" 2>&1 | grep -E "Seq Scan|Index|Execution Time"

echo
echo "########## 建 post_store 函数索引 (CONCURRENTLY, 大表 ~2-3 分钟) ##########"
$PSQL -v ON_ERROR_STOP=1 -c \
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_post_sub_lower ON post_store (lower(sub), fetched_at)" \
  2>&1 | tail -3
echo "--- comment_store 函数索引 (小表, 秒级)"
$PSQL -v ON_ERROR_STOP=1 -c \
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_comment_sub_lower ON comment_store (lower(sub), fetched_at)" \
  2>&1 | tail -3

echo
echo "########## 校验: validity + 大小 (INVALID 必须重建) ##########"
Q "SELECT c.relname||' | '||i.relname||' | indisvalid='||x.indisvalid||' indisready='||x.indisready
        ||' | '||pg_size_pretty(pg_relation_size(i.oid))
   FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_class c ON c.oid=x.indrelid
   WHERE i.relname IN ('idx_post_sub_lower','idx_comment_sub_lower')"

echo
echo "########## 建索引后: 同一查询代价 (期望 Index Scan / Index Only Scan, ms 级) ##########"
$PSQL -c "\timing on" -c "EXPLAIN (ANALYZE, COSTS off)
SELECT COUNT(*) FROM post_store WHERE LOWER(sub)='saas' AND fetched_at LIKE '2026-09-13%'" 2>&1 | grep -E "Seq Scan|Index|Execution Time"
echo "--- 锚点刷新形态 (comment_store GROUP BY lower(sub))"
$PSQL -c "\timing on" -c "EXPLAIN (ANALYZE, COSTS off)
SELECT lower(sub), MAX(fetched_at) FROM comment_store
WHERE lower(sub) IN (SELECT lower(sub) FROM sub_reserve) GROUP BY 1" 2>&1 | grep -E "Seq Scan|Index|Execution Time"

echo
echo "########## 收尾健康 ##########"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
df -h /opt | tail -1
echo "=== done $(date '+%F %T')"
