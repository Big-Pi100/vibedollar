#!/bin/bash
# 2026-09-13 部署 run_log 日清 (①) + 立即执行一次 + post_store 全表 VACUUM (③)
set -u
LOG=/tmp/deploy_runlog_vacuum.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## ① 部署 v3_scheduler.py (run_log 日清) ##########"
DST=/opt/vibedollar/vibedollar_v2/v3_scheduler.py
EXPECT=$(cat /tmp/v3_scheduler.py.md5)
echo "live_before=$(md5 $DST)  expect=$EXPECT"
CP -a "$DST" "/opt/vibedollar/backup/v3_scheduler.py.pre_runlog_$TS"
[ "$(md5 /tmp/v3_scheduler.py)" = "$EXPECT" ] || { echo SRC_MISMATCH; exit 1; }
CP /tmp/v3_scheduler.py "$DST" && echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/v3_scheduler.py && echo COMPILE_OK || exit 1
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 12
echo "v3-backend=$(systemctl is-active v3-backend)"

echo
echo "########## ①b 立即执行一次日清 (验证代码路径 + 立竿见影) ##########"
echo "--- 清理前"
Q "SELECT 'run_log rows='||count(*)||' size='||pg_size_pretty(pg_total_relation_size('run_log')) FROM run_log"
Q "SELECT '最老='||min(ts) FROM run_log"
timeout 300 ./venv/bin/python -c "
import sys; sys.path.insert(0,'/opt/vibedollar')
from vibedollar_v2.v3_scheduler import prune_run_log
print('prune_run_log -> 删除', prune_run_log(), '行 (保留 30 天)')
" 2>&1 | tail -3
echo "--- 清理后"
Q "SELECT 'run_log rows='||count(*)||' size='||pg_size_pretty(pg_total_relation_size('run_log')) FROM run_log"
Q "SELECT '最老='||min(ts) FROM run_log"
Q "SELECT '保留行数(近30天)='||count(*) FROM run_log WHERE ts >= to_char(now()-interval '30 day','YYYY-MM-DD HH24:MI:SS')"

echo
echo "########## ③ post_store 全表 VACUUM (ANALYZE) ##########"
echo "--- vacuum 前"
Q "SELECT relname||' size='||pg_size_pretty(pg_total_relation_size(relid))
        ||' live='||n_live_tup||' dead='||n_dead_tup
        ||' last_vac='||coalesce(to_char(greatest(last_vacuum,last_autovacuum),'MM-DD HH24:MI'),'-')
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
# VACUUM 不能在事务里 → 用 psql 直连 (autocommit) + nohup 后台 (不挡我的 ssh)
nohup timeout 1800 psql "$DSN" -c "VACUUM (ANALYZE) post_store" -c "VACUUM (ANALYZE) comment_store" \
  > /tmp/vacuum_$(date +%H%M%S).log 2>&1 &
echo "VACUUM 已在后台启动 (pid $!) — 不阻塞读写 (ShareUpdateExclusive)"
sleep 90
echo "--- 90s 后状态"
Q "SELECT relname||' size='||pg_size_pretty(pg_total_relation_size(relid))
        ||' live='||n_live_tup||' dead='||n_dead_tup
        ||' last_vac='||coalesce(to_char(greatest(last_vacuum,last_autovacuum),'MM-DD HH24:MI'),'-')
        ||' last_anlz='||coalesce(to_char(greatest(last_analyze,last_autoanalyze),'MM-DD HH24:MI'),'-')
   FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store')"
echo "--- 有无 VACUUM 进程仍在跑"
ps -eo pid,etime,cmd | grep -E "VACUUM|vacuum" | grep -v grep | head -3 || echo "(已结束)"
echo "--- 健康"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'post_store='||count(*) FROM post_store"
echo "=== done $(date '+%F %T')"
