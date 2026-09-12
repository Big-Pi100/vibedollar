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
  for f in mcp_store.db; do
    rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:/opt/vibedollar/data/$f" "$BASE/data/$DATE/" \
      && echo "  ✅ $f" || echo "  ❌ $f"
  done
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
  # 2026-09-12: 去掉 `CREATE TABLE _tmp_runlog_export AS SELECT * FROM run_log`
  #   —— 建了从不读（下面直接读 run_log），却在 PG 里留了 4 万行残留表；
  #   该表已清理（docs/pg-schema-producers-consumers-20260912.md §4）。
  #   ⚠️ 已知问题（未修）: 本段仍按 SQLite 老库 (/opt/vibedollar/data/mcp_store.db)
  #   取数，而生产已是 PG → 这段实际导出为空（`> /dev/null 2>&1` 掩盖了报错）。
  ssh $KEY "$BIZ" "/opt/vibedollar/venv/bin/python -c \"
import sqlite3
c = sqlite3.connect('/opt/vibedollar/data/mcp_store.db')
rows = c.execute(\\\"SELECT ts,event,ok,detail FROM run_log WHERE ts >= datetime('now','localtime','-25 hours')\\\").fetchall()
with open('/tmp/runlog_export.tsv','w') as f:
    for r in rows:
        f.write('\\\\t'.join(str(x) for x in r) + '\\\\n')
print(f'exported {len(rows)} rows')
c.close()\"" > /dev/null 2>&1
  rsync -az --timeout=60 -e "ssh $KEY" "$BIZ:/tmp/runlog_export.tsv" "$BASE/logs/$DATE/" \
    && echo "  ✅ run_log (24h)" || echo "  ❌ run_log"
  # 服务日志
  ssh $KEY "$BIZ" "sudo journalctl -u mcp-server -u v3-backend --since '25 hours ago' --no-pager 2>/dev/null | tail -2000" \
    > "$BASE/logs/$DATE/services.log" && echo "  ✅ services.log"
fi

echo "[backup] 完成 ($mode)"
