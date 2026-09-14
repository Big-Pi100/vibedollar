#!/bin/bash
# 残留收尾: L2 即时查原语 + daily 保鲜路径 + 预填(两率 40 / 政策 80)
PG="sudo -u postgres psql -d vibedollar -tA"
cd /opt/vibedollar
PY=/opt/vibedollar/venv/bin/python

echo "=== [1] L2 即时查原语 check_leads_now (真实线索; 发送前那道墙) ==="
IDS=$($PG -c "SELECT string_agg(id::text, ',') FROM (SELECT id FROM lead_pool WHERE url <> '' ORDER BY id DESC LIMIT 10) t")
echo "  ids=$IDS"
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --check-now --ids "$IDS"

echo
echo "=== [2] 每日保鲜 -3.4e 用的同一调用 (dry-run) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --check-threads --scored-only --limit 50 --dry-run

echo
echo "=== [3] 预填两率: 再抽 40 个 sub ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --sample --due --limit 40 > /tmp/pf_rates.json 2>&1
echo "  cli_exit=$?"
$PY - <<'PY'
import json
d = json.load(open('/tmp/pf_rates.json'))
ok = [x for x in d if x.get('sampled')]
print(f"  rates sampled {len(ok)}/{len(d)}  skipped={len(d)-len(ok)}")
PY

echo
echo "=== [4] 预填社区政策: 80 个 sub (gates/rules) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --meta --limit 80 > /tmp/pf_meta.json 2>&1
echo "  cli_exit=$?"
$PY - <<'PY'
import json
d = json.load(open('/tmp/pf_meta.json'))
ok = [x for x in d if x.get('meta')]
print(f"  meta fetched {len(ok)}/{len(d)}")
g = {}
for x in ok:
    for gg in (x.get('gates') or []):
        g[gg] = g.get(gg, 0) + 1
print("  门槛分布:", g)
PY

echo
echo "=== [5] 现状 ==="
$PG -c "SELECT 'rows=' || count(*) || '  有政策=' || count(*) FILTER (WHERE rules_fetched_at IS NOT NULL) || '  有两率=' || count(*) FILTER (WHERE c_removal_rate IS NOT NULL) FROM sub_safety"
$PG -c "SELECT '  限制评论=' || count(*) FILTER (WHERE sr_restrict_commenting) || '  限制发帖=' || count(*) FILTER (WHERE sr_restrict_posting) || '  需flair=' || count(*) FILTER (WHERE sr_link_flair_enabled) FROM sub_safety"
$PG -c "SELECT '  tier2 待抽=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.c_removal_rate IS NULL"
$PG -c "SELECT '  tier2 待政策=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a LEFT JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.rules_fetched_at IS NULL"
