#!/usr/bin/env python3
"""Xpoz 采集通道 — Free 500 credits 一次性 / Pro $16 7500 credits/月

用官方 Python SDK (pip install xpoz, v0.7.6):
  - search_posts: 全局关键词搜索 (历史数据 + 评论搜索)
  - get_post_with_comments: 帖子+评论一起拿 (评论=线索资产)
  - search_comments: 评论搜索

字段映射 (v0.7.6 实测):
  RedditPost:   id/title/selftext/permalink/author_username/subreddit_name/score/comments_count
  RedditComment: id/body/parent_post_id/author_username/score

key 配置: 环境变量 XPOZ_API_KEY 或 ~/.workbuddy/skills/anysearch/.env (XPOZ_API_KEY=xxx)
注册: xpoz.ai (login → copy token)

注意: Free 500 credits 一次性 (不刷新) → 用完后走 ArcticShift/redditapis 兜底
"""
import os

from pipeline.providers import BaseProvider


class XpozProvider(BaseProvider):
    name = "xpoz"

    def __init__(self):
        super().__init__()
        self._key = os.getenv("XPOZ_API_KEY", "")
        if not self._key:
            try:
                env_path = os.path.expanduser("~/.workbuddy/skills/anysearch/.env")
                if os.path.exists(env_path):
                    for line in open(env_path, encoding="utf-8"):
                        if line.strip().startswith("XPOZ_API_KEY="):
                            self._key = line.strip().split("=", 1)[1].strip()
                            break
            except Exception:  # noqa: BLE001
                pass
        self.enabled = bool(self._key)

    def _client(self):
        import sys
        from pathlib import Path
        lib_path = Path(__file__).parent.parent.parent / "libs" / "xpoz"
        if lib_path.exists() and str(lib_path) not in sys.path:
            sys.path.insert(0, str(lib_path))
        from xpoz import XpozClient
        return XpozClient(api_key=self._key)

    def _post_dict(self, p, keyword: str) -> dict:
        """Xpoz RedditPost → 统一 dict"""
        permalink = getattr(p, "permalink", "") or ""
        url = getattr(p, "post_url", "") or (f"https://www.reddit.com{permalink}" if permalink else "")
        author = getattr(p, "author_username", "") or ""
        return {
            "source_id": f"xpoz_{getattr(p, 'id', '') or keyword}",
            "title": getattr(p, "title", "") or "",
            "body": getattr(p, "selftext", "") or "",
            "url": url,
            "author": f"u/{author}" if author else "",
            "platform": "reddit",
            "search_keyword": keyword,
            "score": getattr(p, "score", 0) or 0,
            "comments_count": getattr(p, "comments_count", 0) or 0,
            "likes": 0, "retweets": 0, "replies": 0, "views": 0, "bookmarks": 0,
            "comments": [],
        }

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        if not self.enabled:
            return []
        try:
            client = self._client()
            result = client.reddit.search_posts(keyword, limit=limit)
            posts = [self._post_dict(p, keyword) for p in result.items]
            client.close()
            return self._ok(posts)
        except Exception as e:  # noqa: BLE001
            return self._fail(e)

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        if not self.enabled:
            return []
        try:
            client = self._client()
            result = client.reddit.search_comments(keyword, limit=limit)
            comments = []
            for c in result.items:
                pid = getattr(c, "parent_post_id", "") or ""
                comments.append({
                    "url": f"https://www.reddit.com/comments/{pid}" if pid else "",
                    "author": f"u/{getattr(c, 'author_username', '')}" if getattr(c, "author_username", "") else "",
                    "text": getattr(c, "body", "") or "",
                })
            client.close()
            return self._ok(comments)
        except Exception as e:  # noqa: BLE001
            return self._fail(e)

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        if not self.enabled:
            return []
        try:
            client = self._client()
            result = client.reddit.search_posts("", subreddit=subreddit, limit=limit)
            posts = [self._post_dict(p, subreddit) for p in result.items]
            client.close()
            return self._ok(posts)
        except Exception as e:  # noqa: BLE001
            return self._fail(e)

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        if not self.enabled:
            return []
        try:
            client = self._client()
            result = client.reddit.get_post_with_comments(post_id, limit=limit)
            comments = []
            for c in getattr(result, "comments", []) or []:
                comments.append({
                    "author": f"u/{getattr(c, 'author_username', '')}" if getattr(c, "author_username", "") else "",
                    "text": getattr(c, "body", "") or "",
                })
            client.close()
            return self._ok(comments)
        except Exception as e:  # noqa: BLE001
            return self._fail(e)
