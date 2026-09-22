#!/usr/bin/env python3
"""一次性修数据: 声明与证据分列 (owner 2026-09-23 "复制草稿 = 声明已发" 口径迁移)。

背景 (docs/core/08-incidents-conventions.md §3.14):
  旧实现里 `mark_sent` "没找到评论" 时写了 `outreach_posted_at=now` + `comment_id=''`,
  于是 (a) 前端按 posted_at 判"已发出"; (b) 服务端 sent 按 comment_id 判"没发" —— 口径打架;
  (c) `_write_match` 旧守卫是 `outreach_comment_id IS NULL`, 而写进去的是空串 →
      该行被**锁死**, 之后按用户名发现真找到评论也写不进。

本脚本修两类历史行 (只这两类, 条件互不覆盖):
  ① 解锁: outreach_comment_id = '' (空串)  → NULL
  ② 纠正: comment_id 为空 且 posted_at 非空 → posted_at = NULL,
          declared_at = COALESCE(已有, outreach_checked_at)  ← **不写 now()**: 只认真实的核对时间

用法 (业务机):
    VIBEDOLLAR_DB_MODE=postgres python scripts/fix_outreach_declared_state.py           # dry-run
    VIBEDOLLAR_DB_MODE=postgres python scripts/fix_outreach_declared_state.py --apply    # 写库

⚠️ 2026-09-23 事故 (本脚本第一版): 条件写成 `outreach_comment_id IS NULL` —— 全库 1594 行
   comment_id 都是 NULL 且绝大多数从未触达 → **全表命中**, 给 1590 条无关行盖了 declared_at。
   当场按 `declared_at IS NOT NULL AND outreach_state<>'unknown'` 回滚 (只留 4 条真声明)。
   教训: 迁移的 WHERE 不能把 "IS NULL" 当"空串"; dry-run 的行数就是安全阀 —— 本次
   dry-run 报了 1594 (预期 4) 却仍然 --apply, **数字不合理就该停**。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline.metrics import _conn  # noqa: E402

LOCK_COND = "outreach_comment_id = ''"
SENT_COND = ("COALESCE(outreach_comment_id, '') = '' "
             "AND outreach_posted_at IS NOT NULL")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写库 (缺省只 dry-run)")
    a = ap.parse_args()
    conn = _conn()
    try:
        try:
            from vibedollar_v2.pipeline.sub_safety import ensure_schema
            ensure_schema(conn)      # 幂等建列 (outreach_declared_at)
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 建列失败 (可能已存在): {e!r}")
        lock = conn.execute(
            "SELECT COUNT(1) FROM delivered_log WHERE " + LOCK_COND).fetchone()[0]
        sent = conn.execute(
            "SELECT COUNT(1) FROM delivered_log WHERE " + SENT_COND).fetchone()[0]
        print(f"① 空串锁死 {lock} 行 → comment_id = NULL")
        print(f"② posted_at 误写 {sent} 行 → posted_at = NULL (declared_at 记核对时间)")
        if not a.apply:
            print("dry-run —— 加 --apply 才写库")
            return 0
        conn.execute("UPDATE delivered_log SET outreach_posted_at = NULL, "
                     "outreach_declared_at = COALESCE(outreach_declared_at, "
                     "outreach_checked_at) WHERE " + SENT_COND)
        conn.execute("UPDATE delivered_log SET outreach_comment_id = NULL WHERE "
                     + LOCK_COND)
        conn.commit()
        lock2 = conn.execute(
            "SELECT COUNT(1) FROM delivered_log WHERE " + LOCK_COND).fetchone()[0]
        sent2 = conn.execute(
            "SELECT COUNT(1) FROM delivered_log WHERE " + SENT_COND).fetchone()[0]
        print(f"已修: 残留 ①{lock2} ②{sent2} (都应为 0)")
        for r in conn.execute(
                "SELECT id, sub_id, COALESCE(outreach_state,''), outreach_declared_at, "
                "COALESCE(outreach_comment_id,'<NULL>') FROM delivered_log "
                "WHERE outreach_declared_at IS NOT NULL ORDER BY id").fetchall():
            print("  回读", r)
        return 0 if (lock2 == 0 and sent2 == 0) else 1
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
