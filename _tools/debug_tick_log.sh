#!/bin/bash
# 2026-09-13: 排查 tick 评论步的打点去哪了 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
echo "=== 现在 $(date '+%F %T')"
echo "--- run_log 里的 event 种类 + 最近时间"
Q "SELECT event||' n='||count(*)||' 最近='||to_char(max(ts::timestamp),'HH24:MI:SS')
   FROM run_log WHERE ts::timestamp > now() - interval '2 hour' GROUP BY event ORDER BY 2 DESC LIMIT 12"
echo "--- 最近 25 分钟全部打点 (不分 event)"
Q "SELECT id||' '||ts||' '||event||' ok='||ok||' '||coalesce(product,'')||' '||coalesce(detail,'')
   FROM run_log WHERE ts::timestamp > now() - interval '25 min' ORDER BY id DESC LIMIT 12"
echo "--- 近期失败打点 (ok=0)"
Q "SELECT id||' '||ts||' '||event||' '||coalesce(detail,'')||' err='||coalesce(err,'')
   FROM run_log WHERE ok=0 ORDER BY id DESC LIMIT 6"
echo "--- v3-backend 日志 (journal, 近 10 分钟)"
journalctl -u v3-backend --since "10 min ago" --no-pager | tail -15
echo "--- tick 计数: 进程已运行时长 vs pull 打点数 (近 22 分钟)"
ps -eo pid,etime,cmd | grep v3_scheduler | grep -v grep
Q "SELECT 'pull_ticks_22min='||count(*) FROM run_log WHERE event='pull'
   AND ts::timestamp > now() - interval '22 min'"
echo "--- comment_store"
Q "SELECT 'rows='||count(*) FROM comment_store"
Q "SELECT 'last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT '近5分钟新增='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '5 min'"
Q "SELECT '近5分钟涉及的sub='||count(DISTINCT lower(sub)) FROM comment_store
   WHERE fetched_at::timestamp > now() - interval '5 min'"
