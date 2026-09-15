#!/bin/bash
# 2026-09-13 收尾快照 (只读): 服务/内存/负载/语料库/索引/评论刷新节奏
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- 服务"
for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem; do
  printf '%-18s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done
echo "--- 资源 (僵尸清掉后)"
free -m | head -2
cat /proc/loadavg
echo "python 进程数: $(ps -eo cmd | grep -c '[p]ython')  daily_collect 残留: $(ps -eo cmd | grep -c '[d]aily_collect')"
echo "--- 语料库"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
Q "SELECT 'comment_last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT 'comment_new_1h='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '1 hour'"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
echo "--- 索引 (含本批新增)"
Q "SELECT i.relname||' '||pg_size_pretty(pg_relation_size(i.oid))||' valid='||x.indisvalid
   FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid
   WHERE i.relname IN ('idx_post_sub_lower','idx_comment_sub_lower','idx_post_sub_utc')
   ORDER BY 1"
echo "--- 评论锚点刷新 (tick 内接续) 最近打点"
Q "SELECT ts||' '||coalesce(detail,'') FROM run_log WHERE event='comment_refresh'
   ORDER BY id DESC LIMIT 3"
echo "--- post 拉取心跳 (应仍每 ~60-90s)"
Q "SELECT to_char(max(ts::timestamp),'HH24:MI:SS') AS last_pull FROM run_log WHERE event='pull'"
echo "--- cron: vps_collect 是否已停"
crontab -l | grep -c "^# 0 6 .*vps_collect" || true
echo "=== done $(date '+%F %T')"
