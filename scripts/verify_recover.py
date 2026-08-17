#!/usr/bin/env python3
"""生产验证: key 找回 + welcome_credit_used"""
import json, httpx

c = httpx.Client(timeout=60)
H = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
BASE = 'https://mcp.vibedollar.net/mcp'

r = c.post(BASE, headers=H, json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
    'params': {'protocolVersion': '2025-03-26', 'capabilities': {},
               'clientInfo': {'name': 'verify2', 'version': '1'}}})
sid = r.headers.get('mcp-session-id')
H2 = dict(H)
H2['mcp-session-id'] = sid


def call(name, args, key=None):
    h3 = dict(H2)
    if key:
        h3['Authorization'] = 'Bearer ' + key
    r2 = c.post(BASE, headers=h3, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
        'params': {'name': name, 'arguments': args}})
    for line in r2.text.splitlines():
        if line.startswith('data:') and 'result' in line:
            d = json.loads(line[5:].strip())
            return json.loads(d['result']['content'][0]['text'])
    return None


print('=== 1. 已注册邮箱 register (找回模式, 不再拒绝) ===')
d = call('vibe_register', {'email': '690861018@qq.com'})
print('ok:', d.get('ok'), '| status:', d.get('status'), '| msg:', d.get('message', '')[:50], '| error:', d.get('error'))
print()
print('=== 2. vibe_balance 带 welcome_credit_used ===')
# 用已有 key (该账号已有余额 0.4, welcome_credit 已领过)
d = call('vibe_balance', {}, key='vibedollar_944cfb81601ad4ad79e3a298b35bd9ec')
print('ok:', d.get('ok'), '| credit:', d.get('credit_usd'), '| welcome_credit_used:', d.get('welcome_credit_used'))
