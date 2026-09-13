#!/bin/bash
# 重新部署修好 fetchone 的 sub_safety.py + 复测 ④ 正文可得性
set -uo pipefail
sudo cp /tmp/sub_safety.py /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py || exit 1
echo "remote_md5=$(md5sum /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py | cut -d' ' -f1)"
cd /opt/vibedollar
PYTHONPATH=/opt/vibedollar /opt/vibedollar/venv/bin/python _tools/verify_avail.py
