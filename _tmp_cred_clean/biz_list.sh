#!/bin/bash
printf %s dmliZWRvbGxhcl9wZ18yMDI2CmRtbGlaV1J2Ykd4aGNsOXdaMTh5TURJMgo= | base64 -d > /tmp/.vscan.txt
chmod 600 /tmp/.vscan.txt
sudo grep -rlF -f /tmp/.vscan.txt --exclude=.vscan.txt --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev / > /tmp/.vh.txt 2>/dev/null
echo "COUNT=$(wc -l < /tmp/.vh.txt)"
while read -r f; do sudo stat -c '%a %8s %n' "$f"; done < /tmp/.vh.txt
rm -f /tmp/.vscan.txt /tmp/.vh.txt
echo REMOVED
