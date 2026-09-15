#!/bin/bash
# 2026-09-13: post_store 锁队列事故探针 (只读)
# 上一版挂死 → 因为连 count(*) 都被 ACCESS EXCLUSIVE 等待队列堵住。
# 本版: 只查共享内存视图 (pg_stat_activity/pg_locks/pg_stat_user_tables) +
#       PGOPTIONS 兜底 statement_timeout, 绝不阻塞。
export PGPASSWORD=vibedollar_pg_2026
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGOPTIONS="-c statement_timeout=8000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== ① post_store 相关 backend (pid|state|时长|等待|app|持锁/被谁堵|query)"
Q "SELECT pid, state, now()-query_start AS dur, coalesce(wait_event_type,'-') AS wait,
          coalesce(application_name,'-') AS app, pg_blocking_pids(pid)::text AS blocked_by,
          left(regexp_replace(query,'\s+',' ','g'), 70) AS q
   FROM pg_stat_activity
   WHERE (query ILIKE '%post_store%' OR pid IN (
            SELECT unnest(pg_blocking_pids(pid)) FROM pg_stat_activity WHERE pid <> pg_backend_pid()))
     AND pid <> pg_backend_pid()
   ORDER BY query_start"

echo "=== ② DELETE 归属 (谁在跑 cleanup)"
Q "SELECT pid, coalesce(application_name,'-'), coalesce(client_addr::text,'-'),
          backend_start, xact_start, now()-query_start AS dur
   FROM pg_stat_activity WHERE query ILIKE '%DELETE FROM post_store%'"

echo "=== ③ post_store 锁全景 (mode|granted|计数) — 未授予的排队者 = 堵塞源"
Q "SELECT l.mode, l.granted, count(*)
   FROM pg_locks l JOIN pg_class c ON c.oid=l.relation
   WHERE c.relname IN ('post_store','comment_store') GROUP BY 1,2 ORDER BY 2,1"

echo "=== ③b 锁等待链 (被堵者 → 堵它的 pid)"
Q "SELECT a.pid, a.state, now()-a.query_start AS dur,
          pg_blocking_pids(a.pid)::text AS blocked_by,
          left(regexp_replace(a.query,'\s+',' ','g'),60)
   FROM pg_stat_activity a
   WHERE a.wait_event_type='Lock' AND a.pid <> pg_backend_pid() ORDER BY a.query_start"

echo "=== ③c 读是否被堵 (statement_timeout=8s — 超时即证据)"
Q "SELECT count(*) AS post_store_rows FROM post_store" || echo "  ^若报 statement timeout = post_store 读已被队列堵死"
Q "SELECT count(*) AS comment_store_rows FROM comment_store"

echo "=== ③d DELETE 推进情况 (pg_stat_user_tables 是共享内存, 不拿表锁)"
Q "SELECT n_tup_del, n_live_tup, n_dead_tup FROM pg_stat_user_tables WHERE relname='post_store'"
sleep 15
Q "SELECT n_tup_del, n_live_tup, n_dead_tup FROM pg_stat_user_tables WHERE relname='post_store'"

echo "=== ④ 服务状态"
for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem; do
  printf '%-18s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done
echo "--- 进程 (etime=运行时长)"
ps -eo pid,etime,cmd | grep -E 'v3_scheduler|mcp_server|internal_api' | grep -v grep

echo "=== ⑤ 修复前提: 索引/列是否都已存在 (存在 → 新代码零 DDL)"
Q "SELECT indexname FROM pg_indexes WHERE indexname IN
   ('idx_post_sub_utc','idx_post_tsv_gin','idx_comment_post_id','idx_comment_tsv_gin','idx_comment_store_sub') ORDER BY 1"
Q "SELECT table_name||'.'||column_name FROM information_schema.columns
   WHERE (table_name='post_store' AND column_name IN ('pid','tsv'))
      OR (table_name='comment_store' AND column_name IN ('tsv')) ORDER BY 1"
echo "=== done $(date '+%F %T')"
