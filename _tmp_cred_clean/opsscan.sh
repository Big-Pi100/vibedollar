#!/bin/bash
sudo find /opt /etc /root /home /srv /var/www /usr/local -xdev -type f -perm /022 \
  -not -path '*/node_modules/*' -not -path '*/.npm/*' -not -path '*/.cache/*' -not -path '*/.git/*' \
  -not -path '*/venv/*' -not -path '*/site-packages/*' 2>/dev/null > /tmp/_wl.txt
echo "candidates=$(wc -l < /tmp/_wl.txt)"
while read -r f; do
  if sudo grep -qIE 'sk-[A-Za-z0-9_-]{20,}|://[^:/[:space:]]+:[^@[:space:]]{6,}@' "$f" 2>/dev/null; then sudo stat -c '%a %8s %n' "$f"; fi
done < /tmp/_wl.txt | head -30
rm -f /tmp/_wl.txt
echo "=== END ==="
