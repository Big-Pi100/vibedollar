#!/bin/bash
# 2026-09-13: tick 评论刷新节奏验证 + run_log/健康 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- run_log 列名"
Q "SELECT string_agg(column_name, ',' ORDER BY ordinal_position)
   FROM information_schema.columns WHERE table_name='run_log'"
echo "--- run_log 最近 pull 打点 (应 ~60s 一条无空档)"
Q "SELECT id||' '||ts||' ok='||ok||' '||coalesce(detail,'') FROM run_log
   WHERE event='pull' ORDER BY id DESC LIMIT 5"
echo "--- run_log 最近 comment_refresh 打点"
Q "SELECT id||' '||ts||' ok='||ok||' '||coalesce(detail,'') FROM run_log
   WHERE event='comment_refresh' ORDER BY id DESC LIMIT 5"
echo "--- pull 打点间隔 (最近 8 条的时间差, 秒)"
Q "SELECT string_agg(d::text, ' ') FROM (
     SELECT round(extract(epoch from (ts::timestamp - lag(ts::timestamp)
            OVER (ORDER BY id)))) AS d
     FROM run_log WHERE event='pull' ORDER BY id DESC LIMIT 8) t"
echo "--- v3-backend 已运行时长 / 重启时刻"
ps -eo pid,etime,cmd | grep v3_scheduler | grep -v grep
echo "--- comment_store"
Q "SELECT 'rows='||count(*) FROM comment_store"
Q "SELECT 'last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT '近30分钟新增='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '30 min'"
echo "--- 后台 60-sub 补跑"
ps -eo pid,etime,cmd | grep refresh-comments | grep -v grep | head -1
echo "--- 健康"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'long_txn='||count(*) FROM pg_stat_activity
   WHERE xact_start IS NOT NULL AND now()-xact_start > interval '60 second'"
echo "--- 今日 post 拉取量 (帖子侧未受影响)"
Q "SELECT 'post_new_today='||count(*) FROM post_store WHERE fetched_at LIKE to_char(now(),'YYYY-MM-DD')||'%'"
