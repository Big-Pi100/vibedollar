#!/bin/bash
# 覆盖推满: 剩余的 tier2 两率 + 全部锚点社区政策
set -uo pipefail
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"
cd /opt/vibedollar

echo "=== 起点 ==="
$PG -c "SELECT 'rows=' || count(*) || ' 两率=' || count(*) FILTER (WHERE c_removal_rate IS NOT NULL) || ' 政策=' || count(*) FILTER (WHERE rules_fetched_at IS NOT NULL) FROM sub_safety"
$PG -c "SELECT '  tier2 待两率=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.c_removal_rate IS NULL"

echo
echo "=== [1] 两率: 再抽 60 个 (价值优先) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --sample --due --limit 60 > /tmp/pf2_rates.json 2>&1
echo "  cli_exit=$?"
$PY - <<'PY'
import json
d = json.load(open('/tmp/pf2_rates.json'))
ok = [x for x in d if x.get('sampled')]
print(f"  sampled {len(ok)}/{len(d)}")
PY

echo
echo "=== [2] 社区政策: --force 取满 100 个锚点 (修正出处标注 + 补缺) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --meta --force --limit 100 > /tmp/pf2_meta.json 2>&1
echo "  cli_exit=$?"
$PY - <<'PY'
import json
d = json.load(open('/tmp/pf2_meta.json'))
ok = [x for x in d if x.get('meta')]
g = {}
for x in ok:
    for gg in (x.get('gates') or []):
        g[gg] = g.get(gg, 0) + 1
print(f"  meta {len(ok)}/{len(d)}   门槛分布: {g}")
PY

echo
echo "=== [3] 终态 ==="
$PG -c "SELECT 'rows=' || count(*) || '  两率=' || count(*) FILTER (WHERE c_removal_rate IS NOT NULL) || '  政策=' || count(*) FILTER (WHERE rules_fetched_at IS NOT NULL) FROM sub_safety"
$PG -c "SELECT '  有规则文本=' || count(*) FILTER (WHERE rules_text IS NOT NULL) || '  其中 submit_text 型(无前缀)=' || count(*) FILTER (WHERE rules_text IS NOT NULL AND rules_text NOT LIKE '[public_description]%') FROM sub_safety"
$PG -c "SELECT '  tier2 待两率=' || count(*) || '  待政策=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a LEFT JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.c_removal_rate IS NULL OR s2.rules_fetched_at IS NULL"
echo
echo "=== [4] 最严的 10 个 (客户该躲开的) ==="
$PG -c "SELECT '  ' || rpad(sub,22) || ' 评论移除率=' || rpad(round(c_removal_rate*100)::text || '%',5) || ' 删帖率=' || rpad(coalesce(round(p_removal_rate*100)::text,'-') || '%',5) || ' 需flair=' || coalesce(sr_link_flair_enabled::text,'-') FROM sub_safety WHERE c_removal_rate IS NOT NULL ORDER BY c_removal_rate DESC LIMIT 10"
echo
echo "=== [5] 最宽松的 5 个 (最该去回帖的) ==="
$PG -c "SELECT '  ' || rpad(sub,22) || ' 评论移除率=' || rpad(round(c_removal_rate*100)::text || '%',5) || ' 样本=' || c_sample_n FROM sub_safety WHERE c_removal_rate IS NOT NULL AND c_sample_n >= 30 ORDER BY c_removal_rate ASC LIMIT 5"
