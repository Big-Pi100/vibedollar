#!/usr/bin/env python3
"""一次性回填: 交付台账的正文快照 (delivered_log.body) + 帖子 id (post_id)。

背景 (docs/delivered-detail-id-mismatch-20260912.md §3): 交付物正文原来只存在于
`lead_pool`(建候选时的临时副本) 与 `post_store`(按 sub 分档过期的语料) ——
`delivered_log` 没有 body 列, 语料一过保留窗, 交付历史正文就永久丢失 (结构性风险)。

B 步已在交付路径写快照; 本脚本把**历史行**按多源回退补上:
    快照(无) → lead_pool → post_store(按 post id) → comment_store
让它们不再依赖任何会过期的临时表。

用法 (业务机):
    VIBEDOLLAR_DB_MODE=postgres python scripts/backfill_delivered_body.py           # dry-run
    VIBEDOLLAR_DB_MODE=postgres python scripts/backfill_delivered_body.py --apply    # 写库

幂等: 只补 COALESCE(body,'')='' 的行 —— 重跑一次应报 "本次可补 0"。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline.metrics import (  # noqa: E402
    _conn, delivered_body, post_id_from_url)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写库 (缺省只 dry-run)")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少行 (0=全部)")
    a = ap.parse_args()

    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(1) FROM delivered_log").fetchone()[0]
        have = conn.execute(
            "SELECT COUNT(1) FROM delivered_log WHERE COALESCE(body,'') <> ''").fetchone()[0]
        sql = ("SELECT id, api_key, COALESCE(sub_id,0), COALESCE(url,''), "
               "COALESCE(url_hash,''), COALESCE(url,'') "
               "FROM delivered_log WHERE COALESCE(body,'') = ''")
        if a.limit:
            sql += f" LIMIT {int(a.limit)}"
        rows = conn.execute(sql).fetchall()
        print(f"交付行总数={total} 已有快照={have} 待补={len(rows)}"
              f"  {'[APPLY]' if a.apply else '[DRY-RUN]'}")

        by_src: dict[str, int] = {}
        still_missing = 0
        updated = 0
        for i, r in enumerate(rows, 1):
            body, src = delivered_body(conn, r[1], r[2], r[3], r[4])
            pid = post_id_from_url(r[3])
            if body:
                by_src[src] = by_src.get(src, 0) + 1
            else:
                still_missing += 1
            if a.apply:
                conn.execute(
                    "UPDATE delivered_log SET body=?, post_id=? "
                    "WHERE id=? AND COALESCE(body,'')=''",
                    (body or "", pid, r[0]))
                updated += 1
                if i % 100 == 0:
                    conn.commit()
                    print(f"  ... {i}/{len(rows)}")
        if a.apply:
            conn.commit()

        print("按来源可补:", ", ".join(f"{k}={v}" for k, v in sorted(by_src.items())) or "(无)")
        print(f"仍然没有正文的={still_missing}")
        if a.apply:
            after = conn.execute(
                "SELECT COUNT(1) FROM delivered_log WHERE COALESCE(body,'') <> ''"
            ).fetchone()[0]
            print(f"写库完成: UPDATE 语句发出={updated} 有快照 {have} → {after}")
        else:
            print("(dry-run — 加 --apply 才写库)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
