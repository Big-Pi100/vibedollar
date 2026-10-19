#!/bin/bash
echo "=== targeted stat ==="
for f in /root/.workbuddy/skills/anysearch/.env /home/ubuntu/.workbuddy/skills/anysearch/.env /opt/vibedollar/.env /opt/vibedollar/creem_payment/.env /root/pg_pw_rollback_20260919_183729.txt /opt/vibedollar-ops/.env /opt/vibedollar-ops/.env.agent; do
  if sudo test -e "$f"; then sudo stat -c '%a %U:%G %s %n' "$f"; else echo "ABSENT $f"; fi
done
echo "=== cred-shaped files, any perms (excl venv/node_modules/site-packages) ==="
sudo find /opt /etc /root /home /srv /var/www /usr/local -xdev -type f \( -name '.env' -o -name '*.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' -o -name '.pgpass' -o -name '.netrc' -o -name 'credentials*' -o -name '*secret*' \) -not -path '*/venv/*' -not -path '*/node_modules/*' -not -path '*/site-packages/*' -printf '%m %u:%g %8s %p\n' 2>/dev/null | sort -k4 | head -50
echo "=== group/other-WRITABLE config files (excl venv/node_modules) ==="
sudo find /opt /etc /root /home /srv /var/www /usr/local -xdev -type f -perm /022 -not -path '*/venv/*' -not -path '*/node_modules/*' -not -path '*/site-packages/*' -not -path '*/.git/*' -printf '%m %u:%g %8s %p\n' 2>/dev/null | head -40
echo "=== END ==="
