#!/bin/bash
# 2026-09-13 反证: 语料库告警分支真的会响吗 (业务机侧 — 注入异常值跑临时副本)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
cd /opt/vibedollar
# 在判定前注入: comment_age_h=100h (停增) + lock_waiters=3 (等锁) + post_analyze_age_h=99
sed -e 's/^    _ca = _sv.get("comment_age_h", -1)/    _sv["comment_age_h"]=100.0; _sv["comment_new_24h"]=0; _sv["lock_waiters"]=3; _sv["post_analyze_age_h"]=99; _sv["anchor_stale"]=180\n    _ca = _sv.get("comment_age_h", -1)/' \
    /opt/vibedollar/ops/ops_check.py > /tmp/ops_falsify.py
echo "注入点确认:"; grep -n '_sv\["comment_age_h"\]=100.0' /tmp/ops_falsify.py | head -2
timeout 90 ./venv/bin/python -B /tmp/ops_falsify.py 2>/dev/null | ./venv/bin/python -c "
import json, sys
d = json.load(sys.stdin)
s = d.get('store') or {}
print('status =', s.get('status'))
print('alerts:')
for a in (s.get('alerts') or []):
    print('  ', a.get('level'), a.get('msg'))
"
rm -f /tmp/ops_falsify.py
