#!/usr/bin/env python3
"""热度+相关性综合排名 (设计文档 §2.2)。

排名分来源 (用户定稿): 用 agent 自己 LLM 评的相关度分 (0-100),
非 vibe_leads 返回 score (交还模式 = 赞数, 失真 — 138 实测方向不稳定)。

三场景权重 (用户定稿 2026-08-28):
  RANK_SEO    = {score: 0.7, heat: 0.2, comments: 0.1}  # SEO 证据帖选材
  RANK_CREATE = {score: 0.5, heat: 0.3, comments: 0.2}  # 热度二次创作 (score 主导 — #14)
  RANK_EMAIL  = {score: 0.5, heat: 0.3, comments: 0.2}  # 敲门砖佐证选材

归一化: 每维 (值-min)/(max-min) → 0-1 → 加权求和。
"""
from __future__ import annotations

RANK_SEO = {"score": 0.7, "heat": 0.2, "comments": 0.1}
# #14 修正 (2026-08-29 用户 review): Q3 反转后 — score 过滤真需求后热度排序
RANK_CREATE = {"score": 0.5, "heat": 0.3, "comments": 0.2}
RANK_EMAIL = {"score": 0.5, "heat": 0.3, "comments": 0.2}


def _norm(values: list[float], v: float) -> float:
    """min-max 归一化到 0-1 (单值/全等时返回 0)。"""
    if not values:
        return 0.0
    lo, hi = min(values), max(values)
    if hi <= lo:
        return 0.0
    return (v - lo) / (hi - lo)


def rank_posts(posts: list[dict], weights: dict | None = None) -> list[dict]:
    """按场景权重综合排名 (返回排序后的 posts, 带 rank 字段)。

    posts: [{"score": agent 相关度 0-100, "heat": 赞数, "comments": 评论数, ...}]
    weights: 默认 RANK_SEO — 或用 RANK_CREATE / RANK_EMAIL。
    """
    w = weights or RANK_SEO
    if not posts:
        return []
    scores = [float(p.get("score") or 0) for p in posts]
    heats = [float(p.get("heat") or 0) for p in posts]
    comments = [float(p.get("comments") or 0) for p in posts]
    for p, s, h, cm in zip(posts, scores, heats, comments):
        rank = (w.get("score", 0) * _norm(scores, s)
                + w.get("heat", 0) * _norm(heats, h)
                + w.get("comments", 0) * _norm(comments, cm))
        p["rank"] = round(rank, 4)
    return sorted(posts, key=lambda x: x.get("rank", 0), reverse=True)
