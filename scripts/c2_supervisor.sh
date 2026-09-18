#!/bin/bash
# C2 回填看守进程 (2026-09-11): 撞 429 就停批 → 冷却后续跑, 直到回填完成
# 用法: setsid nohup bash /opt/vibedollar/_c2_supervisor.sh < /dev/null > /dev/null 2>&1 &
set -u
cd /opt/vibedollar
set -a; . /opt/vibedollar/.env; set +a
export VIBEDOLLAR_DB_MODE=postgres
LOG=/opt/vibedollar/_c2_backfill.log
for i in $(seq 1 60); do
  LEFT=$(sudo -u postgres psql -d vibedollar -tAc "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0" | tr -d ' ')
  echo "=== [sup] round $i $(date '+%F %T'): 剩余 $LEFT ===" >> "$LOG"
  if [ "$LEFT" = "0" ]; then
    echo "=== [sup] 全部回填完成, 退出 ===" >> "$LOG"
    break
  fi
  /opt/vibedollar/venv/bin/python -u -m scripts.backfill_sub_catalog \
      --bucket all --max-requests 40000 --min-interval 3.0 >> "$LOG" 2>&1
  RC=$?
  echo "=== [sup] round $i 结束 rc=$RC $(date '+%F %T'); 冷却 900s ===" >> "$LOG"
  [ "$RC" = "0" ] || sleep 900
done
echo "=== [sup] 看守进程退出 $(date '+%F %T') ===" >> "$LOG"
