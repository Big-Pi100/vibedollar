#!/bin/bash
# 启动 C2→P1→P2 接力看守 (幂等)
# 注意: 不能只用 `pgrep -f 脚本名` 判存在 —— 任何命令行里**提到**该名字的 shell
# 都会被匹配到 (实测: ssh 命令行/调用者自身 → 假阳性导致看守没启动)。
# 这里只认"以该脚本为唯一参数启动的 bash"。
set -u
RUNNING=""
for p in $(pgrep -f '_pool_phase_supervisor.sh' 2>/dev/null); do
  [ "$p" = "$$" ] && continue
  [ "$p" = "$PPID" ] && continue
  _args=$(ps -o args= -p "$p" 2>/dev/null || true)
  case "$_args" in
    "bash /opt/vibedollar/_pool_phase_supervisor.sh") RUNNING="$p" ;;
  esac
done
if [ -n "$RUNNING" ]; then
  echo "already running: $RUNNING"
else
  setsid nohup bash /opt/vibedollar/_pool_phase_supervisor.sh < /dev/null > /dev/null 2>&1 &
  echo "launched pid $!"
  sleep 5
fi
echo "--- C2 看守/回填 ---"
pgrep -af 'backfill_sub_catalog|_c2_supervisor' | head -3
echo "--- 接力日志 ---"
tail -4 /opt/vibedollar/_pool_phase.log 2>/dev/null || echo "(暂无)"
echo "--- C2 进度 ---"
sudo -u postgres psql -d vibedollar -tAc "SELECT 'fetched='||count(1) FILTER (WHERE fetched=1)||'/'||count(1)||' 剩余='||count(1) FILTER (WHERE COALESCE(fetched,0)=0) FROM sub_catalog"
