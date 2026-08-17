#!/usr/bin/env python3
"""多渠道采集架构 — Provider 抽象层 (v2.8)

设计目标:
1. 多渠道并行 → 服务可靠性 (单通道故障不中断采集)
2. 交叉验证 → 同一帖子/评论从多个来源对比 (数据一致性/质量)

Provider 接口 (所有通道统一实现):
    name: str                      # 通道名 (anysearch/arctic_shift/xpoz/redditapis)
    def search_posts(keyword: str, limit: int) -> list[dict]:
        # 按关键词搜索帖子 (全局搜索能力), 返回帖子 dict 列表
    def search_comments(keyword: str, limit: int) -> list[dict]:
        # 按关键词搜索评论 (评论=线索资产), 返回评论 dict 列表
    def fetch_subreddit_posts(subreddit: str, limit: int) -> list[dict]:
        # 按 subreddit 拉帖子 (无全局搜索能力的通道用这个)
    def fetch_post_comments(post_id: str) -> list[dict]:
        # 按 post_id 拉该帖评论 (评论=线索资产)

帖子 dict 统一格式:
    {source_id, title, body, url, author, platform, score,
     comments_count, comments: [{author, text}]}
"""
from dataclasses import dataclass, field


@dataclass
class BaseProvider:
    """所有采集通道的基类 (统一接口)"""
    name: str = field(default="base", init=False)  # 子类在 __init__ 设置, 不被构造覆盖
    enabled: bool = True
    hits: int = 0                      # 累计命中数 (统计用)
    errors: int = 0                    # 累计错误数 (健康监控)

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        raise NotImplementedError

    def _ok(self, results: list) -> list:
        self.hits += len(results)
        return results

    def _fail(self, e: Exception) -> list:
        self.errors += 1
        return []


def get_providers() -> list[BaseProvider]:
    """按优先级返回所有启用的采集通道。

    v2.8: 多渠道并行 — AnySearch(现有) + ArcticShift(免费) + Xpoz(免费,待key)
    + RedditApis(付费兜底,待key)。单通道失败不影响其他。
    """
    from pipeline.providers.anysearch_provider import AnySearchProvider
    from pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from pipeline.providers.xpoz_provider import XpozProvider
    from pipeline.providers.redditapis_provider import RedditApisProvider

    return [
        AnySearchProvider(),      # 主通道 (全局关键词搜索, 现有限流)
        ArcticShiftProvider(),    # 免费通道 (按 subreddit 深采, 已验证可用)
        XpozProvider(),           # 免费通道 (全局搜索, 需 API key 后启用)
        RedditApisProvider(),     # 付费兜底 (全局搜索+评论, 需 API key 后启用)
    ]
