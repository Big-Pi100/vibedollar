#!/usr/bin/env python3
"""实际调用 vibe_knowledge (product_type + min_revenue) / vibe_reddit, 打印真实返回结构"""
import json, httpx

c = httpx.Client(timeout=180)
H = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
BASE = 'https://mcp.vibedollar.net/mcp'
KEY = 'vibedollar_0b24cc8c787f171455d1f3c4cc96078b'

# 初始化会话
r = c.post(BASE, headers=H, json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
    'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
               'clientInfo': {'name': 'probe', 'version': '1'}}})
sid = r.headers.get('mcp-session-id')
H2 = dict(H)
H2['mcp-session-id'] = sid
H2['Authorization'] = 'Bearer ' + KEY


def call(name, args):
    r2 = c.post(BASE, headers=H2, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
        'params': {'name': name, 'arguments': args}})
    for line in r2.text.splitlines():
        if line.startswith('data:') and 'result' in line:
            d = json.loads(line[5:].strip())
            return json.loads(d['result']['content'][0]['text'])
    return None


print('=== 1. vibe_knowledge(min_revenue=10000, limit=3) ===')
d = call('vibe_knowledge', {'min_revenue': 10000, 'limit': 3})
if d and d.get('ok'):
    data = d['data']
    print('view:', data.get('view'), '| matched:', data.get('matched_count'), '| searched:', data.get('searched'))
    for case in data.get('similar_cases', [])[:3]:
        print('  name=%s | revenue=%s | category=%s' % (
            case.get('name'), case.get('revenue_mrr'), case.get('category')))
else:
    print('失败:', d)

print()
print('=== 2. vibe_knowledge(product_type="saas") ===')
d = call('vibe_knowledge', {'product_type': 'saas'})
if d and d.get('ok'):
    data = d['data']
    print('view:', data.get('view'), '| matched:', data.get('matched_count'),
          '| median_mrr:', data.get('median_revenue_mrr'))
    print('top_channels:', [(t.get('name'), t.get('cases')) for t in data.get('top_channels', [])[:3]])
    print('top_tools:', [(t.get('name'), t.get('cases')) for t in data.get('top_tools', [])[:3]])
    print('top_cases:', [(t.get('name'), t.get('revenue_mrr')) for t in data.get('top_cases', [])[:2]])
    sc = data.get('similar_cases', [])
    if sc:
        print('similar_cases[0] 字段:', list(sc[0].keys()))
else:
    print('失败:', d)

print()
print('=== 3. vibe_reddit(keywords="wiki software", max_results=5) ===')
d = call('vibe_reddit', {'keywords': 'wiki software', 'max_results': 5})
if d and d.get('ok'):
    data = d['data']
    print('posts:', data.get('count'))
    for p in data.get('posts', [])[:3]:
        print('  title=%s | sub=%s | score=%s | comments=%s' % (
            str(p.get('title', ''))[:45], p.get('subreddit'),
            p.get('score'), p.get('comments_count')))
        cm = p.get('comments', [])
        if cm:
            print('    comment[0] 字段:', list(cm[0].keys()))
            print('    comment[0]: author=%s text=%r' % (cm[0].get('author'),
                  str(cm[0].get('text', ''))[:50]))
    rpt = data.get('report', {})
    if rpt:
        print('report 字段:', list(rpt.keys()))
        print('verdict:', rpt.get('verdict', {}).get('level'), '-', rpt.get('verdict', {}).get('conclusion', '')[:40])
else:
    print('失败:', d)
