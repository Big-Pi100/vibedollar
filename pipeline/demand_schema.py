#!/usr/bin/env python3
"""需求库 schema — vibe_reddit 数据生产方式 (2026-08-14 用户拍板 v2)

v2 决策: 去掉聚类层 (clusters/cluster_need/cluster_users)。
帖子库 = 帖子 + 关键词链接 (need/tags/keywords 直接可搜), 与案例库 (vibe_knowledge) 同构:
  用户输入 → 搜 needs 表 (need_text/tags/keywords 匹配) → 返回帖子 + 用户

表结构:
  needs       (已有) 逐帖 NeedClue: need_text/constraint_text/persona/angle/keywords
                     + 新增列: tags(JSON) / source_post_id / platform
  users       (已有) Reddit 用户名 (可触达)
  need_users  (已有) need ↔ user 链接
  索引: needs.tags / needs.need_text / need_users.need_id (查询加速)
"""
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "need_store.db"


def init_schema(conn: sqlite3.Connection) -> None:
    # 1. needs 表加 tags / source_post_id / platform 列 (幂等)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(needs)").fetchall()]
    if "tags" not in cols:
        conn.execute("ALTER TABLE needs ADD COLUMN tags TEXT DEFAULT '[]'")
    if "source_post_id" not in cols:
        conn.execute("ALTER TABLE needs ADD COLUMN source_post_id INTEGER DEFAULT 0")
    if "platform" not in cols:
        conn.execute("ALTER TABLE needs ADD COLUMN platform TEXT DEFAULT 'reddit'")

    # 2. 查询索引 (v2: 无聚类, 直接搜 needs)
    idx = [r[1] for r in conn.execute("PRAGMA index_list(needs)").fetchall()]
    if "idx_needs_tags" not in idx:
        conn.execute("CREATE INDEX idx_needs_tags ON needs(tags)")
    if "idx_needs_need_text" not in idx:
        conn.execute("CREATE INDEX idx_needs_need_text ON needs(need_text)")
    if "idx_needs_source_post" not in idx:
        conn.execute("CREATE INDEX idx_needs_source_post ON needs(source_post_id)")
    need_user_idx = [r[1] for r in conn.execute("PRAGMA index_list(need_users)").fetchall()]
    if "idx_need_users_need" not in need_user_idx:
        conn.execute("CREATE INDEX idx_need_users_need ON need_users(need_id)")
    conn.commit()


def drop_cluster_tables(conn: sqlite3.Connection) -> None:
    """v2: 移除聚类表 (若存在)"""
    for t in ("clusters", "cluster_need", "cluster_users"):
        conn.execute(f"DROP TABLE IF EXISTS {t}")
    conn.commit()


if __name__ == "__main__":
    conn = sqlite3.connect(str(DB_PATH))
    init_schema(conn)
    drop_cluster_tables(conn)
    conn.close()
    print("✅ 需求库 schema v2 初始化完成 (已移除聚类层):", DB_PATH)
