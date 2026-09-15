#!/bin/bash
# 2026-09-13 排查证据 (只读): ① LOWER(sub) 查询代价 ② work_mem 影响 ③ 内存/负载 ④ 僵尸进程
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=300000 -c lock_timeout=3000"
echo "=== 现在 $(date '+%F %T')"

echo
echo "########## ① LOWER(sub) 查询代价 (sub_pull.account_daily_ingest 的真实形态) ##########"
psql "$DSN" -c "\timing on" -c "
EXPLAIN (ANALYZE, BUFFERS, COSTS off)
SELECT COUNT(*) FROM post_store WHERE LOWER(sub)='saas' AND fetched_at LIKE '2026-09-13%'" 2>&1 | tail -12
echo "--- comment_store 锚点刷新形态 (207 sub IN 聚合)"
psql "$DSN" -c "\timing on" -c "
EXPLAIN (ANALYZE, COSTS off)
SELECT lower(sub), MAX(fetched_at) FROM comment_store
WHERE lower(sub) IN (SELECT lower(sub) FROM sub_reserve) GROUP BY 1" 2>&1 | tail -8
echo "--- 现有索引"
psql "$DSN" -tA -c "SELECT indexname||' '||indexdef FROM pg_indexes
   WHERE tablename IN ('post_store','comment_store') ORDER BY 1"

echo
echo "########## ② work_mem 对清理物化的影响 (同一 SQL: 默认 4MB vs 64MB) ##########"
CUT=$(( $(date +%s) - 7*86400 ))
SQL="SELECT count(*) FROM post_store p
WHERE p.created_utc < $CUT
  AND LOWER(p.sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
  AND NOT EXISTS (SELECT 1 FROM (
        SELECT post_id, row_number() OVER (PARTITION BY LOWER(sub) ORDER BY created_utc DESC) rn
        FROM post_store WHERE LOWER(sub) NOT IN (SELECT LOWER(sub) FROM sub_reserve WHERE tier='deep')
      ) t WHERE t.post_id = p.post_id AND t.rn <= 3000)
  AND NOT EXISTS (SELECT 1 FROM delivered_log d
        WHERE d.post_id = p.post_id AND COALESCE(d.post_id,'') <> '')"
echo "--- 默认 work_mem=$(psql "$DSN" -tAc 'SHOW work_mem')"
psql "$DSN" -c "\timing on" -c "$SQL" 2>&1 | tail -4
echo "--- work_mem=64MB"
psql "$DSN" -c "\timing on" -c "SET work_mem='64MB'" -c "$SQL" 2>&1 | tail -4
echo "--- 库累计临时文件"
psql "$DSN" -tA -c "SELECT 'temp_bytes='||temp_bytes||' temp_files='||temp_files
   FROM pg_stat_database WHERE datname='vibedollar'"

echo
echo "########## ③ 机器资源 ##########"
free -m | head -3
echo "nproc=$(nproc)  load=$(cat /proc/loadavg)"
psql "$DSN" -tA -c "SELECT name||'='||setting||coalesce(' '||unit,'') FROM pg_settings
   WHERE name IN ('work_mem','shared_buffers','max_connections','effective_cache_size')"

echo
echo "########## ④ 僵尸 daily_collect.py 排查 ##########"
echo "--- 数量 / 最早最晚"
ps -eo pid,lstart,cmd | grep daily_collect | grep -v grep | wc -l
ps -eo pid,etime,cmd | grep daily_collect | grep -v grep | head -2
ps -eo pid,etime,cmd | grep daily_collect | grep -v grep | tail -1
echo "--- 取一个最老的看状态/FD/内存/阻塞点"
P=$(ps -eo pid,etime,cmd | grep daily_collect | grep -v grep | head -1 | awk '{print $1}')
echo "pid=$P"
grep -E '^(State|VmRSS|Threads|FDSize)' /proc/$P/status 2>/dev/null
echo "open_fds=$(ls /proc/$P/fd 2>/dev/null | wc -l)"
echo "wchan=$(cat /proc/$P/wchan 2>/dev/null)"
echo "cmdline=$(tr '\0' ' ' < /proc/$P/cmdline 2>/dev/null)"
echo "--- 它有没有占 PG 连接"
ss -tnp 2>/dev/null | grep -c "pid=$P"
echo "--- 全部 python 进程数 / PG 连接数"
ps -eo cmd | grep -c '[p]ython'
psql "$DSN" -tA -c "SELECT 'pg_conns='||count(*) FROM pg_stat_activity"
echo "--- 谁启动的 (父进程/启动脚本)"
grep -n "daily_collect" /opt/vibedollar/scripts/vps_collect.sh 2>/dev/null || echo "(vps_collect.sh 未提及)"
echo "--- daily_collect.py 里有没有死循环/阻塞读取"
grep -nE "while True|sleep\(|input\(|read\(\)|\.join\(\)" /opt/vibedollar/pipeline/daily_collect.py 2>/dev/null | head -12
echo "=== done $(date '+%F %T')"
