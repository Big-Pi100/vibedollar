#!/bin/bash
# 启动接力看守 (pool-phase)。
# ⚠️ 2026-09-19 (owner 批"修"): 生产停/起接力**必须 sudo** —— 不带 sudo 的
#   `systemctl start` 会**静默失败** (polkit 拒绝), 于是"以为起了其实没起";
#   若同时 stop 也没生效, 就会出现**两个看守** (或漏起)。做法: sudo -n + 查码 +
#   后置条件断言 (恰好 1 个看守)。
set -uo pipefail

echo "=== 启动 relay ==="
sudo -n systemctl start pool-phase || {
  echo "❌ systemctl start 失败 (缺 sudo 权限? 不带 sudo 会静默失败)"; exit 2; }
sleep 8
echo -n "is-active: "; systemctl is-active pool-phase || true

# 后置条件: 恰好 1 个看守 (0 个=没起来, >1 个=双看守)。
n=$(pgrep -f '[p]ool_phase_supervisor' | wc -l)
echo "看守进程数: $n (期望 1)"
if [ "$n" != "1" ]; then
  echo "❌ 看守数 = $n ≠ 1 — 接力没起来或起了两份"; pgrep -af '[p]ool_phase_supervisor'; exit 3
fi
echo "=== 线上 P2 调用行 ==="
grep -n 'run_until_done P2' /opt/vibedollar/_pool_phase_supervisor.sh
echo "=== 新 relay 日志 ==="
tail -6 /opt/vibedollar/_pool_phase.log
