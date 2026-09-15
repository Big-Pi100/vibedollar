#!/bin/bash
# 2026-09-13 处置 ④2: mcp_server._init_db 里两处无条件 DDL 加守卫 + 部署验证
set -u
LOG=/tmp/deploy_mcp_ddlguard.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)
SRC=/tmp/mcp_server.py
DST=/opt/vibedollar/vibedollar_v2/mcp_server.py
EXPECT=$(cat /tmp/mcp_server.py.md5)

echo "=== 0. 前置: lead_pool.comment_id 现值 (守卫应判为无需 ALTER)"
Q "SELECT 'comment_id_default=['||coalesce(column_default,'NULL')||']'
   FROM information_schema.columns WHERE table_name='lead_pool' AND column_name='comment_id'"
echo "--- kw_change_log 索引现状 (4 个应已存在 → 守卫会跳过建索引)"
Q "SELECT string_agg(indexname, ', ' ORDER BY indexname) FROM pg_indexes
   WHERE tablename='kw_change_log'"

echo
echo "=== 1. 部署"
echo "live_before=$(md5 $DST)"
CP -a "$DST" "/opt/vibedollar/backup/mcp_server.py.pre_ddlguard_$TS" || { echo BACKUP_FAIL; exit 1; }
[ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $(md5 $SRC)"; exit 1; }
CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)  expect=$EXPECT"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/mcp_server.py && echo COMPILE_OK || exit 1
echo "--- 守卫自检: 不该再有裸 CREATE INDEX IF NOT EXISTS / 无条件 SET DEFAULT"
grep -c 'CREATE INDEX IF NOT EXISTS {_ix}' vibedollar_v2/mcp_server.py || true
grep -c "ALTER COLUMN comment_id " vibedollar_v2/mcp_server.py || true

echo
echo "=== 2. 全新进程 init 计时 (守卫后应无 DDL 锁等待)"
T0=$(date +%s%N)
timeout 120 ./venv/bin/python -c "
import time
from vibedollar_v2 import mcp_server as m
t = time.time(); c = m._init_db(); print('  _init_db %.2fs' % (time.time() - t))
c.close()" 2>&1 | tail -3
T1=$(date +%s%N)
echo "  含解释器启动合计: $(( (T1-T0)/1000000 )) ms"

echo
echo "=== 3. 重启 mcp-server"
sudo -n systemctl restart mcp-server 2>/dev/null || systemctl restart mcp-server
sleep 12
echo "mcp-server=$(systemctl is-active mcp-server)"
ps -eo pid,etime,cmd | grep mcp_server | grep -v grep | head -1
echo "--- 重启后锁等待/连接"
Q "SELECT 'lock_waiters='||count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
Q "SELECT 'pg_conns='||count(*) FROM pg_stat_activity"
echo "--- MCP 端口是否在听"
ss -tlnp 2>/dev/null | grep -c ':8769' || true
echo "=== done $(date '+%F %T')"
