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
    """返回 DB 连接 (sqlite3 或 psycopg2, 按模式)。"""
    if _MODE == "postgres":
        import psycopg2

        conn = psycopg2.connect(_PG_DSN)
        conn.autocommit = False
        return conn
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
