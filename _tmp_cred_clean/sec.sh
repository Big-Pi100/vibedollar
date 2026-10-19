#!/bin/bash
echo "=== 664/666 files with a REAL secret value (sk- key or DSN shape) ==="
sudo find /opt /etc /root /home /srv /var/www /usr/local -xdev -type f -perm /022 \
  -not -path '*/venv/*' -not -path '*/node_modules/*' -not -path '*/site-packages/*' -not -path '*/.git/*' \
  -not -path '*/backup/data/*' 2>/dev/null > /tmp/_w.txt
echo "world/group-writable file count: $(wc -l < /tmp/_w.txt)"
sudo grep -lIE 'sk-[A-Za-z0-9_-]{20,}|://[^:/[:space:]]+:[^@[:space:]]{6,}@' $(cat /tmp/_w.txt | tr '\n' ' ') 2>/dev/null | head -30
echo "--- done ---"
rm -f /tmp/_w.txt
