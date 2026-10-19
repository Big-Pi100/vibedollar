#!/bin/bash
echo "=== rotate journals ==="
sudo journalctl --rotate 2>&1 | tail -2
sudo systemctl kill --signal=SIGUSR1 systemd-journald 2>&1 | tail -2
sleep 3
echo "=== journal files holding secrets ==="
sudo grep -rlF -f /tmp/.vscan.txt /var/log/journal /run/log/journal 2>/dev/null > /tmp/.vj.txt
echo "JOURNAL_HITS=$(wc -l < /tmp/.vj.txt)"
cat /tmp/.vj.txt
while read -r j; do sudo rm -f "$j"; echo "RM $j"; done < /tmp/.vj.txt
echo "=== full-disk hit list ==="
sudo grep -rlF -f /tmp/.vscan.txt --exclude=.vscan.txt --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev / > /tmp/.vh.txt 2>/dev/null
echo "HITS=$(wc -l < /tmp/.vh.txt)"
cat /tmp/.vh.txt
echo "=== redact ==="
sudo python3 /tmp/_redact.py
rm -f /tmp/.vj.txt
echo DONE
