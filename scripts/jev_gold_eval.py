#!/usr/bin/env python3
"""Jev vs 人工 gold set vs 历史标签 (50 条, 带产品上下文)。只读。"""
import json, os, sys, time
sys.path.insert(0, '/opt/vibedollar')
from dotenv import load_dotenv
load_dotenv('/opt/vibedollar/.env')
os.environ.setdefault('VIBEDOLLAR_DB_MODE', 'postgres')
from typesafe_sdk import Noul, Score, TypeSafeClient

items = json.load(open('/tmp/gold50.json', encoding='utf-8'))
g = json.load(open('/tmp/gold50_verdicts.json', encoding='utf-8'))
G = g['verdicts']; LOW = set(g.get('low_confidence_sids') or [])
print('gold: relevant=%d irrelevant=%d (低置信 %d 条)' % (
    sum(1 for x in G.values() if x == 'relevant'), sum(1 for x in G.values() if x == 'irrelevant'), len(LOW)))
Q = {
  'is_buyer': Noul(instructions={
     'question': ('The state holds a PRODUCT and a Reddit POST. Is the post\'s author a potential '
                  'BUYER for that product — do they express a need this product solves, or ask how to '
                  'solve it themselves?'),
     'answer_yes_when': ['asks for help, tools or advice about the exact problem this product solves',
                         'is evaluating or comparing options in this product\'s category for their own use',
                         'describes their own unsolved need in this product\'s domain'],
     'answer_no_when': ['the post is in an unrelated domain from the product',
                        'the author is announcing, launching or promoting their own product or progress',
                        'the author is recruiting testers or early users for free feedback',
                        'the author offers services in this category themselves',
                        'the post is thought-leadership, a comparison or a news roundup with no own ask'],
  }),
  'fit': Score(instructions='How well does this post fit this product as a demand lead?',
     criteria=['unrelated domain, no connection to the product',
               'same broad space but the author has no such need',
               'the need is present but not this product\'s focus',
               'the author has the problem this product solves',
               'the author explicitly asks for exactly what this product offers']),
}
res = []
lat = []
with TypeSafeClient() as client:
    for x in items:
        sd = {'product': (x['product'] or '')[:600],
              'supply_side': (x['supply_side'] or '')[:400],
              'demand_side': (x['demand_side'] or '')[:400],
              'demand_pain': (x['demand_pain'] or '')[:400],
              'post': {'subreddit': x['subreddit'], 'title': x['title'], 'body': x['body']}}
        t0 = time.time()
        try:
            r = client.system_one(state=sd, questions=Q)
        except Exception as e:
            print('ERR', x['sid'], str(e)[:70]); continue
        lat.append((time.time() - t0) * 1000)
        p = float(r.answers['is_buyer'].noul); s = float(r.answers['fit'].score)
        res.append({'sid': x['sid'], 'lead': x['lead_id'], 'sub': x['sub_id'],
                    'gold': G[str(x['sid'])], 'ours': x['ours'], 'ours_score': x['ours_score'],
                    'noul': round(p, 3), 'score': round(s, 2), 'low': str(x['sid']) in LOW,
                    'title': (x['title'] or '')[:58]})
def confusion(rows, pred_of, truth='gold'):
    tp = fp = tn = fn = 0
    for r in rows:
        pr = pred_of(r); tr = r[truth]
        if tr == 'relevant':
            tp += (pr == 'relevant'); fn += (pr != 'relevant')
        else:
            fp += (pr == 'relevant'); tn += (pr != 'relevant')
    return tp, fp, tn, fn
rules = {'Jev noul>=.5': lambda r: 'relevant' if r['noul'] >= 0.5 else 'irrelevant',
         'Jev score>=2.4': lambda r: 'relevant' if r['score'] >= 2.4 else 'irrelevant',
         '历史标签(我们)': lambda r: r['ours']}
print()
for name, fn in rules.items():
    tp, fp, tn, fn_ = confusion(res, fn)
    n = tp + fp + tn + fn_
    print('%-16s vs gold: 一致率=%.3f  TP=%d FP=%d TN=%d FN=%d' % (name, (tp+tn)/n, tp, fp, tn, fn_))
    if name.startswith('Jev noul'):
        rest = [r for r in res if str(r['sid']) not in LOW]
        tp2, fp2, tn2, fn2 = confusion(rest, fn)
        n2 = tp2+fp2+tn2+fn2
        print('%-16s (只算高置信 gold, n=%d): 一致率=%.3f TP=%d FP=%d TN=%d FN=%d' % ('', n2, (tp2+tn2)/n2, tp2, fp2, tn2, fn2))
lat.sort()
print('\nJev 时延: 中位=%.0f ms 均值=%.0f' % (lat[len(lat)//2], sum(lat)/len(lat)))
print('\n分歧明细 (gold vs Jev-noul vs 我们):')
for r in res:
    jv = 'relevant' if r['noul'] >= 0.5 else 'irrelevant'
    if jv != r['gold'] or r['ours'] != r['gold']:
        tags = []
        if jv != r['gold']: tags.append('Jev错' if not r['low'] else 'Jev错(低置信gold)')
        if r['ours'] != r['gold']: tags.append('标签错')
        print('  [%s] sid=%-2s sub=%-3s gold=%-10s jev=%s(%.2f/s%.2f) ours=%s/%s | %s' % (
            ','.join(tags), r['sid'], r['sub'], r['gold'], jv, r['noul'], r['score'], r['ours'], r['ours_score'], r['title']))