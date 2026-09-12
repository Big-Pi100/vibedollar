#!/bin/bash
# deploy_to_ops.sh — 把运维侧脚本从仓库装到**运维机** `/opt/vibedollar-ops/scripts/`
#
# 为什么需要这个脚本: 运维机 (43.160.194.26) 只有你手上的钥匙能进 (开发机/业务机都没权限),
# 而这几支脚本又必须待在运维机 (owner 定调: 运维脚本只待在运维机 —— 见同目录 README.md)。
# 于是把"部署"做成**一条命令**: 备份 → 安装 → 双端校验 → 渲染冒烟。
#
# 用法 (在运维机上, 仓库任意位置):
#   bash deploy_to_ops.sh                 # 源 = 本脚本所在目录
#   bash deploy_to_ops.sh /path/to/scripts/ops   # 指定源目录
#   DRY=1 bash deploy_to_ops.sh           # 只打印将做什么
set -uo pipefail

SRC="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
DST="${OPS_DIR:-/opt/vibedollar-ops/scripts}"
TS=$(date '+%Y%m%d_%H%M%S')
FILES=(inspect.py backup.sh rotate.sh)
DIRS=(agent)

echo "源: $SRC"
echo "目标: $DST"
[ -d "$SRC" ] || { echo "✗ 源目录不存在"; exit 1; }
[ -d "$DST" ] || { echo "✗ 目标目录不存在 ($DST) —— 确认这是运维机"; exit 1; }
command -v python3 >/dev/null || { echo "✗ 缺 python3"; exit 1; }

echo "=== ① 备份 ==="
if [ "${DRY:-0}" = "1" ]; then
  echo "  (dry) tar -czf $DST.bak_$TS.tar.gz -C $(dirname "$DST") $(basename "$DST")"
else
  tar -czf "$DST.bak_$TS.tar.gz" -C "$(dirname "$DST")" "$(basename "$DST")" 2>/dev/null \
    && echo "  备份 $DST.bak_$TS.tar.gz"
fi

echo "=== ② 安装 ==="
for f in "${FILES[@]}"; do
  [ -f "$SRC/$f" ] || { echo "  ⚠️ 源缺 $f (跳过)"; continue; }
  if [ "${DRY:-0}" = "1" ]; then echo "  (dry) install $f"; continue; fi
  install -m 755 "$SRC/$f" "$DST/$f" && echo "  ✅ $f"
done
for d in "${DIRS[@]}"; do
  [ -d "$SRC/$d" ] || continue
  if [ "${DRY:-0}" = "1" ]; then echo "  (dry) rsync $d/"; continue; fi
  mkdir -p "$DST/$d"
  cp -a "$SRC/$d/." "$DST/$d/" && echo "  ✅ $d/ ($(ls -1 "$SRC/$d" | tr '\n' ' '))"
done

echo "=== ③ 校验 (md5 + 语法) ==="
for f in "${FILES[@]}"; do
  [ -f "$SRC/$f" ] || continue
  a=$(md5sum "$SRC/$f" | cut -d' ' -f1); b=$(md5sum "$DST/$f" 2>/dev/null | cut -d' ' -f1)
  [ "$a" = "$b" ] && echo "  ✅ $f ($a)" || echo "  ✗ $f 不一致 ($a vs $b)"
done
python3 -m py_compile "$DST/inspect.py" && echo "  ✅ inspect.py 语法 OK"
bash -n "$DST/backup.sh" && echo "  ✅ backup.sh 语法 OK"

echo "=== ④ 渲染冒烟 (SSH 抓真 JSON → 出报告, 不发信) ==="
cd "$DST" && python3 - <<'PY'
import importlib.util, subprocess, sys, os
spec = importlib.util.spec_from_file_location("insp", os.path.join(os.getcwd(), "inspect.py"))
m = importlib.util.module_from_spec(spec); sys.modules["insp"] = m
spec.loader.exec_module(m)
m.send_mail = lambda *a, **k: None          # 冒烟不发信
try:
    m.main()
    print("  ✅ 报告渲染成功 (未发信)")
except SystemExit:
    pass
except Exception as e:
    print("  ✗ 渲染失败:", str(e)[:160])
PY

echo "=== ⑤ 完成 ==="
echo "  巡检由 cron 触发 (见 AGENTS.md: 每小时一次); 回滚: tar xzf $DST.bak_$TS.tar.gz -C $(dirname "$DST")"
