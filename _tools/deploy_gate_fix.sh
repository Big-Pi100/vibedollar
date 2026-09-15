#!/bin/bash
# 2026-09-13 部署接力门控修复 (阶段1: 只计在用 sub + 硬预算 + C2 在跑时 --allow-concurrent)
set -u
LOG=/tmp/deploy_gate.log
exec > >(tee "$LOG") 2>&1
DST=/opt/vibedollar/_pool_phase_supervisor.sh
SRC=/tmp/pool_phase_supervisor.sh
EXPECT=$(cat /tmp/pool_phase_supervisor.sh.md5)
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
TS=$(date +%Y%m%d_%H%M%S)

echo "=== 1. 漂移比对 (线上 vs 本次改动)"
echo "live_before=$(md5 $DST)  staged=$(md5 $SRC)  expect=$EXPECT"
diff <(sudo -n cat "$DST" 2>/dev/null || cat "$DST") "$SRC" | head -30 || true
echo "--- 差异行数: $(diff <(sudo -n cat "$DST" 2>/dev/null || cat "$DST") "$SRC" | grep -c '^[<>]' || true)"

echo
echo "=== 2. 备份 + 部署"
CP -a "$DST" "/opt/vibedollar/backup/pool_phase_supervisor.sh.pre_gatefix_$TS" || { echo BACKUP_FAIL; exit 1; }
CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
bash -n "$DST" && echo "BASH_SYNTAX_OK" || exit 1

echo
echo "=== 3. 门控口径对照 (在用 vs 全表)"
export PGPASSWORD=vibedollar_pg_2026
USABLE_SQL="COALESCE(fetched,0)=0 AND EXISTS (SELECT 1 FROM (
    SELECT lower(sub) AS s FROM sub_monitor
    UNION SELECT lower(sub) FROM product_sub_list
    UNION SELECT lower(sub) FROM comment_store
    UNION SELECT lower(subreddit) FROM lead_pool) u
  WHERE u.s = lower(sub_catalog.display_name))"
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tAc \
  "SELECT '在用待补(新门控)='||count(1) FROM sub_catalog WHERE ${USABLE_SQL}"
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tAc \
  "SELECT '全表待补(旧门控)='||count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0"

echo
echo "=== 4. 重启 pool-phase 服务 (加载新门控)"
sudo -n systemctl restart pool-phase 2>/dev/null || systemctl restart pool-phase
sleep 20
echo "pool-phase=$(systemctl is-active pool-phase)"
ps -eo pid,etime,cmd | grep pool_phase_supervisor | grep -v grep | head -2

echo
echo "=== 5. 40s 后看日志 (应出现新的阶段1行 + 在用待补数)"
sleep 40
tail -6 /opt/vibedollar/_pool_phase.log
echo "--- C2 进程状态"
ps -eo pid,etime,cmd | grep backfill_sub_catalog | grep -v grep | head -1 || echo "(无 C2 进程)"
echo "=== done $(date '+%F %T')"
