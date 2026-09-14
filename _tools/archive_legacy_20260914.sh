#!/bin/bash
# 归档 4 个遗留重复文件 (9/5 架构清理的残余; 零引用) — 移动而非删除, 双端 md5 核对
set -uo pipefail
ROOT=/opt/vibedollar
DEST=$ROOT/backup/legacy_20260914
FILES="vibedollar_v2/pipeline/mcp_server.py vibedollar_v2/pipeline/pdm_r13.py vibedollar_v2/v3s_r15.py vibedollar_v2/v3s_r16.py"

echo "=== [1] 归档前: 引用复核 (应无输出) ==="
grep -rln 'pdm_r13\|pipeline\.mcp_server\|v3s_r15\|v3s_r16' "$ROOT" --include='*.py' --include='*.sh' --include='*.service' 2>/dev/null | grep -v "$DEST" | head -5
echo "  (以上为空 = 无任何代码引用它们)"

echo
echo "=== [2] 建归档目录 ==="
sudo mkdir -p "$DEST/pipeline" || exit 1

echo
echo "=== [3] 移动 + 双端 md5 ==="
for f in $FILES; do
  src="$ROOT/$f"
  if [ ! -f "$src" ]; then echo "  (不存在, 跳过) $f"; continue; fi
  m1=$(md5sum "$src" | cut -d' ' -f1)
  case "$f" in
    vibedollar_v2/pipeline/*) tgt="$DEST/pipeline/$(basename "$f")" ;;
    *) tgt="$DEST/$(basename "$f")" ;;
  esac
  sudo mv "$src" "$tgt" || { echo "  ✗ 移动失败 $f"; exit 1; }
  m2=$(md5sum "$tgt" | cut -d' ' -f1)
  if [ "$m1" = "$m2" ]; then echo "  OK   $(basename "$f")  $m1  -> ${tgt#$ROOT/}"; else echo "  MISMATCH $(basename "$f")"; fi
done

echo
echo "=== [4] 清对应 __pycache__ (.pyc 无 .py 不可导入, 但留着碍眼) ==="
sudo rm -f "$ROOT"/vibedollar_v2/pipeline/__pycache__/mcp_server.*.pyc \
           "$ROOT"/vibedollar_v2/pipeline/__pycache__/pdm_r13.*.pyc \
           "$ROOT"/vibedollar_v2/__pycache__/v3s_r15.*.pyc \
           "$ROOT"/vibedollar_v2/__pycache__/v3s_r16.*.pyc 2>/dev/null
echo "  done"

echo
echo "=== [5] 复核: 活树里已无这些文件 ==="
for f in $FILES; do
  if [ -f "$ROOT/$f" ]; then echo "  ✗ 仍在: $f"; else echo "  ✓ 已移出: $f"; fi
done

echo
echo "=== [6] 归档内容 ==="
ls -la "$DEST" "$DEST/pipeline" 2>/dev/null | grep -E '\.py$'

echo
echo "=== [7] 服务 + 线上枚举 (应从 15 处/4 缺口 → 10 处/0 缺口) ==="
systemctl is-active mcp-server v3-backend internal_api ops-server pool-phase | tr '\n' ' '; echo
cd "$ROOT" && PYTHONPATH="$ROOT" "$ROOT/venv/bin/python" _tools/enum_explicit_columns.py --check 2>&1 | tail -2
