#!/bin/bash
echo "=== all .env under workbuddy dirs ==="
sudo find /root /home -xdev -path '*/.workbuddy/*' -name '.env*' -printf '%m %u:%g %8s %p\n' 2>/dev/null
echo "=== 664/666 files containing credential-ish content (excl venv/node_modules/.git/pycache) ==="
sudo grep -rlIE '(_KEY|_SECRET|_TOKEN|PASSWORD|PASSWD|APIKEY|api_key|secret_key)[[:space:]]*[:=]' /opt /etc /root /home /srv /var/www /usr/local --include='*' -s 2>/dev/null \
 | grep -vE '/(venv|node_modules|site-packages|\.git|__pycache__|dist|build)/' | head -40 > /tmp/_cred_files.txt
wc -l < /tmp/_cred_files.txt
while read -r f; do printf '%s %s\n' "$(sudo stat -c '%a %U:%g' "$f" 2>/dev/null)" "$f"; done < /tmp/_cred_files.txt | sort | head -40
rm -f /tmp/_cred_files.txt
echo "=== ops canonical ops_check ==="
ls -l /opt/vibedollar-ops/ops_check.py /opt/vibedollar-ops/health_check_pg.py 2>&1 | head
echo "=== END ==="
