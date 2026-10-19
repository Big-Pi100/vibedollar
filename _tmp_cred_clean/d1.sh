#!/bin/bash
set -u
RB=/root/pg_pw_rollback_20260919_183729.txt
echo "== rollback record =="
sudo test -f "$RB" && echo "EXISTS size=$(sudo stat -c%s "$RB") mode=$(sudo stat -c%a "$RB")" || echo MISSING
echo "-- masked structure (alnum runs >=6 collapsed) --"
sudo perl -ne 's/[A-Za-z0-9]{6,}/"****(".length($&).")"/ge; print' "$RB" | head -30
echo "-- candidate 18-char tokens --"
sudo perl -ne 'while(/\b([A-Za-z0-9]{18})\b/g){print "$1\n"}' "$RB" | sort -u > /tmp/_c18.txt
echo "count=$(wc -l < /tmp/_c18.txt)"
awk '{cls=($0 ~ /^[A-Za-z0-9]{18}$/)?"ALNUM18":(($0 ~ /^[0-9]+$/ && length($0)==14)?"TIMESTAMP":"OTHER"); print length($0), cls}' /tmp/_c18.txt | sort | uniq -c
echo "-- sha256 prefixes --"
while read -r t; do printf '%s %s\n' "$(printf %s "$t" | sha256sum | cut -c1-6)" "${#t}"; done < /tmp/_c18.txt
rm -f /tmp/_c18.txt
echo "== sudo -n =="; sudo -n true && echo "sudo_n_ok"
