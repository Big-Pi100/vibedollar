#!/bin/bash
# 2026-09-13 运维机: 部署 inspect.py (漂移告警渲染) + dry 验证 (抑制邮件)
set -u
LOG=/tmp/deploy_inspect_drift.log
exec > >(tee "$LOG") 2>&1
DST=/opt/vibedollar-ops/scripts/inspect.py
SRC=/tmp/inspect.py
EXPECT=$(cat /tmp/inspect.py.md5)
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
TS=$(date +%Y%m%d_%H%M%S)
cd /opt/vibedollar-ops

echo "=== 1. 部署"
echo "live_before=$(md5 $DST)  expect=$EXPECT"
CP -a "$DST" "/opt/vibedollar-ops/backup/inspect.py.pre_drift_$TS"
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo SRC_MISMATCH; exit 1; }
CP "$SRC" "$DST" && echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
python3 -m py_compile "$DST" && echo COMPILE_OK || exit 1

echo
echo "=== 2. dry 验证 (不发邮件; SSH 真采一次 ops_check)"
set -a; . /opt/vibedollar-ops/.env.agent 2>/dev/null; set +a
timeout 300 python3 - <<'PY' > /tmp/inspect_drift_dry.out 2>&1
import importlib.util
spec = importlib.util.spec_from_file_location(
    "vops_inspect", "/opt/vibedollar-ops/scripts/inspect.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.send_mail = lambda subject, body, env=None, **k: print("MAIL_SUPPRESSED", subject)
m.main()
PY
echo "rc=$?"
echo "--- Traceback 数 (0 = 渲染没崩):"; grep -c "Traceback" /tmp/inspect_drift_dry.out || true
echo "--- [漂移] 告警行:"; grep -n "漂移" /tmp/inspect_drift_dry.out | head -5 || echo "(无 — 当前无漂移)"
echo "--- 报告状态行:"; grep -m1 "^# vibedollar 巡检报告" /tmp/inspect_drift_dry.out || head -2 /tmp/inspect_drift_dry.out
echo "=== done $(date '+%F %T')"
