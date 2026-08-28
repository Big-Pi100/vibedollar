"""存量产品描述回填 — 官网简介填 product_en + LLM 供需填 sd_json (2026-08-27)。

用法:
  python scripts/backfill_product_desc.py [--limit N] [--dry] [--scope all|mkt|comp]
  python scripts/backfill_product_desc.py --sd [--limit N]   # 只补 sd_json (product_en 已有)
  --dry: 只统计不写
幂等: 已填跳过; 失败记录。

依赖: vibedollar_v2.pipeline.desc_fetch (域名探测 + 官网 tagline + 供需 LLM)。
"""
import argparse
import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
for _base in (os.path.dirname(_here), "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.pipeline.desc_fetch import _gen_sd_json, fetch_product_desc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--scope", default="all", choices=["all", "mkt", "comp"])
    ap.add_argument("--sd", action="store_true",
                    help="只补 sd_json (product_en 已有但 sd_json 空)")
    args = ap.parse_args()

    like = {"all": "%", "mkt": "vibedollar_mkt_%", "comp": "vibedollar_comp_%"}[args.scope]

    conn = db_conn()
    if args.sd:
        rows = conn.execute(
            "SELECT ps.id, ps.product, ps.product_en, ps.sd_json FROM product_subs ps "
            "JOIN api_keys a ON a.api_key=ps.api_key "
            "WHERE ps.status='active' AND a.api_key LIKE ? "
            "AND ps.product_en != '' AND ps.product_en IS NOT NULL "
            "AND (ps.sd_json='' OR ps.sd_json IS NULL OR ps.sd_json=' ') "
            "ORDER BY ps.id LIMIT ?", (like, args.limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT ps.id, ps.product, ps.product_en, ps.sd_json FROM product_subs ps "
            "JOIN api_keys a ON a.api_key=ps.api_key "
            "WHERE ps.status='active' AND a.api_key LIKE ? ORDER BY ps.id LIMIT ?",
            (like, args.limit)).fetchall()
    total = len(rows)
    filled, skipped, failed = 0, 0, 0
    t0 = time.time()
    mode = "sd_json" if args.sd else "product_en+sd_json"
    print(f"待处理 {total} 个订阅 (scope={args.scope}, mode={mode})")

    for sid, product, en, sd in rows:
        if args.sd:
            # 只补 sd_json
            if sd and sd.strip() and sd.strip() != " ":
                skipped += 1
                continue
            desc = en or fetch_product_desc(product)
            if not desc:
                failed += 1
                print(f"  ❌ sub={sid} {product[:30]}: 无 product_en")
                continue
            sd_new = f"[dry] {product}" if args.dry else _gen_sd_json(desc)
            if not sd_new:
                failed += 1
                print(f"  ❌ sub={sid} {product[:30]}: LLM 供需生成失败")
                continue
            if args.dry:
                print(f"  [dry] sub={sid} {product[:30]}: {sd_new[:70]}")
            else:
                conn.execute("UPDATE product_subs SET sd_json=? WHERE id=?",
                             (sd_new, sid))
                conn.commit()
                print(f"  ✅ sub={sid} {product[:30]}: {sd_new[:70]}")
            filled += 1
            continue

        # 全量模式: product_en + sd_json
        if en and en.strip():
            skipped += 1
            continue
        desc = fetch_product_desc(product) if not args.dry else f"[dry] {product}"
        if not desc:
            failed += 1
            print(f"  ❌ sub={sid} {product[:30]}: 无 tagline")
            continue
        if args.dry:
            filled += 1
            print(f"  [dry] sub={sid} {product[:30]}: {desc[:70]}")
        else:
            conn.execute("UPDATE product_subs SET product_en=? WHERE id=?",
                         (desc, sid))
            conn.commit()
            filled += 1
            print(f"  ✅ sub={sid} {product[:30]}: {desc[:70]}")

    print(f"\n完成: 已填 {filled} | 已跳过 {skipped} | 失败 {failed} | 耗时 {time.time()-t0:.0f}s")
    conn.close()


if __name__ == "__main__":
    main()
