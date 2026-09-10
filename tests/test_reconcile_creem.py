"""scripts/reconcile_creem.py 对账/过期降级逻辑单测 (T05)。

覆盖: 过期订阅置 free + status='expired' / 未到期不动 / 非 creem 渠道不动 /
dry-run 不修改 / wechat 渠道订阅不受影响。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import reconcile_creem  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    api_key TEXT PRIMARY KEY,
    email TEXT,
    credit_usd REAL DEFAULT 0,
    credit_cny REAL DEFAULT 0,
    billing_currency TEXT DEFAULT '',
    created_at TEXT,
    status TEXT DEFAULT 'active',
    tier TEXT DEFAULT 'free'
);
CREATE TABLE IF NOT EXISTS subscriptions (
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
);
"""


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "mcp_store.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    # 用户 A: creem 订阅已过期 (active) → 应降级
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        ("vibedollar_expired0001", "a@example.com", "2026-07-01T00:00:00", "active", "pro"),
    )
    conn.execute(
        """INSERT INTO subscriptions
           (api_key, tier, status, provider, provider_sub_id,
            current_period_start, current_period_end, plan_price_usd, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        ("vibedollar_expired0001", "pro", "active", "creem", "sub_expired_1",
         "2026-07-01T00:00:00", "2026-08-01T00:00:00", 79.0, "2026-07-01T00:00:00"),
    )
    # 用户 B: creem 订阅 cancelled 已过期 → 也应降级 (cancelled 到期)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        ("vibedollar_cancel001", "b@example.com", "2026-07-01T00:00:00", "active", "starter"),
    )
    conn.execute(
        """INSERT INTO subscriptions
           (api_key, tier, status, provider, provider_sub_id,
            current_period_start, current_period_end, plan_price_usd, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        ("vibedollar_cancel001", "starter", "cancelled", "creem", "sub_cancel_1",
         "2026-07-01T00:00:00", "2026-08-01T00:00:00", 39.0, "2026-07-01T00:00:00"),
    )
    # 用户 C: creem 订阅未过期 → 不动
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        ("vibedollar_future001", "c@example.com", "2026-08-01T00:00:00", "active", "pro"),
    )
    conn.execute(
        """INSERT INTO subscriptions
           (api_key, tier, status, provider, provider_sub_id,
            current_period_start, current_period_end, plan_price_usd, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        ("vibedollar_future001", "pro", "active", "creem", "sub_future_1",
         "2026-08-01T00:00:00", "2099-01-01T00:00:00", 79.0, "2026-08-01T00:00:00"),
    )
    # 用户 D: 微信渠道已过期 → 不动 (reconcile 只处理 creem)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        ("vibedollar_wechat01", "d@example.com", "2026-07-01T00:00:00", "active", "starter"),
    )
    conn.execute(
        """INSERT INTO subscriptions
           (api_key, tier, status, provider, provider_sub_id,
            current_period_start, current_period_end, plan_price_usd, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        ("vibedollar_wechat01", "starter", "active", "wechat", "VD-WX-1",
         "2026-07-01T00:00:00", "2026-08-01T00:00:00", 39.0, "2026-07-01T00:00:00"),
    )
    conn.commit()
    conn.close()
    return path


def _tier(db_path, api_key):
    conn = sqlite3.connect(str(db_path))
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return row[0] if row else None


def _sub_status(db_path, provider_sub_id):
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT status FROM subscriptions WHERE provider_sub_id=?", (provider_sub_id,)
    ).fetchone()
    conn.close()
    return row[0] if row else None


def test_reconcile_downgrades_expired_creem_subs(db_path):
    report = reconcile_creem.run(db_path)
    assert report["expired_count"] == 2  # 用户 A (active) + 用户 B (cancelled)
    assert _tier(db_path, "vibedollar_expired0001") == "free"
    assert _sub_status(db_path, "sub_expired_1") == "expired"
    assert _tier(db_path, "vibedollar_cancel001") == "free"
    assert _sub_status(db_path, "sub_cancel_1") == "expired"


def test_reconcile_keeps_future_and_wechat(db_path):
    report = reconcile_creem.run(db_path)
    # 未过期 creem 不动
    assert _tier(db_path, "vibedollar_future001") == "pro"
    assert _sub_status(db_path, "sub_future_1") == "active"
    # 微信渠道不动 (双轨隔离)
    assert _tier(db_path, "vibedollar_wechat01") == "starter"
    assert _sub_status(db_path, "VD-WX-1") == "active"
    assert report["expired_count"] == 2


def test_reconcile_dry_run_no_changes(db_path):
    report = reconcile_creem.run(db_path, dry_run=True)
    assert report["dry_run"] is True
    assert report["expired_count"] == 2
    assert _tier(db_path, "vibedollar_expired0001") == "pro"  # 未修改
    assert _sub_status(db_path, "sub_expired_1") == "active"


def test_reconcile_idempotent_second_run(db_path):
    reconcile_creem.run(db_path)
    report2 = reconcile_creem.run(db_path)
    assert report2["expired_count"] == 0  # 已全部 expired, 不再命中
    assert _tier(db_path, "vibedollar_expired0001") == "free"
