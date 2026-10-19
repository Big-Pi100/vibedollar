#!/bin/bash
echo "=== ls ==="
ls -la --time-style=long-iso /tmp/ops_src_r2/ /tmp/ops_sync/ /tmp/ops_stage_bodyfix/ 2>&1 | head -40
echo "=== referencing configs ==="
grep -rl 'ops_src_r2\|ops_sync\|ops_stage_bodyfix' /etc/cron.d /etc/crontab /var/spool/cron /opt/vibedollar-ops 2>/dev/null | head -10
echo "=== running procs ==="
pgrep -af 'ops_check|ops_sync' | head -10
echo "=== END ==="
