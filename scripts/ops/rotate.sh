#!/usr/bin/env bash
# vibedollar 备份轮转 (运维机, 每日调用): 保留 7 天滚动
set -uo pipefail
BASE="/opt/vibedollar-ops/backup"
KEEP=7

echo "[rotate] 数据备份保留:"
for d in "$BASE"/data/*/; do
  [ -d "$d" ] || continue
  name=$(basename "$d")
  age=$(( ( $(date +%s) - $(date -d "$name" +%s) ) / 86400 ))
  if [ "$age" -gt "$KEEP" ]; then
    rm -rf "$d"
    echo "  删除 $name ($age 天)"
  else
    echo "  保留 $name ($age 天)"
  fi
done

echo "[rotate] 日志备份保留:"
for d in "$BASE"/logs/*/; do
  [ -d "$d" ] || continue
  name=$(basename "$d")
  age=$(( ( $(date +%s) - $(date -d "$name" +%s) ) / 86400 ))
  if [ "$age" -gt "$KEEP" ]; then
    rm -rf "$d"
    echo "  删除 $name ($age 天)"
  else
    echo "  保留 $name ($age 天)"
  fi
done
echo "[rotate] 完成"
