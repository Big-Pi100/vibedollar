#!/usr/bin/env python3
"""Jev 影子评测 v2 —— 按 skill 的问句设计规范重写 (窄判定 + 显式排除 + no-match)。只读 PG。"""
import json, os, sys, time
sys.path.insert(0, '/opt/vibedollar')
from dotenv import load_dotenv
load_dotenv('/opt/vibedollar/.env')
os.environ.setdefault('VIBEDOLLAR_DB_MODE', 'postgres')
from vibedollar_v2.pipeline.metrics import _conn
from typesafe_sdk import Choice, Noul, TypeSafeClient

N = int(os.environ.get('N_PER_SIDE', '40'))
c = _conn()
sql = ('(SELECT sf.lead_id, sf.user_verdict v, sf.user_score us, lp.title t, lp.body b '
       '   FROM scoring_feedback sf JOIN lead_pool lp ON lp.id=sf.lead_id AND lp.api_key=sf.api_key '
       "  WHERE sf.user_verdict='relevant' AND sf.user_score >= 60 AND LENGTH(COALESCE(lp.body,''))>300 "
       '  ORDER BY random() LIMIT %d) UNION ALL '
       '(SELECT sf.lead_id, sf.user_verdict v, sf.user_score us, lp.title t, lp.body b '
       '   FROM scoring_feedback sf JOIN lead_pool lp ON lp.id=sf.lead_id AND lp.api_key=sf.api_key '
       "  WHERE sf.user_verdict='irrelevant' AND sf.user_score > 0 AND sf.user_score < 60 "
       "    AND LENGTH(COALESCE(lp.body,''))>300 "
       '  ORDER BY random() LIMIT %d)') % (N, N)
rows = c.execute(sql).fetchall()
c.close()
print('样本 = %d' % len(rows))

# 按 skill 规范: 一个问句只问一个窄判定; 排除项写进 criteria; 给 no-match 出口
Q = {
  'wants_customers': Noul(instructions={
      'question': ('Is customer acquisition the author\'s OWN unsolved problem right now — are they '
                   'asking for help getting customers, users or leads for something they built?'),
      'answer_yes_when': ['asks how/where to find customers, users, leads, or first users',
                          'states they built something and cannot get users',
                          'asks for advice on outreach, demand or distribution for their own product'],
      'answer_no_when': ['recruiting beta testers or early users for free feedback',
                         'announcing, launching or sharing their own product or progress',
                         'offering their own services or agency work to others',
                         'merely discussing marketing/customer acquisition as a topic'],
  }),
  'post_kind': Choice(instructions='What kind of post is this, from a lead-generation standpoint?',
      criteria={'help_seeking': 'the author asks for help with their OWN customer acquisition',
                 'beta_recruitment': 'recruiting testers or early users, free feedback',
                 'product_announcement': 'announcing, launching or showing their own product',
                 'service_offering': 'the author offers their own services to others',
                 'topic_discussion': 'discusses marketing or customers as a subject, no own need',
                 'unrelated': 'nothing to do with customers, products or marketing'}),
}
rules = {'noul>=.5': lambda p, k: p >= 0.5,
         'kind==help_seeking': lambda p, k: k == 'help_seeking',
         'both (窄)': lambda p, k: (p >= 0.5 and k == 'help_seeking')}
stat = {x: {'a': 0, 'tp': 0, 'fp': 0, 'tn': 0, 'fn': 0} for x in rules}
lat, dis, kinds = [], [], {}
n = 0; shape_shown = False
with TypeSafeClient() as client:
    for lead_id, verdict, us, title, body in rows:
        state = 'Title: %s\n\nBody: %s' % (title or '', (body or '')[:2500])
        t0 = time.time()
        try:
            r = client.system_one(state=state, questions=Q)
        except Exception as e:
            print('  ERR', lead_id, str(e)[:90]); continue
        lat.append((time.time() - t0) * 1000)
        p = float(r.answers['wants_customers'].noul)
        if not shape_shown:
            print('Choice 返回形状:', repr(r.answers['post_kind'])[:220]); shape_shown = True
        k = getattr(r.answers['post_kind'], 'choice', None) or getattr(r.answers['post_kind'], 'selected', None)
        kinds[k] = kinds.get(k, 0) + 1
        n += 1
        for name, fn in rules.items():
            pred = 'relevant' if fn(p, k) else 'irrelevant'
            d = stat[name]
            if pred == verdict: d['a'] += 1
            if verdict == 'relevant':
                if pred == 'relevant': d['tp'] += 1
                else: d['fn'] += 1
            else:
                if pred == 'relevant': d['fp'] += 1
                else: d['tn'] += 1
        if len(dis) < 10 and ((verdict == 'relevant') != (p >= 0.5 and k == 'help_seeking')):
            dis.append({'lead_id': lead_id, 'ours': verdict, 'ours_score': us, 'noul': round(p, 3),
                        'kind': k, 'title': (title or '')[:68]})
print()
for name, d in stat.items():
    print('规则 %-20s 一致率=%.3f  TP=%d FP=%d TN=%d FN=%d' % (name, d['a']/max(1,n), d['tp'], d['fp'], d['tn'], d['fn']))
if lat:
    lat.sort(); print('时延 ms: 中位=%.0f 均值=%.0f' % (lat[len(lat)//2], sum(lat)/len(lat)))
print('post_kind 分布 =', json.dumps(kinds, ensure_ascii=False))
print()
print('分歧样本 (窄规则):')
for d in dis: print('  ', json.dumps(d, ensure_ascii=False))