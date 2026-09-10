#!/usr/bin/env python3
"""v2.2 sub 清单存量回填 (2026-09-09 — docs/sub-anchor-search-redesign §5.1②).

彻底 sub 锚点 (Q1) 上线前, 现有订阅无 sub_list → 按"历史验证面"回填:
初始清单 = 该订阅 lead_pool 历史命中过的 subreddit (去重),
按 delivered 数 DESC 优先, pooled 数 DESC 次级, 封顶 N (默认 20)。
营销舰队 (mkt/comp 等内部账号) 同规则回填。

用法 (服务器, 生产 PG):
  python scripts/backfill_sub_list.py [--dry-run] [--cap 20]

幂等: INSERT OR IGNORE (撞已存在行跳过 — agent 已手动改过的清单不覆盖,
但 replace 过的清单可能有 agent 删掉的 sub → 本脚本只补不删)。
"""
import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402
from vibedollar_v2.subname import norm_sub  # noqa: E402 — 2026-09-10: sub 名归一化

CAP_DEFAULT = 20


def main() -> None:
    ap = argparse.ArgumentParser(description="sub 清单存量回填 (历史命中面)")
    ap.add_argument("--dry-run", action="store_true", help="只看不写")
    ap.add_argument("--cap", type=int, default=CAP_DEFAULT, help="每订阅封顶")
    ap.add_argument("--scope", default="all",
                    help="all=全部 active 订阅 / customer / internal (mkt/comp)")
    args = ap.parse_args()

    conn = db_conn()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        scope_sql = ""
        if args.scope == "customer":
            scope_sql = " AND COALESCE(ak.account_kind,'customer')='customer'"
        elif args.scope == "internal":
            scope_sql = " AND COALESCE(ak.account_kind,'customer')!='customer'"
        subs = conn.execute(
            "SELECT s.id, s.api_key, s.product, s.product_id, "
            "COALESCE(ak.account_kind,'customer') kind "
            "FROM product_subs s LEFT JOIN api_keys ak ON ak.api_key = s.api_key "
            "WHERE s.status='active' AND s.product_id > 0" + scope_sql +
            " ORDER BY s.id").fetchall()
        total_added = total_skipped = 0
        detail = []
        for sid, api_key, product, pid, kind in subs:
            # 该订阅历史命中 sub (delivered 优先排序, pooled 次级)
            rows = conn.execute(
                "SELECT subreddit, "
                "COUNT(*) FILTER (WHERE status='delivered') n_del, "
                "COUNT(*) n_pool "
                "FROM lead_pool WHERE sub_id=? AND subreddit != '' "
                "GROUP BY subreddit "
                "ORDER BY n_del DESC, n_pool DESC LIMIT ?",
                (sid, args.cap)).fetchall()
            added = skipped = 0
            got = []
            for sub, n_del, n_pool in rows:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO product_sub_list "
                    "(sub_id, sub, added_at, source) VALUES (?,?,?,?)",
                    (sid, norm_sub(sub), now, "backfill"))
                if cur.rowcount:
                    added += 1
                    got.append(f"{sub}(d{n_del})")
                else:
                    skipped += 1
            total_added += added
            total_skipped += skipped
            detail.append({"sub_id": sid, "kind": kind,
                           "product": str(product)[:24],
                           "added": added, "skipped": skipped,
                           "top": got[:5]})
            if not args.dry_run and (added or skipped):
                conn.commit()
        if args.dry_run:
            print("dry-run: 不写库")
        print(f"回填完成: 订阅 {len(subs)} | 新增 {total_added} | 已存在跳过 "
              f"{total_skipped} (source=backfill, 每订阅封顶 {args.cap})")
        for d in detail:
            print(f"  sub{d['sub_id']} [{d['kind']}] {d['product']}: "
                  f"+{d['added']} skip={d['skipped']} "
                  f"{' '.join(d['top'][:3])}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
