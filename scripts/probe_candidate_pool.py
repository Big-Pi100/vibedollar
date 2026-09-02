#!/usr/bin/env python3
"""probe_candidate_pool — 只读查营销订阅候选积累 (VPS 用)。

用途: 端到端验证前置 (#584 等候选) — 看每个营销订阅的 lead_pool 积累
      (new 候选数 + 最近入池时间 + 订阅 last_run_at — 判断是否在积累)。

只读: 不 claim / 不消费 / 不改任何数据 (PG SELECT only)。

用法 (VPS):
  python probe_candidate_pool.py [--key mkt|comp] [--min-new N]
"""
import argparse
import os
import sys

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
sys.path.insert(0, "/opt/vibedollar")

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="只读查营销订阅候选积累")
    ap.add_argument("--key", default="mkt", choices=["mkt", "comp"],
                    help="key 前缀 (mkt=营销 / comp=竞品)")
    ap.add_argument("--min-new", type=int, default=0,
                    help="只显示 new ≥ N 的订阅")
    args = ap.parse_args()

    like = f"vibedollar_{args.key}_%"
    pg = db_conn()
    try:
        rows = pg.execute(
            "SELECT ps.id, ps.api_key, ps.product, ps.last_run_at, "
            " (SELECT COUNT(*) FROM lead_pool lp WHERE lp.sub_id=ps.id "
            "  AND lp.status='new') AS new_n, "
            " (SELECT MAX(lp.created_at) FROM lead_pool lp "
            "  WHERE lp.sub_id=ps.id) AS last_lead_at "
            "FROM product_subs ps WHERE ps.status='active' "
            "AND ps.api_key LIKE ? ORDER BY ps.api_key, ps.id",
            (like,)).fetchall()
    finally:
        pg.close()

    total_new = 0
    active = 0
    print(f"{'sub_id':>6} {'key':<15} {'产品':<30} {'new':>4} "
          f"{'last_run_at':<20} {'last_lead_at'}")
    print("-" * 90)
    for r in rows:
        sid, key, product, last_run, new_n, last_lead = r
        if new_n < args.min_new:
            continue
        active += 1
        total_new += int(new_n or 0)
        print(f"{sid:>6} {str(key)[:13]:<15} {str(product)[:30]:<30} "
              f"{int(new_n or 0):>4} {str(last_run or ''):<20} "
              f"{str(last_lead or '')[:19]}")
    print("-" * 90)
    print(f"active 营销订阅: {active} | 累计 new 候选: {total_new}")


if __name__ == "__main__":
    main()
