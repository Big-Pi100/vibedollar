#!/usr/bin/env python3
"""交付行按**订阅**唯一的守卫 (owner: 订阅级隔离是设计)。

背景: lead_pool 的唯一键是 (sub_id, url_hash) —— 订阅级; 而 delivered_log 曾是
(api_key, url) —— **账号级**。同一账号第二个订阅判 relevant 时:
  INSERT OR IGNORE 被静默吞 -> 交付行不存在;
  随后回查按 (api_key,url) -> 拿到**别的订阅**那一行 -> delivered_id 串订阅;
  客户为第二次领取已付费 (首领即计费按订阅算)。
实测: 8 个账号共 630 条缺失 (627 属营销账号 —— 按设计不写 delivered_log; 20 条已回填)。

跑法: python tests/test_delivery_sub_scope.py
"""
from __future__ import annotations

import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def ck(cond, label, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + label
          + ((' -- ' + str(detail)) if (detail and not cond) else ''))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding='utf-8', errors='replace')


MCP = src('vibedollar_v2/mcp_server.py')
MET = src('vibedollar_v2/pipeline/metrics.py')


def main():
    print('== ① 唯一键改成订阅级 ==')
    ck('uq_delivered_log_sub' in MCP
       and 'ON delivered_log(api_key, sub_id, url_hash)' in MCP,
       '①a 建 (api_key, sub_id, url_hash) 唯一索引')
    ck('DROP INDEX IF EXISTS uq_delivered_log' in MCP
       and 'DROP CONSTRAINT IF EXISTS uq_delivered_log' in MCP,
       '①b 删掉旧的账号级唯一索引/约束 (两种形态都试)')
    print('== ② 交付读写都按订阅 ==')
    ck('AND url_hash=?' in MCP and 'WHERE api_key=? AND sub_id=? ' in MCP,
       '②a 交付行回查按 (api_key, sub_id, url_hash)')
    ck('DELETE FROM delivered_log WHERE api_key=? AND sub_id=? AND url=?' in MCP,
       '②b override 撤回交付只删本订阅那一行')
    ck("WHERE api_key=? AND sub_id=? AND url=? " in MCP
       and "AND COALESCE(body,'')=''" in MCP,
       '②c 补正文快照也限本订阅')
    ck("COALESCE(url_hash, ''), COALESCE(sub_id, 0) FROM lead_pool" in MET
       and 'WHERE api_key=? AND sub_id=? AND url_hash=?' in MET,
       '②d 候选 id -> 交付行解析按候选所属订阅')
    print('== ③ 逆测: 不该再有只按 (api_key,url) 的交付行读写 ==')
    ck(MCP.count('delivered_log WHERE api_key=? AND url=?') == 0,
       '③a 没有残留的账号级 url 读写')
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