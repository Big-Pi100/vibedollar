#!/usr/bin/env python3
"""迁移 materials → pipeline_leads (2026-09-02 阶段3 — 营销管线正式数据层)。

背景: 判真独立服务 lead_judge_sync 落库 materials (VPS 已验证 295 行) —
用户定调: 应建正式管线表 pipeline_leads 保存 (营销管线的一部分 — A1/A3
消费此表) — materials 是中间临时表 → 一次性迁移 (幂等 — 可重跑)。

补充字段: api_key/track/product 从主程序 PG product_subs (sub_id 反查) —
本地连不上 PG 时回退 marketing.db subscriptions (sub_id → case_name)。

用法 (VPS):
  python scripts/migrate_materials_to_pipeline.py [--dry-run]
"""
from __future__ import annotations

import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)


def _track_of(api_key: str) -> str:
    if "comp_" in api_key:
        return "comp"
    if "mkt_09" in api_key or "mkt_10" in api_key:
        return "hot"
    if "mkt_" in api_key:
        return "cold"
    return "cold"


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只看不动")
    args = ap.parse_args()

    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    try:
        rows = mk.execute(
            "SELECT * FROM materials").fetchall()
    except Exception as e:  # noqa: BLE001
        print(f"读 materials 失败: {e}")
        return

    # sub_id → (api_key, product) — PG product_subs 反查 (只读 — 红线允许)
    sub_meta = {}
    try:
        os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
        from vibedollar_v2.pipeline.db import db_conn
        pg = db_conn()
        try:
            for r in pg.execute(
                    "SELECT id, api_key, product FROM product_subs").fetchall():
                sub_meta[int(r[0])] = (str(r[1]), str(r[2]))
        finally:
            pg.close()
    except Exception as e:  # noqa: BLE001 — PG 不可达 → 回退 subscriptions
        print(f"⚠️ PG 反查失败 ({str(e)[:60]}) — 回退 subscriptions")
        try:
            for r in mk.execute(
                    "SELECT sub_id, case_name FROM subscriptions "
                    "WHERE sub_id > 0").fetchall():
                sub_meta.setdefault(int(r[0]), ("", str(r[1])))
        except Exception:  # noqa: BLE001
            pass

    moved = 0
    skipped = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for r in rows:
        sub_id = int(r["sub_id"] or 0)
        post_id = str(r["post_id"] or "")
        if not post_id:
            skipped += 1
            continue
        dup = mk.execute(
            "SELECT 1 FROM pipeline_leads WHERE sub_id=? AND post_id=?",
            (sub_id, post_id)).fetchone()
        if dup:
            skipped += 1
            continue
        api_key, product = sub_meta.get(sub_id, ("", ""))
        track = _track_of(api_key)
        if args.dry_run:
            print(f"  [dry] sub {sub_id} post {post_id} → "
                  f"{track} ({api_key[:20] or 'no-key'}) {product[:24]}")
            moved += 1
            continue
        mk.execute(
            "INSERT INTO pipeline_leads (sub_id, api_key, track, product, "
            "post_id, url, title, author, subreddit, body, score, reason, "
            "intent, kw, verdict, judge_source, status, claimed_at, consumer, "
            "created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'new','','',?,?)",
            (sub_id, api_key, track, product[:300], post_id,
             str(r["url"] or "")[:500], str(r["title"] or "")[:300],
             str(r["author"] or "")[:120], str(r["subreddit"] or "")[:120],
             str(r["body"] or "")[:4000], int(r["score"] or 0),
             str(r["reason"] or "")[:400], str(r["intent"] or "")[:20],
             str(r["kw"] or "")[:200], str(r["verdict"] or "relevant"),
             str(r["judge_source"] or "server"),
             str(r["created_at"] or now)[:19] or now, now))
        moved += 1
    if not args.dry_run:
        mk.commit()
    print(f"\n迁移: 新入 {moved} | 跳过 {skipped} (无 post_id/已存在)"
          + (" (dry-run)" if args.dry_run else ""))
    if not args.dry_run:
        n = mk.execute("SELECT COUNT(*) FROM pipeline_leads").fetchone()[0]
        print(f"pipeline_leads 现有 {n} 行")
    mk.close()


if __name__ == "__main__":
    main()
