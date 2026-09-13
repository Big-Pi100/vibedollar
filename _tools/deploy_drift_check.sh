#!/bin/bash
# 2026-09-13 部署 §13 systemd 脚本漂移检查 (清单 + 检查器 + ops_check) 并验证
set -u
LOG=/tmp/deploy_drift.log
exec > >(tee "$LOG") 2>&1
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 1. 部署 ##########"
# 检查器 + 清单 (清单不在 CI 路径内 → 必须手工 scp)
CP /tmp/check_systemd_scripts.py /opt/vibedollar/scripts/check_systemd_scripts.py
CP /tmp/systemd-scripts.json /opt/vibedollar/scripts/systemd-scripts.json
echo "checker md5=$(md5 /opt/vibedollar/scripts/check_systemd_scripts.py) (期望 $(cat /tmp/check_systemd_scripts.py.md5))"
echo "manifest md5=$(md5 /opt/vibedollar/scripts/systemd-scripts.json) (期望 $(cat /tmp/systemd-scripts.json.md5))"
[ "$(md5 /opt/vibedollar/scripts/check_systemd_scripts.py)" = "$(cat /tmp/check_systemd_scripts.py.md5)" ] || { echo SRC_MISMATCH; exit 1; }
# ops_check.py (§13)
DST=/opt/vibedollar/ops/ops_check.py
CP -a "$DST" "/opt/vibedollar/backup/ops_check.py.pre_drift_$TS"
echo "ops_check live_before=$(md5 $DST) → expect $(cat /tmp/ops_check.py.md5)"
CP /tmp/ops_check.py "$DST"
echo "ops_check live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$(cat /tmp/ops_check.py.md5)" ] || { echo OPS_MISMATCH; exit 1; }
./venv/bin/python -m py_compile scripts/check_systemd_scripts.py ops/ops_check.py && echo COMPILE_OK || exit 1

echo
echo "########## 2. 真漂移检测 (线上比对) ##########"
timeout 120 ./venv/bin/python scripts/check_systemd_scripts.py --check; echo "rc=$? (0=无漂移)"
echo "--- 清单内容"
timeout 60 ./venv/bin/python scripts/check_systemd_scripts.py --list

echo
echo "########## 3. 反证: 造一个漂移文件 ##########"
rm -rf /tmp/driftprobe && mkdir -p /tmp/driftprobe
for f in _pool_phase_supervisor.sh vibedollar_v2/mcp_server.py vibedollar_v2/v3_scheduler.py \
         scripts/ops_server.py scripts/sub_catalog.py scripts/backfill_sub_catalog.py \
         scripts/shallow_pool_sweep.py ops/ops_check.py ops/mkt_check.py; do
  mkdir -p "/tmp/driftprobe/$(dirname $f)"
  CP "/opt/vibedollar/$f" "/tmp/driftprobe/$f" 2>/dev/null || true
done
echo "# 人为漂移 (反证用)" >> /tmp/driftprobe/_pool_phase_supervisor.sh
timeout 120 ./venv/bin/python scripts/check_systemd_scripts.py --check --prefix /tmp/driftprobe
echo "rc=$? (期望 1 — 检测到 _pool_phase_supervisor.sh 漂移)"
rm -rf /tmp/driftprobe

echo
echo "########## 4. 巡检 §13 段 ##########"
timeout 90 ./venv/bin/python -B /opt/vibedollar/ops/ops_check.py 2>/dev/null | ./venv/bin/python -c "
import json, sys
d = json.load(sys.stdin)
sd = d.get('script_drift') or {}
print('script_drift:', json.dumps(sd, ensure_ascii=False))
print('顶层键数:', len(d), '缺失:', [k for k in ('store','script_drift','pool','integrity','ops_hygiene') if k not in d])
"
echo "=== done $(date '+%F %T')"
