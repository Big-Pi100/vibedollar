#!/bin/bash
# R6 (2026-08-25): PG 备份 — pg_dump 压缩 + 轮转
# 2026-09-17 (owner "落地"): **分层** —— 每日只备"不可再生层"(元数据), 语料
#   (post_store/comment_store) 改为**每周**一份全量。依据 docs/full-catalog-comment-pull-cap300-20260916.md §7:
#     · 语料占库体 92% 却是**可重拉**的(cap 300 一轮 ≈4.8 天), 且 dump 7 天涨了 4.3 倍
#       (339M→1.5G) → 运维机 40G 盘必爆; 而不可再生层只有 8%(api_keys/订阅清单/
#       lead_pool/delivered_log 交付快照/usage_log/sub_catalog.rules_json…) → 每天备。
#     · 不按"相关/不相关"切: 部分表导出会留悬挂引用, 且 metrics.delivered_body 会回落到语料。
#     · run_log 也不进这个 dump —— 另有小时级异地导出 (scripts/ops/export_runlog.py)。
# 保留: 元数据 7 份 / 语料全量 2 份 (运维机侧同策略, 见 scripts/ops/rotate.sh)
# cron: 0 3 * * * /opt/vibedollar/ops/pg_backup.sh
set -e
BK=/opt/vibedollar/data/backups
META_DIR="$BK/meta"
FULL_DIR="$BK/full"
mkdir -p "$META_DIR" "$FULL_DIR"
TS=$(date +%Y%m%d_%H%M)
DOW=$(date +%u)                 # 7 = 周日
META_KEEP=7
FULL_KEEP=2
log() { echo "[$(date '+%F %T')] $*" >> "$BK/backup.log"; }

# ── ① 元数据 (每日) ──────────────────────────────────────────────
TMPM="/tmp/.pg_bk_meta_$TS.dump"
if sudo -u postgres /usr/bin/pg_dump -d vibedollar -F c \
      --exclude-table=post_store --exclude-table=comment_store --exclude-table=run_log \
      -f "$TMPM" 2>>"$BK/backup.log"; then
  sudo chown ubuntu:ubuntu "$TMPM"
  mv "$TMPM" "$META_DIR/vibedollar_meta_$TS.dump"
  log "OK meta $(du -h "$META_DIR/vibedollar_meta_$TS.dump" | cut -f1)"
else
  log "meta pg_dump FAILED"
  rm -f "$TMPM"
  exit 1
fi

# ── ② 语料全量 (每周日; 本地一份都没有时补一次 → 保证随时有可恢复的全量) ──
if [ "$DOW" = "7" ] || [ -z "$(ls -1 "$FULL_DIR"/*.dump 2>/dev/null)" ]; then
  TMPF="/tmp/.pg_bk_full_$TS.dump"
  if sudo -u postgres /usr/bin/pg_dump -d vibedollar -F c -f "$TMPF" 2>>"$BK/backup.log"; then
    sudo chown ubuntu:ubuntu "$TMPF"
    mv "$TMPF" "$FULL_DIR/vibedollar_full_$TS.dump"
    log "OK full $(du -h "$FULL_DIR/vibedollar_full_$TS.dump" | cut -f1)"
  else
    log "full pg_dump FAILED"
    rm -f "$TMPF"
  fi
fi

# ── ③ 轮转 ──────────────────────────────────────────────────────
ls -1t "$META_DIR"/vibedollar_meta_*.dump 2>/dev/null | tail -n +$((META_KEEP+1)) | xargs -r rm -f
ls -1t "$FULL_DIR"/vibedollar_full_*.dump 2>/dev/null | tail -n +$((FULL_KEEP+1)) | xargs -r rm -f
# 迁移期: 旧版扁平命名 vibedollar_<ts>.dump 按老规则(7 份)自然滚出
ls -1t $BK/vibedollar_*.dump 2>/dev/null | tail -n +8 | xargs -r rm -f
echo "meta: $(ls -1 "$META_DIR"/*.dump 2>/dev/null | wc -l) 份 | full: $(ls -1 "$FULL_DIR"/*.dump 2>/dev/null | wc -l) 份"
ls -1t "$META_DIR"/*.dump 2>/dev/null | head -2
ls -1t "$FULL_DIR"/*.dump 2>/dev/null | head -2
