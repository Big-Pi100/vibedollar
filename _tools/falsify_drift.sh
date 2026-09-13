#!/bin/bash
# 2026-09-13 反证: 造漂移文件 → 检查器必须报 🔴 且 rc=1
set -u
cd /opt/vibedollar
rm -rf /tmp/driftprobe && mkdir -p /tmp/driftprobe
for f in _pool_phase_supervisor.sh vibedollar_v2/mcp_server.py vibedollar_v2/v3_scheduler.py \
         scripts/ops_server.py scripts/sub_catalog.py scripts/backfill_sub_catalog.py \
         scripts/shallow_pool_sweep.py ops/ops_check.py ops/mkt_check.py; do
  mkdir -p "/tmp/driftprobe/$(dirname $f)"
  cp "/opt/vibedollar/$f" "/tmp/driftprobe/$f" 2>/dev/null || true
done
# 造漂移: 给看守追加一行 (普通 cp → ubuntu 可写)
echo "# 人为漂移 (反证用)" >> /tmp/driftprobe/_pool_phase_supervisor.sh
echo "探针文件 md5: $(md5sum /tmp/driftprobe/_pool_phase_supervisor.sh | cut -d' ' -f1) (线上 $(md5sum /opt/vibedollar/_pool_phase_supervisor.sh | cut -d' ' -f1))"
echo "--- 检查器输出 (期望 🔴 一条 + rc=1):"
./venv/bin/python scripts/check_systemd_scripts.py --check --prefix /tmp/driftprobe
echo "rc=$?"
echo "--- 清理探针"
rm -rf /tmp/driftprobe
echo "--- 清理后线上复检 (期望 漂移 0):"
./venv/bin/python scripts/check_systemd_scripts.py --check
echo "rc=$?"
