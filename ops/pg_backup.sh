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
#
# ── 2026-09-19 (备份静默事故 ①): 失败**必须可见** ─────────────────────────────
# 事故: 2026-09-17 01:51 部署本脚本时丢了可执行位 (mode 644), 而 cron 是**直接执行**
#   `/opt/vibedollar/ops/pg_backup.sh` → 内核在**第 1 行之前**就拒绝 (rc=126
#   Permission denied), 所以连一条 log 都写不出来 ⇒ backup.log 自 09-17 02:11 起
#   整整两天零输出, 而运维侧 backup.sh 只会"拉最新一份", 把 09-17 的旧文件原样抄进
#   新日期目录 → 快照看起来照常生成、内容是旧的。cron 的输出又被
#   "No MTA installed, discarding output" 丢掉 → 生产者和消费方**两层都静默**。
# 结构性防线 (三条, 缺一不可):
#   ① 本脚本**任何**退出路径都落一行 log + 写 $STATUS (巡检可读的机器可读标记);
#   ② 部署侧 `.sh` 一律 `install -m 755` (见 scripts/deploy_python.py);
#   ③ 巡检侧比对**可执行位** (见 scripts/check_systemd_scripts.py + ops_check.py §13)。
set -e
BK=/opt/vibedollar/data/backups
META_DIR="$BK/meta"
FULL_DIR="$BK/full"
STATUS="$BK/backup.status"
mkdir -p "$BK" "$META_DIR" "$FULL_DIR"
TS=$(date +%Y%m%d_%H%M)
DOW=$(date +%u)                 # 7 = 周日
META_KEEP=7
FULL_KEEP=2
STAGE="start"
DETAIL=""
log() { echo "[$(date '+%F %T')] $*" >> "$BK/backup.log"; }

# ── 退出即落状态 (2026-09-19): 无论是 pg_dump 失败、轮转失败还是脚本被 kill,
#    EXIT trap 都会写一行 log + 覆写 $STATUS。readback 用单行 key=value, 便于巡检
#    直接读 (ops_check.py / scripts/ops/inspect.py 都读这个文件)。
_on_exit() {
  _rc=$?
  if [ "$_rc" -eq 0 ]; then _st=OK; else _st=FAIL; fi
  if [ "$_st" = FAIL ]; then log "FAILED rc=$_rc stage=$STAGE ${DETAIL:-}"; fi
  {
    echo "ts=$(date '+%F %T')"
    echo "epoch=$(date +%s)"
    echo "status=$_st"
    echo "rc=$_rc"
    echo "stage=$STAGE"
    echo "detail=${DETAIL:-}"
    echo "meta_latest=$(ls -1t "$META_DIR"/vibedollar_meta_*.dump 2>/dev/null | head -1)"
    echo "full_latest=$(ls -1t "$FULL_DIR"/vibedollar_full_*.dump 2>/dev/null | head -1)"
  } > "$STATUS.tmp" 2>/dev/null || true
  mv -f "$STATUS.tmp" "$STATUS" 2>/dev/null || true
  return 0
}
_on_err() { DETAIL="line $2: $BASH_COMMAND (rc=$1)"; return 0; }
trap '_on_err $? $LINENO' ERR
trap _on_exit EXIT

# ── ⓪ 自检 (2026-09-19): 直执行需要可执行位 —— 手工 `bash 本脚本` 时提前警告 ──
if [ ! -x "$0" ]; then
  log "WARN $0 没有可执行位 (cron 直接执行会 rc=126) — chmod +x 后才会被 cron 拉起"
fi

# ── ① 元数据 (每日) ──────────────────────────────────────────────
STAGE="meta"
TMPM="/tmp/.pg_bk_meta_$TS.dump"
if sudo -u postgres /usr/bin/pg_dump -d vibedollar -F c \
      --exclude-table=post_store --exclude-table=comment_store --exclude-table=run_log \
      -f "$TMPM" 2>>"$BK/backup.log"; then
  sudo chown ubuntu:ubuntu "$TMPM"
  mv "$TMPM" "$META_DIR/vibedollar_meta_$TS.dump"
  if [ ! -s "$META_DIR/vibedollar_meta_$TS.dump" ]; then
    DETAIL="元数据 dump 落盘后为 0 字节"; exit 1
  fi
  log "OK meta $(du -h "$META_DIR/vibedollar_meta_$TS.dump" | cut -f1)"
else
  DETAIL="meta pg_dump 失败 (见 backup.log 上一段 stderr)"
  log "meta pg_dump FAILED"
  rm -f "$TMPM"
  exit 1
fi

# ── ② 语料全量 (每周日; 本地一份都没有时补一次 → 保证随时有可恢复的全量) ──
if [ "$DOW" = "7" ] || [ -z "$(ls -1 "$FULL_DIR"/*.dump 2>/dev/null)" ]; then
  STAGE="full"
  TMPF="/tmp/.pg_bk_full_$TS.dump"
  if sudo -u postgres /usr/bin/pg_dump -d vibedollar -F c -f "$TMPF" 2>>"$BK/backup.log"; then
    sudo chown ubuntu:ubuntu "$TMPF"
    mv "$TMPF" "$FULL_DIR/vibedollar_full_$TS.dump"
    if [ ! -s "$FULL_DIR/vibedollar_full_$TS.dump" ]; then
      DETAIL="语料全量 dump 落盘后为 0 字节"; exit 1
    fi
    log "OK full $(du -h "$FULL_DIR/vibedollar_full_$TS.dump" | cut -f1)"
  else
    # 周备失败**不**让整轮判 FAIL (元数据已成功 —— 那才是不可再生层), 但必须显式可见
    DETAIL="full pg_dump 失败 (元数据已成功)"
    log "full pg_dump FAILED"
    rm -f "$TMPF"
  fi
fi

# ── ③ 轮转 ──────────────────────────────────────────────────────
STAGE="rotate"
ls -1t "$META_DIR"/vibedollar_meta_*.dump 2>/dev/null | tail -n +$((META_KEEP+1)) | xargs -r rm -f
ls -1t "$FULL_DIR"/vibedollar_full_*.dump 2>/dev/null | tail -n +$((FULL_KEEP+1)) | xargs -r rm -f
# 迁移期: 旧版扁平命名 vibedollar_<ts>.dump
# ⚠️ 2026-10-15 修复: 原来是 `tail -n +8` = **永远留最新 7 份** —— 但扁平 dump 自
#   2026-09-17 起**已不再产生** (改写 meta/ 与 full/), 所以这 7 份**永远挤不掉**:
#   实测 09-10~09-16 共 **4,492 MB** 白占盘。而它们又是**现存的唯一 9 月快照**
#   (运维机只从 10-04 起有全量、10-08 起有日备) ⇒ 也不能当场删干净。
#   改成**按龄**: 过 FLAT_LEGACY_KEEP_DAYS 天才清 —— 既不"永远留着", 也不动唯一的历史快照。
FLAT_LEGACY_KEEP_DAYS="${FLAT_LEGACY_KEEP_DAYS:-60}"
_n_flat=$(find "$BK" -maxdepth 1 -name 'vibedollar_*.dump' -type f \
            -mtime "+$FLAT_LEGACY_KEEP_DAYS" -print -delete 2>/dev/null | wc -l)
[ "${_n_flat:-0}" -gt 0 ] && log "清掉 ${_n_flat} 份过龄遗留扁平 dump (>${FLAT_LEGACY_KEEP_DAYS} 天)"
STAGE="done"
echo "meta: $(ls -1 "$META_DIR"/*.dump 2>/dev/null | wc -l) 份 | full: $(ls -1 "$FULL_DIR"/*.dump 2>/dev/null | wc -l) 份"
ls -1t "$META_DIR"/*.dump 2>/dev/null | head -2
ls -1t "$FULL_DIR"/*.dump 2>/dev/null | head -2
