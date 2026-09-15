#!/bin/bash
# 2026-09-13 部署 lead_pool 终态清理 + 产线反证 (探针行自清)
set -u
LOG=/tmp/deploy_terminal.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 1. 部署两个文件 ##########"
for pair in "word_optimizer.py:vibedollar_v2/pipeline/word_optimizer.py" \
            "v3_scheduler.py:vibedollar_v2/v3_scheduler.py"; do
  base="${pair%%:*}"; rel="${pair##*:}"
  SRC=/tmp/$base; DST=/opt/vibedollar/$rel; EXPECT=$(cat /tmp/$base.md5)
  echo "--- $rel live_before=$(md5 $DST)"
  CP -a "$DST" "/opt/vibedollar/backup/$(basename $rel).pre_terminal_$TS"
  [ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $base $(md5 $SRC)"; exit 1; }
  CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
  echo "    live_after=$(md5 $DST)"
  [ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
done
./venv/bin/python -m py_compile vibedollar_v2/pipeline/word_optimizer.py vibedollar_v2/v3_scheduler.py \
  && echo COMPILE_OK || exit 1
sudo -n systemctl restart v3-backend 2>/dev/null || systemctl restart v3-backend
sleep 12
echo "v3-backend=$(systemctl is-active v3-backend)"

echo
echo "########## 2. 处置前: 终态行数 (应无 >90 天行 → 结果只影响探针) ##########"
Q "SELECT 'expired 总='||count(*)||' 其中>90天='||count(*) FILTER (
        WHERE delivered_at<>'' AND delivered_at < to_char(now()-interval '90 day','YYYY-MM-DD HH24:MI:SS'))
   FROM lead_pool WHERE status='expired'"
Q "SELECT 'closed 总='||count(*)||' 其中>90天='||count(*) FILTER (
        WHERE delivered_at<>'' AND delivered_at < to_char(now()-interval '90 day','YYYY-MM-DD HH24:MI:SS'))
   FROM lead_pool WHERE status='closed'"
Q "SELECT 'delivered 总='||count(*) FROM lead_pool WHERE status='delivered'"

echo
echo "########## 3. 产线反证 (--live, 探针行跑完即清) ##########"
timeout 300 ./venv/bin/python /tmp/test_terminal_cleanup.py --live 2>&1 | tail -14
echo "rc=$?"

echo
echo "########## 4. 处置后复核 (真实数据不应被误删) ##########"
Q "SELECT 'expired='||count(*) FROM lead_pool WHERE status='expired'"
Q "SELECT 'closed='||count(*) FROM lead_pool WHERE status='closed'"
Q "SELECT 'delivered='||count(*) FROM lead_pool WHERE status='delivered'"
Q "SELECT '探针残留='||count(*) FROM lead_pool WHERE api_key='__term_probe__'"
Q "SELECT 'lead_pool 总行='||count(*)||' size='||pg_size_pretty(pg_total_relation_size('lead_pool')) FROM lead_pool"
echo "=== done $(date '+%F %T')"
