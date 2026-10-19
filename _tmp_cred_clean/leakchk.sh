#!/bin/bash
echo "variantfile_lines=$(wc -l < /tmp/.vscan.txt)"
echo "=== hits ==="
sudo grep -rlF -f /tmp/.vscan.txt --exclude=.vscan.txt --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev / > /tmp/.vh.txt 2>/dev/null
echo "COUNT=$(wc -l < /tmp/.vh.txt)"
while read -r f; do
  printf '%s' "$f"
  n=0
  while IFS= read -r p; do
    n=$((n+1))
    if sudo grep -qaF -e "$p" "$f" 2>/dev/null; then printf ' HIT_%d' "$n"; fi
  done < /tmp/.vscan.txt
  printf '\n'
done < /tmp/.vh.txt
echo "=== END ==="
