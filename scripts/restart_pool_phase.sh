#!/bin/bash
# 重启接力看守 (换成含 C6 阶段的版本)。只杀 args 恰好等于看守脚本的进程 ——
# 避免 pgrep -f 匹配到命令行里提到该名字的 shell (实测踩过)。
set -u
for p in $(pgrep -f '_pool_phase_supervisor.sh' 2>/dev/null); do
  _a=$(ps -o args= -p "$p" 2>/dev/null || true)
  case "$_a" in
    "bash /opt/vibedollar/_pool_phase_supervisor.sh")
      echo "kill 旧看守 pid $p"; kill "$p" 2>/dev/null || true ;;
  esac
done
sleep 2
bash /opt/vibedollar/_start_pool_phase.sh
echo "--- 接力日志 (应显示新阶段序列 C2 → C6 → C2' → P1 → P2) ---"
tail -5 /opt/vibedollar/_pool_phase.log
echo "--- C2 进度 ---"
sudo -u postgres psql -d vibedollar -tAc "SELECT 'fetched='||count(1) FILTER (WHERE fetched=1)||'/'||count(1)||' 剩余='||count(1) FILTER (WHERE COALESCE(fetched,0)=0) FROM sub_catalog"
