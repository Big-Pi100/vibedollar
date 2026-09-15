#!/bin/bash
# 2026-09-13 方案 A 部署: 锚点刷新 cap 3000→300 (只管新鲜度) + CLI --cap + 实证
set -u
LOG=/tmp/deploy_cap300.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)
SRC=/tmp/sub_pull.py; DST=/opt/vibedollar/vibedollar_v2/pipeline/sub_pull.py
EXPECT=$(cat /tmp/sub_pull.py.md5)

echo "=== 1. 部署"
echo "live_before=$(md5 $DST)"
CP -a "$DST" "/opt/vibedollar/backup/sub_pull.py.pre_cap300_$TS" || { echo BACKUP_FAIL; exit 1; }
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 $SRC)"; exit 1; }
CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)  expect=$EXPECT"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/pipeline/sub_pull.py && echo COMPILE_OK || exit 1
grep -n "^REFRESH_COMMENTS_CAP" vibedollar_v2/pipeline/sub_pull.py

echo
echo "=== 2. CLI dry-run (确认 --cap 解析 + 锚点/陈旧)"
timeout 180 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull \
    --refresh-comments --dry-run 2>&1 | tail -18

echo
echo "=== 3. 实证 cap 生效: 对一个从未拉过的陈旧 sub 真跑 (期望 n_comments <= 300)"
echo "--- 跑前该 sub 评论数"
Q "SELECT 'army_comments_before='||count(*) FROM comment_store WHERE lower(sub)='army'"
T0=$(date +%s)
timeout 300 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull \
    --refresh-comments --sub army --cap 300 2>&1 | tail -18
T1=$(date +%s); echo "用时 $((T1-T0))s"
echo "--- 跑后"
Q "SELECT 'army_comments_after='||count(*) FROM comment_store WHERE lower(sub)='army'"
Q "SELECT 'last_fetch='||max(fetched_at) FROM comment_store WHERE lower(sub)='army'"

echo
echo "=== 4. 重启 v3-backend (加载新 cap)"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 12
echo "v3-backend=$(systemctl is-active v3-backend)"
echo "--- 最近锚点刷新打点 (下一条应是 <=300)"
Q "SELECT ts||' '||detail FROM run_log WHERE event='comment_refresh' ORDER BY id DESC LIMIT 3"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
echo "=== done $(date '+%F %T')"
