#!/bin/bash
# 2026-09-13: post_store 锁队列恢复 (需 owner 批准; 默认 dry-run)
# 用法: bash recover_lock.sh          → 只打印将要终止的 backend
#       bash recover_lock.sh --yes    → 真正终止
# 原理: 终止"客户端进程已消失"的 backend (孤儿) — 它们要么在跑一条永远无法
#       COMMIT 的事务, 要么在等锁且永远不会有人来收结果。活着服务发起的
#       backend **不动** (它们拿到锁后会自然完成)。
export PGPASSWORD=vibedollar_pg_2026
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGOPTIONS="-c statement_timeout=15000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
DO=0; [ "$1" = "--yes" ] && DO=1

echo "=== 终止前: post_store 队列"
Q "SELECT pid, state, coalesce(wait_event_type,'-'), client_port, now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),50)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"

SS=$(ss -tnp 2>/dev/null)
DEAD=""
for p in $(Q "SELECT client_port FROM pg_stat_activity WHERE query ILIKE '%post_store%'
              AND client_port IS NOT NULL AND pid <> pg_backend_pid()" | tr -d ' '); do
  if ! echo "$SS" | grep -q "127.0.0.1:$p .*users:"; then DEAD="$DEAD,$p"; fi
done
DEAD=${DEAD#,}
echo "=== 客户端已消失的端口 (无属主): [$DEAD]"

if [ -z "$DEAD" ]; then echo "=== 无孤儿 backend — 不动作"; else
  echo "=== 将要终止的 backend"
  Q "SELECT pid, client_port, now()-query_start AS dur,
            left(regexp_replace(query,'\s+',' ','g'),50)
     FROM pg_stat_activity
     WHERE client_port IN ($DEAD) AND pid <> pg_backend_pid() ORDER BY query_start"
  if [ $DO -eq 1 ]; then
    echo "=== 执行 pg_terminate_backend"
    Q "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity
       WHERE client_port IN ($DEAD) AND pid <> pg_backend_pid()"
    sleep 5
  else
    echo "=== (dry-run — 加 --yes 才真正终止)"
  fi
fi

echo "=== 终止后: 队列"
Q "SELECT pid, state, coalesce(wait_event_type,'-'), now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),50)
   FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"
echo "=== post_store 读是否恢复 (8s 超时)"
Q "SELECT count(*) AS post_store_rows FROM post_store" && echo "  ✓ 读已恢复" || echo "  ✗ 仍被堵"
echo "=== 服务"
for s in mcp-server v3-backend internal_api ops-server; do
  printf '%-16s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done
echo "=== done $(date '+%F %T')"
