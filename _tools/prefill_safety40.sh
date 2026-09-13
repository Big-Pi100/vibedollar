#!/bin/bash
# 预填 40 个高价值 sub (每个 2 请求 ≈ 54s/20 个 → 约 2 分钟)
cd /opt/vibedollar
PYTHONPATH=/opt/vibedollar /opt/vibedollar/venv/bin/python -m vibedollar_v2.pipeline.sub_safety \
  --sample --due --limit 40 > /tmp/prefill40.json 2>&1
echo "cli_exit=$?"
python3 - <<'PY'
import json
try:
    d = json.load(open('/tmp/prefill40.json'))
except Exception as e:
    print("parse err:", e)
    print(open('/tmp/prefill40.json').read()[:500])
    raise SystemExit
ok = [x for x in d if x.get('sampled')]
sk = [x for x in d if not x.get('sampled')]
print(f"sampled {len(ok)}/{len(d)}   skipped {len(sk)} {[s.get('why') for s in sk][:6]}")
hi = sorted([x for x in ok if (x.get('c_removal_rate') or 0) >= 0.15],
            key=lambda x: -(x.get('c_removal_rate') or 0))
print(f"其中评论移除率 >=15% 的 {len(hi)} 个 (最严):")
for x in hi[:12]:
    print(f"    {x['sub']:24s} c_rate={x['c_removal_rate']}  p_rate={x['p_removal_rate']}  "
          f"automod={x['automod_rate']}  flair={x['flair_rate']}")
print(f"强制 flair 的 {sum(1 for x in ok if (x.get('flair_rate') or 0) >= 0.95)} 个; "
      f"automod>0 的 {sum(1 for x in ok if (x.get('automod_rate') or 0) > 0)} 个")
PY
sudo -u postgres psql -d vibedollar -tA -c "SELECT 'sub_safety_rows=' || count(*) FROM sub_safety"
sudo -u postgres psql -d vibedollar -tA -c "SELECT 'tier2_pending=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a LEFT JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.sub IS NULL"
