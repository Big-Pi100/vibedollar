"""PG subscriptions 状态更新 (状态类事件: cancelled/past_due/unpaid/expired/paused)。

职责: 仅对 subscriptions 表做**纯状态 UPDATE**, 不动 api_keys.tier——
降级 (置 free) 由 scripts/reconcile_creem.py 每日统一执行 (架构 §2.3)。

2026-09-06 (#3): 双后端同 internal_api —
  VIBEDOLLAR_DB_MODE=postgres → db_conn() (PG — 与 internal_api set_tier
  写同一张 PG subscriptions, 取消/欠费事件才能被 reconcile 读到而降级);
  否则 sqlite (本地/测试回退 — creem conftest tmp 夹具继续可用)。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

# 进程内 WAL 初始化缓存 (BugFix 2 同款: 并发首次切换 journal_mode 会 locked)
_WAL_LOCK = threading.Lock()
_WAL_INIT_DB: str | None = None


class SubscriptionsStore:
    """PG subscriptions 状态更新 (provider='creem' 渠道)。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = str(db_path)
        if os.environ.get("VIBEDOLLAR_DB_MODE") == "postgres":
            pass  # PG 模式: 无需 sqlite WAL/目录
        else:
            self._ensure_wal()
        self._init_db()

    def _ensure_wal(self) -> None:
        """进程内对同一 DB 只切换一次 WAL 模式 (与 internal_api 同款 double-checked lock)。"""
        global _WAL_INIT_DB
        if _WAL_INIT_DB == self._db_path:
            return
        with _WAL_LOCK:
            if _WAL_INIT_DB == self._db_path:
                return
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
            finally:
                conn.close()
            _WAL_INIT_DB = self._db_path

    def _connect(self):
        """连接 DB (双后端, 同 internal_api): PG → db_conn(); 否则 sqlite 回退。"""
        if os.environ.get("VIBEDOLLAR_DB_MODE") == "postgres":
            from vibedollar_v2.pipeline.db import db_conn
            return db_conn()
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        """确保 subscriptions 表存在 (复用 mcp_server.py 结构, IF NOT EXISTS 幂等)。"""
        conn = self._connect()
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    api_key TEXT,
                    tier TEXT,
                    status TEXT DEFAULT 'active',
                    provider TEXT,
                    provider_sub_id TEXT,
                    current_period_start TEXT,
                    current_period_end TEXT,
                    plan_price_usd REAL,
                    created_at TEXT
                )"""
            )
            conn.commit()
        finally:
            conn.close()

    def mark_status(self, provider_sub_id: str, status: str, provider: str = "creem") -> int:
        """按 provider_sub_id 标状态 (仅 UPDATE status, 保留 period_end 与 tier)。

        返回受影响行数; 0 表示该 provider 渠道下无此订阅 (webhook 先于 active 到达,
        记录告警但不报错, active 事件随后会建立订阅)。
        """
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE subscriptions SET status=? WHERE provider=? AND provider_sub_id=?",
                (status, provider, provider_sub_id),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def get_by_provider_sub_id(
        self, provider_sub_id: str, provider: str = "creem"
    ) -> dict | None:
        """按 provider_sub_id 查询订阅 (联调/对账用)。"""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE provider=? AND provider_sub_id=?",
                (provider, provider_sub_id),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()
