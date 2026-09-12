#!/bin/bash
# 安装并启用 pool-phase systemd 服务 (C2→C6→C2'→P1→P2 无人值守接力, 开机自启 + 挂了自动拉起)
#   1) 停掉旧的 nohup 看守 (避免两份)
#   2) 装 unit → daemon-reload → enable --now
#   3) 核验: 服务 active + 日志进入阶段1
set -uo pipefail

echo "=== 1) 停掉旧 nohup 看守 (只杀 args 恰好等于看守脚本的进程) ==="
for p in $(pgrep -f '_pool_phase_supervisor.sh' 2>/dev/null); do
  a=$(ps -o args= -p "$p" 2>/dev/null || true)
  case "$a" in
    "bash /opt/vibedollar/_pool_phase_supervisor.sh")
      echo "  kill nohup 看守 pid $p"; kill "$p" 2>/dev/null || true ;;
  esac
done
sleep 2

echo "=== 2) 安装 unit ==="
sudo install -m 644 /tmp/pool-phase.service /etc/systemd/system/pool-phase.service
sudo systemctl daemon-reload
sudo systemctl enable pool-phase.service 2>&1 | tail -2
sudo systemctl restart pool-phase.service
sleep 8

echo "=== 3) 核验 ==="
echo -n "is-active: "; systemctl is-active pool-phase.service
echo -n "is-enabled: "; systemctl is-enabled pool-phase.service
systemctl show pool-phase.service -p Restart -p RestartUSec -p MainPID --value | tr '\n' ' '; echo
echo "--- 服务最近日志 ---"
sudo journalctl -u pool-phase --since '3 minutes ago' --no-pager | tail -6
echo "--- 接力日志 ---"
tail -3 /opt/vibedollar/_pool_phase.log
echo "--- C2 进度 ---"
sudo -u postgres psql -d vibedollar -tAc \
  "SELECT 'fetched='||count(1) FILTER (WHERE fetched=1)||'/'||count(1)||' 剩余='||count(1) FILTER (WHERE COALESCE(fetched,0)=0) FROM sub_catalog"
