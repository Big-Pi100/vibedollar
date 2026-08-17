#!/usr/bin/env python3
"""需求分析瘦身管线 — 逐帖产出 NeedClue + 标签 (vibe_reddit 需求库生产方式)

2026-08-14 用户拍板 (v2): 砍掉贝叶斯/方案/grill + 去掉聚类层。
  posts.db 帖子 → chain-of-why 需求分析 → NeedClue(need/constraint/persona/angle)
  + 关键词标签(tags) → 写 need_store.db (needs/users/need_users)
  查询时直接搜 needs 表 (与案例库 vibe_knowledge 同构, 无聚类层)。

设计:
- 输入: 一条帖子 (title + body + comments)
- 分析: demand_analyze prompt 生成 需求假设 → need/constraint/persona + tags
- 入库: needs 表 (tags 可搜) + users 表 (可触达) + need_users 链接
- 无聚类: 用户查询时搜 tags/need_text 直接命中帖子

成本: 每帖 1 次 LLM 调用
"""
import json
import re
import sqlite3
import time
from pathlib import Path

import yaml  # noqa: F401

WORK_DIR = Path(__file__).parent.parent
DB_PATH = WORK_DIR / "data" / "need_store.db"
POSTS_DB = WORK_DIR / "data" / "posts.db"

import sys  # noqa: E402
if str(WORK_DIR) not in sys.path:
    sys.path.insert(0, str(WORK_DIR))

from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm, load_prompt  # noqa: E402
from pipeline.demand_schema import init_schema  # noqa: E402


def _get_config() -> Config:
    """读 key: 优先环境变量 DEEPSEEK_API_KEY, 其次旧 pipeline.py"""
    import os as _os
    import re as _re
    key = _os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        old = WORK_DIR / "pipeline.py"
        if old.exists():
            m = _re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', old.read_text(encoding="utf-8"))
            if m:
                key = m.group(1)
    return Config(deepseek_key=key, prompt_dir=WORK_DIR / "prompts")


def analyze_post(post: dict, config: Config) -> dict:
    """单帖需求分析 → NeedClue + tags。失败返回 {} (调用方决定跳过/重试)。

    保留 chain-of-why (hypotheses 生成), 砍贝叶斯/搜索验证。
    """
    title = post.get("title") or ""
    body = post.get("body") or ""
    if not title and not body:
        return {}

    prompt = load_prompt("demand_analyze.md", config)
    comments_txt = ""
    comments = post.get("comments") or []
    if comments:
        cmts = [f"- {c.get('author','')}: {str(c.get('text',''))[:200]}" for c in comments[:8]]
        comments_txt = "\n\nComments:\n" + "\n".join(cmts)

    ctx = f"Post title: {title}\n\nPost body: {body[:800]}{comments_txt}"
    try:
        res = call_llm(prompt, ctx, config)
    except Exception:  # noqa: BLE001
        return {}

    # 兼容 4 形态返回
    if isinstance(res, dict) and res.get("error"):
        return {}
    need = res.get("need") if isinstance(res, dict) else ""
    constraint = res.get("constraint") if isinstance(res, dict) else ""
    persona = res.get("persona") if isinstance(res, dict) else ""
    tags = res.get("tags") if isinstance(res, dict) else []
    angle = res.get("angle") if isinstance(res, dict) else ""

    if not need:
        return {}

    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    tags = [str(t) for t in (tags or [])][:5]
    if not tags and angle:
        tags = [angle]
    if not tags:
        tags = [need[:40]]

    return {
        "need": str(need)[:300],
        "constraint": str(constraint)[:300],
        "persona": str(persona)[:200],
        "angle": str(angle)[:80],
        "tags": tags,
    }


def load_posts_from_db(limit: int = None, platform: str = "reddit", status: str = "pending") -> list[dict]:
    """从 posts.db 加载帖子 (含 comments)"""
    conn = sqlite3.connect(str(POSTS_DB))
    conn.row_factory = sqlite3.Row
    q = f"SELECT * FROM posts WHERE platform=? AND status=? ORDER BY id"
    if limit:
        q += f" LIMIT {limit}"
    rows = conn.execute(q, (platform, status)).fetchall()
    posts = []
    for r in rows:
        cmts = conn.execute("SELECT author, text FROM comments WHERE post_id=?", (r["id"],)).fetchall()
        posts.append({
            "id": r["id"],
            "source_id": r["source_id"],
            "title": r["title"],
            "body": r["body"],
            "url": r["url"],
            "author": r["author"],
            "comments": [{"author": c["author"], "text": c["text"]} for c in cmts],
        })
    conn.close()
    return posts


def record_user(conn: sqlite3.Connection, username: str) -> int:
    """写用户 (与 pipeline/store.record_user 同规范): 格式校验 + 机器人过滤 + 幂等。

    users 表: username UNIQUE + first_seen/last_seen NOT NULL (缺字段会静默失败!)
    返回 user_id (0 = 无效/已存在已返回 id)。
    """
    if not re.match(r"u/[a-zA-Z0-9_-]+$", username):
        return 0
    name_lower = username.lower()
    bot_patterns = ["bot", "remind", "automod", "repost", "image", "translate"]
    if any(b in name_lower for b in bot_patterns):
        return 0
    now = time.time()
    conn.execute(
        "INSERT OR IGNORE INTO users (username, platform, first_seen, last_seen) VALUES (?, 'reddit', ?, ?)",
        (username, now, now),
    )
    row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
    return row[0] if row else 0


def process_batch(limit: int = 10, config: Config = None) -> dict:
    """批量处理: 帖子 → NeedClue → 入库 (无聚类)"""
    config = config or _get_config()
    posts = load_posts_from_db(limit=limit)
    if not posts:
        return {"processed": 0, "needs": 0, "skipped": 0}

    conn = sqlite3.connect(str(DB_PATH))
    init_schema(conn)
    from pipeline.demand_schema import drop_cluster_tables
    drop_cluster_tables(conn)  # v2: 确保聚类表被移除
    conn.row_factory = sqlite3.Row

    processed = needs_saved = skipped = 0
    post_conn = sqlite3.connect(str(POSTS_DB))

    for post in posts:
        processed += 1
        result = analyze_post(post, config)
        if not result:
            skipped += 1
            # 标记跳过 (避免重复处理): 用 source_id 幂等
            post_conn.execute("UPDATE posts SET status='analyzed' WHERE id=?", (post["id"],))
            post_conn.commit()
            continue

        try:
            # 1. 查是否已分析过 (source_id 幂等)
            exists = conn.execute(
                "SELECT id FROM needs WHERE source_post_id=?", (post["id"],)
            ).fetchone()
            if exists:
                post_conn.execute("UPDATE posts SET status='analyzed' WHERE id=?", (post["id"],))
                post_conn.commit()
                continue

            # 2. 写 needs 表
            cur = conn.execute(
                """INSERT INTO needs
                   (post_id, need_text, constraint_text, persona, angle,
                    keywords, source_post_id, platform, tags, analyzed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    post["id"], result["need"], result["constraint"], result["persona"],
                    result["angle"], json.dumps(result["tags"]),
                    post["id"], "reddit", json.dumps(result["tags"]),
                    time.strftime("%Y-%m-%dT%H:%M:%S"),
                ),
            )
            need_id = cur.lastrowid

            # 3. 帖子作者 → users
            author = (post.get("author") or "").strip()
            if author:
                uid = record_user(conn, author)
                if uid:
                    conn.execute(
                        "INSERT OR IGNORE INTO need_users (need_id, user_id, source) VALUES (?,?,?)",
                        (need_id, uid, "author"),
                    )

            # 4. 评论作者 → users
            for c in post.get("comments") or []:
                c_author = (c.get("author") or "").strip()
                if c_author and "deleted" not in c_author:
                    uid2 = record_user(conn, c_author)
                    if uid2:
                        conn.execute(
                            "INSERT OR IGNORE INTO need_users (need_id, user_id, source) VALUES (?,?,?)",
                            (need_id, uid2, "comment"),
                        )

            conn.commit()
            needs_saved += 1
            post_conn.execute("UPDATE posts SET status='analyzed' WHERE id=?", (post["id"],))
            post_conn.commit()

        except Exception as e:  # noqa: BLE001
            conn.rollback()
            print(f"  ⚠️ post {post['id']} 入库失败: {e}")

    conn.close()
    post_conn.close()
    return {"processed": processed, "needs": needs_saved, "skipped": skipped}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    r = process_batch(limit=args.limit)
    print(f"✅ 处理: {r}")
