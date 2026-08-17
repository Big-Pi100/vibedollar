#!/usr/bin/env python3
"""生产验证合并后的 vibe_knowledge"""
import json, httpx

c = httpx.Client(timeout=90)
H = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
BASE = 'https://mcp.vibedollar.net/mcp'
KEY = 'vibedollar_0b24cc8c787f171455d1f3c4cc96078b'

r = c.post(BASE, headers=H, json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
    'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
               'clientInfo': {'name': 'verify', 'version': '1'}}})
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


print('=== 1. vibe_knowledge(product_type="marketplace") — category 匹配生效 ===')
d = call('vibe_knowledge', {'product_type': 'marketplace'})
if d and d.get('ok'):
    data = d['data']
    print('matched:', data.get('matched_count'), '| view:', data.get('view'))
    for sc in data.get('similar_cases', [])[:3]:
        print('  -', sc.get('name', '')[:40], '| cat:', sc.get('category'))
else:
    print('失败:', d)

print()
print('=== 2. vibe_knowledge(min_revenue=100000) — 候选池/收入过滤 ===')
d = call('vibe_knowledge', {'min_revenue': 100000})
if d and d.get('ok'):
    data = d['data']
    print('matched:', data.get('matched_count'), '| searched:', data.get('searched'))
    print('candidates:', [(c.get('name'), c.get('revenue_mrr')) for c in data.get('candidates', [])[:3]])
    for sc in data.get('similar_cases', [])[:3]:
        print('  -', sc.get('name', '')[:40], '| $', sc.get('revenue_mrr'))
else:
    print('失败:', d)

print()
print('=== 3. 旧 vibe_cases 应已移除 ===')
d = call('vibe_cases', {'min_revenue': 10000})
print('vibe_cases 调用结果:', 'ok' if d and d.get('ok') else ('不存在/错误: ' + str(d)[:120] if d else '无响应'))
