#!/bin/bash
# 停接力看守 (pool-phase)。
# ⚠️ 2026-09-19 (owner 批"修" / 运维安全隐患): 生产停/起接力**必须 sudo**。
#   不带 sudo 的 `systemctl stop` 在 ubuntu 用户下会**静默失败** (polkit:
#   "Interactive authentication required", 退出码非 0 但脚本继续往下跑) →
#   看起来"停过了", 实际旧看守还活着 → 紧接着一起新的就**两个看守并存**
#   (2026-09-19 现场发生过, 靠人工才兜回单看守)。
#   本脚本因此: ① 一律 `sudo -n` (非交互; 没配免密就**立刻报错**, 不静默/不卡住);
#              ② 每步查退出码 + 复核后置条件 (0 个看守), 不满足就 exit 非 0。
set -uo pipefail

echo "=== 停 relay (避免覆盖正在执行的 bash 脚本) ==="
sudo -n systemctl stop pool-phase || {
  echo "❌ systemctl stop 失败 (缺 sudo 权限? 不带 sudo 会静默失败 → 可能双看守)"; exit 2; }
sleep 2
echo -n "is-active: "; systemctl is-active pool-phase || true

# 后置条件: 看守进程数必须为 0。pgrep -f 会**自匹配**本脚本的 sh -c 命令行,
#   所以用 [.] 把模式打断 (2026-09-19 刚修过的同一类坑)。
n=$(pgrep -f '[p]ool_phase_supervisor' | wc -l)
echo "看守进程数: $n"
if [ "$n" != "0" ]; then
  echo "❌ 仍有 $n 个看守存活 — 停接力失败 (双看守风险)"; pgrep -af '[p]ool_phase_supervisor'; exit 3
fi
pgrep -af '[b]ackfill_sub_catalog|[s]hallow_pool_sweep' | head -3 || echo "  (无子进程存活)"
tail -2 /opt/vibedollar/_pool_phase.log
