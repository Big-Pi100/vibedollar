#!/usr/bin/env python3
"""未判定 (status='sent') 条目的**释放/清队列**入口 (2026-09-19, owner §a)。

⚠️ 这是**运维入口**, 不是手工 SQL —— 它把活全交给 "pipeline/lead_release"
(与 vibe_leads 的懒释放、v3_scheduler 的 10min 兜底**同一份代码**):
  · 只动 "lead_pool" 的 status/sent_at/claimed_by (target=new) 或
    status/delivered_at (target=expired);
  · **绝不碰 first_claimed_at** → 计费史不变、**不会重复计费**
    (首领即计费: claim_sql 只在 first_claimed_at='' 时写它);
  · **绝不碰 delivered_log** (不在任何 SQL 里);
  · web 领走的人工待判**默永不释放** (--include-web 才动, 慎用);
  · 每批 ≤ --limit 行 + 独立事务 → 不长时间锁表;
  · 每次真跑写一条 run_log (event='unjudged_release') 留痕。

用法 (在业务机 /opt/vibedollar, 用 venv 的 python):
    # 只看数 (默认 dry-run):
    PYTHONIOENCODING=utf-8 venv/bin/python -m scripts.release_unjudged_leads
    # 真跑: 释放**任意年龄**的 agent 未判定 (清历史积压):
    PYTHONIOENCODING=utf-8 venv/bin/python -m scripts.release_unjudged_leads \
        --hours 0 --apply
    # 只按默认阈值 (24h) 释放:
    PYTHONIOENCODING=utf-8 venv/bin/python -m scripts.release_unjudged_leads --apply
    # 限定订阅 / key 前缀:
    ... --subs 400,371 --apply

为什么需要 --hours 0: 默认阈值 (24h) 只清"该清的"; 一次性历史积压 (E2E 残留)
可能全是今天的, 需要显式授权才释放 (不静默改变语义)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from vibedollar_v2.pipeline import lead_release as lr
from vibedollar_v2.pipeline.db import db_conn


def _counts(conn) -> dict:
    q = conn.execute(
        "SELECT "
        " (SELECT COUNT(1) FROM lead_pool WHERE status='sent'),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='sent' AND COALESCE(claimed_by,'')='agent'),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='sent' AND claimed_by='web'),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='sent' AND COALESCE(first_claimed_at,'')=''),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='new'),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='expired')").fetchone()
    return {"sent": int(q[0]), "sent_agent": int(q[1]), "sent_web": int(q[2]),
            "sent_unbilled": int(q[3]), "new": int(q[4]), "expired": int(q[5])}


def _sent_age(conn) -> dict:
    q = conn.execute(
        "SELECT MIN(" + lr.RELEASE_TS_SQL + "), MAX(" + lr.RELEASE_TS_SQL + ") "
        "FROM lead_pool WHERE status='sent'").fetchone()
    return {"oldest": q[0], "newest": q[1]}


def main() -> int:
    ap = argparse.ArgumentParser(description="未判定 sent 释放 (默认 dry-run)")
    ap.add_argument("--hours", type=int, default=None,
                    help=f"年龄阈值 (小时); 0 = 不限年龄 (清历史积压)。默认取 "
                         f"{lr.RELEASE_HOURS_ENV} / {lr.RELEASE_HOURS_DEFAULT}h")
    ap.add_argument("--apply", action="store_true", help="真跑 (不加=只报数)")
    ap.add_argument("--target", default="new", choices=["new", "expired"],
                    help="new=回池 (默认, 保留计费点) / expired=终态")
    ap.add_argument("--subs", default="", help="逗号分隔的 subscription_id (默认全库)")
    ap.add_argument("--key-prefix", default="", help="只释放该 key 前缀的行")
    ap.add_argument("--include-web", action="store_true",
                    help="**危险**: 连 web 人工待判一起释放 (默认排除)")
    ap.add_argument("--limit", type=int, default=lr.RELEASE_BATCH_DEFAULT,
                    help=f"单批上限 (默认 {lr.RELEASE_BATCH_DEFAULT})")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args()

    conn = db_conn()
    out: dict = {}
    try:
        db = str((conn.execute("SELECT current_database()").fetchone() or [""])[0])
        out["db"] = db
        if "vibedollar" not in db:
            print(f"REFUSE: 目标库 {db!r} 不是 vibedollar 库", file=sys.stderr)
            return 2
        out["before"] = _counts(conn)
        out["age"] = _sent_age(conn)
        out["dry_run"] = not a.apply
        out["hours"] = (lr.release_hours() if a.hours is None else a.hours)
        out["target"] = a.target
        out["only_agent"] = not a.include_web
        subs = [int(x) for x in a.subs.split(",") if x.strip()] or [None]
        res = []
        for sid in subs:
            r = lr.release_stale(
                conn, hours=(lr.release_hours() if a.hours is None else a.hours),
                sub_id=sid, api_key=(a.key_prefix or None), limit=a.limit,
                dry_run=not a.apply, only_agent=(not a.include_web),
                target=a.target, reason="script:release_unjudged_leads")
            res.append({k: v for k, v in r.items() if k != "ids"})
            if a.apply:
                conn.commit()
            # 一批干完; 未加 --apply 时不会再变, 直接跳出 (只报数)
            if not a.apply:
                break
            if not sid:
                break
        out["runs"] = res
        out["released"] = sum(x.get("released", 0) for x in res)
        out["scanned"] = sum(x.get("scanned", 0) for x in res)
        out["after"] = _counts(conn)
    finally:
        conn.close()
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        b, af = out["before"], out["after"]
        print(f"[release] 库 {out['db']} | {'DRY-RUN (未写入)' if out['dry_run'] else 'APPLY'}"
              f" | hours={out['hours']} target={out['target']} "
              f"only_agent={out['only_agent']}")
        print(f"  before: sent={b['sent']} (agent={b['sent_agent']} web={b['sent_web']}"
              f" | 未计费 {b['sent_unbilled']}) | new={b['new']} expired={b['expired']}")
        print(f"  最老 sent={out['age']['oldest']} 最新={out['age']['newest']}")
        print(f"  可释放 {out['scanned']} 条 → 实际释放 {out['released']} 条")
        print(f"  after : sent={af['sent']} (agent={af['sent_agent']} web={af['sent_web']}"
              f" | 未计费 {af['sent_unbilled']}) | new={af['new']} expired={af['expired']}")
        print("  计费史: first_claimed_at 未改动 → usage_log/delivered_log 均未触碰")
        if out["dry_run"]:
            print("  (dry-run 不改数据; 确认后加 --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
