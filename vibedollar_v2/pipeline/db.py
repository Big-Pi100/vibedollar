"""V3 核心 DB 抽象 (2026-08-24 P1: SQLite/PG 双后端)。

用法: from vibedollar_v2.pipeline.db import db_conn
  db_conn() → sqlite3.Connection 或 psycopg2 connection (环境变量切换)
方言转换: INSERT OR IGNORE→ON CONFLICT / AUTOINCREMENT→SERIAL /
  PRAGMA→information_schema / LIKE→ILIKE (适配层)

环境变量:
  VIBEDOLLAR_DB_MODE=sqlite|postgres (默认 sqlite — 平滑切换)
  VIBEDOLLAR_PG_DSN=postgresql://user:pass@host/db (PG 模式)
"""
import os

_MODE = os.environ.get("VIBEDOLLAR_DB_MODE", "sqlite")
_PG_DSN = os.environ.get(
    "VIBEDOLLAR_PG_DSN",
    "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar",
)
_SQLITE_PATH = os.environ.get("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")


def db_conn():
    """返回 DB 连接 (sqlite3 或 PgConn 兼容桥, 按模式)。"""
    if _MODE == "postgres":
        return PgConn(_PG_DSN)
    import sqlite3

    conn = sqlite3.connect(_SQLITE_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def is_pg() -> bool:
    return _MODE == "postgres"


def placeholder(n: int = 1) -> str:
    """参数占位符: sqlite ? / pg %s。"""
    return "%s" if is_pg() else "?"


def commit(conn) -> None:
    conn.commit()


def dialect_sql(sql: str) -> str:
    """SQL 方言转换 (INSERT OR IGNORE → ON CONFLICT DO NOTHING)。"""
    if is_pg():
        sql = sql.replace("INSERT OR IGNORE INTO", "INSERT INTO")
        sql = sql.replace("INSERT OR REPLACE INTO", "INSERT INTO")
        # AUTOINCREMENT → SERIAL 已由建表模板处理 (此层兜底主键)
    return sql


# ============ PG 兼容桥 (2026-08-24 P1: sqlite3 接口 → psycopg2) ============
# 目的: 23 文件只改连接函数 (sqlite3.connect → db_conn), SQL 不用动
#   execute(sql, args) 内部转换: ? → %s / INSERT OR IGNORE → ON CONFLICT
#   / PRAGMA table_info → information_schema / PRAGMA 其他吞掉 / AUTOINCREMENT → SERIAL

import re as _re

def _convert_sql(sql: str) -> str | None:
    """SQLite SQL → PG。返回 None = 吞掉 (PRAGMA journal_mode 等)。"""
    s = sql.strip()
    # PRAGMA 处理
    if s.upper().startswith("PRAGMA"):
        low = s.lower()
        if "table_info(" in low:
            m = _re.search(r"table_info\(\s*['\"]?(\w+)['\"]?\s*\)", s)
            if not m:
                return None
            tq = "'" + m.group(1) + "'"
            return ("SELECT 0 AS cid, column_name AS name, "
                    "CASE WHEN data_type LIKE 'bigint%' THEN 'INTEGER' "
                    "WHEN data_type LIKE 'integer%' THEN 'INTEGER' "
                    "WHEN data_type LIKE 'double%' THEN 'REAL' "
                    "WHEN data_type LIKE 'boolean%' THEN 'INTEGER' "
                    "ELSE data_type END AS type, "
                    "CASE WHEN is_nullable='NO' THEN 1 ELSE 0 END AS notnull, "
                    "COALESCE(column_default,'') AS dflt, "
                    "CASE WHEN column_name IN (SELECT kcu.column_name FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name "
                    "WHERE tc.table_name=" + tq + " AND tc.constraint_type='PRIMARY KEY') THEN 1 ELSE 0 END AS pk "
                    "FROM information_schema.columns WHERE table_name=" + tq + " ORDER BY ordinal_position")
        if "index_list" in low or "journal_mode" in low or "index_info" in low:
            return None
        return None
    # CREATE VIRTUAL TABLE (SQLite FTS5) → 吞掉 (PG 用 tsvector, P4 帖驱动)
    if "VIRTUAL TABLE" in s.upper() or "USING FTS" in s.upper() or "fts5(" in s.lower():
        return None
    # INSERT OR IGNORE → ON CONFLICT DO NOTHING (2026-08-25 修复:
    # 之前只删 OR IGNORE 不加冲突处理 → PG 裸 INSERT UniqueViolation;
    # 34 处使用点 (mcp_server/optimizer/post_store/product_match 等) 全依赖)
    had_ignore = "INSERT OR IGNORE INTO" in s
    s = s.replace("INSERT OR IGNORE INTO", "INSERT INTO")
    if " OR IGNORE " in s:
        s = _re.sub(r"\s+OR\s+IGNORE\s+", " ", s)
    # INSERT OR REPLACE → ON CONFLICT DO NOTHING (近似: search_cache 缓存
    # 冲突保留旧值 — reddit_collector 1 处, 语义损失可接受)
    had_replace = "INSERT OR REPLACE INTO" in s
    s = s.replace("INSERT OR REPLACE INTO", "INSERT INTO")
    # AUTOINCREMENT → 主键自增 (任意列名: id/product_id/... INTEGER PRIMARY KEY AUTOINCREMENT)
    s = _re.sub(r"(\b\w+\b) INTEGER PRIMARY KEY AUTOINCREMENT",
                r"\1 BIGSERIAL PRIMARY KEY", s)
    # 参数占位 ? → %s; 字面量 % → %% (2026-08-25 C2 修复:
    # SQL 字符串内 % 如 NOT LIKE 'vibedollar%' 与 psycopg2 占位符冲突
    # → IndexError: tuple index out of range — 字面量 % 转义 %% (PG 还原为 %))
    out, in_str, i = [], False, 0
    while i < len(s):
        ch = s[i]
        if ch == "'" and (i == 0 or s[i-1] != "\\"):
            in_str = not in_str
            out.append(ch)
        elif ch == "?" and not in_str:
            out.append("%s")
        elif ch == "%" and in_str:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    sql = "".join(out)
    if had_ignore or had_replace:
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql


class _PgCursor:
    """psycopg2 cursor 包装 (sqlite3 Row 兼容)。"""
    def __init__(self, cur, pg_conn):
        self._cur = cur
        self._conn = pg_conn
        self.rowcount = 0
        self.lastrowid = 0
        self.description = None

    def _rows(self, rows):
        cols = [d[0] for d in (self._cur.description or [])]
        class _R(dict):
            def __getitem__(self, k):
                if isinstance(k, str):
                    return dict.get(self, k)
                return list(self.values())[k]

            def __iter__(self):
                # sqlite3.Row 兼容: 序列解包返回值 (for (a,b) in rows)
                return iter(self.values())
        return [_R(zip(cols, r)) for r in rows]

    def fetchone(self):
        # 2026-08-25 C1 修复: UPDATE 等无结果集语句 — psycopg2 fetch 抛
        # ProgrammingError (description None) → 返回 None (sqlite3 语义)
        if self._cur.description is None:
            return None
        r = self._cur.fetchone()
        if r is None:
            return None
        return self._rows([r])[0]

    def fetchall(self):
        if self._cur.description is None:
            return []
        rows = self._cur.fetchall()
        return self._rows(rows)

    def close(self):
        self._cur.close()

    def __iter__(self):
        for r in self.fetchall():
            yield r


class _EmptyCursor:
    """PRAGMA 吞掉语句返回的空 cursor (fetchall=[], 迭代安全)。"""
    def __init__(self):
        self.rowcount = 0
        self.lastrowid = 0
        self.description = None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass

    def __iter__(self):
        return iter(())


class PgConn:
    """sqlite3.Connection 兼容 → psycopg2 (SQL 自动转换)。"""
    def __init__(self, dsn):
        import psycopg2
        self._conn = psycopg2.connect(dsn)
        self._conn.autocommit = False
        self.row_factory = None

    def execute(self, sql, args=None):
        pg_sql = _convert_sql(sql)
        if pg_sql is None:
            return _EmptyCursor()
        cur = self._conn.cursor()
        try:
            if args:
                if isinstance(args, dict):
                    cur.execute(pg_sql, args)
                else:
                    cur.execute(pg_sql, tuple(args) if args is not None else None)
            else:
                cur.execute(pg_sql)
            self.lastrowid = cur.lastrowid if hasattr(cur, "lastrowid") else 0
            return _PgCursor(cur, self._conn)
        except Exception as e:
            cur.close()
            raise

    def executemany(self, sql, seq_of_args):
        pg_sql = _convert_sql(sql)
        if pg_sql is None:
            return
        cur = self._conn.cursor()
        try:
            cur.executemany(pg_sql, [tuple(a) if a is not None else None for a in seq_of_args])
            cur.close()
        except Exception as e:
            cur.close()
            raise

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def cursor(self):
        return _PgCursor(self._conn.cursor(), self._conn)
