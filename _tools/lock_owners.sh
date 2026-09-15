#!/bin/bash
# 2026-09-13: 定位 post_store 锁队列里每个 backend 的**客户端进程** (只读)
# 用途: 决定哪些服务能安全重启 (跑 DELETE 的那个进程绝不能重启 — 4.5h 进度会回滚)
export PGPASSWORD=vibedollar_pg_2026
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGOPTIONS="-c statement_timeout=8000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }

echo "=== ① 队列成员 + 客户端端口"
Q "SELECT pid, state, coalesce(wait_event_type,'-') AS wait, client_port,
          backend_start, now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),55) AS q
   FROM pg_stat_activity
   WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid()
   ORDER BY query_start"

echo "=== ② 端口 → 进程 (ss)"
PORTS=$(Q "SELECT client_port FROM pg_stat_activity WHERE query ILIKE '%post_store%'
             AND client_port IS NOT NULL AND pid <> pg_backend_pid()" | paste -sd, -)
echo "ports: $PORTS"
SS=$(ss -tnp 2>/dev/null || sudo -n ss -tnp 2>/dev/null)
for p in $(echo "$PORTS" | tr ',' ' '); do
  echo "--- client_port $p"
  echo "$SS" | grep -E "[:.]$p\b" || echo "    (ss 无该端口 — 可能需 root)"
done
echo "=== ②b 所有连到 postgres 的 python 进程"
echo "$SS" | grep -E ':5432' | grep -oE 'pid=[0-9]+' | sort -u | tr '\n' ' '
echo

echo "=== ③ 服务主进程"
for s in mcp-server v3-backend internal_api ops-server pool-phase vibedollar-creem cloudflared; do
  printf '%-18s %-10s ' "$s" "$(systemctl is-active $s 2>&1)"
  systemctl show -p MainPID --value $s 2>/dev/null
done

echo "=== ④ 所有 python 进程 (etime=运行时长, 找 06:39 左右起的长命进程)"
ps -eo pid,ppid,lstart,etime,cmd | grep -E 'python' | grep -v grep

echo "=== ⑤ cron (cleanup_expired 是不是定时任务)"
crontab -l 2>&1 | grep -vE '^\s*#' | grep -vE '^\s*$' | head -30
echo "--- root cron"
sudo -n crontab -l 2>&1 | grep -vE '^\s*#' | grep -vE '^\s*$' | head -30
echo "--- systemd timers"
systemctl list-timers --all --no-pager 2>/dev/null | head -12

echo "=== ⑥ cleanup_expired 调用点 (谁触发)"
grep -rn "cleanup_expired" /opt/vibedollar --include=*.py 2>/dev/null | grep -vE '\.pyc' | head -20
echo "=== done $(date '+%F %T')"
