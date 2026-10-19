#!/bin/bash
base64 -d < /tmp/.vscan.b64 | tr -d '\r' > /tmp/.vscan.txt
chmod 600 /tmp/.vscan.txt
echo "lines=$(wc -l < /tmp/.vscan.txt)"
cut -c1-1 /tmp/.vscan.txt >/dev/null
awk '{ printf "line %d len %d\n", NR, length($0) }' /tmp/.vscan.txt
rm -f /tmp/.vscan.b64
