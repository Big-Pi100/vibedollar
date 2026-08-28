# DEPRECATED (2026-08-28): v1 旧采集管线 — 已被 v3 词搜+sub_pull 取代; 保留作后备通道, 无调度
#!/usr/bin/env python3
"""每日采集任务 (v2.8) — 多渠道新帖 + 存量评论补全 一体化

每日 cron 执行:
  1. 多渠道采集新帖 (AnySearch 全局搜索 + ArcticShift 按 sub 深采) → 入库
  2. ArcticShift 补评论: 对库内 comments_count>0 且评论<3 的帖拉评论 → 挂帖入库
  3. 输出统计 (新增帖/评论 = 现金池增长)

用法:
    python pipeline/daily_collect.py [--limit N] [--backfill N]
"""
import argparse
import sys
import time
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.providers.arctic_shift_provider import ArcticShiftProvider
from pipeline.posts import PostStore
from pipeline.arctic_round import SUBS


def collect_new_posts(limit: int = 100) -> int:
    """1. ArcticShift 拉满采集新帖 (每 sub 100 条 = 单次上限)

    v2.8.2: 近30天每 sub ≥100 帖, 拉满不浪费 (用户指令: 每天自动跑满)
    windows=1 (近30天), 评论全量深采 (每100帖约19条真实评论)
    """
    from pipeline.arctic_round import run_arctic_round
    stats = run_arctic_round(posts_per_sub=limit, comments_per_post=15, windows=1)
    return stats.get("posts_new", 0)


def backfill_comments(batch: int = 100) -> int:
    """2. ArcticShift 补评论: 库内评论<3 的帖拉评论"""
    p = ArcticShiftProvider()
    store = PostStore()
    db = sqlite3.connect(str(Path(__file__).parent.parent / "data" / "posts.db"))

    total_added = 0
    while True:
        rows = db.execute("""
            SELECT id, url, comments_count FROM posts
            WHERE platform='reddit' AND url LIKE '%/comments/%' AND comments_count > 0
            AND id IN (SELECT post_id FROM comments GROUP BY post_id HAVING COUNT(*) < 3)
            LIMIT ?
        """, (batch,)).fetchall()
        if not rows:
            break
        added_batch = 0
        for pid, url, cc in rows:
            post_pid = url.split("/comments/")[1].split("/")[0]
            try:
                cmts = p.fetch_post_comments(post_pid, limit=15)
                real = [c for c in cmts if c["author"] and "AutoModerator" not in c["author"]
                        and c["text"] and c["text"] not in ("[removed]", "[deleted]")]
                for c in real:
                    if store.insert_comment_by_post_url(url, c["author"], c["text"]):
                        added_batch += 1
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        total_added += added_batch
        print(f"  补评论批次: +{added_batch} (剩余 {len(rows)} 帖)", flush=True)
        if len(rows) < batch:
            break  # 最后一批

    db.close()
    return total_added


def main():
    parser = argparse.ArgumentParser(description="每日采集 (新帖+补评论)")
    parser.add_argument("--limit", type=int, default=100, help="每 sub 拉帖数 (ArcticShift 上限 100, 拉满)")
    parser.add_argument("--backfill-batch", type=int, default=100, help="补评论每批帖数")
    args = parser.parse_args()

    print("=" * 50, flush=True)
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 每日采集开始", flush=True)

    # 1. 新帖采集
    print("阶段 1: 多渠道采集新帖...", flush=True)
    try:
        new_posts = collect_new_posts(args.limit)
        print(f"  新帖新增: {new_posts}", flush=True)
    except Exception as e:  # noqa: BLE001 — 新帖失败不阻塞补评论
        print(f"  新帖采集异常: {e}", flush=True)

    # 2. 补评论 (核心资产扩充)
    print("阶段 2: 存量评论补全...", flush=True)
    try:
        new_comments = backfill_comments(args.backfill_batch)
        print(f"  评论新增: {new_comments}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"  补评论异常: {e}", flush=True)

    # 3. 统计
    db = sqlite3.connect(str(Path(__file__).parent.parent / "data" / "posts.db"))
    total_posts = db.execute("SELECT COUNT(*) FROM posts WHERE platform='reddit'").fetchone()[0]
    total_comments = db.execute("SELECT COUNT(*) FROM comments").fetchone()[0]
    db.close()
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 完成: 库内帖子 {total_posts} | 评论 {total_comments} (评论=线索)", flush=True)
    print("=" * 50, flush=True)


if __name__ == "__main__":
    main()
