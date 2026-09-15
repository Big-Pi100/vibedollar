#!/bin/bash
# 2026-09-13: 快速查 deploy_cleanup_fix.sh 执行到哪一步 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=20000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- live post_store.py md5 (期望 87a8c01ff992e598f15d2f21e5f1be86 = 分批版)"
md5sum /opt/vibedollar/vibedollar_v2/pipeline/post_store.py
echo "--- 最新备份"
ls -t /opt/vibedollar/backup/post_store.py.* 2>/dev/null | head -3
echo "--- 新常量是否已在线上文件"
grep -c "CLEANUP_BATCH\|PARTITION BY LOWER(sub)\|pg_try_advisory_lock" /opt/vibedollar/vibedollar_v2/pipeline/post_store.py
echo "--- post_store 活动"
Q "SELECT pid, state, coalesce(wait_event_type,'-'), now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),58)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"
echo "--- 长事务 (>60s)"
Q "SELECT pid, now()-xact_start AS dur, left(regexp_replace(query,'\s+',' ','g'),48)
   FROM pg_stat_activity WHERE xact_start IS NOT NULL
   AND now()-xact_start > interval '60 second' ORDER BY xact_start"
echo "--- 服务 / 进程"
systemctl is-active mcp-server v3-backend internal_api ops-server
ps -eo pid,etime,cmd | grep -E 'v3_scheduler|mcp_server|backfill_sub_catalog' | grep -v grep
echo "--- 行数 / 锁等待"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
echo "--- v3-backend 清理日志"
journalctl -u v3-backend -n 60 --no-pager | grep -E "cleanup|清理|daily" | tail -10
