#!/usr/bin/env python3
"""作废旧草稿 (owner 2026-09-24: 旧的草稿都应该重新写过, 留着基本没有什么价值)。

为什么作废: 那批稿子是在**旧任务书**(没有「他发这条想要什么」段、范例清一色问句)下写的。
回测 (最近 300 条): 以问号结尾 67%、第一人称经验 0.7%、**动作与帖子意图失配 43%** ——
留着它会让客户继续复制「考问作者」的句子。

做法 (**可逆**): 先把现有 outreach_draft 原样归档到 outreach_draft_archive
  (含 api_key / sub_id / post_id / 帖子意图 / 动作判定 / 归档时间 / 原因),
再把 delivered_log.outreach_draft 清空 —— 之后 agent 再来取任务书就是「还没写稿」,
用新的任务书重写。清空**不动计费**: 草稿从来不是计费物 (计的是 leads)。

为什么归档而不是直接删: ① 出问题能回滚 (一句 UPDATE ... FROM archive);
  ② 这批稿子是「动作失配」的**负样本集**, 复盘要用。

用法: python scripts/purge_stale_drafts.py            # 只预演 (默认)
      python scripts/purge_stale_drafts.py --apply    # 真写 (归档 + 清空)
"""
from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import outreach_advice as oa  # noqa: E402

ARCHIVE_DDL = ("CREATE TABLE IF NOT EXISTS outreach_draft_archive ("
               "  delivered_id INTEGER, api_key TEXT, sub_id INTEGER, post_id TEXT, "
               "  draft TEXT, poster_intent TEXT, move_ok BOOLEAN, move_hit TEXT, "
               "  archived_at TEXT, reason TEXT)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写 (默认只预演)")
    args = ap.parse_args()
    c = oa.db_conn()
    try:
        rows = [dict(r) for r in c.execute(
            "SELECT dl.id, dl.api_key, dl.sub_id, dl.post_id, dl.outreach_draft AS draft, "
            "  COALESCE(dl.title, ps.title, '') AS title, COALESCE(ps.body, '') AS body "
            "FROM delivered_log dl LEFT JOIN post_store ps ON ps.post_id = dl.post_id "
            "WHERE COALESCE(dl.outreach_draft, '') <> ''").fetchall()]
        if not rows:
            print('没有存量草稿 (已经是干净的)')
            return 0
        by_post = collections.Counter()
        bad = 0
        for r in rows:
            p = oa.poster_intent({'title': r.get('title') or '', 'body': r.get('body') or ''})
            m = oa.move_fit_check(str(r.get('draft') or ''), p['code'])
            by_post[p['code']] += 1
            r['_p'] = p['code']
            r['_ok'] = bool(m.get('ok'))
            r['_hit'] = (m.get('hit') or '')[:40]
            if not m.get('ok'):
                bad += 1
        print('待作废草稿: %d 条   其中动作失配: %d 条 = %.0f%%' % (len(rows), bad, 100.0 * bad / len(rows)))
        print('帖子类型分布:', dict(by_post.most_common()))
        if not args.apply:
            print('')
            print('预演样例 (前 3 条, 展示为什么该重写):')
            for r in rows[:3]:
                print('  [%s] %s' % (r['_p'], str(r['draft'])[:90]))
                print('      帖子: %s' % str(r.get('title') or '')[:80])
            print('')
            print('预演结束 —— 加 --apply 归档 + 清空')
            return 0
        c.execute(ARCHIVE_DDL)
        import time as _t
        now = _t.strftime('%Y-%m-%d %H:%M:%S')
        for r in rows:
            c.execute("INSERT INTO outreach_draft_archive (delivered_id, api_key, sub_id, post_id, "
                      "  draft, poster_intent, move_ok, move_hit, archived_at, reason) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (int(r['id']), r['api_key'], r.get('sub_id'), r.get('post_id'), r['draft'],
                       r['_p'], r['_ok'], r['_hit'], now,
                       '旧任务书产物 + 动作失配率 43% (owner: 旧的草稿都应该重新写过)'))
        c.execute("UPDATE delivered_log SET outreach_draft='' "
                  "WHERE COALESCE(outreach_draft,'') <> ''")
        c.commit()
        left = dict(c.execute("SELECT COUNT(*) AS n FROM delivered_log "
                              "WHERE COALESCE(outreach_draft,'') <> ''").fetchone())
        arch = dict(c.execute('SELECT COUNT(*) AS n FROM outreach_draft_archive').fetchone())
        print('已归档 %d 条 (表内累计 %s), 线上残留草稿 %s 条' % (len(rows), arch.get('n'), left.get('n')))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
