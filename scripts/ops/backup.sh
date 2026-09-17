#!/usr/bin/env bash
# vibedollar 备份 (运维机 43.160.194.26 执行, SSH 到业务机 214.151 拉取)
# 用法: backup.sh data|logs|all
# data: 每日 (元数据 dump + creem_events.db + site/) → backup/data/<date>/;
#       语料全量 dump (每周一份) → backup/full/ (2 份轮转) — 2026-09-17 分层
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
  # R28 (2026-08-26): PG dump 异地 — 生产权威数据 (原仅业务机本地, 整机丢失即全丢)。
  # 2026-09-12 修正: 原为 rsync 整个 backups/ 目录 → 业务机"7 天滚动集"被整套抄进
  #   每天的快照目录 = 7× 冗余 (运维机 8.9G/日增 1.1G/约 10 天撑爆) → 改为只拉最新一份。
  # 2026-09-17 (owner "落地", 见 docs/full-catalog-comment-pull-cap300-20260916.md §7):
  #   **分层** —— 元数据 dump **每日**拉 (快照目录内, 跟 data 一起 7 天轮转);
  #   语料全量 dump **每周**一份, 放在 $BASE/full/ (独立 2 份轮转, rotate.sh 管)。
  #   为什么不再拉"最新一份全库": 语料占库体 92% 却可重拉, 每日全量会让运维机先爆。
  NEWMETA=$(ssh $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/meta/vibedollar_meta_*.dump 2>/dev/null | head -1")
  if [ -n "$NEWMETA" ]; then
    rsync -az --timeout=120 -e "ssh $KEY" "$BIZ:$NEWMETA" "$BASE/data/$DATE/pg/" \
      && echo "  ✅ 元数据 dump $(basename "$NEWMETA")" || echo "  ❌ 元数据 dump"
    # 2026-09-17: 同一快照目录**只留最新一份** dump —— 业务机一天可能生成多份 (cron + 手工),
    #   运维侧也可能一天被跑多次 → 否则快照里堆 N 份 (实测 09-17 堆了 2 份),
    #   而巡检有"单快照含 >1 份 dump = 拉取未去重"的不变量 (dumps_per_snap == 1)。
    _old=$(ls -1t "$BASE/data/$DATE/pg/"*.dump 2>/dev/null | tail -n +2)
    if [ -n "$_old" ]; then
      echo "$_old" | xargs -r rm -f
      echo "  🧹 快照内只留最新 1 份 (清掉 $(echo "$_old" | wc -l) 份旧的)"
    fi
  else
    echo "  ❌ 元数据 dump (业务机 meta/ 里没有可拉的 dump)"
  fi
  NEWFULL=$(ssh $KEY "$BIZ" "ls -1t /opt/vibedollar/data/backups/full/vibedollar_full_*.dump 2>/dev/null | head -1")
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
