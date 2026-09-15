#!/bin/bash
# 2026-09-13: ① sub 锚点评论刷新 — 部署 sub_pull.py + v3_scheduler.py 并验证
set -u
LOG=/tmp/deploy_commentrefresh.log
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

echo "########## 1. 备份 + 部署 (sub_pull.py / v3_scheduler.py) ##########"
for pair in "sub_pull.py:pipeline/sub_pull.py" "v3_scheduler.py:v3_scheduler.py"; do
  base="${pair%%:*}"; rel="${pair##*:}"
  SRC=/tmp/$base; DST=$D/$rel
  EXPECT=$(cat /tmp/$base.md5)
  echo "--- $rel"
  echo "    live_before=$(md5 $DST)  expect=$EXPECT"
  CP -a "$DST" "/opt/vibedollar/backup/$(basename $rel).pre_comref_$TS" || { echo BACKUP_FAIL; exit 1; }
  [ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $base $(md5 $SRC)"; exit 1; }
  CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
  echo "    live_after=$(md5 $DST)"
  [ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
done
./venv/bin/python -m py_compile vibedollar_v2/pipeline/sub_pull.py vibedollar_v2/v3_scheduler.py && echo COMPILE_OK || exit 1

echo
echo "########## 2. dry-run: 锚点 / 陈旧判定 (不调 API) ##########"
timeout 180 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull --refresh-comments --dry-run 2>&1 | tail -25

echo
echo "########## 3. 真跑 3 个 sub (端到端入库) ##########"
echo "--- 跑前 comment_store 最新 fetched_at"
Q "SELECT coalesce(max(fetched_at),'-') FROM comment_store"
timeout 600 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull \
    --refresh-comments --max-subs 3 2>&1 | tail -25
echo "--- 跑后"
Q "SELECT 'last_fetch='||coalesce(max(fetched_at),'-') FROM comment_store"
Q "SELECT 'comment_rows='||count(*) FROM comment_store"
Q "SELECT 'last3d='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '1 hour'"

echo
echo "########## 4. 重启 v3-backend (daily 挂钩生效) ##########"
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 12
echo "v3-backend=$(systemctl is-active v3-backend)"
journalctl -u v3-backend --since "2 min ago" --no-pager | grep -E "评论刷新|daily|启动" | tail -6
echo "=== done $(date '+%F %T')"
