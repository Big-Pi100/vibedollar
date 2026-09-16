#!/bin/bash
# deploy_to_ops.sh — 把运维侧脚本从仓库装到**运维机** `/opt/vibedollar-ops/scripts/`
#
# 为什么需要这个脚本: 运维机 (43.160.194.26) 只有你手上的钥匙能进 (开发机/业务机都没权限),
# 而这几支脚本又必须待在运维机 (owner 定调: 运维脚本只待在运维机 —— 见同目录 README.md)。
# 于是把"部署"做成**一条命令**: 备份 → 归一化 → 安装 → 双端校验 → 渲染冒烟。
#
# 用法 (在运维机上, 仓库任意位置):
#   bash deploy_to_ops.sh                 # 源 = 本脚本所在目录
#   bash deploy_to_ops.sh /path/to/scripts/ops   # 指定源目录
#   DRY=1 bash deploy_to_ops.sh           # 只打印将做什么
set -uo pipefail

SRC="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
DST="${OPS_DIR:-/opt/vibedollar-ops/scripts}"
TS=$(date '+%Y%m%d_%H%M%S')
FILES=(inspect.py backup.sh rotate.sh ops_check.py inspect_schema.py store_alerts.py)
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

# ② 暂存 + 行尾归一化 (2026-09-12)
# 仓库在 Windows 上 core.autocrlf=true → 工作副本里 14 支 .sh 有 7 支是 CRLF, 而
# CRLF 的 shell 脚本传上 Linux 直接 `syntax error near unexpected token '$'do\r''`
# (实测: rotate.sh)。所以**先归一化再安装**, 并把"哪些文件原来是 CRLF"打出来 ——
# 让这个仓库卫生问题保持可见, 而不是靠每次记得手工 sed。
STG=$(mktemp -d)
trap 'rm -rf "$STG"' EXIT
echo "=== ② 暂存 + 行尾归一化 ==="
cp -a "$SRC/." "$STG/"
CRLF=$(find "$STG" -type f \( -name '*.sh' -o -name '*.py' \) -exec grep -lU $'\r' {} + 2>/dev/null | sed "s|$STG/||" | tr '\n' ' ')
if [ -n "$CRLF" ]; then
  echo "  ⚠️ 源里这些文件是 CRLF, 已归一化为 LF: $CRLF"
  find "$STG" -type f \( -name '*.sh' -o -name '*.py' \) -exec sed -i 's/\r$//' {} +
else
  echo "  ✅ 源全部已是 LF"
fi

echo "=== ③ 安装 ==="
for f in "${FILES[@]}"; do
  [ -f "$STG/$f" ] || { echo "  ⚠️ 源缺 $f (跳过)"; continue; }
  if [ "${DRY:-0}" = "1" ]; then echo "  (dry) install $f"; continue; fi
  install -m 755 "$STG/$f" "$DST/$f" && echo "  ✅ $f"
done
for d in "${DIRS[@]}"; do
  [ -d "$STG/$d" ] || continue
  if [ "${DRY:-0}" = "1" ]; then echo "  (dry) rsync $d/"; continue; fi
  mkdir -p "$DST/$d"
  cp -a "$STG/$d/." "$DST/$d/" && echo "  ✅ $d/ ($(ls -1 "$STG/$d" | tr '\n' ' '))"
done

echo "=== ④ 校验 (md5 对暂存版 + 语法) ==="
for f in "${FILES[@]}"; do
  [ -f "$STG/$f" ] || continue
  a=$(md5sum "$STG/$f" | cut -d' ' -f1); b=$(md5sum "$DST/$f" 2>/dev/null | cut -d' ' -f1)
  [ "$a" = "$b" ] && echo "  ✅ $f ($a)" || echo "  ✗ $f 不一致 ($a vs $b)"
done
python3 -m py_compile "$DST/inspect.py" && echo "  ✅ inspect.py 语法 OK"
for f in "$DST"/*.sh; do bash -n "$f" && echo "  ✅ $(basename "$f") 语法 OK"; done

echo "=== ⑤ 渲染冒烟 (SSH 抓真 JSON → 出报告, 不发信) ==="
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

echo "=== ⑥ 完成 ==="
echo "  巡检由 cron 触发 (见 AGENTS.md: 每小时一次); 回滚: tar xzf $DST.bak_$TS.tar.gz -C $(dirname "$DST")"
