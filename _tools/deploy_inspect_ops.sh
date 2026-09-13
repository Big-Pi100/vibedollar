#!/bin/bash
# 2026-09-13: 运维机部署 inspect.py (语料库健康渲染) — 并**抑制邮件**做 dry 验证
set -u
LOG=/tmp/deploy_inspect.log
exec > >(tee "$LOG") 2>&1
TS=$(date +%Y%m%d_%H%M%S)
DST=/opt/vibedollar-ops/scripts/inspect.py
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar-ops

echo "########## 1. 漂移检测 + 备份 + 部署 ##########"
echo "live_before=$(md5 $DST)  (仓库旧版 3c54d02e7833f264d9f6769b84d7dae7)"
EXPECT=$(cat /tmp/inspect.py.md5)
mkdir -p /opt/vibedollar-ops/backup
CP -a "$DST" "/opt/vibedollar-ops/backup/inspect.py.pre_storehealth_$TS" || { echo BACKUP_FAIL; exit 1; }
[ "$(md5 /tmp/inspect.py)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 /tmp/inspect.py)"; exit 1; }
CP /tmp/inspect.py "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)  expect=$EXPECT"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
python3 -m py_compile "$DST" && echo COMPILE_OK || exit 1
echo "--- 语法/结构自检: 新段是否在"
grep -c "语料库健康" "$DST"

echo
echo "########## 2. dry 验证: 跑整份报告但**不发邮件** (SSH 到业务机真采一次) ##########"
set -a; . /opt/vibedollar-ops/.env.agent 2>/dev/null; set +a
T0=$(date +%s)
timeout 300 python3 - <<'PY' > /tmp/inspect_dry.out 2>&1
import importlib.util
spec = importlib.util.spec_from_file_location(
    "vops_inspect", "/opt/vibedollar-ops/scripts/inspect.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.send_mail = lambda subject, body, env=None, **k: print(
    "=== SUBJECT:", subject, "\n=== BODY ===\n" + body)
m.main()
PY
T1=$(date +%s)
echo "rc=$? 用时=$((T1-T0))s"
echo "--- 报告里「语料库健康」段:"
sed -n '/## 语料库健康/,/^$/p' /tmp/inspect_dry.out | head -20
echo "--- 告警行 ([根基] 开头):"
grep -n "\[根基\]" /tmp/inspect_dry.out | head -8 || echo "(无 — 当前健康)"
echo "--- 是否出现 Traceback (渲染崩溃即整份报告丢):"
grep -c "Traceback" /tmp/inspect_dry.out || true
echo "--- 报告状态行"
grep -m1 "^# vibedollar 巡检报告" /tmp/inspect_dry.out || head -3 /tmp/inspect_dry.out
echo "=== done $(date '+%F %T')"
