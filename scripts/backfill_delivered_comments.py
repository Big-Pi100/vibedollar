#!/usr/bin/env python3
"""对**已交付线索帖**补采评论 (2026-09-23, owner: "跑")。

背景: 参考池要用"已交付线索帖里的高赞回复", 但评论采集是按 sub 限额做的 ——
sub 355 的 695 条交付帖里只有 222 条在 comment_store 里有评论 (score>=3 的仅 24 条),
池子太薄。本脚本对**缺评论的交付帖**逐帖补采 (/comments/search?link_id=... → comment_store)。

特性:
  · 幂等: 只补 comment_store 里没有评论的帖; 且复用 comment_fetch_log (空帖也记档, 不重拉);
  · 可续跑: 中断后重跑接着补 (进度就是 comment_store / comment_fetch_log 本身);
  · 限流: 帖间 sleep (默认 1.5s) + provider 自身退避; 撞 429 则本轮提前收工 (下轮继续);
  · 只读 Reddit 公开档案, 不发任何东西。

用法 (业务机):
    VIBEDOLLAR_DB_MODE=postgres python scripts/backfill_delivered_comments.py --limit 300
    ... --sub 355          只补某订阅
    ... --sleep 1.0 --per-post 100
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline.metrics import _conn  # noqa: E402

LOG = "comment_fetch_log"


def _ensure_log(c) -> None:
    try:
        c.execute("CREATE TABLE IF NOT EXISTS comment_fetch_log ("
                  "post_id TEXT PRIMARY KEY, n_comments INTEGER, fetched_at TIMESTAMPTZ)")
        c.commit()
    except Exception:  # noqa: BLE001 — 表已存在/权限问题都不影响主流程
        pass


def pending(conn, sub_id: int, limit: int) -> list[dict]:
    """缺评论的交付帖 (去重, 排除已记档的空帖)。"""
    cond = " AND d.sub_id=?" if sub_id else ""
    args: list = [sub_id] if sub_id else []
    rows = conn.execute(
        "SELECT DISTINCT d.post_id, COALESCE(d.sub_id,0) AS sub_id FROM delivered_log d "
        "LEFT JOIN (SELECT DISTINCT post_id FROM comment_store) cs ON cs.post_id = d.post_id "
        "WHERE COALESCE(d.post_id, '') <> '' AND cs.post_id IS NULL" + cond +
        " ORDER BY d.post_id DESC LIMIT ?", tuple(args) + (int(limit),)).fetchall()
    out = [dict(r) for r in rows]
    try:
        known = {str(dict(r)["post_id"]) for r in
                 conn.execute("SELECT post_id FROM " + LOG).fetchall()}
        out = [x for x in out if str(x["post_id"]) not in known]
    except Exception:  # noqa: BLE001
        pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub", type=int, default=0, help="只补这个订阅 (0=全部)")
    ap.add_argument("--limit", type=int, default=200, help="本轮最多补多少帖")
    ap.add_argument("--per-post", type=int, default=100, help="每帖最多拉多少评论")
    ap.add_argument("--sleep", type=float, default=1.5, help="帖间间隔(秒)")
    a = ap.parse_args()

    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp

    p = ArcticShiftProvider()
    conn = _conn()
    _ensure_log(conn)
    todo = pending(conn, a.sub, a.limit)
    print("[backfill] 待补 %d 帖 (sub=%s, per_post=%d)" % (len(todo), a.sub or "all", a.per_post),
          flush=True)
    n_post = n_comm = n_new = n_empty = n_fail = 0
    for i, x in enumerate(todo, 1):
        if _asp._RATE_LIMITED and time.time() - float(_asp._RATE_LIMITED) < 300:
            print("[backfill] Arctic 429 限流中 —— 本轮收工, 稍后重跑接着补", flush=True)
            break
        pid = str(x["post_id"])
        try:
            rc = p.fetch_post_comments(pid, limit=a.per_post)
            cms = rc if isinstance(rc, list) else (rc.get("data") or [])
            added = post_store.upsert_comments(cms) if cms else 0
            n_post += 1
            n_comm += len(cms)
            n_new += int(added or 0)
            if not cms:
                n_empty += 1
            conn.execute("INSERT INTO " + LOG + " (post_id, n_comments, fetched_at) "
                         "VALUES (?, ?, now()) ON CONFLICT (post_id) DO UPDATE "
                         "SET n_comments=EXCLUDED.n_comments, fetched_at=EXCLUDED.fetched_at",
                         (pid, len(cms)))
            conn.commit()
        except Exception as e:  # noqa: BLE001 — 单帖失败继续
            n_fail += 1
            print("[backfill] %s fail: %s" % (pid, str(e)[:80]), flush=True)
        if i % 25 == 0:
            print("[backfill] %d/%d 帖 · 评论 %d · 新入库 %d · 空帖 %d · 失败 %d"
                  % (i, len(todo), n_comm, n_new, n_empty, n_fail), flush=True)
        time.sleep(a.sleep)
    print("[backfill] DONE posts=%d comments=%d new=%d empty=%d fail=%d"
          % (n_post, n_comm, n_new, n_empty, n_fail), flush=True)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
