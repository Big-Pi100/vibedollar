#!/usr/bin/env python3
"""C5 `lead_pool` 治理清理 (2026-09-11) —— **批次化 + 默认 dry-run**。

背景 (docs/sub-catalog-capacity-pull-plan-20260911.md §2.4):
  · 310,597 行 / 1,165 MB, 3,931 B/行; `new` 占 94% 行数, 其中 body 302 MB
  · C5 口径: `new` 不存正文 (领取时由 vibe_leads 从 post_store/comment_store 附着)、
    单订阅未领候选上限 5,000、`new` 超 30 天清理、`rejected` 保留 90 天
本脚本负责**一次性历史积压** (代码侧 word_optimizer 只做每日稳态兜底, 每 sub 每轮
最多 5,000 / 超龄 20,000 —— 207k 积压按日跑要 40 天)。

三个阶段 (按此顺序执行, 避免白改即将删除的行):
  1. cap   —— 单订阅 new 超 5,000: 按 score DESC, created_at DESC 留头部, 裁尾
  2. stale —— new 超 30 天未领: 直接删
  3. body  —— 剩下的 new 行 body 清空 (正文改由领取时附着)

用法 (在服务器, /opt/vibedollar):
    # 只看数 (默认 dry-run, 不写任何数据):
    python -m scripts.cleanup_lead_pool --phase all
    # 真跑 (需显式 --apply; 建议先跑 cap+stale, 再跑 body):
    python -m scripts.cleanup_lead_pool --phase cap,stale --apply
    python -m scripts.cleanup_lead_pool --phase body --apply
    # 清理后回收空间 (可选, 会短暂加重 IO):
    python -m scripts.cleanup_lead_pool --vacuum

安全:
  · 目标库名必须含 "vibedollar" (防误连其它库); 只动 lead_pool 且只动 status='new'
    (以及 body 清理阶段的 new 行) —— sent/delivered/rejected/expired 一律不碰;
  · 每批一条语句 + 独立事务 + 批间 sleep (默认 0.2s) → 不长时间锁表, autovacuum
    跟得上; 中断即停, 重跑继续 (幂等)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from vibedollar_v2.pipeline.db import db_conn

# 与 word_optimizer 常量保持一致 (唯一定义处; 脚本用于历史积压, 批量更大)
SUB_CAND_CAP = 5000
NEW_RETENTION_DAYS = 30
BATCH = 20000          # 每批行数
SLEEP = 0.2            # 批间休眠 (秒)


def _counts(conn) -> dict:
    q = conn.execute(
        "SELECT "
        " (SELECT COUNT(1) FROM lead_pool WHERE status='new'),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='new' AND COALESCE(body,'')<>''),"
        " (SELECT pg_size_pretty(pg_total_relation_size('lead_pool'))),"
        " (SELECT COALESCE(SUM(GREATEST(n - ?, 0)), 0) FROM "
        "   (SELECT COUNT(1) n FROM lead_pool WHERE status='new' GROUP BY sub_id) t),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='new' AND created_at <> '' "
        "   AND created_at < ?),"
        " (SELECT COUNT(1) FROM lead_pool WHERE status='rejected' AND delivered_at <> '' "
        "   AND delivered_at < ?)"
        , (SUB_CAND_CAP,
           time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - NEW_RETENTION_DAYS * 86400)),
           time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - 90 * 86400)))).fetchone()
    return {"new_rows": int(q[0]), "new_with_body": int(q[1]),
            "table_size": q[2], "cap_excess": int(q[3]),
            "stale_new_30d": int(q[4]), "rejected_over_90d": int(q[5])}


def phase_cap(conn, *, apply: bool, batch: int, max_batches: int) -> dict:
    """单订阅 new 超上限 → 裁尾 (score DESC, created_at DESC 留头部)。"""
    over = conn.execute(
        "SELECT sub_id FROM lead_pool WHERE status='new' "
        "GROUP BY sub_id HAVING COUNT(1) > ?", (SUB_CAND_CAP,)).fetchall()
    deleted = 0
    for (sid,) in over:
        for _ in range(max_batches):
            if not apply:
                break
            n = conn.execute(
                "WITH doomed AS (SELECT id FROM lead_pool WHERE sub_id=? "
                "AND status='new' ORDER BY score DESC, created_at DESC "
                "OFFSET ? LIMIT ?) "
                "DELETE FROM lead_pool WHERE id IN (SELECT id FROM doomed)",
                (int(sid), SUB_CAND_CAP, batch)).rowcount
            conn.commit()
            deleted += n
            if n < batch:
                break
            time.sleep(SLEEP)
    return {"subs_over_cap": len(over), "deleted": deleted}


def phase_stale(conn, *, apply: bool, batch: int, max_batches: int) -> dict:
    """new 超 30 天未领 → 删。"""
    before = time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() - NEW_RETENTION_DAYS * 86400))
    deleted = 0
    for _ in range(max_batches):
        if not apply:
            break
        n = conn.execute(
            "WITH doomed AS (SELECT id FROM lead_pool WHERE status='new' "
            "AND created_at <> '' AND created_at < ? LIMIT ?) "
            "DELETE FROM lead_pool WHERE id IN (SELECT id FROM doomed)",
            (before, batch)).rowcount
        conn.commit()
        deleted += n
        if n < batch:
            break
        time.sleep(SLEEP)
    return {"deleted": deleted}


def phase_body(conn, *, apply: bool, batch: int, max_batches: int) -> dict:
    """剩余的 new 行 body 清空 (正文改由领取时附着)。"""
    cleared = 0
    for _ in range(max_batches):
        if not apply:
            break
        n = conn.execute(
            "WITH doomed AS (SELECT id FROM lead_pool WHERE status='new' "
            "AND COALESCE(body,'') <> '' LIMIT ?) "
            "UPDATE lead_pool SET body='' WHERE id IN (SELECT id FROM doomed)",
            (batch,)).rowcount
        conn.commit()
        cleared += n
        if n < batch:
            break
        time.sleep(SLEEP)
    return {"cleared": cleared}


def vacuum() -> None:
    c = db_conn()
    try:
        # VACUUM 不能在事务块里跑 → 借原生连接开 autocommit (仅本脚本; 用后复原)
        c._conn.autocommit = True
        t0 = time.time()
        c.execute("VACUUM (ANALYZE) lead_pool")
        print(f"[C5] VACUUM (ANALYZE) lead_pool 完成 ({time.time() - t0:.1f}s)")
        c._conn.autocommit = False
    finally:
        c.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="C5 lead_pool 治理清理 (默认 dry-run)")
    ap.add_argument("--phase", default="all",
                    help="cap,stale,body / all (默认 all; 按 cap→stale→body 顺序)")
    ap.add_argument("--apply", action="store_true", help="真跑 (不加=只报数)")
    ap.add_argument("--batch", type=int, default=BATCH, help=f"每批行数 (默认 {BATCH})")
    ap.add_argument("--max-batches", type=int, default=200,
                    help="每阶段最多几批 (默认 200; 防一次跑太久)")
    ap.add_argument("--vacuum", action="store_true", help="清理后 VACUUM (ANALYZE)")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args()

    conn = db_conn()
    out: dict = {}
    try:
        _row = conn.execute("SELECT current_database()").fetchone()
        dsn_tail = str(_row[0]) if _row else ""
        out["db"] = dsn_tail
        if "vibedollar" not in dsn_tail:
            print(f"REFUSE: 目标库 {dsn_tail!r} 不是 vibedollar 库", file=sys.stderr)
            return 2
        out["before"] = _counts(conn)
        phases = (["cap", "stale", "body"] if a.phase == "all"
                  else [p.strip() for p in a.phase.split(",") if p.strip()])
        out["dry_run"] = not a.apply
        out["phases"] = phases
        for p in phases:
            t0 = time.time()
            if p == "cap":
                r = phase_cap(conn, apply=a.apply, batch=a.batch,
                              max_batches=a.max_batches)
            elif p == "stale":
                r = phase_stale(conn, apply=a.apply, batch=a.batch,
                                max_batches=a.max_batches)
            elif p == "body":
                r = phase_body(conn, apply=a.apply, batch=a.batch,
                               max_batches=a.max_batches)
            else:
                print(f"未知阶段: {p}", file=sys.stderr)
                return 2
            r["seconds"] = round(time.time() - t0, 1)
            out[p] = r
        out["after"] = _counts(conn)
    finally:
        conn.close()
    if a.vacuum and a.apply:
        vacuum()
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        b, af = out["before"], out["after"]
        print(f"[C5] 库 {out['db']} | {'DRY-RUN (未写入)' if out['dry_run'] else 'APPLY'}")
        print(f"  before: new={b['new_rows']} (带正文 {b['new_with_body']}) "
              f"表 {b['table_size']} | 超上限待裁 {b['cap_excess']} | "
              f"超 30 天 {b['stale_new_30d']} | rejected>90d {b['rejected_over_90d']}")
        for p in out["phases"]:
            print(f"  {p}: {out[p]}")
        if out["dry_run"]:
            print("  (dry-run 不改数据; 确认后加 --apply)")
        print(f"  after: new={af['new_rows']} (带正文 {af['new_with_body']}) "
              f"表 {af['table_size']}")
        if not a.vacuum:
            print("  提示: 清理完可加 --vacuum 回收空间")
    return 0


if __name__ == "__main__":
    sys.exit(main())
