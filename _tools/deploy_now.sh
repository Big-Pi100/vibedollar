#!/bin/bash
# 2026-09-13: 先部署分批清理 (取证查询挪到安静窗口再跑 — 之前卡在重查询上)
set -u
LOG=/tmp/deploy_now.log
exec > >(tee "$LOG") 2>&1
SRC=/tmp/post_store.py
DST=/opt/vibedollar/vibedollar_v2/pipeline/post_store.py
EXPECT=$(cat /tmp/post_store.md5)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=20000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar

echo "=== 0. 杀掉上一轮卡死的部署脚本 + 它那条重查询"
pkill -f deploy_cleanup_fix.sh && echo "已杀 deploy_cleanup_fix.sh" || echo "(无残留脚本)"
Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE query ILIKE 'SELECT ''old_target=%' OR query ILIKE 'SELECT ''new_target=%'"

echo "=== 1. 部署 (md5 双边)"
echo "live_before=$(md5 $DST)  expect=$EXPECT"
BAK=/opt/vibedollar/backup/post_store.py.pre_batchcleanup_$(date +%Y%m%d_%H%M%S)
CP -a "$DST" "$BAK" || { echo BACKUP_FAIL; exit 1; }
echo "backup=$BAK md5=$(md5 $BAK)"
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 $SRC)"; exit 1; }
CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py && echo COMPILE_OK || exit 1
echo "新常量/守卫命中行数: $(grep -c 'CLEANUP_BATCH\|PARTITION BY LOWER(sub)\|pg_try_advisory_lock' vibedollar_v2/pipeline/post_store.py)"

echo "=== 2. 终止单条大 DELETE (改为分批) + 清掉卡住的 CREATE INDEX 等待者"
Q "SELECT 'killing|'||pid||'|'||left(regexp_replace(query,'\s+',' ','g'),60)
   FROM pg_stat_activity WHERE query ILIKE 'DELETE FROM post_store%' AND pid <> pg_backend_pid()"
Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE (query ILIKE 'DELETE FROM post_store%'
          OR query ILIKE 'CREATE INDEX IF NOT EXISTS idx_post_sub_utc%')
     AND pid <> pg_backend_pid()"
echo "--- 卡了 5h+ 的 backfill_sub_catalog 客户端 (旧代码, 一直重发 CREATE INDEX)"
ps -o pid,etime,cmd -p 3517663 2>/dev/null | tail -n +2
kill 3517663 2>/dev/null && echo "已 kill 3517663" || echo "(已不在)"

echo "=== 3. 重启 v3-backend 加载分批版 (run_daily 会重跑清理 — 这次是分批的)"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 15
echo "v3-backend: $(systemctl is-active v3-backend)"

echo "=== 4. 20s 后状态"
sleep 20
Q "SELECT pid, state, coalesce(wait_event_type,'-'), now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),60)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn_60s='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
ps -eo pid,etime,cmd | grep -E 'v3_scheduler|mcp_server' | grep -v grep
echo "=== done $(date '+%F %T')"
