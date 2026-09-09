#!/usr/bin/env python3
"""v2.2 step4c: low 池迁移 retire (2026-09-09 — docs/sub-anchor-search-redesign
§3.1.4/§5.1①). agent 清单接管后执行: 出池"无验证价值"的 low sub。

口径 (与 reserve_sync low 候选一致):
  sub_monitor active + sub_reserve tier='low' (8h 重算后)
  + 不在任何 active 订阅的 product_sub_list 引用
  + 近 30d 无 delivered
→ sub_pull.retire_sub (停拉出池; 语料 cleanup 按窗口清; 若未来 agent 清单
  引用 → 重新取货入池, 无数据损失风险 — 幂等可逆)。

用法: python scripts/retire_low_pool.py [--dry-run] [--limit N]
"""
import argparse, os, sys, time
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
sys.path.insert(0, str(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from vibedollar_v2.pipeline.db import db_conn  # noqa: E402
from vibedollar_v2.pipeline import sub_pull  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="0=全部")
    args = ap.parse_args()
    c = db_conn()
    cut30 = time.strftime("%Y-%m-%d %H:%M:%S",
                          time.localtime(int(time.time()) - 30 * 86400))
    refs = {r[0] for r in c.execute(
        "SELECT DISTINCT sub FROM product_sub_list WHERE sub_id IN "
        "(SELECT id FROM product_subs WHERE status='active')").fetchall()}
    refs_low = {s.lower() for s in refs}
    del30 = {str(r[0]).lower() for r in c.execute(
        "SELECT DISTINCT subreddit FROM lead_pool "
        "WHERE status='delivered' AND subreddit != '' AND delivered_at >= %s",
        (cut30,)).fetchall()}
    cands = [str(r[0]) for r in c.execute(
        "SELECT m.sub FROM sub_monitor m JOIN sub_reserve r ON r.sub = m.sub "
        "AND r.tier='low' WHERE m.status='active'").fetchall()]
    cands = [s for s in cands
             if s.lower() not in refs_low and s.lower() not in del30]
    print(f"候选 low retire: {len(cands)} (无清单引用 + 30d 无 delivered)")
    if args.limit:
        cands = cands[:args.limit]
    if args.dry_run:
        print(f"dry-run: 示例 {cands[:15]}")
        return
    n = 0
    for s in cands:
        try:
            sub_pull.retire_sub(s)
            n += 1
        except Exception as e:  # noqa: BLE001
            print(f"  r/{s} retire 失败: {e}")
    print(f"retire 完成: {n} 个 low sub 出池")
    c.close()


if __name__ == "__main__":
    main()
