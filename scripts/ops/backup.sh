#!/usr/bin/env bash
# vibedollar 备份 (运维机 43.160.194.26 执行, SSH 到业务机 214.151 拉取)
# 用法: backup.sh data|logs|all
# data: 每日全量 (mcp_store.db + creem_events.db + site/) → backup/data/<date>/
# logs: 每小时增量 (run_log 导出 + 服务日志) → backup/logs/<date>/
# 保留: 7 天滚动 (rotate.sh 由 agent 每日调用)
set -uo pipefail

BIZ="ubuntu@43.160.214.151"
KEY="-i /home/ubuntu/.ssh/vibedollar_ops -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new"
BASE="/opt/vibedollar-ops/backup"
DATE=$(date +%Y%m%d)

mode="${1:-all}"
mkdir -p "$BASE/data/$DATE" "$BASE/logs/$DATE"

if [[ "$mode" == "data" || "$mode" == "all" ]]; then
  echo "[backup] 数据全量 → $BASE/data/$DATE"
  # 2026-09-12 修正: 原来每天 rsync `data/mcp_store.db` —— 生产 2026-08-24 起已切 PG,
  #   该文件只剩 4 KB 空壳, 每天"✅"成功却只备份了个空壳 (假成功)。改为显式报告并跳过;
  #   权威数据备份走下面的 pg dump。
  MSSIZE=$(ssh $KEY "$BIZ" "stat -c%s /opt/vibedollar/data/mcp_store.db 2>/dev/null || echo 0")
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
  # R28 (2026-08-26): PG dump 异地 — 生产权威数据 (原仅业务机本地,
  # 整机丢失即全丢) → 随每日拉取同步 (业务机 7 天轮转 + 运维机保留)
  # 2026-09-12 修正 (实测): 原为 rsync 整个 backups/ 目录 → 业务机"7 天滚动集"
  # 被整套抄进每天的快照目录 = 7× 冗余 (运维机 backup 8.9G, 日增 ~1.1G, 可用 11G,
  # 约 10 天撑爆, 而巡检只看业务机磁盘 → 无人发现)。改为只拉**最新一份** dump:
  # 运维机自留 7 天快照 = 同样 7 天窗口, 体积降 ~7 倍。
  NEWDUMP=$(ssh $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/vibedollar_*.dump 2>/dev/null | head -1")
  if [ -n "$NEWDUMP" ]; then
    rsync -az --timeout=120 -e "ssh $KEY" "$BIZ:$NEWDUMP" "$BASE/data/$DATE/pg/" \
      && echo "  ✅ pg dump $(basename "$NEWDUMP")" || echo "  ❌ pg dump"
  else
    echo "  ❌ pg dump (业务机无 dump 可拉)"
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
  EXPORT_LOG=$(ssh $KEY "$BIZ" "/opt/vibedollar/venv/bin/python \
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
