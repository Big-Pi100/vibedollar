"""vibedollar 支付网关本地订单存储 (SQLite payments.db)。

只存订单状态机 (幂等/对账), 单机单进程, 零运维。
建表语句与架构 §3.2 一致 (额外加 last_error 列, 供决策 4 透出可读错误)。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from models import Order

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    out_trade_no    TEXT PRIMARY KEY,
    api_key         TEXT NOT NULL,
    email           TEXT,
    tier            TEXT NOT NULL,
    amount_cents    INTEGER NOT NULL,
    currency        TEXT DEFAULT 'CNY',
    status          TEXT DEFAULT 'NOTPAY',
    transaction_id  TEXT,
    tier_applied    INTEGER DEFAULT 0,
    last_error      TEXT DEFAULT '',
    created_at      TEXT,
    paid_at         TEXT
)
"""


def _now_str() -> str:
    """本地时间 %Y-%m-%dT%H:%M:%S (与 mcp_server.py 一致)。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _row_to_order(row: sqlite3.Row) -> Order:
    return Order(
        out_trade_no=row["out_trade_no"],
        api_key=row["api_key"],
        email=row["email"] or "",
        tier=row["tier"],
        amount_cents=int(row["amount_cents"] or 0),
        currency=row["currency"] or "CNY",
        status=row["status"] or "NOTPAY",
        transaction_id=row["transaction_id"] or "",
        tier_applied=bool(row["tier_applied"]),
        last_error=row["last_error"] or "",
        created_at=row["created_at"] or "",
        paid_at=row["paid_at"] or "",
    )


class OrderStore:
    """本地订单 CRUD + 状态机流转 (条件更新防竞态翻倍)。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        # 网关单进程 + 少量并发读 (轮询), WAL 避免读写互斥
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute(_SCHEMA)
            conn.commit()
        finally:
            conn.close()

    # ── CRUD ────────────────────────────────────────────────
    def create(self, order: Order) -> Order:
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO orders
                   (out_trade_no, api_key, email, tier, amount_cents, currency,
                    status, transaction_id, tier_applied, last_error, created_at, paid_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    order.out_trade_no, order.api_key, order.email, order.tier,
                    order.amount_cents, order.currency, order.status,
                    order.transaction_id, int(order.tier_applied), order.last_error,
                    order.created_at, order.paid_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return order

    def get(self, out_trade_no: str) -> Order | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM orders WHERE out_trade_no=?", (out_trade_no,)
            ).fetchone()
            return _row_to_order(row) if row else None
        finally:
            conn.close()

    # ── 状态机流转 (全部条件更新, 幂等) ──────────────────────
    def mark_paid(self, out_trade_no: str, transaction_id: str) -> bool:
        """NOTPAY → SUCCESS (条件更新; 已 SUCCESS/NEED_RETRY 时不翻转, 防重复置tier)。"""
        conn = self._connect()
        try:
            cur = conn.execute(
                """UPDATE orders SET status='SUCCESS', transaction_id=?,
                       paid_at=?, last_error=''
                   WHERE out_trade_no=? AND status='NOTPAY'""",
                (transaction_id, _now_str(), out_trade_no),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def mark_tier_applied(self, out_trade_no: str) -> bool:
        """置 tier 成功: tier_applied=1, 清 last_error; 若为 NEED_RETRY 一并翻回 SUCCESS。"""
        conn = self._connect()
        try:
            cur = conn.execute(
                """UPDATE orders
                   SET tier_applied=1, last_error='',
                       status = CASE WHEN status = 'NEED_RETRY' THEN 'SUCCESS' ELSE status END
                   WHERE out_trade_no=? AND tier_applied=0""",
                (out_trade_no,),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def mark_need_retry(self, out_trade_no: str, reason: str) -> None:
        """SUCCESS → NEED_RETRY (置 tier 可重试失败时标记, 微信会重试回调)。"""
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE orders SET status='NEED_RETRY', last_error=? WHERE out_trade_no=?",
                (reason, out_trade_no),
            )
            conn.commit()
        finally:
            conn.close()

    def mark_api_key_not_found(self, out_trade_no: str) -> None:
        """决策 4: 置 tier 返回 404 (api_key not found), 订单保持 SUCCESS (钱已收)。

        BugFix 1: NEED_RETRY → 404 时同样翻回 SUCCESS (状态机不再卡 NEED_RETRY,
        回调应答 SUCCESS 终止微信重试, 客户端轮询透出可读错误, 由客户联系服务方)。
        """
        conn = self._connect()
        try:
            conn.execute(
                """UPDATE orders
                   SET last_error='api_key not found',
                       status = CASE WHEN status = 'NEED_RETRY' THEN 'SUCCESS' ELSE status END
                   WHERE out_trade_no=?""",
                (out_trade_no,),
            )
            conn.commit()
        finally:
            conn.close()

    def mark_credit_already_claimed(self, out_trade_no: str) -> None:
        """v2.4: Welcome Credit 重复购买 (already_used) —— 订单 SUCCESS + tier_applied=1
        (业务动作视为已执行, 不加钱) + last_error 保留透出给前端弹"已领取"提示。

        与 mark_tier_applied 的区别: 不清 last_error (前端轮询可见可读错误)。
        """
        conn = self._connect()
        try:
            conn.execute(
                """UPDATE orders
                   SET tier_applied=1, last_error='welcome_credit already claimed',
                       status = CASE WHEN status = 'NEED_RETRY' THEN 'SUCCESS' ELSE status END
                   WHERE out_trade_no=?""",
                (out_trade_no,),
            )
            conn.commit()
        finally:
            conn.close()

    def mark_closed(self, out_trade_no: str) -> None:
        """NOTPAY → CLOSED (微信侧订单关闭/撤销时同步)。"""
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE orders SET status='CLOSED' WHERE out_trade_no=? AND status='NOTPAY'",
                (out_trade_no,),
            )
            conn.commit()
        finally:
            conn.close()
