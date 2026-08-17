"""帖子数据获取层 — 从 SQLite 读写原始帖子和评论。"""

import hashlib
import re
import sqlite3
import time
from pathlib import Path


DB_PATH = Path(__file__).parent.parent / "data" / "posts.db"


class PostStore:
    """原始帖子数据存储。

    Schema:
      posts    — 帖子（每个帖子一条记录，只含原始数据，不含分析结果）
      comments — 评论（帖子有评论才写入）
    """

    def __init__(self, db_path: Path = None):
        self.db_path = db_path or DB_PATH
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT UNIQUE NOT NULL,
                    title TEXT DEFAULT '',
                    body TEXT DEFAULT '',
                    url TEXT DEFAULT '',
                    author TEXT DEFAULT '',
                    platform TEXT DEFAULT 'reddit',
                    search_keyword TEXT DEFAULT '',
                    score INTEGER DEFAULT 0,
                    likes INTEGER DEFAULT 0,
                    retweets INTEGER DEFAULT 0,
                    replies INTEGER DEFAULT 0,
                    views INTEGER DEFAULT 0,
                    bookmarks INTEGER DEFAULT 0,
                    comments_count INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'pending',
                    discovered_at TEXT DEFAULT '',
                    imported_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id INTEGER REFERENCES posts(id),
                    author TEXT DEFAULT '',
                    text TEXT DEFAULT '',
                    position INTEGER DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status);
                CREATE INDEX IF NOT EXISTS idx_posts_platform ON posts(platform);
                CREATE INDEX IF NOT EXISTS idx_posts_keyword ON posts(search_keyword);
                CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id);
            """)

    # ── 查询 ──

    def get_pending_posts(self, limit: int = 1) -> list[dict]:
        """获取待分析的帖子"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM posts WHERE status='pending' ORDER BY id LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_post(self, post_id: int) -> dict:
        """按内部 ID 获取帖子"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
            return dict(r) if r else {}

    def get_post_by_source(self, source_id: str) -> dict:
        """按 source_id 获取帖子"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute(
                "SELECT * FROM posts WHERE source_id=?", (source_id,)
            ).fetchone()
            return dict(r) if r else {}

    def get_comments(self, post_id: int) -> list[dict]:
        """获取帖子的评论"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM comments WHERE post_id=? ORDER BY position",
                (post_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_post_with_comments(self, post_id: int) -> dict:
        """获取帖子 + 评论（兼容旧版 load_posts 的 dict 格式）"""
        post = self.get_post(post_id)
        if not post:
            return {}
        post["comments"] = self.get_comments(post_id)
        return post

    # ── 更新 ──

    def update_status(self, post_id: int, status: str):
        """更新帖子状态"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "UPDATE posts SET status=? WHERE id=?", (status, post_id)
            )

    def upsert_post(self, source_id: str, title: str = "", body: str = "",
                    url: str = "", author: str = "", platform: str = "reddit",
                    search_keyword: str = "", score: int = 0,
                    likes: int = 0, retweets: int = 0, replies: int = 0,
                    views: int = 0, bookmarks: int = 0,
                    comments_count: int = 0) -> int:
        """插入或忽略一条帖子（去重依据: source_id），返回 post_id"""
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """INSERT OR IGNORE INTO posts
                   (source_id, title, body, url, author, platform,
                    search_keyword, score, likes, retweets, replies,
                    views, bookmarks, comments_count, status, imported_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)""",
                (source_id, title, body, url,
                 author, platform, search_keyword,
                 score, likes, retweets, replies,
                 views, bookmarks, comments_count, now)
            )
            row = conn.execute(
                "SELECT id FROM posts WHERE source_id=?", (source_id,)
            ).fetchone()
            return row[0] if row else 0

    def _insert_comment(self, post_id: int, author: str, text: str, position: int = 0):
        """插入一条评论 (幂等: 同帖同作者同文本跳过, 防重复采集)"""
        with sqlite3.connect(str(self.db_path)) as conn:
            exists = conn.execute(
                "SELECT id FROM comments WHERE post_id=? AND author=? AND text=?",
                (post_id, author, text),
            ).fetchone()
            if exists:
                return
            conn.execute(
                "INSERT INTO comments (post_id, author, text, position) VALUES (?,?,?,?)",
                (post_id, author, text, position)
            )

    def insert_comment_by_post_url(self, url: str, author: str, text: str) -> bool:
        """v2.6: reddit_comment 搜索结果 — 按帖子 URL 找到帖子, 评论挂到它下面。

        幂等: 同帖同作者同文本跳过。找不到帖子时返回 False (调用方独立入库)。
        挂帖成功后清理同 (url, author) 的独立评论记录 (跨路径去重)。
        URL 兼容双前缀 (https://www.reddit.comhttps://www.reddit.com/...)。
        """
        if not url or not author:
            return False
        # 双前缀清洗
        clean_url = re.sub(r"^https?://(?:www\.)?reddit\.comhttps?://", "https://", url)
        # 提取 post_id (URL 里 /comments/XXXX/)
        m = re.search(r"/comments/([a-z0-9]+)", clean_url)
        post_id = m.group(1) if m else ""
        with sqlite3.connect(str(self.db_path)) as conn:
            row = None
            if post_id:
                row = conn.execute(
                    "SELECT id FROM posts WHERE url LIKE ? LIMIT 1",
                    (f"%/comments/{post_id}/%",),
                ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT id FROM posts WHERE url=? OR url LIKE ? LIMIT 1",
                    (clean_url, clean_url.rstrip("/") + "%"),
                ).fetchone()
            if not row:
                return False
            post_id_db = row[0]
            exists = conn.execute(
                "SELECT id FROM comments WHERE post_id=? AND author=? AND text=?",
                (post_id_db, author, text),
            ).fetchone()
            if exists:
                return False
            conn.execute(
                "INSERT INTO comments (post_id, author, text, position) VALUES (?,?,?,?)",
                (post_id_db, author, text, 0),
            )
            conn.execute(
                "UPDATE posts SET comments_count = comments_count + 1 WHERE id=?",
                (post_id_db,),
            )
            # 跨路径去重: 删除同 (url, author) 的独立评论记录 (search_keyword='comment')
            # 该评论之前独立入库过 → 现在挂上帖子了, 独立记录冗余, 清理
            conn.execute(
                "DELETE FROM posts WHERE search_keyword='comment' AND author=? AND url=? AND id != ?",
                (author, clean_url, post_id_db),
            )
            return True

    def _extract_reddit_id(self, url: str) -> str:
        """从 Reddit URL 中提取帖子 ID 作为 source_id。

        无法提取时回退为 URL 的 MD5 哈希前 16 位。

        Args:
            url: Reddit 帖子 URL。

        Returns:
            Reddit 帖子 ID 或 MD5 哈希回退值。
        """
        m = re.search(r"reddit\.com/r/\w+/comments/(\w+)", url)
        if m:
            return m.group(1)
        return hashlib.md5(url.encode()).hexdigest()[:16]

    def import_found_urls(self) -> int:
        """从 need_store.db 的 found_urls 表中导入 Reddit URL 到 posts.db
        返回新增的帖子数量（去重后）"""
        ns_db = Path(__file__).parent.parent / "data" / "need_store.db"
        if not ns_db.exists():
            return 0

        new_count = 0
        with sqlite3.connect(str(ns_db)) as ns:
            urls = ns.execute("SELECT DISTINCT url FROM found_urls").fetchall()

        for (url,) in urls:
            if "reddit.com" not in url:
                continue
            # 从 URL 提取 Reddit post ID 作为 source_id
            source_id = self._extract_reddit_id(url)

            # 从 URL 提取标题片段作为占位 title
            title = ""
            m2 = re.search(r"reddit\.com/r/\w+/comments/\w+/([\w-]+)", url)
            if m2:
                title = m2.group(1).replace("-", " ").replace("_", " ")

            pid = self.upsert_post(
                source_id=source_id,
                title=title,
                url=url,
                platform="reddit",
                search_keyword="",
            )
            if pid:
                new_count += 1

        return new_count

    def import_parsed_posts(self, posts: list[dict]) -> int:
        """批量导入解析后的搜索结果到 posts.db。

        对每个帖子: 调用 upsert_post() 存储 title/body/url/author/score/comments_count。
        对每条评论: 调用 _insert_comment() 存储 post_id/author/text/position。
        已存在的帖子 (按 source_id 去重) 整体跳过，不重复插入评论。

        Args:
            posts: :func:`parse_search_results` 返回的字典列表。

        Returns:
            新增帖子数量。
        """
        new_count = 0
        for post in posts:
            url = post.get("url", "")
            if not url:
                continue
            source_id = self._extract_reddit_id(url)

            # 已存在的帖子跳过 (去重)
            if self.get_post_by_source(source_id):
                continue

            pid = self.upsert_post(
                source_id=source_id,
                title=post.get("title", ""),
                body=post.get("body", ""),
                url=url,
                author=post.get("author", ""),
                platform="reddit",
                score=post.get("score", 0),
                comments_count=post.get("comments_count", 0),
            )
            if pid:
                new_count += 1
                # 插入评论
                for position, comment in enumerate(post.get("comments", [])):
                    self._insert_comment(
                        post_id=pid,
                        author=comment.get("author", ""),
                        text=comment.get("text", ""),
                        position=position,
                    )

        return new_count

    # ── 统计 ──

    def stats(self) -> dict:
        with sqlite3.connect(str(self.db_path)) as conn:
            return {
                "total": conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0],
                "pending": conn.execute(
                    "SELECT COUNT(*) FROM posts WHERE status='pending'"
                ).fetchone()[0],
                "analyzed": conn.execute(
                    "SELECT COUNT(*) FROM posts WHERE status='done'"
                ).fetchone()[0],
                "reddit": conn.execute(
                    "SELECT COUNT(*) FROM posts WHERE platform='reddit'"
                ).fetchone()[0],
                "x": conn.execute(
                    "SELECT COUNT(*) FROM posts WHERE platform LIKE '%x%'"
                ).fetchone()[0],
                "comments": conn.execute(
                    "SELECT COUNT(*) FROM comments"
                ).fetchone()[0],
            }

    def list_by_keyword(self) -> list[dict]:
        """按搜索关键词分组统计帖子数"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT search_keyword, COUNT(*) as cnt FROM posts GROUP BY search_keyword ORDER BY cnt DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def search_posts_by_keywords(self, keywords: list[str], limit: int = 10,
                                 min_score: int = 0,
                                 exclude_urls: set[str] | None = None) -> list[dict]:
        """v2.6: 需求库查库 — 关键词匹配 title/body 返回帖子 (含评论)。

        与联网搜索的差异: 零 LLM 零外部调用, 直接查本地 posts.db。
        匹配: 任一关键词子串命中 title 或 body (LIKE 大小写不敏感)。

        v2.9.3 收严: 短词 (<5 字符) 只匹配 title (body 大文本噪音多, 如 "wiki"
        命中 "Wikipedia" 正文导致 r/funny 病毒帖 — 复测第三轮根因)。
        v2.9.4 排序修复: ORDER BY 改为「标题命中优先 + score 次级」— 之前 score DESC
        让热门高分帖 (score 上万) 压过相关低分帖 (复测 9.5 B/C 热门帖根因)。
        v2.2 深挖: exclude_urls 排除已交付帖子 (用户深挖新客户, 每次查询拿新帖)。
        """
        if not keywords:
            return []
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            conds, where_params, title_conds, title_params = [], [], [], []
            for kw in keywords:
                kw_esc = kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                if len(kw) < 5:
                    # 短词: 只 title (正文噪音大)
                    conds.append("title LIKE ? ESCAPE '\\'")
                    where_params.append(f"%{kw_esc}%")
                    title_conds.append("title LIKE ? ESCAPE '\\'")
                    title_params.append(f"%{kw_esc}%")
                else:
                    # 长词: title 子串 + body 词边界 (v2.9.3: body 只 % 词 % 前后空格,
                    # 去掉 body 子串 — 防 "crypto" 命中 "cryptocurrency"/无关帖 body)
                    conds.append("(title LIKE ? ESCAPE '\\' "
                                 "OR body LIKE ? ESCAPE '\\')")
                    where_params.extend([f"%{kw_esc}%", f"% {kw_esc} %"])
                    title_conds.append("title LIKE ? ESCAPE '\\'")
                    title_params.append(f"%{kw_esc}%")
            where = " OR ".join(conds)
            title_rank = " OR ".join(title_conds) if title_conds else "0"
            # v2.2 深挖: 排除已交付帖子 (exclude_urls)
            ex_clause, ex_params = "", []
            if exclude_urls:
                ex_vals = [u for u in exclude_urls if u][:2000]
                if ex_vals:
                    ex_clause = f" AND url NOT IN ({','.join(['?'] * len(ex_vals))})"
                    ex_params = list(ex_vals)
            # v2.9.4: 排除 AnySearch 时代脏数据 (评论帖 body=搜索结果全文, 以 '- Subreddit:'
            # 开头; title='comment' 的解析失败残留; title 以 'Re:' 开头的评论残留) —
            # 这类帖污染匹配且无真实线索价值
            query = (
                f"SELECT * FROM posts WHERE platform='reddit' AND ({where}) "
                f"AND score >= ? "
                f"AND title != 'comment' "
                f"AND title NOT LIKE 'Re:%' "
                f"AND (body NOT LIKE '- Subreddit:%' OR body IS NULL OR body = '') "
                f"{ex_clause} "
                f"ORDER BY (CASE WHEN ({title_rank}) THEN 0 ELSE 1 END), score DESC "
                f"LIMIT ?"
            )
            params = where_params + [min_score] + title_params + ex_params + [limit]
            rows = conn.execute(query, params).fetchall()
            posts = []
            for r in rows:
                cmts = conn.execute(
                    "SELECT author, text FROM comments WHERE post_id=?", (r["id"],)
                ).fetchall()
                posts.append({
                    "id": r["id"],
                    "title": r["title"],
                    "url": r["url"],
                    "subreddit": "",
                    "score": r["score"],
                    "comments_count": r["comments_count"],
                    "body": r["body"],
                    "author": r["author"],
                    "comments": [{"author": c["author"], "text": c["text"]} for c in cmts],
                })
            return posts
