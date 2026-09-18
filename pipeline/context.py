"""上下文构建：从帖子数据生成 LLM 输入"""

import re


def build_ctx(post: dict) -> str:
    """从帖子字典生成统一格式的上下文文本"""
    title = post.get("title", "")
    body = post.get("body", "")
    comments = post.get("comments") or []

    # 清理正文
    if "--- Comments ---" in body:
        body = body.split("--- Comments ---")[0].strip()
    body = re.sub(r"^- ?Subreddit:.*?Comments:\s*\d+\s*", "", body).strip()

    # 全部评论，超30条时分段
    comment_lines = []
    for c in comments:
        text = (c.get("text") or "").strip()
        if text:
            comment_lines.append(f"- [{c['author']}] {text}")

    if len(comment_lines) > 30:
        chunks = []
        total_chunks = (len(comment_lines) - 1) // 30 + 1
        for i in range(0, len(comment_lines), 30):
            seg = comment_lines[i : i + 30]
            chunks.append(
                f"--- 评论区 第{i//30+1}/{total_chunks}段 ---\n"
                + "\n".join(seg)
            )
        comments_text = "\n\n".join(chunks)
    else:
        comments_text = "\n".join(comment_lines)

    score = max(post.get("score", 0), post.get("likes", 0))
    return (
        f"标题: {title}\n"
        f"热度: {score} | 评论数: {len(comments)}\n"
        f"正文: {body}\n\n"
        f"全部评论区 ({len(comments)} 条):\n"
        f"{comments_text}"
    )
