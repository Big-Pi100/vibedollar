#!/bin/bash
echo "=== masked sk- occurrences in legacy dumps ==="
for f in /opt/vibedollar/backup/legacy_tables_20260912_230903.sql /opt/vibedollar/backup/legacy_tables_20260912_212320.sql; do
  echo "-- $f"
  sudo grep -oE 'sk-[A-Za-z0-9_-]{20,}' "$f" 2>/dev/null | awk '{print "   sk-****(len=" length($0) ") sha8=" substr($0,1,3)"?"}' | sort -u | head -5
  sudo grep -oE 'sk-[A-Za-z0-9_-]{20,}' "$f" 2>/dev/null | while read -r k; do printf '%s' "$k" | sha256sum | cut -c1-8; done | sort -u | head -5
done
echo "=== END ==="
