#!/bin/bash
# 2026-09-13 ③: 枚举门槛 5000 → 50 (crontab 里的月度枚举) + 备份
set -u
TS=$(date +%Y%m%d_%H%M%S)
mkdir -p /opt/vibedollar/backup
crontab -l > "/opt/vibedollar/backup/crontab.ubuntu.$TS.bak" && \
  echo "crontab 备份: /opt/vibedollar/backup/crontab.ubuntu.$TS.bak"
echo "--- 改动前:"
crontab -l | grep -n "sub_catalog\|--min 5000" || echo "(无匹配)"
python3 - <<'PY'
import subprocess
cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
out, hit = [], 0
for l in cur.splitlines():
    if "sub_catalog.py" in l and "--min 5000" in l:
        l = l.replace("--min 5000", "--min 50")
        l += "  # [2026-09-13 owner: 枚举门槛 5000→50; 注意 C2 待补量会大涨 + 接力阶段1 门控需同步放宽]"
        hit += 1
    out.append(l)
open("/tmp/crontab.new", "w").write("\n".join(out) + "\n")
print("改写行数:", hit)
PY
crontab /tmp/crontab.new
echo "--- 改动后:"
crontab -l | grep -n "sub_catalog" || echo "(无匹配)"
echo "--- crontab 可读性复核 (总行数)"
crontab -l | wc -l
