#!/bin/bash
# 2026-09-13: 部署「语料库健康」巡检 — 业务机 ops_check.py + 运维机 inspect.py
# 前置: 先查线上副本是否与仓库一致 (漂移检测), 再备份 → md5 双边 → 编译 → 实测
set -u
LOG=/tmp/deploy_store_inspect.log
exec > >(tee "$LOG") 2>&1
TS=$(date +%Y%m%d_%H%M%S)
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }

echo "########## 业务机: /opt/vibedollar/ops/ops_check.py ##########"
cd /opt/vibedollar
DST=/opt/vibedollar/ops/ops_check.py
echo "live_before=$(md5 $DST)  (仓库旧版 e3d5811c0c0ed3c71f7bc7cc1e91af7e)"
EXPECT=$(cat /tmp/ops_check.py.md5)
CP -a "$DST" "/opt/vibedollar/backup/ops_check.py.pre_storehealth_$TS" || { echo BACKUP_FAIL; exit 1; }
[ "$(md5 /tmp/ops_check.py)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 /tmp/ops_check.py)"; exit 1; }
CP /tmp/ops_check.py "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)  expect=$EXPECT"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile ops/ops_check.py && echo COMPILE_OK || exit 1

echo
echo "########## 实测: 巡检输出 store 段 (限时 90s — 与线上同一超时口径) ##########"
T0=$(date +%s)
OUT=$(timeout 90 ./venv/bin/python -B /opt/vibedollar/ops/ops_check.py 2>/tmp/opsck.err)
RC=$?
T1=$(date +%s)
echo "rc=$RC  用时=$((T1-T0))s  (超时/rc!=0 会让巡检拿不到 JSON)"
if [ -n "$OUT" ]; then
  echo "$OUT" | ./venv/bin/python -c "
import json,sys
d=json.load(sys.stdin)
s=d.get('store',{})
print('--- store 段:')
print(json.dumps(s, ensure_ascii=False, indent=1))
print('--- 顶层键数:', len(d))
"
else
  echo "(无输出)"; tail -5 /tmp/opsck.err
fi
echo "--- 关键回归: JSON 可解析 + 顶层键都在"
echo "$OUT" | ./venv/bin/python -c "
import json,sys
d=json.load(sys.stdin)
need=['hb','data','svc','store','pool','integrity','ops_hygiene']
miss=[k for k in need if k not in d]
print('缺失顶层键:', miss or '无')
print('store.status =', (d.get('store') or {}).get('status'))
"
echo "=== done $(date '+%F %T')"
