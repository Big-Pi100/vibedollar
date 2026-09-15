#!/bin/bash
# 2026-09-13: (a) tick 评论刷新是否到点执行 (b) 接力看守是否卡在等 C2 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"

echo "--- (a) tick: comment_refresh 打点 (event=comment_refresh)"
Q "SELECT id||' '||ts||' ok='||ok||' '||coalesce(detail,'') FROM run_log
   WHERE event='comment_refresh' ORDER BY id DESC LIMIT 6"
echo "--- tick: 最近 pull 打点 + 间隔 (post 侧是否照常)"
Q "SELECT id||' '||ts||' '||coalesce(detail,'') FROM run_log
   WHERE event='pull' ORDER BY id DESC LIMIT 3"
Q "SELECT string_agg(d::text,' ') FROM (
     SELECT round(extract(epoch from (ts::timestamp - lag(ts::timestamp)
            OVER (ORDER BY id)))) AS d FROM run_log WHERE event='pull'
     ORDER BY id DESC LIMIT 10) t"
echo "--- v3-backend 运行时长 (tick 计数起点)"
ps -eo pid,etime,cmd | grep v3_scheduler | grep -v grep

echo
echo "--- (b) 接力看守: 还卡在等 C2 吗"
ps -eo pid,etime,cmd | grep -E 'pool_phase_supervisor|backfill_sub_catalog|shallow_pool_sweep' | grep -v grep
echo "--- sub_catalog 未回填 (fetched=0) 数量 = 看守等的条件"
Q "SELECT 'fetched0='||count(*) FROM sub_catalog WHERE COALESCE(fetched,0)=0"
Q "SELECT 'sub_catalog_total='||count(*) FROM sub_catalog"
echo "--- 看守日志尾部"
tail -8 /opt/vibedollar/_pool_phase.log 2>/dev/null || echo "(无日志)"

echo
echo "--- 数据面"
Q "SELECT 'comment_rows='||count(*) FROM comment_store"
Q "SELECT 'comment_last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT 'comment_subs='||count(DISTINCT lower(sub)) FROM comment_store"
Q "SELECT 'post_new_today='||count(*) FROM post_store WHERE fetched_at LIKE to_char(now(),'YYYY-MM-DD')||'%'"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
echo "--- 后台 60-sub 补跑"
ps -eo pid,etime,cmd | grep refresh-comments | grep -v grep | head -1
