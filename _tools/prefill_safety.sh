#!/bin/bash
# 1) 重新部署 sub_safety.py (价值优先排序) 2) 量 tick 周期 3) 预填 20 个高价值 sub
set -uo pipefail
sudo cp /tmp/sub_safety.py /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py || exit 1
m1=$(md5sum /tmp/sub_safety.py | cut -d' ' -f1)
m2=$(md5sum /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py | cut -d' ' -f1)
[ "$m1" = "$m2" ] && echo "deploy md5 OK $m1" || { echo "md5 MISMATCH"; exit 1; }

PG="sudo -u postgres psql -d vibedollar -tA"
cd /opt/vibedollar

echo
echo "=== tick 周期: 自重启以来的 tick 数 (run_log 每个 tick 一批 pull_sub) ==="
$PG -c "SELECT 'ticks_since_restart=' || count(DISTINCT ts) || '  window=' || min(ts) || ' .. ' || max(ts) FROM run_log WHERE event='pull_sub' AND ts >= '2026-09-14 00:33:56'"
$PG -c "SELECT '  last 6 tick ts: ' || string_agg(DISTINCT ts, ' | ') FROM (SELECT DISTINCT ts FROM run_log WHERE event='pull_sub' AND ts >= '2026-09-14 00:33:56' ORDER BY ts DESC LIMIT 6) t"

echo
echo "=== 预填: 高价值优先抽 20 个 sub (每个 2 请求) ==="
PYTHONPATH=/opt/vibedollar /opt/vibedollar/venv/bin/python -m vibedollar_v2.pipeline.sub_safety --sample --due --limit 20 > /tmp/prefill20.json 2>&1 &
BGPID=$!
wait $BGPID
echo "  exit=$?"
python3 - <<'PY'
import json
try:
    d = json.load(open('/tmp/prefill20.json'))
except Exception as e:
    print("  parse err:", e); raise SystemExit
ok = [x for x in d if x.get('sampled')]
print(f"  抽样成功 {len(ok)}/{len(d)}")
for x in ok:
    print(f"    {x['sub']:24s} c_n={x['c_sample_n']:3d} c_rate={x['c_removal_rate']} "
          f"p_rate={x['p_removal_rate']} automod={x['automod_rate']} flair={x['flair_rate']}")
for x in d:
    if not x.get('sampled'):
        print(f"    [skip] {x['sub']}: {x.get('why')}")
PY

echo
echo "=== sub_safety 现状 ==="
$PG -c "SELECT 'rows=' || count(*) FROM sub_safety"
$PG -c "SELECT '  ' || sub || ' ' || coalesce(c_removal_rate::text,'-') FROM sub_safety ORDER BY fetched_at DESC LIMIT 8"
