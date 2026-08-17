#!/usr/bin/env python3
"""RedditApis 采集通道 — $0.50 免费额度/$0.002次 (需 API key 后启用)

全局搜索 + 评论搜索端点 (已验证存在)。注册: redditapis.com
key 配置: 环境变量 REDDITAPIS_API_KEY 或 ~/.workbuddy/skills/anysearch/.env
"""
import os

from pipeline.providers import BaseProvider


class RedditApisProvider(BaseProvider):
    name = "redditapis"

    def __init__(self):
        super().__init__()
        self.enabled = bool(os.getenv("REDDITAPIS_API_KEY", ""))

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        if not self.enabled:
            return []
        # TODO(v2.8): RedditApis API 接入 (注册拿 key 后实现)
        return self._fail(NotImplementedError("RedditApis key 未配置"))

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []
