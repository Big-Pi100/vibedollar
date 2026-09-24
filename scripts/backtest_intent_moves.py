#!/usr/bin/env python3
"""回测: 已存草稿的「动作」与帖子意图配不配 (§3.40, 只读)。

owner 2026-09-24 定调: 两条被版主删掉的草稿不是信息增量问题, 是**驴唇不对马嘴** ——
发布帖下质疑产品设计 / 抠次要分类。这个脚本拿**已存的 1017 条草稿**回测同一套判据:
  · 帖子类型分布 (poster_intent)
  · 每条草稿的动作 (move_fit_check) 与是否失配, 以及失配原因排行
  · 关键指标: 以问号结尾的比例 / 第一人称经验比例 (对照: 高赞回复几乎全是陈述句)

用法: python scripts/backtest_intent_moves.py            # 全量
      python scripts/backtest_intent_moves.py --limit 200
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import outreach_advice as oa  # noqa: E402

_EXP = re.compile(r"\b(?:i|we) (?:have|had|ran|built|tried|use|used|switched|spent)\b", re.I)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只看最近 N 条 (默认全量)")
    args = ap.parse_args()
    c = oa.db_conn()
    try:
        sql = ("SELECT dl.id, dl.outreach_draft AS draft, "
               "  COALESCE(dl.title, ps.title, '') AS title, "
               "  COALESCE(ps.body, '') AS body "
               "FROM delivered_log dl LEFT JOIN post_store ps ON ps.post_id = dl.post_id "
               "WHERE COALESCE(dl.outreach_draft, '') <> '' ORDER BY dl.id DESC")
        if args.limit:
            sql += " LIMIT %d" % int(args.limit)
        rows = [dict(r) for r in c.execute(sql).fetchall()]
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    n = len(rows)
    if not n:
        print('没有草稿可回测')
        return 0
    by_post = collections.Counter()
    by_move = collections.Counter()
    fails = collections.Counter()
    fail_by_post = collections.Counter()
    q_end = exp = 0
    for r in rows:
        p = oa.poster_intent({'title': r.get('title') or '', 'body': r.get('body') or ''})
        by_post[p['code']] += 1
        m = oa.move_fit_check(str(r.get('draft') or ''), p['code'])
        by_move[m.get('move') or '(陈述句)'] += 1
        if str(r.get('draft') or '').strip().endswith('?'):
            q_end += 1
        if _EXP.search(str(r.get('draft') or '')):
            exp += 1
        if not m.get('ok'):
            fails[(m.get('hit') or '')[:40] or '(no-hit)'] += 1
            fail_by_post[p['code']] += 1
    print('草稿总数', n)
    print('以问号结尾 %.0f%% (对照: 高赞回复几乎全是陈述句)' % (100.0 * q_end / n))
    print('第一人称经验 %.1f%%' % (100.0 * exp / n))
    print('帖子类型分布:', dict(by_post.most_common()))
    print('动作分布:', dict(by_move.most_common()))
    print('动作失配: %d 条 = %.0f%%' % (sum(fails.values()), 100.0 * sum(fails.values()) / n))
    print('  按帖子类型:', dict(fail_by_post.most_common()))
    print('  失配原因 top10:')
    for k, v in fails.most_common(10):
        print('    %5d  %s' % (v, k))
    return 0


if __name__ == "__main__":
    sys.exit(main())
