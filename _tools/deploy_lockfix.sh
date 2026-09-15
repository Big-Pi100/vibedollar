#!/bin/bash
# 2026-09-13: 部署 post_store DDL-on-init 修复 + 重启卡住的服务 + 实证
SRC=/tmp/post_store.py
DST=/opt/vibedollar/vibedollar_v2/pipeline/post_store.py
EXPECT=73ab31c7dc918cafa06cd6e1f4725652
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }

echo "=== 0. 前置: tsv NULL 行数 (重启前, 记录状态)"
cd /opt/vibedollar
export PGPASSWORD=vibedollar_pg_2026
PSQL="psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tA -c"
$PSQL "SELECT 'post_store_rows='||count(*) FROM post_store"
$PSQL "SELECT 'post_tsv_null='||count(*) FROM post_store WHERE tsv IS NULL"
$PSQL "SELECT 'comment_tsv_null='||count(*) FROM comment_store WHERE tsv IS NULL"

echo "=== 1. 备份现网文件"
echo "live_before: $(md5 $DST)"
mkdir -p /opt/vibedollar/backup
BAK=/opt/vibedollar/backup/post_store.py.pre_lockfix_$(date +%Y%m%d_%H%M%S)
CP -a "$DST" "$BAK" || { echo "BACKUP_FAIL"; exit 1; }
echo "backup: $BAK  md5=$(md5 $BAK)"

echo "=== 2. 校验源 md5 → 覆盖 → 双方 md5"
echo "src: $(md5 $SRC)  expect $EXPECT"
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MD5_MISMATCH"; exit 1; }
CP "$SRC" "$DST" || { echo "COPY_FAIL"; exit 1; }
echo "dst: $(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo "DST_MD5_MISMATCH"; exit 1; }

echo "=== 3. 语法检查"
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py && echo COMPILE_OK || { echo "COMPILE_FAIL"; exit 1; }

echo "=== 4. 重启前先证: 新代码下全新进程 init 是否秒起 (时间)"
for i in 1 2; do
  timeout 60 ./venv/bin/python -c "
import time
from vibedollar_v2.pipeline import post_store as ps
t = time.time(); c = ps._conn(); dt = time.time() - t
cols = [r[1] for r in c.execute('PRAGMA table_info(post_store)').fetchall()]
print('  fresh_proc_%d: init %.2fs  post_store_cols=%d' % ($i, dt, len(cols)))
c.close()" 2>&1
done

echo "=== 5. 重启 mcp-server + v3-backend (加载新代码)"
sudo -n systemctl restart mcp-server v3-backend 2>/dev/null || systemctl restart mcp-server v3-backend
sleep 10
for s in mcp-server v3-backend internal_api ops-server pool-phase; do
  printf '  %-14s %s\n' "$s" "$(systemctl is-active $s 2>&1)"
done
echo "--- 新进程"
ps -eo pid,etime,cmd | grep -E 'v3_scheduler|mcp_server' | grep -v grep

echo "=== 6. 重启后: 队列是否干净 + tsv 状态"
export PGOPTIONS="-c statement_timeout=15000"
$PSQL "SELECT 'queue|'||count(*) FROM pg_stat_activity WHERE query ILIKE '%post_store%' AND wait_event_type='Lock'"
$PSQL "SELECT 'post_store_rows='||count(*) FROM post_store"
$PSQL "SELECT 'post_tsv_null='||count(*) FROM post_store WHERE tsv IS NULL"
$PSQL "SELECT 'comment_rows='||count(*) FROM comment_store"
echo "=== done $(date '+%F %T')"
