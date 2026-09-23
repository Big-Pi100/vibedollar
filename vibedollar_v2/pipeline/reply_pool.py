#!/usr/bin/env python3
"""交付帖评论补采 / 复采 (参考池的数据腿) —— 2026-09-23 owner 定的三件事之二三。

背景 (docs/core/08 §3.24): 「相关帖池」= 该订阅**已交付线索帖**里的高赞回复。实测发现:
  · 补采(一次)买到的是**覆盖面**, 不是**高互动存量** —— 冷帖补进来赞数还是 0/1;
  · 赞数是**会涨的**, 而我们存的是**快照** → 必须**定期复采**同一批帖, 高互动存量才会变大。

本模块给两件事:
  · backfill: 补**缺评论**的交付帖 (一次性把覆盖面拉满);
  · refresh:  复采**评论快照过期**的交付帖 (默认 3 天), 让赞数追上现实 —— 挂到 6h 巡检腿;
两者同一套取数/入库/记档逻辑 (comment_store + comment_fetch_log), 幂等可续跑。

边界: 只读 Reddit 公开档案 (/comments/search?link_id=...), 不发任何东西。
"""
from __future__ import annotations

import time

LOG = "comment_fetch_log"
DEFAULT_PER_POST = 100     # Arctic 单页上限
DEFAULT_SLEEP = 1.2        # 帖间间隔 (限流)
STALE_DAYS = 3             # 评论快照多久算旧 → 复采


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def _ensure_log(conn) -> None:
    try:
        # fetched_at 保持 TEXT (与既有 comment_fetch_log 一致 —— 表已存在, 改类型会动到线上数据)
        conn.execute("CREATE TABLE IF NOT EXISTS " + LOG + " ("
                     "post_id TEXT PRIMARY KEY, n_comments INTEGER, fetched_at TEXT)")
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


def targets(conn, sub_id: int = 0, limit: int = 200, stale_days: int = STALE_DAYS) -> list[dict]:
    """待补/待复采的交付帖。

    · 缺评论的 (comment_store 里一条都没有) → 补;
    · 有评论但**最新快照早于 stale_days** 的 → 复采 (赞数会涨)。
    """
    cond = " AND d.sub_id=?" if sub_id else ""
    args: list = [sub_id] if sub_id else []
    rows = conn.execute(
        "SELECT d.post_id, COALESCE(d.sub_id,0) AS sub_id, "
        "       COUNT(cs.comment_id) AS have, MAX(cs.fetched_at) AS newest "
        "FROM delivered_log d LEFT JOIN comment_store cs ON cs.post_id = d.post_id "
        "WHERE COALESCE(d.post_id, '') <> ''" + cond +
        " GROUP BY d.post_id, d.sub_id "
        # 注意: comment_store.fetched_at 是 **TEXT** ('YYYY-MM-DD HH:MM:SS'), 不能直接和
        #   timestamptz 比 —— 左边显式 ::timestamptz (2026-09-23 实测踩到 UndefinedFunction)。
        " HAVING COUNT(cs.comment_id) = 0 "
        "     OR MAX(cs.fetched_at)::timestamptz < now() - (? || ' days')::interval "
        " ORDER BY have ASC, d.post_id DESC LIMIT ?",
        tuple(args) + (str(int(stale_days)), int(limit))).fetchall()
    return [dict(r) for r in rows]


def fetch_and_store(conn, items: list[dict], per_post: int = DEFAULT_PER_POST,
                    sleep: float = DEFAULT_SLEEP, tag: str = "pool") -> dict:
    """逐帖取评论 → comment_store, 并记 comment_fetch_log。幂等 + 可续跑。"""
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    p = ArcticShiftProvider()
    n_post = n_comm = n_new = n_empty = n_fail = 0
    for i, x in enumerate(items, 1):
        if _asp._RATE_LIMITED and time.time() - float(_asp._RATE_LIMITED) < 300:
            print("[%s] Arctic 429 限流中 —— 本轮收工, 稍后接着来" % tag, flush=True)
            break
        pid = str(x.get("post_id"))
        try:
            rc = p.fetch_post_comments(pid, limit=per_post)
            cms = rc if isinstance(rc, list) else (rc.get("data") or [])
            added = post_store.upsert_comments(cms) if cms else 0
            n_post += 1
            n_comm += len(cms)
            n_new += int(added or 0)
            if not cms:
                n_empty += 1
            conn.execute("INSERT INTO " + LOG + " (post_id, n_comments, fetched_at) "
                         "VALUES (?, ?, to_char(now(), 'YYYY-MM-DD HH24:MI:SS')) "
                         "ON CONFLICT (post_id) DO UPDATE "
                         "SET n_comments=EXCLUDED.n_comments, fetched_at=EXCLUDED.fetched_at",
                         (pid, len(cms)))
            conn.commit()
        except Exception as e:  # noqa: BLE001 — 单帖失败继续
            n_fail += 1
            print("[%s] %s fail: %s" % (tag, pid, str(e)[:80]), flush=True)
        if i % 25 == 0:
            print("[%s] %d/%d 帖 · 评论 %d · 新入库 %d · 空帖 %d · 失败 %d"
                  % (tag, i, len(items), n_comm, n_new, n_empty, n_fail), flush=True)
        time.sleep(sleep)
    return {"posts": n_post, "comments": n_comm, "new": n_new, "empty": n_empty,
            "fail": n_fail}


def refresh(limit: int = 40, sub_id: int = 0, stale_days: int = STALE_DAYS,
            per_post: int = DEFAULT_PER_POST, sleep: float = DEFAULT_SLEEP) -> dict:
    """6h 巡检腿调用的入口: 复采"快照过期"的交付帖 (默认 40 帖/轮 ≈ 160 帖/天)。"""
    conn = _conn()
    try:
        _ensure_log(conn)
        items = targets(conn, sub_id=sub_id, limit=limit, stale_days=stale_days)
        if not items:
            return {"posts": 0, "comments": 0, "new": 0, "empty": 0, "fail": 0,
                    "note": "no_stale_targets"}
        out = fetch_and_store(conn, items, per_post=per_post, sleep=sleep, tag="refresh")
        out["targets"] = len(items)
        return out
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
