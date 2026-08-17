"""用户-需求数据库：持久化分析结果、用户关联、搜索足迹"""

import re
import sqlite3
import time
from pathlib import Path


class NeedStore:
    """基于 SQLite 的用户-需求存储。

    Schema:
      posts     — 被分析的帖子（每个帖子分析一次，产生一个 need）
      needs     — 分析结果卡（need/constraint/persona/angle/confidence）
      users     — 真实 Reddit 用户（只存 u/xxx 格式）
      need_users— 用户与需求的关联（一个用户可能关联多个需求）
      found_urls— 搜索发现的 URL（非 Reddit 用户的链接，如产品页）
      search_log— 搜索足迹（查询词、角度、命中数）
    """

    def __init__(self, db_path: Path = None):
        if db_path is None:
            db_path = Path(__file__).parent.parent / "data" / "need_store.db"
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT UNIQUE NOT NULL,
                    title TEXT DEFAULT '',
                    platform TEXT DEFAULT 'reddit',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS needs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id INTEGER REFERENCES posts(id),
                    need_text TEXT DEFAULT '',
                    constraint_text TEXT DEFAULT '',
                    persona TEXT DEFAULT '',
                    angle TEXT DEFAULT '',
                    confidence REAL DEFAULT 0,
                    keywords TEXT DEFAULT '[]',
                    consistency TEXT DEFAULT '',
                    evidence_strength TEXT DEFAULT '',
                    audience_estimate INTEGER DEFAULT 0,
                    analyzed_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    platform TEXT DEFAULT 'reddit',
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS need_users (
                    need_id INTEGER REFERENCES needs(id),
                    user_id INTEGER REFERENCES users(id),
                    source TEXT DEFAULT 'comment',
                    PRIMARY KEY (need_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS found_urls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    need_id INTEGER REFERENCES needs(id),
                    url TEXT NOT NULL,
                    domain TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    found_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS search_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    need_id INTEGER REFERENCES needs(id),
                    query TEXT NOT NULL,
                    angle TEXT DEFAULT '',
                    result_count INTEGER DEFAULT 0,
                    timestamp REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS solutions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    need_id INTEGER REFERENCES needs(id),
                    solution TEXT DEFAULT '',
                    analogy TEXT DEFAULT '',
                    zero_cost_verify TEXT DEFAULT '',
                    target_audience TEXT DEFAULT '',
                    key_risk TEXT DEFAULT '',
                    grill_json TEXT DEFAULT '[]',
                    confidence REAL DEFAULT 0,
                    created_at REAL NOT NULL
                );
            """)

    # ── posts ──

    def record_post(self, source_id: str, title: str = "",
                    platform: str = "reddit") -> int:
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO posts (source_id, title, platform, created_at) VALUES (?,?,?,?)",
                (source_id, title, platform, now)
            )
            row = conn.execute(
                "SELECT id FROM posts WHERE source_id=?", (source_id,)
            ).fetchone()
            return row[0] if row else cur.lastrowid

    # ── needs ──

    def record_need(self, post_id: int, need_text: str = "",
                    constraint_text: str = "", persona: str = "",
                    angle: str = "", confidence: float = 0.0,
                    keywords: list = None,
                    consistency: str = "",
                    evidence_strength: str = "",
                    audience_estimate: int = 0) -> int:
        now = time.time()
        import json
        kw_json = json.dumps(keywords or [], ensure_ascii=False)
        with sqlite3.connect(str(self.db_path)) as conn:
            # 兼容旧表：如果没有consistency/evidence_strength列则先加
            cols = [c[1] for c in conn.execute("PRAGMA table_info(needs)").fetchall()]
            if "consistency" not in cols:
                conn.execute("ALTER TABLE needs ADD COLUMN consistency TEXT DEFAULT ''")
            if "evidence_strength" not in cols:
                conn.execute("ALTER TABLE needs ADD COLUMN evidence_strength TEXT DEFAULT ''")

            cur = conn.execute(
                """INSERT INTO needs
                   (post_id, need_text, constraint_text, persona, angle,
                    confidence, keywords, consistency, evidence_strength,
                    audience_estimate, analyzed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (post_id, need_text, constraint_text, persona, angle,
                 confidence, kw_json, consistency, evidence_strength,
                 audience_estimate, now)
            )
            return cur.lastrowid

    def update_need_audience(self, need_id: int, audience: int):
        """更新需求的 audience_estimate（URL 过滤后修正）"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "UPDATE needs SET audience_estimate=? WHERE id=?",
                (audience, need_id)
            )

    def get_need(self, need_id: int) -> dict:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute("SELECT * FROM needs WHERE id=?", (need_id,)).fetchone()
            return dict(r) if r else {}

    def load_clue(self, need_id: int):
        """从 DB 加载 NeedClue，用于断点续跑。

        从 needs 表加载核心字段（need/constraint/persona/angle/confidence/
        keywords/audience_estimate），从 need_users 关联表加载 user_ids。
        keywords 在 DB 中是 JSON 字符串，需反序列化为 list[str]。

        Args:
            need_id: needs 表的主键 ID

        Returns:
            NeedClue 对象；如果 need_id 不存在则返回 None。
        """
        from pipeline.models import NeedClue
        import json

        row = self.get_need(need_id)
        if not row:
            return None

        # 反序列化 keywords (JSON 字符串 -> list[str])
        raw_keywords = row.get("keywords", "[]")
        try:
            keywords = json.loads(raw_keywords) if isinstance(raw_keywords, str) else (raw_keywords or [])
        except (json.JSONDecodeError, TypeError):
            keywords = []

        # 加载关联用户 (u/xxx 格式)
        user_rows = self.get_need_users(need_id)
        user_ids = [u["username"] for u in user_rows if u.get("username")]

        return NeedClue(
            need=row.get("need_text", ""),
            constraint=row.get("constraint_text", ""),
            persona=row.get("persona", ""),
            angle=row.get("angle", ""),
            confidence=row.get("confidence", 0.0) or 0.0,
            keywords=keywords,
            user_ids=user_ids,
            audience_estimate=row.get("audience_estimate", 0) or 0,
        )

    # ── users (only u/xxx) ──

    def record_user(self, username: str, platform: str = "reddit") -> int:
        if not re.match(r"u/[a-zA-Z0-9_-]+$", username):
            return 0
        # 过滤机器人
        name_lower = username.lower()
        bot_patterns = ["bot", "remind", "automod", "repost", "image", "translate"]
        if any(b in name_lower for b in bot_patterns):
            return 0
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            cur = conn.execute(
                "SELECT id FROM users WHERE username=?", (username,)
            )
            row = cur.fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET last_seen=? WHERE id=?",
                    (now, row[0])
                )
                return row[0]
            cur = conn.execute(
                "INSERT INTO users (username, platform, first_seen, last_seen) VALUES (?,?,?,?)",
                (username, platform, now, now)
            )
            return cur.lastrowid

    # ── need <-> user 关联 ──

    def link_user(self, need_id: int, user_id: int, source: str = "comment"):
        if user_id == 0:
            return
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO need_users (need_id, user_id, source) VALUES (?,?,?)",
                (need_id, user_id, source)
            )

    def get_need_users(self, need_id: int) -> list[dict]:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT u.id, u.username, nu.source
                   FROM need_users nu JOIN users u ON nu.user_id=u.id
                   WHERE nu.need_id=? ORDER BY u.username""",
                (need_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_user_needs(self, username: str) -> list[dict]:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT n.id, n.need_text, n.constraint_text, n.angle,
                          n.confidence, n.analyzed_at
                   FROM needs n
                   JOIN need_users nu ON nu.need_id=n.id
                   JOIN users u ON u.id=nu.user_id
                   WHERE u.username=? ORDER BY n.analyzed_at DESC""",
                (username,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ── found_urls ──

    def record_url(self, need_id: int, url: str, title: str = ""):
        from urllib.parse import urlparse
        domain = urlparse(url).netloc if url else ""
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO found_urls (need_id, url, domain, title, found_at) VALUES (?,?,?,?,?)",
                (need_id, url, domain, title, now)
            )

    # ── search_log ──

    def record_search(self, query: str, need_id: int = 0,
                      angle: str = "", result_count: int = 0):
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO search_log (need_id, query, angle, result_count, timestamp) VALUES (?,?,?,?,?)",
                (need_id, query, angle, result_count, now)
            )

    # ── query helpers ──

    def stats(self) -> dict:
        with sqlite3.connect(str(self.db_path)) as conn:
            return {
                "posts": conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0],
                "needs": conn.execute("SELECT COUNT(*) FROM needs").fetchone()[0],
                "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                "need_users": conn.execute("SELECT COUNT(*) FROM need_users").fetchone()[0],
                "urls": conn.execute("SELECT COUNT(*) FROM found_urls").fetchone()[0],
                "searches": conn.execute("SELECT COUNT(*) FROM search_log").fetchone()[0],
            }

    def list_needs(self, limit: int = 10) -> list[dict]:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT n.id, n.need_text, n.constraint_text, n.angle,
                          n.confidence, n.audience_estimate, n.analyzed_at,
                          p.title as post_title
                   FROM needs n JOIN posts p ON n.post_id=p.id
                   ORDER BY n.analyzed_at DESC LIMIT ?""",
                (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def list_users(self, limit: int = 20) -> list[dict]:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT u.id, u.username, u.first_seen, u.last_seen,
                          (SELECT COUNT(*) FROM need_users WHERE user_id=u.id) as need_count
                   FROM users u ORDER BY u.last_seen DESC LIMIT ?""",
                (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ── solutions ──

    def record_solution(self, need_id: int, solution: str = "",
                        analogy: str = "", zero_cost_verify: str = "",
                        target_audience: str = "", key_risk: str = "",
                        grill_rounds: list = None,
                        confidence: float = 0) -> int:
        import json
        now = time.time()
        grill_json = json.dumps(grill_rounds or [], ensure_ascii=False)
        with sqlite3.connect(str(self.db_path)) as conn:
            cur = conn.execute(
                """INSERT INTO solutions
                   (need_id, solution, analogy, zero_cost_verify,
                    target_audience, key_risk, grill_json, confidence, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (need_id, solution, analogy, zero_cost_verify,
                 target_audience, key_risk, grill_json, confidence, now)
            )
            return cur.lastrowid

    def get_solution(self, need_id: int) -> dict:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute(
                "SELECT * FROM solutions WHERE need_id=? ORDER BY created_at DESC LIMIT 1",
                (need_id,)
            ).fetchone()
            return dict(r) if r else {}
