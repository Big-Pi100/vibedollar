#!/usr/bin/env python3
"""Arctic Shift 采集通道 — 免费 (Pushshift 继任者, 无需认证, 已验证可用)

能力:
  - 按 subreddit 拉帖子 (带时间过滤/排序):  GET /api/posts/search?subreddit=X&limit=N
  - 按 post_id 拉评论 (完整评论树):          GET /api/comments/search?link_id=t3_XXX
  - 无全局关键词搜索 (只能 subreddit 内) → search_* 降级为按 sub 拉

数据: 2005 至今全量历史, ~120k 请求/小时, 免费无认证。
"""
import json
import time
import urllib.request

from pipeline.providers import BaseProvider

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"


def _get(url: str, timeout: int = 15) -> dict | None:
    """GET JSON, 失败返回 None (不抛异常, 由调用方统计)"""
    req = urllib.request.Request(url, headers={"User-Agent": "vibedollar/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:  # noqa: BLE001 — 网络/解析失败统一降级
        return None


class ArcticShiftProvider(BaseProvider):
    name = "arctic_shift"

    def _post_to_dict(self, p: dict, keyword: str = "") -> dict:
        """Arctic Shift 帖子 → 统一 dict 格式 (与 AnySearch 兼容)"""
        url = ""
        permalink = p.get("permalink") or ""
        if permalink:
            url = f"https://www.reddit.com{permalink}"
        elif p.get("url"):
            url = p.get("url", "")
        source_id = hashlib_md5(f"{p.get('id','')}:{url}:reddit")
        return {
            "source_id": source_id,
            "title": p.get("title") or "",
            "body": p.get("selftext") or "",
            "url": url,
            "author": f"u/{p.get('author')}" if p.get("author") else "",
            "platform": "reddit",
            "search_keyword": keyword or (p.get("subreddit") or ""),
            "score": p.get("score") or 0,
            "comments_count": p.get("num_comments") or 0,
            "likes": 0,
            "retweets": 0,
            "replies": 0,
            "views": 0,
            "bookmarks": 0,
            "comments": [],  # 评论单独拉
        }

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 50, days: int = 30,
                              before: int | None = None) -> list[dict]:
        """按 subreddit 拉帖子 (Arctic Shift 主能力) — 滚动时间窗口 + 过滤被删帖。

        v2.8.1 时间窗口滚动: before 参数控制窗口上界, 支持深采更老的高价值帖。
          - 窗口 [after, before]: after = now - days, before = 指定时间戳 (可选)
          - 例: 拉 30-60 天前 → before=now-30d, days=30
        limit 上限 100 (ArcticShift 单次最大), 充分利用单次请求。
        不按 title/关键词过滤 — 关键词可能在内容/评论里, 评论=线索核心资产。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        after = int(time.time()) - days * 86400
        url = f"{ENDPOINT}/posts/search?subreddit={q}&limit={min(limit * 3, 100)}&after={after}&sort=desc"
        if before:
            url += f"&before={before}"
        data = _get(url)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty: {subreddit}"))
        posts = []
        for p in data["data"]:
            title = p.get("title") or ""
            if title.startswith("[ Removed") or title.startswith("[ Deleted") or title == "[deleted]":
                continue
            if not p.get("author"):
                continue
            posts.append(self._post_to_dict(p, subreddit))
            if len(posts) >= limit:
                break
        return self._ok(posts)

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        # Arctic Shift 无全局搜索 → 降级为空 (由 AnySearch/Xpoz 覆盖)
        return []

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        """按 post_id 拉评论 (评论=线索资产)"""
        link_id = post_id if post_id.startswith("t3_") else f"t3_{post_id}"
        url = f"{ENDPOINT}/comments/search?link_id={link_id}&limit={limit}"
        data = _get(url)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty comments: {post_id}"))
        comments = [{
            "author": f"u/{c.get('author')}" if c.get("author") else "",
            "text": c.get("body") or "",
        } for c in data["data"][:limit]]
        return self._ok(comments)


def hashlib_md5(s: str) -> str:
    import hashlib
    return hashlib.md5(s.encode()).hexdigest()[:16]
