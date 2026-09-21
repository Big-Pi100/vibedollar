#!/usr/bin/env python3
"""Jev 引擎 (技能包 score_batch --engine jev) 的守卫 —— 纯离线, 零 API 调用、零库写入。

两段:
  ① `jev_decide` 纯函数: OR 规则 / 分歧升级 / 置信折算;
  ② **端到端回放**: 用假的 MCP 客户端 + 录制答案跑完整 main(), 断言回传 payload
     (verdict / confidence / reason) 与 escalate_ids 都对 —— 这就是 --replay-answers 的用途。
"""
from __future__ import annotations

import importlib.util
import io
import json
import pathlib
import sys
import tempfile
from contextlib import redirect_stdout

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL = ROOT / 'publish/vibedollar-skill/scripts'
sys.path.insert(0, str(SKILL))
FAILS = []


def ck(cond, label, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + label
          + ((' -- ' + str(detail)) if (detail and not cond) else ''))
    if not cond:
        FAILS.append(label)


spec = importlib.util.spec_from_file_location('sb_skill', SKILL / 'score_batch.py')
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)


def t_decide():
    print('== ① jev_decide (纯函数) ==')
    a = sb.jev_decide(0.9, 0.1)
    # 2026-09-21 判据调整: 升级 = 落在不确定带 [0.3,0.7], **不是**两问分歧
    #   (实测 1145 条: 分歧判据同升级率下自动带错误翻倍)。分歧仍单独报为 disagree。
    ck(a['relevant'] is True and a['escalate'] is False and a['disagree'] is True,
       '①a 单问强命中 → relevant 且**不升级** (0.9 在带外); 分歧记为 disagree 仅供参考', a)
    ck(abs(a['confidence'] - 0.8) < 1e-6, '①b 置信 = 最强证据离 0.5 的距离×2', a)
    b = sb.jev_decide(0.1, 0.1)
    ck(b['relevant'] is False and b['escalate'] is False, '①c 两问都否 → irrelevant 且不升级', b)
    ck(abs(b['confidence'] - 0.8) < 1e-6, '①d 否判的置信同样按距离折算', b)
    c = sb.jev_decide(0.55, 0.52)
    ck(c['relevant'] is True and c['escalate'] is True,
       '①e 两问都过但都在 0.55 附近 → **仍然升级** (抛硬币就该交人; 升级看带不看分歧)', c)
    ck(c['confidence'] < 0.2, '①f 都贴近边界 → 置信低 (应交给 agent)', c)
    d = sb.jev_decide(0.0, 1.0)
    ck(d['confidence'] == 1.0 and d['score'] == 100, '①g 极值不越界', d)


class FakeMCP:
    """假 vibedollar 客户端: 不出网、不写库, 只记录被回传的 payload。"""
    submitted = []

    def __init__(self, key):
        self.key = key

    def call(self, name, args=None):
        if name == 'vibe_list_subs':
            return {'data': {'subscriptions': [{'id': 1, 'product': 'test product for founders',
                                                'sd_json': json.dumps({'demand_side': 'founders'})}]}}
        if name == 'vibe_leads':
            return {'data': {'posts': [
                {'id': 101, 'title': 'how do I find my first customers?', 'subreddit': 'SaaS', 'body': 'x' * 500},
                {'id': 102, 'title': 'marketing help needed', 'subreddit': 'startups', 'body': 'y' * 500},
                {'id': 103, 'title': 'unrelated post', 'subreddit': 'pics', 'body': 'z' * 500},
            ], 'pending': []}}
        if name == 'vibe_submit_score':
            FakeMCP.submitted = list(args.get('scores') or [])
            return {'ok': True, 'passed': len(FakeMCP.submitted), 'rejected': 0, 'errors': []}
        return {}


def t_replay_e2e():
    print('== ② 端到端离线回放 (假 MCP, 零 API/零库写) ==')
    answers = {'answers': {'101': {'is_buyer': 0.9, 'acquisition_ask': 0.1},
                           '102': {'is_buyer': 0.1, 'acquisition_ask': 0.8},
                           '103': {'is_buyer': 0.2, 'acquisition_ask': 0.3}}}
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as fh:
        json.dump(answers, fh)
        path = fh.name
    sb.MCPClient = FakeMCP
    FakeMCP.submitted = []
    sys.argv = ['score_batch.py', '--key', 'k', '--sub', '1', '--limit', '3',
                '--engine', 'jev', '--replay-answers', path, '--parallel', '2']
    buf = io.StringIO()
    with redirect_stdout(buf):
        sb.main()
    out = json.loads(buf.getvalue().strip().split('\n')[-1])
    ck(out['engine'] == 'jev/replay', '②a 回执标明引擎=jev/replay (可审计)', out.get('engine'))
    ck(out['judged'] == 3 and out['failed'] == 0, '②b 三条全判出 (回放无网络)', out)
    # 101(0.9/0.1) 与 102(0.1/0.8) 都是"一问强命中" → 置信高, 自动过;
    # 103(0.2/0.3) 两问都低且 max=0.3 落在带上 → 这才是要交人看的那条。
    ck(sorted(out['escalate_ids']) == [103], '②c 只有落在不确定带的那条升级 (不是分歧的那两条)',
       out.get('escalate_ids'))
    ck(out['relevant'] == 2, '②d OR 规则: 101/102 relevant, 103 不是', out.get('relevant'))
    by = {p['id']: p for p in FakeMCP.submitted}
    ck(by[101]['verdict'] == 'relevant' and by[103]['verdict'] == 'irrelevant',
       '②e 回传 verdict 正确', by)
    ck(all('confidence' in by[i] and 0.0 <= by[i]['confidence'] <= 1.0 for i in (101, 102, 103)),
       '②f 每条都回了 confidence (服务端只存不用)', {i: by[i].get('confidence') for i in (101, 102, 103)})
    ck(by[101].get('reason', '').startswith('[jev'), '②g reason 标为机器记录 (非解释)', by[101].get('reason'))


def main():
    t_decide()
    t_replay_e2e()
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