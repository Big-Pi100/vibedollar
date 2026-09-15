#!/bin/bash
# 2026-09-13: 部署"评论刷新 tick 内接续"版 + 验证 (不阻塞 post 拉取)
set -u
LOG=/tmp/deploy_comref_tick.log
exec > >(tee "$LOG") 2>&1
D=/opt/vibedollar/vibedollar_v2
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 1. 部署 ##########"
for pair in "sub_pull.py:pipeline/sub_pull.py" "v3_scheduler.py:v3_scheduler.py"; do
  base="${pair%%:*}"; rel="${pair##*:}"
  SRC=/tmp/$base; DST=$D/$rel; EXPECT=$(cat /tmp/$base.md5)
  echo "--- $rel  live_before=$(md5 $DST)"
  CP -a "$DST" "/opt/vibedollar/backup/$(basename $rel).pre_comref_tick_$TS" || { echo BACKUP_FAIL; exit 1; }
  [ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $base $(md5 $SRC)"; exit 1; }
  CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
  echo "    live_after=$(md5 $DST)  expect=$EXPECT"
  [ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
done
./venv/bin/python -m py_compile vibedollar_v2/pipeline/sub_pull.py vibedollar_v2/v3_scheduler.py && echo COMPILE_OK || exit 1

echo
echo "########## 2. tick 接线自检 (--once: 全新进程第 1 轮应为 not_due, 不调 API) ##########"
timeout 300 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull --once 2>&1 | tail -22

echo
echo "########## 3. 重启 v3-backend ##########"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 20
echo "v3-backend=$(systemctl is-active v3-backend)"

echo
echo "########## 4. 90s 后: post 拉取是否照常 (tick 未被拖慢) ##########"
sleep 90
journalctl -u v3-backend --since "3 min ago" --no-pager | grep -E "评论|comment|Traceback|异常" | tail -6
echo "--- run_log 最近 pull 打点 (应每 ~60s 一条, 无空档)"
Q "SELECT to_char(created_at::timestamp,'HH24:MI:SS')||' '||coalesce(detail,'') FROM run_log
   WHERE kind='pull' ORDER BY id DESC LIMIT 5"
echo "--- run_log 最近 comment_refresh 打点"
Q "SELECT to_char(created_at::timestamp,'HH24:MI:SS')||' '||coalesce(detail,'') FROM run_log
   WHERE kind='comment_refresh' ORDER BY id DESC LIMIT 5"
echo "--- 后台 60-sub 补跑进度"
ps -eo pid,etime,cmd | grep refresh-comments | grep -v grep | head -2
Q "SELECT 'comment_rows='||count(*) FROM comment_store"
Q "SELECT 'last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
echo "--- 健康"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
echo "=== done $(date '+%F %T')"
