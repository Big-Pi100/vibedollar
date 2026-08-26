#!/usr/bin/env python3
"""vibedollar Creem 每日对账 + 过期降级脚本 (境外 VPS, 独立于服务进程)。

职责 (架构 §5.2 / §10 #5):
  扫描 provider='creem' 且 status IN ('active','cancelled','past_due','unpaid')
  且 current_period_end < now 的订阅:
    1) UPDATE api_keys SET tier='free' WHERE api_key=?     (降级)
    2) UPDATE subscriptions SET status='expired' WHERE id=? (标过期)

降级不走 internal_api (其 ALLOWED_TIERS 只有 {starter, pro}, 语义是付费升级),
由本脚本直连 data/mcp_store.db 执行; 并发策略与 internal_api 同款 (WAL + busy_timeout),
对 mcp_server 无侵入。

用法:
  python3 scripts/reconcile_creem.py                 # 默认 data/mcp_store.db, 实际执行
  python3 scripts/reconcile_creem.py --dry-run       # 只报告不修改
  python3 scripts/reconcile_creem.py --db /path/mcp_store.db
  python3 scripts/reconcile_creem.py --max-age-days 40   # 仅处理 period_end 距今 > 40 天
推荐 cron: 0 3 * * * cd /opt/vibedollar && .venv/bin/python scripts/reconcile_creem.py >> /var/log/reconcile_creem.log 2>&1
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

# 项目根 (脚本所在目录的上一级)
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "mcp_store.db"

_WAL_LOCK = threading.Lock()
_WAL_INIT_DB: str | None = None


def _now_str() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _connect(db_path: Path):
    """R25 (2026-08-26): 双后端 — 原纯 sqlite3.connect (生产 PG 到期
    降级从未执行 — R6 分裂家族最后一处漏网). PG 模式走主库 (db_conn
    _R 字符串索引兼容 r["api_key"]); SQLite 原逻辑 (WAL + busy_timeout).
    """
    if os.environ.get("VIBEDOLLAR_DB_MODE") == "postgres":
        import sys as _sys
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        from vibedollar_v2.pipeline.db import db_conn
        return db_conn()
    global _WAL_INIT_DB
    db = str(db_path)
    if _WAL_INIT_DB != db:
        with _WAL_LOCK:
            if _WAL_INIT_DB != db:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                conn0 = sqlite3.connect(db)
                try:
                    conn0.execute("PRAGMA journal_mode=WAL;")
                finally:
                    conn0.close()
                _WAL_INIT_DB = db
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def find_expired_subs(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    """扫描已过期的 creem 订阅 (状态仍为非 expired)。"""
    return conn.execute(
        """SELECT id, api_key, tier, provider_sub_id, status, current_period_end
           FROM subscriptions
           WHERE provider='creem'
             AND status IN ('active','cancelled','past_due','unpaid')
             AND current_period_end < ?""",
        (now,),
    ).fetchall()


def downgrade_to_free(conn: sqlite3.Connection, sub_id: int, api_key: str) -> tuple[int, int]:
    """置 free + 标 expired; 返回 (keys_updated, subs_updated)。"""
    cur_keys = conn.execute(
        "UPDATE api_keys SET tier='free' WHERE api_key=?", (api_key,)
    )
    cur_subs = conn.execute(
        "UPDATE subscriptions SET status='expired' WHERE id=?", (sub_id,)
    )
    return cur_keys.rowcount, cur_subs.rowcount


def run(db_path: Path, *, dry_run: bool = False, max_age_days: int | None = None) -> dict:
    """执行对账; 返回报告 dict (供调用/测试断言)。"""
    conn = _connect(db_path)
    try:
        now = _now_str()
        rows = find_expired_subs(conn, now)

        # max_age_days 过滤: 只处理 period_end 距今超过 N 天的 (防御时钟抖动)
        if max_age_days:
            now_dt = datetime.now()
            rows = [
                r
                for r in rows
                if (now_dt - datetime.strptime(r["current_period_end"], "%Y-%m-%dT%H:%M:%S")).days
                >= max_age_days
            ]

        downgraded: list[dict] = []
        for r in rows:
            if dry_run:
                downgraded.append(
                    {
                        "api_key": r["api_key"],
                        "provider_sub_id": r["provider_sub_id"],
                        "tier": r["tier"],
                        "period_end": r["current_period_end"],
                    }
                )
                continue
            keys_updated, subs_updated = downgrade_to_free(conn, r["id"], r["api_key"])
            downgraded.append(
                {
                    "api_key": r["api_key"],
                    "provider_sub_id": r["provider_sub_id"],
                    "tier": r["tier"],
                    "period_end": r["current_period_end"],
                    "keys_updated": keys_updated,
                    "subs_updated": subs_updated,
                }
            )
        if not dry_run:
            conn.commit()
        return {"dry_run": dry_run, "now": now, "expired_count": len(downgraded), "items": downgraded}
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Creem 订阅过期对账/降级")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="mcp_store.db 路径")
    parser.add_argument("--dry-run", action="store_true", help="只报告不修改")
    parser.add_argument("--max-age-days", type=int, default=None, help="仅处理 period_end 距今超过 N 天")
    args = parser.parse_args()

    report = run(Path(args.db), dry_run=args.dry_run, max_age_days=args.max_age_days)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
