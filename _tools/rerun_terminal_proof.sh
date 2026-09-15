#!/bin/bash
# 2026-09-13 重跑终态清理反证 (从仓库目录跑, 路径才对) — 探针行自清
set -u
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
mkdir -p /opt/vibedollar/_tools
CP /tmp/test_terminal_cleanup.py /opt/vibedollar/_tools/test_terminal_cleanup.py
cd /opt/vibedollar
echo "=== 反证前"
Q "SELECT 'expired='||count(*)||' (其中>90天='||count(*) FILTER (WHERE delivered_at<>'' AND delivered_at < to_char(now()-interval '90 day','YYYY-MM-DD HH24:MI:SS'))||')' FROM lead_pool WHERE status='expired'"
Q "SELECT 'closed='||count(*)||' (其中>90天='||count(*) FILTER (WHERE delivered_at<>'' AND delivered_at < to_char(now()-interval '90 day','YYYY-MM-DD HH24:MI:SS'))||')' FROM lead_pool WHERE status='closed'"
Q "SELECT 'delivered='||count(*) FROM lead_pool WHERE status='delivered'"
echo
echo "=== 跑反证 (会顺带按政策清掉真正的 >90 天终态行)"
timeout 300 ./venv/bin/python _tools/test_terminal_cleanup.py --live 2>&1 | tail -12
echo
echo "=== 反证后"
Q "SELECT 'expired='||count(*) FROM lead_pool WHERE status='expired'"
Q "SELECT 'closed='||count(*) FROM lead_pool WHERE status='closed'"
Q "SELECT 'delivered='||count(*) FROM lead_pool WHERE status='delivered'"
Q "SELECT '探针残留='||count(*) FROM lead_pool WHERE api_key='__term_probe__'"
Q "SELECT 'lead_pool 总='||count(*)||' '||pg_size_pretty(pg_total_relation_size('lead_pool')) FROM lead_pool"
echo "=== done $(date '+%F %T')"
