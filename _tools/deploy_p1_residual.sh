#!/bin/bash
# 残留补齐部署 + 重启 + 在线测试
set -uo pipefail
TS=$(date +%Y%m%d_%H%M%S)
BK=/opt/vibedollar/backup/pre_p1resid_$TS
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"
FILES="vibedollar_v2/pipeline/sub_safety.py vibedollar_v2/pipeline/post_store.py vibedollar_v2/pipeline/providers/arctic_shift_provider.py vibedollar_v2/v3_scheduler.py _tools/test_sub_safety.py"

echo "=== [0] 重启前状态 ==="
$PG -c "SELECT 'lock_waiters=' || count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'"
$PG -c "SELECT 'long_xact_gt30s=' || count(*) FROM pg_stat_activity WHERE datname='vibedollar' AND xact_start IS NOT NULL AND now()-xact_start > interval '30 seconds'"
pgrep -af 'shallow_pool_sweep|sub_catalog.py' | head -3

echo
echo "=== [1] 备份 + 部署 + 双端 md5 + 线上 compile ==="
sudo mkdir -p "$BK" || exit 1
cd /opt/vibedollar
for f in $FILES; do
  b=$(basename "$f")
  [ -f "/opt/vibedollar/$f" ] && sudo cp "/opt/vibedollar/$f" "$BK/$b"
  [ -f "/tmp/$b" ] || { echo "  ✗ /tmp/$b 缺失"; exit 1; }
  sudo cp "/tmp/$b" "/opt/vibedollar/$f" || exit 1
  m1=$(md5sum "/tmp/$b" | cut -d' ' -f1); m2=$(md5sum "/opt/vibedollar/$f" | cut -d' ' -f1)
  if [ "$m1" = "$m2" ]; then echo "  OK   $b  $m1"; else echo "  MISMATCH $b"; exit 1; fi
done
sudo chmod 644 /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py /opt/vibedollar/_tools/test_sub_safety.py
$PY -m py_compile $FILES && echo "  remote compile OK" || { echo "  COMPILE FAILED"; exit 1; }

echo
echo "=== [2] 重启 mcp-server + v3-backend ==="
sudo systemctl restart mcp-server && echo "  mcp-server ok"
sleep 3
sudo systemctl restart v3-backend && echo "  v3-backend ok"
sleep 5
for s in mcp-server v3-backend internal_api ops-server pool-phase; do
  printf "  %-14s %s\n" "$s" "$(systemctl is-active $s 2>/dev/null)"
done

echo
echo "=== [3] 新列是否就位 (mcp-server 启动时 ensure_schema) ==="
$PG -c "SELECT 'sub_safety_cols=' || count(*) FROM information_schema.columns WHERE table_name='sub_safety'"
$PG -c "SELECT '  sr_cols: ' || coalesce(string_agg(column_name, ',' ORDER BY column_name), '(none)') FROM information_schema.columns WHERE table_name='sub_safety' AND column_name LIKE 'sr_%'"

echo
echo "=== [4] 在线测试 (含 flair/parent_id 端到端探针 + 政策元数据) ==="
PYTHONPATH=/opt/vibedollar $PY _tools/test_sub_safety.py --live 2>&1 | tail -45

echo
echo "=== [5] 备份目录 ==="
ls "$BK" | tr '\n' ' '; echo
