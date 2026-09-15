#!/bin/bash
# 2026-09-13: 部署 NOT EXISTS 反连接版清理 (物化从 12min+ 降到秒级) + 观察实测耗时
set -u
LOG=/tmp/deploy_notexists.log
exec > >(tee "$LOG") 2>&1
SRC=/tmp/post_store.py
DST=/opt/vibedollar/vibedollar_v2/pipeline/post_store.py
EXPECT=$(cat /tmp/post_store.md5)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=30000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar

echo "=== 1. 部署"
echo "live_before=$(md5 $DST)  expect=$EXPECT"
BAK=/opt/vibedollar/backup/post_store.py.pre_notexists_$(date +%Y%m%d_%H%M%S)
CP -a "$DST" "$BAK" || { echo BACKUP_FAIL; exit 1; }
echo "backup=$BAK md5=$(md5 $BAK)"
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 $SRC)"; exit 1; }
CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py && echo COMPILE_OK || exit 1
echo "NOT EXISTS 出现次数=$(grep -c 'NOT EXISTS' vibedollar_v2/pipeline/post_store.py)"
echo "残留 NOT IN(窗口) 次数=$(grep -c 'NOT IN (SELECT post_id FROM (\|NOT IN (SELECT comment_id FROM (' vibedollar_v2/pipeline/post_store.py || true)"

echo "=== 2. 重启 v3-backend (旧形态物化随之回滚; run_daily 会用新形态重跑)"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 20
echo "v3-backend=$(systemctl is-active v3-backend)"

echo "=== 3. 等 90s 看新形态物化耗时 (journal)"
sleep 90
journalctl -u v3-backend --since "5 min ago" --no-pager | grep -E "post_store\]|待删集|清理进度|daily: 清理" | tail -12
echo "--- 当前活动"
Q "SELECT pid, coalesce(wait_event_type,'-') AS wait, now()-query_start AS dur,
          left(regexp_replace(query,'\s+',' ','g'),58)
   FROM pg_stat_activity WHERE query ILIKE '%_expired%' AND pid <> pg_backend_pid()"
echo "--- 健康指标"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'post_store='||count(*) FROM post_store"
Q "SELECT 'comment_store='||count(*) FROM comment_store"
echo "=== done $(date '+%F %T')"
