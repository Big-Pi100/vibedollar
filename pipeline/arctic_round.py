# DEPRECATED (2026-08-28): v1 旧采集管线 — 已被 v3 词搜+sub_pull 取代; 保留作后备通道, 无调度
#!/usr/bin/env python3
"""ArcticShift 一轮入库 (v2.8) — 高频需求 subreddit 深采帖+评论

流程:
  1. 对每个 high-signal sub: 拉帖子 (近14天, 过滤被删) → 入库
  2. 对入库帖子: 拉评论 (评论=线索资产) → 挂帖入库
  3. 统计: 新增帖数/评论数/作者数 (作者=可触达线索)
"""
import sys
import time
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.providers.arctic_shift_provider import ArcticShiftProvider
from pipeline.collector import save_results_to_db
from pipeline.posts import PostStore

# 高频需求 subreddit (从采集词/需求话题归纳)
SUBS = [
    "SaaS", "startups", "Entrepreneur", "smallbusiness",
    "productivity", "digitalnomad", "freelance", "webdev",
    "indiehackers", "selfhosted", "Notion", "ObsidianMD",
    "remotework", "cscareerquestions", "marketing",
]


def run_arctic_round(subs: list[str] = None, posts_per_sub: int = 100,
                     comments_per_post: int = 10, windows: int = 1) -> dict:
    """ArcticShift 一轮入库 — 每 sub 拉满 100 条 (ArcticShift 单次上限)

    v2.8.2: 近30天每个 sub 实际 ≥100 帖, 之前只拉 10 条 = 浪费 90% 数据。
    默认 windows=1 (近30天), posts_per_sub=100 拉满单次能力。
    不按 title/关键词过滤 — 关键词可能在内容/评论里, 评论=线索核心资产。
    """
    subs = subs or SUBS
    p = ArcticShiftProvider()
    store = PostStore()

    stats = {"subs_ok": 0, "subs_empty": 0, "posts_new": 0,
             "comments_new": 0, "authors_new": 0, "total_posts": 0}
    seen_authors = set()

    for sub in subs:
        # v2.8.1 时间窗口滚动: 每 sub 拉 N 个 30 天窗口 (0-30 / 30-60 / 60-90...)
        # 采更老的高价值帖 (老帖评论稳定=更多线索); 不按 title 过滤 (关键词在内容/评论里)
        # 窗口 w: before = now - w*30d (上界), fetch 内部 after = before - 30d
        all_posts = []
        for w in range(windows):
            before = int(time.time()) - w * 30 * 86400 if w > 0 else None
            try:
                posts = p.fetch_subreddit_posts(sub, limit=posts_per_sub,
                                                days=30, before=before)
                all_posts.extend(posts)
            except Exception as e:  # noqa: BLE001
                print(f"  [{sub}] 窗口{w}采集异常: {e}")
                continue

        if not all_posts:
            stats["subs_empty"] += 1
            print(f"  [{sub}] 0 条 (近{windows*30}天无有效帖)")
            continue

        stats["subs_ok"] += 1
        stats["total_posts"] += len(all_posts)

        # 帖子入库 (source_id 去重)
        n = save_results_to_db(all_posts)
        stats["posts_new"] += n

        # 拉评论入库 (评论=线索) — 所有有评论的帖都拉 (v2.8.2: 不再限制前5帖,
        # 近30天每100帖约19条真实评论, 拉满=更多线索)
        for post in all_posts:
            if not post.get("comments_count") or post["comments_count"] < 1:
                continue
            url = post.get("url", "")
            if "/comments/" not in url:
                continue
            pid = url.split("/comments/")[1].split("/")[0]
            try:
                comments = p.fetch_post_comments(pid, limit=comments_per_post)
            except Exception:  # noqa: BLE001
                comments = []
            if not comments:
                continue
            # 过滤 bot/删除评论
            real = [c for c in comments
                    if c["author"] and "AutoModerator" not in c["author"]
                    and c["text"] and c["text"] not in ("[removed]", "[deleted]")]
            for c in real:
                if store.insert_comment_by_post_url(url, c["author"], c["text"]):
                    stats["comments_new"] += 1
                    seen_authors.add(c["author"])

        time.sleep(0.4)  # 限流缓冲

    stats["authors_new"] = len(seen_authors)
    print("=" * 50)
    print(f"✅ ArcticShift 入库完成:")
    print(f"  sub 成功: {stats['subs_ok']} / 空: {stats['subs_empty']}")
    print(f"  帖子: 拉取 {stats['total_posts']} / 新增 {stats['posts_new']}")
    print(f"  评论: 新增 {stats['comments_new']} (评论=线索)")
    print(f"  独立作者(可触达): {stats['authors_new']}")
    return stats


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="ArcticShift 一轮入库")
    parser.add_argument("--subs", type=str, default="",
                        help="逗号分隔 subreddit 列表 (默认全部)")
    parser.add_argument("--posts", type=int, default=100, help="每 sub 每窗口拉帖数 (ArcticShift 上限 100)")
    parser.add_argument("--comments", type=int, default=10, help="每帖拉评论数")
    parser.add_argument("--windows", type=int, default=1, help="滚动窗口数 (每窗口 30 天, 默认 1=近30天)")
    args = parser.parse_args()

    sub_list = [s.strip() for s in args.subs.split(",") if s.strip()] if args.subs else None
    run_arctic_round(sub_list, args.posts, args.comments, args.windows)
