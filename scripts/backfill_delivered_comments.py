#!/usr/bin/env python3
"""交付帖评论补采 / 复采 (CLI 薄封装 → pipeline.reply_pool)。

用法 (业务机):
    VIBEDOLLAR_DB_MODE=postgres python scripts/backfill_delivered_comments.py --limit 300
    ... --sub 355                 只做某订阅
    ... --refresh --stale-days 3  只复采"快照过期"的帖 (默认也是这个模式之外的一次性补采)
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import reply_pool  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub", type=int, default=0, help="只做这个订阅 (0=全部)")
    ap.add_argument("--limit", type=int, default=200, help="本轮最多多少帖")
    ap.add_argument("--per-post", type=int, default=reply_pool.DEFAULT_PER_POST)
    ap.add_argument("--sleep", type=float, default=reply_pool.DEFAULT_SLEEP)
    ap.add_argument("--stale-days", type=int, default=reply_pool.STALE_DAYS)
    ap.add_argument("--refresh", action="store_true",
                    help="复采模式 (默认: 缺评论优先 + 过期复采, 都是同一套逻辑)")
    a = ap.parse_args()

    conn = reply_pool._conn()
    reply_pool._ensure_log(conn)
    items = reply_pool.targets(conn, sub_id=a.sub, limit=a.limit, stale_days=a.stale_days)
    print("[backfill] 待处理 %d 帖 (sub=%s, stale_days=%d)" % (len(items), a.sub or "all",
                                                              a.stale_days), flush=True)
    out = reply_pool.fetch_and_store(conn, items, per_post=a.per_post, sleep=a.sleep,
                                     tag="refresh" if a.refresh else "backfill")
    print("[backfill] DONE " + str(out), flush=True)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
