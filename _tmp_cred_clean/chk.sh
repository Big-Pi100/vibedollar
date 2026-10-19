#!/bin/bash
FILES="/opt/vibedollar/backup/legacy_tables_20260912_230903.sql /opt/vibedollar/backup/legacy_tables_20260912_212320.sql /opt/vibedollar/backup/vps-drift-20260905/scripts/backfill_account_kind.py"
echo "=== which pattern matches ==="
for f in $FILES; do
  echo "-- $f"
  echo "   sk-count: $(sudo grep -coE 'sk-[A-Za-z0-9_-]{20,}' "$f" 2>/dev/null)"
  echo "   dsn-count: $(sudo grep -coE '://[^:/[:space:]]+:[^@[:space:]]{6,}@' "$f" 2>/dev/null)"
  echo "   masked hosts: $(sudo grep -oE '@[A-Za-z0-9._-]+' "$f" 2>/dev/null | sort -u | head -5 | tr '\n' ' ')"
  echo "   masked dsn: $(sudo grep -oE '://[^:/[:space:]]+:[^@[:space:]]{6,}@' "$f" 2>/dev/null | sed -E 's/:[^:@]+@/****@/' | sort -u | head -3 | tr '\n' ' ')"
done
echo "=== ops refined 664 scan (exclude caches) ==="
sudo find /opt /etc /root /home /srv /var/www /usr/local -xdev -type f -perm /022 -not -path '*/node_modules/*' -not -path '*/.npm/*' -not -path '*/.cache/*' -not -path '*/.git/*' 2>/dev/null | while read -r f; do
  if sudo grep -qIE 'sk-[A-Za-z0-9_-]{20,}|://[^:/[:space:]]+:[^@[:space:]]{6,}@' "$f" 2>/dev/null; then sudo stat -c '%a %8s %n' "$f"; fi
done | head -25
echo "=== END ==="
