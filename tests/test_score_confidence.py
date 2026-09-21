#!/usr/bin/env python3
"""`confidence` 契约守卫 (2026-09-21, 原则「模型层分工」第 4 条)。

原则: **判定置信由调用方回传, 服务端只存不用** —— 不据它改 verdict/score、不做自动决定。
本测试钉三件事:
  ① 归一 (夹到 [0,1], 非法/缺省 → None, 向后兼容);
  ② 落库 (scoring_feedback.user_confidence 的迁移 + INSERT 都在);
  ③ **逆测**: 服务端代码里不得出现「据 confidence 分支」的写法 (if/elif/比较)。
"""
from __future__ import annotations

import importlib.util
import pathlib
import re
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


spec = importlib.util.spec_from_file_location('sb_probe', ROOT / 'vibedollar_v2/pipeline/score_batch.py')
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)
MCP = (ROOT / 'vibedollar_v2/mcp_server.py').read_text(encoding='utf-8', errors='replace')


def t_normalize():
    print('== ① 归一 (纯函数) ==')
    def conf(raw):
        item, err = sb.parse_score_item({'id': 7, 'verdict': 'relevant', **raw})
        return None if err else item.get('confidence')
    ck(conf({}) is None, '①a 不传 → None (向后兼容)')
    ck(conf({'confidence': ''}) is None, '①b 空串 → None')
    ck(conf({'confidence': None}) is None, '①c None → None')
    ck(conf({'confidence': 0.72}) == 0.72, '①d 正常值原样保留')
    ck(conf({'confidence': 0}) == 0.0, '①e 0 是合法值 (不是 None)')
    ck(conf({'confidence': 1.5}) == 1.0, '①f 超过 1 夹到 1.0')
    ck(conf({'confidence': -0.3}) == 0.0, '①g 负数夹到 0.0')
    ck(conf({'confidence': 'abc'}) is None, '①h 非数值 → None (不报错, 不拖垮整批)')
    ck(conf({'confidence': '0.5'}) == 0.5, '①i 字符串数值可用 (宽松解析)')


def t_store():
    print('== ② 落库 (只存) ==')
    ck('ADD COLUMN user_confidence REAL' in MCP, '②a scoring_feedback 有 user_confidence 迁移')
    ck('user_confidence) "' in MCP or 'user_confidence)' in MCP, '②b INSERT 列清单含 user_confidence')
    ck('s.get("confidence")' in MCP, '②c INSERT 取值来自入参 (原样, 不加工)')


def t_no_branch():
    print('== ③ 逆测: 不得据 confidence 分支 ==')
    body = MCP.split('def vibe_submit_score(')[1].split('\ndef ')[0]
    ck(not re.search(r'(?:if|elif)[^\n]*\bconf(?:idence)?\b', body),
       '③a submit_score 里没有 if/elif 依赖 confidence')
    ck(not re.search(r'conf(?:idence)?\s*(?:>=|<=|>|<|==|!=)', body),
       '③b 没有对 confidence 的比较 (不参与任何判定/计费)')
    # 只数**文档字符串之后**的代码: docstring 里解释它是允许的 (而且应当写清)
    _parts = body.split('\"\"\"')
    code_part = '\"\"\"'.join(_parts[2:]) if len(_parts) >= 3 else body
    ck(len(re.findall(r'confidence', code_part)) <= 2,
       '③c 代码区里 confidence 只出现两处 (INSERT 列名 + 取值)',
       re.findall(r'.{0,40}confidence.{0,30}', code_part))


def main():
    t_normalize()
    t_store()
    t_no_branch()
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