#!/usr/bin/env python3
"""Jev 影子评测 v3 —— **带上订阅的产品上下文** (v1/v2 漏了这层, 结论作废)。只读 PG。"""
import json, os, sys, time
sys.path.insert(0, '/opt/vibedollar')
from dotenv import load_dotenv
load_dotenv('/opt/vibedollar/.env')
os.environ.setdefault('VIBEDOLLAR_DB_MODE', 'postgres')
from vibedollar_v2.pipeline.metrics import _conn
from typesafe_sdk import Noul, Score, TypeSafeClient

N = int(os.environ.get('N_PER_SIDE', '40'))
c = _conn()
BASE = ('SELECT sf.lead_id, sf.sub_id, sf.user_verdict v, sf.user_score us, '
        '  lp.subreddit sr, lp.title t, LEFT(COALESCE(lp.body,\'\'),2200) b, '
        '  COALESCE(ps.product,\'\') prod, COALESCE(ps.sd_json,\'{}\') sd '
        '  FROM scoring_feedback sf '
        '  JOIN lead_pool lp ON lp.id=sf.lead_id AND lp.api_key=sf.api_key '
        '  LEFT JOIN product_subs ps ON ps.id=sf.sub_id '
        ' WHERE ')
sql = ('(' + BASE + "sf.user_verdict='relevant' AND sf.user_score >= 60 AND sf.sub_id > 0 "
       "AND LENGTH(COALESCE(lp.body,''))>400 ORDER BY md5(sf.lead_id::text || sf.sub_id::text) LIMIT %d) "
       'UNION ALL (' + BASE + "sf.user_verdict='irrelevant' AND sf.user_score > 0 AND sf.user_score < 60 "
       "AND sf.sub_id > 0 AND LENGTH(COALESCE(lp.body,''))>400 "
       'ORDER BY md5(sf.lead_id::text || sf.sub_id::text) LIMIT %d)') % (N, N)
rows_raw = c.execute(sql).fetchall()
c.close()
seen = set(); rows = []
for r in rows_raw:
    key = (r[0], r[1])
    if key in seen:
        continue
    seen.add(key); rows.append(r)
print('样本 = %d (relevant/irrelevant 各 %d 上限, 按 (lead,sub) 去重)' % (len(rows), N))

Q = {
  'is_buyer': Noul(instructions={
     'question': ('The state holds a PRODUCT and a Reddit POST. Is the post\'s author a potential '
                  'BUYER for that product — do they express a need this product solves, or ask how to '
                  'solve it themselves?'),
     'answer_yes_when': ['describes the exact problem this product solves and wants it solved',
                         'asks for recommendations of tools/services in this product\'s category',
                         'is evaluating or comparing options in this category for their own use'],
     'answer_no_when': ['the post is in an unrelated domain from the product',
                        'the author is announcing, launching or promoting their own product',
                        'the author is recruiting testers or early users for free feedback',
                        'the author sells or offers services in this category themselves'],
  }),
  'fit': Score(instructions='How well does this post fit this product as a demand lead?',
     criteria=['unrelated domain, no connection to the product',
               'same broad space but the author has no such need',
               'the need is present but not the product\'s focus',
               'the author has the problem this product solves',
               'the author explicitly asks for exactly what this product offers']),
}
rules = {'noul>=.5': lambda p, s: p >= 0.5,
         'score>=2.4': lambda p, s: s >= 2.4,
         'both': lambda p, s: (p >= 0.5 and s >= 2.4)}
stat = {k: {'a': 0, 'tp': 0, 'fp': 0, 'tn': 0, 'fn': 0} for k in rules}
lat = []; dis = []; n = 0
with TypeSafeClient() as client:
    for lead_id, sub_id, verdict, us, sr, title, body, prod, sd in rows:
        try:
            sdj = json.loads(sd) if sd else {}
        except Exception:
            sdj = {}
        state = {'product': prod[:600],
                 'supply_side': str(sdj.get('supply_side',''))[:400],
                 'demand_side': str(sdj.get('demand_side',''))[:400],
                 'demand_pain': str(sdj.get('demand_pain',''))[:400],
                 'post': {'subreddit': sr, 'title': title, 'body': body}}
        t0 = time.time()
        try:
            r = client.system_one(state=state, questions=Q)
        except Exception as e:
            print('  ERR', lead_id, str(e)[:80]); continue
        lat.append((time.time() - t0) * 1000)
        p = float(r.answers['is_buyer'].noul); s = float(r.answers['fit'].score)
        n += 1
        for k, fn in rules.items():
            pred = 'relevant' if fn(p, s) else 'irrelevant'
            d = stat[k]
            if pred == verdict: d['a'] += 1
            if verdict == 'relevant':
                d['tp' if pred == 'relevant' else 'fn'] += 1
            else:
                d['fp' if pred == 'relevant' else 'tn'] += 1
        if len(dis) < 8 and ((verdict == 'relevant') != (p >= 0.5)):
            dis.append({'lead_id': lead_id, 'sub': sub_id, 'product': prod[:34], 'ours': verdict,
                        'ours_score': us, 'noul': round(p, 3), 'score': round(s, 2), 'title': (title or '')[:56]})
print()
for k, d in stat.items():
    print('规则 %-12s 一致率=%.3f  TP=%d FP=%d TN=%d FN=%d' % (k, d['a']/max(1,n), d['tp'], d['fp'], d['tn'], d['fn']))
if lat:
    lat.sort(); print('时延 ms: 中位=%.0f 均值=%.0f' % (lat[len(lat)//2], sum(lat)/len(lat)))
print()
print('分歧样本:')
for d in dis: print('  ', json.dumps(d, ensure_ascii=False))