#!/bin/bash
# R6 (2026-08-25): PG 每日备份 — pg_dump 压缩 + 7 天轮转
# cron: 0 3 * * * /opt/vibedollar/ops/pg_backup.sh
set -e
BK=/opt/vibedollar/data/backups
mkdir -p $BK
TS=$(date +%Y%m%d_%H%M)
TMPF="/tmp/.pg_bk_$TS.dump"
sudo -u postgres /usr/bin/pg_dump -d vibedollar -F c -f "$TMPF" 2>>"$BK/backup.log" || {
    echo "[$(date '+%F %T')] pg_dump FAILED" >> "$BK/backup.log"
    rm -f "$TMPF"
    exit 1
  }
sudo chown ubuntu:ubuntu "$TMPF"
mv "$TMPF" "$BK/vibedollar_$TS.dump"
# 7 天轮转
ls -1t $BK/vibedollar_*.dump 2>/dev/null | tail -n +8 | xargs -r rm -f
echo "[$(date '+%F %T')] OK $(du -h $BK/vibedollar_$TS.dump | cut -f1)" >> "$BK/backup.log"
ls -1t $BK/vibedollar_*.dump | head -3
