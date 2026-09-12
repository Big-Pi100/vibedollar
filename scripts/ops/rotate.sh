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

# 2026-09-12 新增: 巡检报告留存 (原先只增不减 —— 实测已 516 个文件)
# 命名形如 health-YYYYMMDD-HHMM.md → 从文件名取日期判龄; 非标准命名(手工存档)不动。
REPORTS_DIR="/opt/vibedollar-ops/reports"
REPORTS_KEEP=90
if [ -d "$REPORTS_DIR" ]; then
  echo "[rotate] 巡检报告保留 ${REPORTS_KEEP} 天:"
  n_del=0
  for f in "$REPORTS_DIR"/*.md; do
    [ -f "$f" ] || continue
    bn=$(basename "$f")
    d=${bn#health-}
    d=${d%%-*}
    case "$d" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) : ;;
      *) continue ;;
    esac
    ts=$(date -d "${d:0:4}-${d:4:2}-${d:6:2}" +%s 2>/dev/null) || continue
    age=$(( ( $(date +%s) - ts ) / 86400 ))
    if [ "$age" -gt "$REPORTS_KEEP" ]; then
      rm -f "$f"; n_del=$((n_del + 1))
    fi
  done
  echo "  删除 $n_del 个, 现存 $(ls -1 "$REPORTS_DIR" | wc -l) 个"
fi
echo "[rotate] 完成"
