#!/bin/bash
set -euo pipefail
export PASS='4d7bcb45f5145f7f351a763afd590af4bac84d3d0c0dfb1bd652187dc08ce7cc'
HITS=/tmp/.vscan_hits.txt
ENC=/opt/vibedollar/backup/_encrypted/old18-archive-remnant-20260920.tar.enc
VF=/tmp/.vscan.txt
LIST=/tmp/_rem_list.txt
grep -v '^/var/log/auth.log.1$' "$HITS" | grep -v '^/tmp/.vscan' > "$LIST"
N=$(wc -l < "$LIST")
echo "REMNANT_FILES=$N"
sed 's#^/##' "$LIST" > /tmp/_rem_rel.txt
tar czf - -C / -T /tmp/_rem_rel.txt | openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:PASS -out "$ENC"
chmod 600 "$ENC"
echo "ENC_PATH=$ENC"
echo "ENC_SIZE=$(stat -c%s "$ENC")"
echo "ENC_SHA256=$(sha256sum "$ENC" | cut -c1-64)"
D=$(openssl enc -d -aes-256-cbc -pbkdf2 -pass env:PASS -in "$ENC" | tar tzf - | wc -l)
echo "DECRYPT_LIST_COUNT=$D EXPECT=$N"
[ "$D" = "$N" ] || { echo VERIFY_FAIL; exit 9; }
while IFS= read -r p; do rm -f "$p"; done < "$LIST"
LIT=$(head -1 "$VF")
b=$(sudo grep -acF "$LIT" /var/log/auth.log.1 || true)
sudo sed -i "s/$LIT/<OLD18-PW-REMOVED>/g" /var/log/auth.log.1
a=$(sudo grep -acF "$LIT" /var/log/auth.log.1 || true)
echo "AUTHLOG_REDACT before=$b after=$a"
rm -f "$LIST" /tmp/_rem_rel.txt "$HITS"
echo DONE
