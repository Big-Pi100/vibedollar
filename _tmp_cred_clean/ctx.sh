#!/bin/bash
for f in /var/log/auth.log.1 /var/log/journal/fd410411419d40079742fdbc36dec028/user-1000@17146409ba5b4aefa67148896c12c9ea-0000000000046933-000659cc9023ee40.journal /var/log/journal/fd410411419d40079742fdbc36dec028/user-1000@17146409ba5b4aefa67148896c12c9ea-00000000000a1b5f-00065aa0beecfcf8.journal; do
  echo "== $f size=$(sudo stat -c%s "$f" 2>/dev/null)"
  echo "   literal_count=$(sudo grep -acF 'vibedollar_pg_2026' "$f" 2>/dev/null)"
  echo "   b64_count=$(sudo grep -acF 'dmliZWRvbGxhcl9wZ18yMDI2' "$f" 2>/dev/null)"
  sudo grep -aoF -m2 -e 'vibedollar_pg_2026' "$f" 2>/dev/null | wc -l
  echo "   masked_context:"
  sudo grep -aoE '.{0,60}'"$(printf %s 'vibedollar_pg_2026')"'.{0,40}' "$f" 2>/dev/null | head -2 | sed -E "s/vibedollar_pg_2026/<<OLD18-PW>>/g; s/[A-Za-z0-9_-]{24,}/<TOK>/g"
done
echo "=== END ==="
