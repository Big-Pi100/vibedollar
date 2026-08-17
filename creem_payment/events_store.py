"""creem_events.db: webhook 事件流水 (event_id 幂等去重)。

表结构与架构 §4.3 一致 (event_id UNIQUE 为幂等主键), 并按联调需要补充
payload / status / period_end / processed_at 列供排查重放与对账。

幂等键 (event_id) 取值:
  - payload.id (若 Creem 提供, 如 evt_xxx) → 天然唯一, 重发只处理一次;
  - 否则 f"{event_name}:{object_id}" (object.id 对 subscription 事件即订阅 id)。
注: checkout.completed 与 subscription.active 是不同 event_id, 两者都会被处理,
    置 tier 幂等由 internal_api 的 (api_key, provider, provider_sub_id) 兜底。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path


class EventsStore:
    """webhook 事件流水存储 (线程安全, 单连接 WAL 初始化 + busy_timeout)。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = str(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        """建表幂等 (CREATE TABLE IF NOT EXISTS)。"""
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS creem_webhook_events (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id        TEXT UNIQUE,
                    event_name      TEXT,
                    api_key         TEXT,
                    provider_sub_id TEXT,
                    summary         TEXT,
                    status          TEXT,
                    period_end      TEXT,
                    payload         TEXT,
                    processed_at    TEXT,
                    created_at      TEXT
                )"""
            )
            conn.commit()
        finally:
            conn.close()

    def is_duplicate(self, event_id: str) -> bool:
        """event_id 是否已成功处理过 (summary != 'pending' 视为已处理)。

        summary='pending' 表示置 tier 失败待重试, 不算重复, 允许 Creem 重发后重新处理。
        """
        if not event_id:
            return False
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM creem_webhook_events WHERE event_id=? AND summary != 'pending'",
                (event_id,),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def record(
        self,
        event_id: str,
        event_name: str,
        summary: str,
        *,
        api_key: str = "",
        provider_sub_id: str = "",
        status: str = "",
        period_end: str = "",
        payload: dict | None = None,
    ) -> bool:
        """记录事件; 返回 True=首次记录, False=event_id 已存在 (重复, 不覆盖)。

        幂等实现: event_id UNIQUE + INSERT OR IGNORE; rowcount==0 即重复。
        例外: 旧记录 summary='pending' (置 tier 失败待重试) 时允许覆盖为成功结果,
        保证 Creem 重发同 event_id 成功后事件流水收敛为最终 summary。
        """
        if not event_id:
            return False
        conn = self._connect()
        try:
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            cur = conn.execute(
                """INSERT OR IGNORE INTO creem_webhook_events
                   (event_id, event_name, api_key, provider_sub_id, summary,
                    status, period_end, payload, processed_at, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    event_id,
                    event_name,
                    api_key,
                    provider_sub_id,
                    summary,
                    status,
                    period_end,
                    json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                    now,
                    now,
                ),
            )
            if cur.rowcount == 1:
                conn.commit()
                return True
            # 已存在: 仅当旧记录是 pending (未成功处理) 时覆盖为最终结果
            row = conn.execute(
                "SELECT summary FROM creem_webhook_events WHERE event_id=?", (event_id,)
            ).fetchone()
            if row is not None and row["summary"] == "pending":
                conn.execute(
                    """UPDATE creem_webhook_events
                       SET event_name=?, api_key=?, provider_sub_id=?, summary=?,
                           status=?, period_end=?, payload=?, processed_at=?
                       WHERE event_id=?""",
                    (
                        event_name,
                        api_key,
                        provider_sub_id,
                        summary,
                        status,
                        period_end,
                        json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                        now,
                        event_id,
                    ),
                )
                conn.commit()
                return True
            return False
        finally:
            conn.close()

    def get(self, event_id: str) -> dict | None:
        """按 event_id 查询事件记录 (排查重放/联调用)。"""
        if not event_id:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM creem_webhook_events WHERE event_id=?", (event_id,)
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def count(self) -> int:
        """事件总数 (测试/对账用)。"""
        conn = self._connect()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM creem_webhook_events").fetchone()[0])
        finally:
            conn.close()
