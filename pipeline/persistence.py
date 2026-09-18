"""数据持久化 — 从 posts.db 获取帖子数据"""

from pipeline.posts import PostStore


def load_posts() -> list[dict]:
    """从 posts.db 加载所有 pending 帖子，含 comments"""
    store = PostStore()
    posts = store.get_pending_posts(limit=1000)
    result = []
    for p in posts:
        p["comments"] = store.get_comments(p["id"])
        result.append(p)
    return result


def get_post(post_id: int = None, source_id: str = None) -> dict:
    """按 ID 或 source_id 获取单条帖子（含 comments）"""
    store = PostStore()
    p = store.get_post_by_source(source_id) if source_id else store.get_post(post_id or 1)
    if p:
        p["comments"] = store.get_comments(p["id"])
    return p
