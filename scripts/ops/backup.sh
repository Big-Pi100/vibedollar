#!/usr/bin/env bash
# vibedollar 备份 (运维机 43.160.194.26 执行, SSH 到业务机 214.151 拉取)
# 用法: backup.sh data|logs|all|dedup [--apply]
# data: 每日 (元数据 dump + creem_events.db + site/) → backup/data/<date>/;
#       语料全量 dump (每周一份) → backup/full/ (2 份轮转) — 2026-09-17 分层
#       **按龄拉取** (2026-09-19): 源 dump 过旧就**不落盘**, 避免"新日期目录里放旧文件"
# logs: 每小时增量 (run_log 导出 + 服务日志) → backup/logs/<date>/
# dedup [--apply]: 回收**逐字节相同**的重复 dump (默认 dry-run) — 2026-09-19
# 保留: 7 天滚动 (rotate.sh 由 agent 每日调用)
set -uo pipefail

BIZ="ubuntu@43.160.214.151"
KEY="-i /home/ubuntu/.ssh/vibedollar_ops -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new"
BASE="/opt/vibedollar-ops/backup"
DATE=$(date +%Y%m%d)

mode="${1:-all}"

# ── dedup (2026-09-19): 回收**逐字节相同**的重复 dump ─────────────────────────
# 为什么需要: 2026-09-12 之前 backup.sh 是把业务机**整套 7 天滚动集** rsync 进每个
#   日期目录 → 同一份 dump 在相邻日期目录里重复出现 (实测 09-11/09-12 各含 6 份与
#   前一天**逐字节相同**的文件 ≈ 1.6 GB; 运维机 40G 盘已用 71%)。
# 纪律 (owner 口径 — 只删"与既有 dump 逐字节相同"的, **至少保留一份**):
#   · 只用 md5 判定**逐字节相同** —— 不看文件名/大小/时间;
#   · 每个 md5 组保留**目录名最新**的那一份 (最新的目录最晚被 rotate.sh 删, 最安全);
#   · 默认 **dry-run**, 要真删必须显式 `--apply`;
#   · 只碰 data/ 与 full/ 下的 *.dump, 不碰 site/、日志、报告。
if [[ "$mode" == "dedup" ]]; then
  APPLY="${2:-}"
  if [[ "$APPLY" == "--apply" ]]; then _what="真删"; else _what="dry-run (加 --apply 才真删)"; fi
  echo "[backup] 重复 dump 回收 → $BASE ($_what)"
  cd "$BASE" || exit 1
  _list=$(mktemp /tmp/bkdedup.XXXXXX)
  find data full -name "*.dump" -type f -print0 2>/dev/null | sort -z | xargs -0 md5sum > "$_list"
  : > "$_list.del"
  awk '{print $1}' "$_list" | sort | uniq -d | while read -r h; do
    grep "^$h " "$_list" | awk '{print $2}' | sort -r | tail -n +2 >> "$_list.del"
  done
  _n=$(wc -l < "$_list.del" | tr -d " ")
  _bytes=$(xargs -r stat -c%s < "$_list.del" 2>/dev/null | awk '{s+=$1} END{print s+0}')
  if [ "$_n" -gt 0 ]; then
    echo "  重复副本清单 (逐个字节相同):"
    while read -r f; do
      printf "    %12s B  %s\n" "$(stat -c%s "$f")" "$f"
    done < "$_list.del"
  fi
  echo "   共 ${_n} 个重复副本, 合计 ${_bytes} B (约 $(( _bytes / 1048576 )) MB)"
  if [ "$_n" -eq 0 ]; then
    echo "   ✅ 没有逐字节重复的 dump"
  elif [[ "$APPLY" == "--apply" ]]; then
    xargs -r rm -f < "$_list.del"
    echo "   ✅ 已删除 ${_n} 个重复副本, 回收 ${_bytes} B"
    echo "   目录现状: $(du -sh "$BASE" | cut -f1)"
  else
    echo "   (dry-run — 未删除任何文件; 加 --apply 真删)"
  fi
  rm -f "$_list" "$_list.del"
  exit 0
fi

mkdir -p "$BASE/data/$DATE" "$BASE/logs/$DATE"

if [[ "$mode" == "data" || "$mode" == "all" ]]; then
  echo "[backup] 数据全量 → $BASE/data/$DATE"
  # 2026-09-12 修正: 原来每天 rsync `data/mcp_store.db` —— 生产 2026-08-24 起已切 PG,
  #   该文件只剩 4 KB 空壳, 每天"✅"成功却只备份了个空壳 (假成功)。改为显式报告并跳过;
  #   权威数据备份走下面的 pg dump。
  MSSIZE=$(ssh -n $KEY "$BIZ" "stat -c%s /opt/vibedollar/data/mcp_store.db 2>/dev/null || echo 0")
  if [[ "${MSSIZE:-0}" -gt 102400 ]]; then
    rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:/opt/vibedollar/data/mcp_store.db" "$BASE/data/$DATE/" \
      && echo "  ✅ mcp_store.db ($MSSIZE bytes)" || echo "  ❌ mcp_store.db"
  else
    echo "  ⏭️  mcp_store.db 跳过 (${MSSIZE:-0} bytes — SQLite 已停用, 生产在 PG)"
  fi
  # R28b (2026-08-26 核实): creem_events.db 实际在 creem_payment/ 下
  # (config BASE_DIR) — 原 data/creem_events.db 每次拉取 ❌ 噪音
  rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:/opt/vibedollar/creem_payment/creem_events.db" "$BASE/data/$DATE/" \
    && echo "  ✅ creem_events.db" || echo "  ❌ creem_events.db"
  # R28 (2026-08-26): PG dump 异地 — 生产权威数据 (原仅业务机本地, 整机丢失即全丢)。
  # 2026-09-12 修正: 原为 rsync 整个 backups/ 目录 → 业务机"7 天滚动集"被整套抄进
  #   每天的快照目录 = 7× 冗余 (运维机 8.9G/日增 1.1G/约 10 天撑爆) → 改为只拉最新一份。
  # 2026-09-17 (owner "落地", 见 docs/full-catalog-comment-pull-cap300-20260916.md §7):
  #   **分层** —— 元数据 dump **每日**拉 (快照目录内, 跟 data 一起 7 天轮转);
  #   语料全量 dump **每周**一份, 放在 $BASE/full/ (独立 2 份轮转, rotate.sh 管)。
  #   为什么不再拉"最新一份全库": 语料占库体 92% 却可重拉, 每日全量会让运维机先爆。
  # 2026-09-19 (备份静默事故 ②): 生产者**自报**状态 —— 业务机 ops/pg_backup.sh 的
  #   EXIT trap 把 status/stage/rc/detail 写进 data/backups/backup.status。先读它,
  #   这样"生产者死了"和"拉取失败"能被分开说清, 而不是只看到"没拉到东西"。
  PRODSTAT=$(ssh -n $KEY "$BIZ" "cat /opt/vibedollar/data/backups/backup.status 2>/dev/null" 2>/dev/null | tr '\n' ' ')
  echo "  ℹ️ 生产者状态: ${PRODSTAT:-（业务机读不到 backup.status — 可能是旧版脚本或权限）}"
  # 2026-09-19 (备份静默事故 ②): **按龄拉取** —— 原来无条件"拉 meta/ 里最新一份"。
  #   生产者 09-17 起静默死掉时, 它把 **09-17 的旧文件原样抄进 09-18 的日期目录**:
  #   快照照常生成、内容是旧的, 而巡检只看"最新 dump 多旧" → 看起来"今天也备了"。
  #   现在: 用**源文件 mtime** 判龄 (rsync -a 保留 mtime → 龄 = 生产者产出时间),
  #   过旧就**不落盘**, 大声告警 —— 宁可让今天没有快照 (真相), 也不制造
  #   "新日期目录里放旧文件"的假象。阈值与 store_alerts.META_STALE_WARN_H 同口径。
  META_MAX_AGE_H="${META_MAX_AGE_H:-30}"
  NEWMETA=$(ssh -n $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/meta/vibedollar_meta_*.dump 2>/dev/null | head -1")
  if [ -n "$NEWMETA" ]; then
    SRC_EPOCH=$(ssh -n $KEY "$BIZ" "stat -c %Y '$NEWMETA' 2>/dev/null || echo 0")
    AGE_H=$(( ( $(date +%s) - ${SRC_EPOCH:-0} ) / 3600 ))
    if [ "${SRC_EPOCH:-0}" -le 0 ] || [ "$AGE_H" -gt "$META_MAX_AGE_H" ]; then
      echo "  ❌ 元数据 dump 源文件过旧: $(basename "$NEWMETA") (${AGE_H}h > ${META_MAX_AGE_H}h)"
      echo "     → **不落盘** (拒绝'新日期目录里放旧文件'的假象)"
      echo "     → 生产者 = 业务机 cron 03:00 /opt/vibedollar/ops/pg_backup.sh"
      echo "     → 先看上面的'生产者状态'; 再查业务机 data/backups/backup.log"
    else
      rsync -az --timeout=120 -e "ssh $KEY" "$BIZ:$NEWMETA" "$BASE/data/$DATE/pg/" \
        && echo "  ✅ 元数据 dump $(basename "$NEWMETA") (源 ${AGE_H}h 前)" || echo "  ❌ 元数据 dump"
      # 2026-09-17: 同一快照目录**只留最新一份** dump —— 业务机一天可能生成多份 (cron + 手工),
      #   运维侧也可能一天被跑多次 → 否则快照里堆 N 份 (实测 09-17 堆了 2 份),
      #   而巡检有"单快照含 >1 份 dump = 拉取未去重"的不变量 (dumps_per_snap == 1)。
      _old=$(ls -1t "$BASE/data/$DATE/pg/"*.dump 2>/dev/null | tail -n +2)
      if [ -n "$_old" ]; then
        echo "$_old" | xargs -r rm -f
        echo "  🧹 快照内只留最新 1 份 (清掉 $(echo "$_old" | wc -l) 份旧的)"
      fi
    fi
  else
    echo "  ❌ 元数据 dump (业务机 meta/ 里没有可拉的 dump)"
    echo "     → 生产者 = 业务机 cron 03:00 /opt/vibedollar/ops/pg_backup.sh (可能从未跑成)"
  fi

  NEWFULL=$(ssh -n $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/full/vibedollar_full_*.dump 2>/dev/null | head -1")
  if [ -n "$NEWFULL" ]; then
    FB=$(basename "$NEWFULL")
    if [ -f "$BASE/full/$FB" ]; then
      echo "  ⏭️  语料全量已存在 ($FB)"
    else
      mkdir -p "$BASE/full"
      rsync -az --timeout=300 -e "ssh $KEY" "$BIZ:$NEWFULL" "$BASE/full/" \
        && echo "  ✅ 语料全量 dump $FB" || echo "  ❌ 语料全量 dump"
    fi
  else
    echo "  ⚠️  业务机暂无语料全量 dump (周备未跑?)"
  fi
  rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:/opt/vibedollar/site/" "$BASE/data/$DATE/site/" \
    && echo "  ✅ site/" || echo "  ❌ site/"
fi

if [[ "$mode" == "logs" || "$mode" == "all" ]]; then
  echo "[backup] 日志增量 → $BASE/logs/$DATE"
  # 2026-09-12 修正 (实测: runlog_export.tsv 自 09-06 18:10 起恒为 0 字节):
  #   ① 取数改走 **PG**（独立脚本 scripts/ops/export_runlog.py，业务机执行）
  #      —— 旧实现内嵌 python -c 连 SQLite 空壳，导出恒为空；
  #   ② **去掉 `> /dev/null 2>&1`**：原写法把报错也吞了，所以"空文件"看起来像成功。
  #      现在保留 stderr，并用非零退出码判定成败。
  EXPORT_OUT="/tmp/runlog_export.tsv"
  EXPORT_LOG=$(ssh -n $KEY "$BIZ" "/opt/vibedollar/venv/bin/python \
/opt/vibedollar/scripts/ops/export_runlog.py $EXPORT_OUT 25 2>&1")
  EXPORT_RC=$?
  echo "  $EXPORT_LOG" | sed 's/^/    /'
  if [[ $EXPORT_RC -ne 0 ]]; then
    echo "  ❌ run_log 导出失败 (rc=$EXPORT_RC) — 见上行错误"
  else
    rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:$EXPORT_OUT" "$BASE/logs/$DATE/" \
      && echo "  ✅ run_log (25h) → $BASE/logs/$DATE/runlog_export.tsv" || echo "  ❌ run_log 拉取失败"
  fi
  # 服务日志
  ssh $KEY "$BIZ" "sudo journalctl -u mcp-server -u v3-backend --since '25 hours ago' --no-pager 2>/dev/null | tail -2000" \
    > "$BASE/logs/$DATE/services.log" && echo "  ✅ services.log"
fi

echo "[backup] 完成 ($mode)"
