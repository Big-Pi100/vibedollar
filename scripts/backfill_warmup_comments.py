#!/usr/bin/env python3
"""给**养号社区**补评论语料 (owner: "达人参考会被用到养号的草稿创作中了吗")。

为什么需要: 养号社区不在任何订阅里 → 主程序从不拉它们的评论, 我们库里几乎没有 (NoStupidQuestions
只有 27 条) → "范例富集"选不出人 (条数>=6 / 中位赞>=2 / 有赞>=3) → 养号任务书里那段是空的。
做法: 取这些 sub 的**高互动帖** (post_store 里 comments_count / score 靠前), 逐帖按 link_id 拉评论
(arctic 档案, **带真实赞数**) → comment_store; 直接复用 reply_pool.fetch_and_store (幂等可续跑)。
"""
import argparse, sys, time
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import reply_pool, warmup
from vibedollar_v2.pipeline.metrics import _conn


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subs", default="", help="逗号分隔; 默认 = 养号清单里所有 comment 角色社区")
    ap.add_argument("--per-sub", type=int, default=12, help="每个社区取几条第互动帖")
    ap.add_argument("--comments", type=int, default=60, help="每帖最多拉几条评论")
    ap.add_argument("--sleep", type=float, default=0.8)
    ap.add_argument("--fresh-posts", action="store_true",
                    help="先从档案拉该 sub 最近 100 帖, 按评论数取最热闹的 (库里那批老帖多半 0 评论, "
                         "拉不到东西 —— 实测 NoStupidQuestions 12 帖只回来 25 条评论)")
    a = ap.parse_args()
    subs = [x.strip() for x in a.subs.split(",") if x.strip()] or \
           [x["sub"] for x in warmup.WARMUP_SEED if x["role"] == "comment"]
    conn = _conn()
    tot = {"posts": 0, "comments": 0, "new": 0}
    try:
        for sub in subs:
            if a.fresh_posts:
                try:
                    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
                    from vibedollar_v2.pipeline.post_store import upsert_posts
                    _p = ArcticShiftProvider()
                    _posts = [x for x in (_p.fetch_subreddit_posts(sub, limit=100, days=14) or [])
                              if int(x.get("created_utc") or 0) > 0]
                    if _posts:
                        upsert_posts(_posts)
                    _posts.sort(key=lambda x: -int(x.get("comments_count") or 0))
                    print("[warmup-corpus] r/%s: 档案取回 %d 帖, 按评论数最热: %s"
                          % (sub, len(_posts), [int(x.get("comments_count") or 0) for x in _posts[:5]]),
                          flush=True)
                except Exception as e:  # noqa: BLE001
                    print("[warmup-corpus] r/%s: 拉新帖失败 %s" % (sub, str(e)[:70]), flush=True)
            rows = conn.execute(
                "SELECT post_id, COALESCE(comments_count,0) c FROM post_store WHERE lower(sub)=lower(?) "
                "ORDER BY COALESCE(comments_count,0) DESC, COALESCE(score,0) DESC LIMIT ?",
                (sub, int(a.per_sub))).fetchall()
            items = [{"post_id": str(tuple(r)[0])} for r in rows]
            if not items:
                print("[warmup-corpus] r/%s: 库里没有帖 —— 跳过" % sub, flush=True)
                continue
            res = reply_pool.fetch_and_store(conn, items, per_post=int(a.comments),
                                             sleep=float(a.sleep), tag="warmup:" + sub)
            for k in tot:
                tot[k] += int(res.get(k) or 0)
            n = tuple(conn.execute("SELECT COUNT(*) FROM comment_store WHERE lower(sub)=lower(?)", (sub,)).fetchone())[0]
            print("[warmup-corpus] r/%-22s 帖 %-3d → 评论 +%-5d 新 %-5d 空帖 %-3d | 该 sub 存量评论 %d"
                  % (sub, res.get("posts", 0), res.get("comments", 0), res.get("new", 0),
                     res.get("empty", 0), n), flush=True)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print("[warmup-corpus] 合计:", tot, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
