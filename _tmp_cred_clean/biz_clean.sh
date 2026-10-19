#!/bin/bash
set -euo pipefail
export PASS='4d7bcb45f5145f7f351a763afd590af4bac84d3d0c0dfb1bd652187dc08ce7cc'
TS=20260920
BASE=/opt/vibedollar/backup
ENC=$BASE/_encrypted
ALL=/tmp/_old18_all_$TS.txt
REL=/tmp/_old18_rel_$TS.txt
OUT=$ENC/old18-archive-$TS.tar.enc
mkdir -p "$ENC"
awk -v b="$BASE/" 'index($0,b)==1 {print substr($0,length(b)+1)}' "$ALL" > "$REL"
NREL=$(wc -l < "$REL")
echo "BASE_HITS=$NREL"
echo "NON_BASE_HITS:"; grep -v "^$BASE/" "$ALL" || true
NONBASE=$(grep -vc "^$BASE/" "$ALL" || true)
echo "NON_BASE_COUNT=$NONBASE"
tar czf - -C "$BASE" -T "$REL" | openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:PASS -out "$OUT"
chmod 600 "$OUT"; chown root:root "$OUT"
echo "ENC_PATH=$OUT"
echo "ENC_SIZE=$(stat -c%s "$OUT")"
echo "ENC_SHA256=$(sha256sum "$OUT" | cut -c1-64)"
D=$(openssl enc -d -aes-256-cbc -pbkdf2 -pass env:PASS -in "$OUT" | tar tzf - | wc -l)
echo "DECRYPT_LIST_COUNT=$D EXPECT=$NREL"
if [ "$D" != "$NREL" ]; then echo "VERIFY_FAIL"; exit 9; fi
while IFS= read -r rel; do rm -f "$BASE/$rel"; done < "$REL"
rm -f /tmp/insp918.py /tmp/inspect_data.py /tmp/inspect_events.py
rm -f "$ALL" "$REL"
echo "PLAINTEXT_DELETED=ok"
echo "DONE"
