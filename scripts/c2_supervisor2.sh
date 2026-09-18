#!/bin/bash
# C2 回填看守 v2 (2026-09-11): 平滑到 ~1000 请求/小时 (ArcticShift 实测可持续速率),
# 每轮上限 1000 请求 → 正常结束即续跑; 撞 429 冷却 30min (等限流窗口过去)
set -u
cd /opt/vibedollar
set -a; . /opt/vibedollar/.env; set +a
export VIBEDOLLAR_DB_MODE=postgres
LOG=/opt/vibedollar/_c2_backfill.log
for i in $(seq 1 200); do
  LEFT=$(sudo -u postgres psql -d vibedollar -tAc "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0" | tr -d ' ')
  echo "=== [sup] round $i $(date '+%F %T'): 剩余 $LEFT ===" >> "$LOG"
  if [ "$LEFT" = "0" ]; then
    echo "=== [sup] 全部回填完成, 退出 ===" >> "$LOG"
    break
  fi
  /opt/vibedollar/venv/bin/python -u -m scripts.backfill_sub_catalog \
      --bucket all --max-requests 1000 --min-interval 2.5 >> "$LOG" 2>&1
  RC=$?
  if [ "$RC" = "0" ]; then
    echo "=== [sup] round $i 正常结束 (限额轮次), 立即续跑 ===" >> "$LOG"
  else
    echo "=== [sup] round $i 结束 rc=$RC $(date '+%F %T'); 撞限流 → 冷却 1800s ===" >> "$LOG"
    sleep 1800
  fi
done
echo "=== [sup] 看守进程退出 $(date '+%F %T') ===" >> "$LOG"
