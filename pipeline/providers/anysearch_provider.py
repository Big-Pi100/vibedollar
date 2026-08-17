#!/usr/bin/env python3
"""AnySearch 采集通道 — 现有主通道 (全局关键词搜索, 有限流)

包装 pipeline/collector.py 现有逻辑, 保持统一 Provider 接口。
"""
import re
import hashlib

from pipeline.providers import BaseProvider


class AnySearchProvider(BaseProvider):
    name = "anysearch"

    def _search(self, keyword: str, stype: str, limit: int) -> str:
        from pipeline.collector import _call_anysearch
        return _call_anysearch([
            "search", keyword,
            "--domain", "social_media",
            "--sub_domain", "social_media.social_media",
            "--sdp", f"type={stype},keyword={keyword}",
            "--max_results", str(min(limit, 10)),
        ])

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        from pipeline.collector import _parse_results
        raw = self._search(keyword, "reddit_post", limit)
        return self._ok(_parse_results(raw, "Reddit", keyword))

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        from pipeline.collector import _parse_comment_results
        raw = self._search(keyword, "reddit_comment", limit)
        return self._ok(_parse_comment_results(raw))

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        # AnySearch 不支持按 subreddit 拉, 用关键词搜索代替 (降级)
        return self.search_posts(f"r/{subreddit}", limit)

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        # AnySearch 不支持按 post_id 拉评论, 返回空 (由 ArcticShift 覆盖)
        return []
