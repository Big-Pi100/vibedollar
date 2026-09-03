#!/usr/bin/env python3
"""评论线索恢复 — 帖评论富集 (2026-09-03)。

背景: 评论级线索 (C1) 原采集 = 词搜锚点内 Arctic /comments/search?body=
(2026-08-21) — 2026-08-27 R35 切 WORDS_LIB_MODE=internal 后评论层只读空
comment_store (无写入源) → comment_store 恒空 → 评论线索停摆 (实证 0 行)。
2026-09-03 恢复调查: Arctic /comments/search?body= 端点已死 (422/超时 —
body 全表扫描被禁, 与 posts body 同命) — 但 /comments/search?link_id=
(fetch_post_comments) 可用 (实测 10 条/帖, 422 重试正常)。

新采集路径 (帖评论富集):
  lead_pool 需求帖 (帖子已因匹配产品词入池 = 需求上下文) → Arctic
  fetch_post_comments(post_id) → comment_store (comment_id 幂等去重) →
  product_match._match_comments (既有) 按产品词 FTS 匹配评论正文 →
  评论线索入 lead_pool (score 50 — "评论线索 (词: kw)")。

容量: 每轮 ≤BATCH_POSTS 帖 × ≤COMMENTS_PER_POST 评论 = ≤10 请求/30min;
  comment_fetch_log 去重 (同帖跨产品/跨轮不重拉)。评论 = 帖内真实讨论 —
  正文含需求词者 = 精准线索 (作者=潜在客户)。

CLI: python -m vibedollar_v2.pipeline.comment_enrich --batch [--limit N]
"""
import json
import os
import re
import time
from pathlib import Path

from vibedollar_v2.pipeline.db import db_conn

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

BATCH_POSTS = 10          # 每轮最多富集帖数 (Arctic 预算 — 30min 段)
COMMENTS_PER_POST = 20    # 每帖最多拉评论数 (sort desc 新评论优先)
POOL_WINDOW_DAYS = 3      # 只富集近 N 天入池的帖 (存量 backlog 有界)
POST_SLEEP = 2            # 帖间间隔 (限流)


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""CREATE TABLE IF NOT EXISTS comment_fetch_log (
        post_id TEXT PRIMARY KEY,
        n_comments INTEGER DEFAULT 0,
        fetched_at TEXT)""")
    conn.commit()
    return conn


def _post_id_from_url(url: str) -> str | None:
    m = re.search(r"/comments/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else None


def _since_str(days: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - days * 86400))


def pending_posts(limit: int = BATCH_POSTS,
                  window_days: int = POOL_WINDOW_DAYS) -> list[dict]:
    """待富集帖: lead_pool 近 N 天入池、未拉过评论 (comment_fetch_log 去重)。
    按入池时间新→旧 (最新需求优先)。"""
    c = _conn()
    try:
        fetched = {str(r[0]) for r in c.execute(
            "SELECT post_id FROM comment_fetch_log").fetchall()}
        rows = c.execute(
            "SELECT url, subreddit, title, MAX(created_at) AS latest "
            "FROM lead_pool "
            "WHERE url != '' AND created_at >= ? "
            "GROUP BY url, subreddit, title "
            "ORDER BY latest DESC LIMIT ?",
            (_since_str(window_days), int(limit * 30))).fetchall()
    finally:
        c.close()
    out: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        pid = _post_id_from_url(r[0])
        if not pid or pid in fetched or pid in seen:
            continue
        seen.add(pid)
        out.append({"post_id": pid, "url": r[0],
                    "sub": str(r[1] or "").lstrip("r/"),
                    "title": r[2] or ""})
        if len(out) >= limit:
            break
    return out


def run_batch(limit: int = BATCH_POSTS) -> dict:
    """富集一轮: 待富集帖 → Arctic fetch_post_comments → comment_store。
    返回 {posts, comments, new, skipped_logged}。"""
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    posts = pending_posts(limit=limit)
    if not posts:
        return {"posts": 0, "comments": 0, "new": 0, "note": "无待富集帖"}
    prov = ArcticShiftProvider()
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    n_post = n_comm = n_new = n_skip = 0
    for p in posts:
        if _asp._RATE_LIMITED and time.time() - _asp._RATE_LIMITED < 300:
            print("[comment-enrich] Arctic 429 限流中 — 中止本轮")
            break
        try:
            rc = prov.fetch_post_comments(p["post_id"],
                                          limit=COMMENTS_PER_POST)
            cms = rc if isinstance(rc, list) else (rc.get("data") or [])
            for cm in cms:
                if isinstance(cm, dict):
                    cm.setdefault("subreddit", p["sub"] or "")
                    cm.setdefault("kw", "")
            added = post_store.upsert_comments(cms)
            n_post += 1
            n_comm += len(cms)
            n_new += added
            # 记档 (含空帖 — 防重拉)
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            c = _conn()
            try:
                c.execute(
                    "INSERT INTO comment_fetch_log (post_id, n_comments, "
                    "fetched_at) VALUES (?,?,?) "
                    "ON CONFLICT(post_id) DO UPDATE SET n_comments=excluded."
                    "n_comments, fetched_at=excluded.fetched_at",
                    (p["post_id"], len(cms), now))
                c.commit()
            finally:
                c.close()
            if not cms:
                n_skip += 1
        except Exception as e:  # noqa: BLE001 — 单帖失败继续
            print(f"[comment-enrich] {p['post_id']} fail: {str(e)[:70]}")
        time.sleep(POST_SLEEP)
    return {"posts": n_post, "comments": n_comm, "new": n_new,
            "empty_posts": n_skip, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


if __name__ == "__main__":
    import sys
    if "--batch" in sys.argv:
        n = BATCH_POSTS
        if "--limit" in sys.argv:
            n = int(sys.argv[sys.argv.index("--limit") + 1])
        print(json.dumps(run_batch(limit=n), ensure_ascii=False, indent=1))
    else:
        print("用法: --batch [--limit N]  (富集一轮 — 需求帖评论 → comment_store)")
