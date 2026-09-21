#!/usr/bin/env python3
"""限流桶按 channel 分离的守卫 (2026-09-21)。

owner: 「我的意思是 agent 端的桶不被 app 端占用, 保证 agent 流畅运行是关键」。

背景 (实测): app 是浏览器跨源调 mcp.vibedollar.net (页面在 vibedollar.net) 必然带
Origin; 而 MCP 客户端不带。此前只有 vibe_leads 认参数 source='web', 其余 23 个工具
全算成 agent → app 打开一次相关线索面板 = 100 次 read, 把 starter 读桶 240/分钟吃掉 42%。

本测试直接调真实限流器 (本地有 fastmcp, 可 import mcp_server):
  ① 身份判定 (Origin / Referer / 历史 source='web' / 不误判别的 source);
  ② **桶真的分开了** —— N 次 web 调用后 agent 的计数与余量纹丝不动;
  ③ 逆测: 旧的共享键形状与不带 channel 的调用点不得回退。
"""
from __future__ import annotations

import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def ck(cond, label, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + label
          + ((' -- ' + str(detail)) if (detail and not cond) else ''))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding='utf-8', errors='replace')


import vibedollar_v2.mcp_server as M  # noqa: E402


def t_identity():
    print('== ① 调用方身份判定 ==')
    ck(M._origin_host({'Origin': 'https://vibedollar.net'}) == 'vibedollar.net',
       '①a Origin 取主机名 (去 scheme)')
    ck(M._origin_host({'origin': 'https://vibedollar.net:443'}) == 'vibedollar.net',
       '①b 带端口照样取主机名 (且头名大小写不敏感)')
    ck(M._origin_host({'Referer': 'https://vibedollar.net/app.html'}) == 'vibedollar.net',
       '①c 没有 Origin 时回落 Referer')
    ck(M._origin_host({'Origin': 'null'}) == '' and M._origin_host({}) == '',
       '①d Origin=null / 无头 → 空 (按 agent 处理)')
    ck(M._caller_channel(headers={'origin': 'https://vibedollar.net'}) == 'web',
       '①e 本站 Origin → web')
    ck(M._caller_channel(headers={'user-agent': 'python-urllib'}) == 'agent',
       '①f 无 Origin (MCP 客户端) → agent')
    ck(M._caller_channel(name='vibe_leads', arguments={'source': 'web'}) == 'web',
       '①g 历史信号 source=web 仍认 (vibe_leads)')
    ck(M._caller_channel(name='vibe_keyword_add', arguments={'source': 'web'}) == 'agent',
       '①h 逆测: 别的工具的 source 参数**不**当身份 (防误判/绕过)')
    ck(M._caller_channel(headers={'origin': 'https://evil.example'}) == 'agent',
       '①i 非本站 Origin → agent')


def t_bucket_split():
    print('== ② 桶分离: web 的调用不动 agent 的计数 ==')
    M._tier_of = lambda key: 'starter'      # 不查库, 固定档位
    k = 'testkey_split_20260921'
    M._RATE_HIST.pop((k, 'read', 'agent'), None)
    M._RATE_HIST.pop((k, 'read', 'web'), None)
    sink = {}
    M._RATE_SINK.set(sink)
    M._rate_limit(k, 'read', 'agent')
    a0 = dict(sink)
    ck(a0.get('channel') == 'agent' and a0.get('limit') == 240,
       '②a agent 读桶 = 240/分钟 (starter)', a0)
    for _ in range(50):
        M._rate_limit(k, 'read', 'web')
    ck(sink.get('channel') == 'web' and sink.get('limit') == 960,
       '②b web 读桶 = 960/分钟 (starter, 独立且更宽)', sink)
    M._rate_limit(k, 'read', 'agent')
    ck(sink.get('used') == 2,
       '②c 50 次 web 调用后 agent 计数只 +1 (自己的那一次) —— 桶真的分开了', sink)
    ck(sink.get('remaining') == 238, '②d agent 余量 = 238 (没被 web 吃掉)', sink)
    ck((k, 'read', 'agent') in M._RATE_HIST and (k, 'read', 'web') in M._RATE_HIST,
       '②e 两条独立的历史 deque (键含 channel)')
    ck(len(M._RATE_HIST[(k, 'read', 'web')]) == 50
       and len(M._RATE_HIST[(k, 'read', 'agent')]) == 2,
       '②f 两个 deque 长度各自独立 (50 vs 2)')
    ck(M._RATE_BUCKETS_WEB['read']['free'] == 480
       and M._RATE_BUCKETS_WEB['pipeline'] == M._RATE_BUCKETS['pipeline']
       and M._RATE_BUCKETS_WEB['write'] == M._RATE_BUCKETS['write'],
       '②g web 的 pipeline/write 与 agent **同值** (计费/写入语义不变), 只有 read 更宽')
    ck(M._RATE_BUCKETS['read']['starter'] == 240,
       '②h 逆测: agent 读桶仍是 240 (没顺手改大 agent 的额度)')


def t_no_regression():
    print('== ③ 逆测: 不得回退到共享桶 ==')
    mcp = src('vibedollar_v2/mcp_server.py')
    ck('bkey = (key, kind)' not in mcp and 'bkey = (key, kind, chan)' in mcp,
       '③a 桶键带 channel')
    ck('_rate_limit(key, "read")' not in mcp
       and '_rate_limit(key, "write")' not in mcp
       and '_rate_limit(key, "pipeline")' not in mcp,
       '③b 三个鉴权入口都显式传 channel (没有裸调用)')
    ck(mcp.count('_caller_channel(headers=headers)') == 3,
       '③c write/read/pipeline 三个入口各传一次', mcp.count('_caller_channel(headers=headers)'))
    ck('"channel": chan' in mcp, '③d 回执 rate 里带 channel (app/agent 各自看自己的桶)')


def main():
    t_identity()
    t_bucket_split()
    t_no_regression()
    print()
    if FAILS:
        print('FAILED %d:' % len(FAILS))
        for f in FAILS:
            print('  - ' + f)
        return 1
    print('ALL PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())