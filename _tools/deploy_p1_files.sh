#!/bin/bash
# 触达助手 P1 部署 (文件级) — 只复制文件, 不重启 (重启另一步)
# 备份 + 双端 md5 核对。ASCII only。
set -uo pipefail
TS=$(date +%Y%m%d_%H%M%S)
BK=/opt/vibedollar/backup/pre_p1_$TS
PY=/opt/vibedollar/venv/bin/python

sudo mkdir -p "$BK" || exit 1

FILES="vibedollar_v2/pipeline/sub_safety.py vibedollar_v2/pipeline/sub_pull.py vibedollar_v2/pipeline/post_store.py vibedollar_v2/mcp_server.py"

echo "=== [1] 备份现有文件 -> $BK ==="
for f in $FILES; do
  if [ -f "/opt/vibedollar/$f" ]; then
    sudo cp "/opt/vibedollar/$f" "$BK/$(basename $f)" || exit 1
    echo "  backed up $f"
  else
    echo "  (new file, no backup needed) $f"
  fi
done

echo
echo "=== [2] 复制新文件 (从 /tmp) ==="
for f in $FILES; do
  b=$(basename "$f")
  if [ ! -f "/tmp/$b" ]; then echo "  ✗ /tmp/$b 缺失"; exit 1; fi
  sudo cp "/tmp/$b" "/opt/vibedollar/$f" || exit 1
  echo "  deployed $f"
done
sudo chmod 644 /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py 2>/dev/null || true

echo
echo "=== [3] 双端 md5 (新文件 vs /tmp 源) ==="
for f in $FILES; do
  b=$(basename "$f")
  m1=$(md5sum "/tmp/$b" | cut -d' ' -f1)
  m2=$(md5sum "/opt/vibedollar/$f" | cut -d' ' -f1)
  if [ "$m1" = "$m2" ]; then echo "  OK   $b  $m1"; else echo "  MISMATCH $b tmp=$m1 live=$m2"; exit 1; fi
done

echo
echo "=== [4] 线上 py_compile ==="
cd /opt/vibedollar
$PY -m py_compile $FILES && echo "  compile OK" || { echo "  COMPILE FAILED"; exit 1; }

echo
echo "=== [5] 备份目录 ==="
ls -la "$BK" | tail -6
