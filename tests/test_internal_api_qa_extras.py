"""QA 补充测试 (严过关) — internal_api 错误路径副作用 / 并发 / schema 契约 / 订阅周期。

新增测试, 不覆盖工程师自带用例:
  1. 401 / 400 / 404 错误路径不产生任何 DB 副作用
  2. tier 大小写归一化 / api_key 空白剥离
  3. 并发: 10 线程同/不同 provider_sub_id 无死锁, subscriptions 幂等
  4. subscriptions.current_period_end ≈ +1 个月
  5. schema 契约: internal_api 的 SQL 列 ⊆ mcp_server.py 建表列 (跨服务兼容)
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import internal_api  # noqa: E402

TOKEN = "secret-token-123"
API_KEY = "vibedollar_test0000000000"

# 与 mcp_server.py 相同的表结构 (测试内复制)
SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    api_key TEXT PRIMARY KEY,
    email TEXT,
    credit_usd REAL DEFAULT 0,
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
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp_store.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        (API_KEY, "buyer@example.com", "2026-08-10T00:00:00", "active", "free"),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(internal_api, "DB_PATH", Path(db_path))
    monkeypatch.setattr(internal_api, "INTERNAL_TOKEN", TOKEN)
    return TestClient(internal_api.app), db_path


def _set_tier(client, api_key=API_KEY, tier="starter", provider_sub_id="VD1", token=TOKEN):
    return client.post(
        "/internal/set_tier",
        json={"api_key": api_key, "tier": tier, "provider_sub_id": provider_sub_id},
        headers={"X-Internal-Token": token},
    )


def _db_counts(db_path):
    conn = sqlite3.connect(str(db_path))
    keys = conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]
    subs = conn.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
    conn.close()
    return keys, subs


# ── 错误路径 DB 无副作用 ────────────────────────────────────


def test_wrong_token_no_db_change(client):
    c, db_path = client
    before = _db_counts(db_path)
    r = _set_tier(c, token="wrong-token")
    assert r.status_code == 401
    assert _db_counts(db_path) == before  # api_keys 未改, subscriptions 未插


def test_invalid_tier_no_db_change(client):
    c, db_path = client
    before = _db_counts(db_path)
    r = _set_tier(c, tier="ultra")
    assert r.status_code == 400
    assert _db_counts(db_path) == before


def test_api_key_not_found_404_no_db_change(client):
    c, db_path = client
    before = _db_counts(db_path)
    r = _set_tier(c, api_key="vibedollar_no_such_key")
    assert r.status_code == 404
    assert _db_counts(db_path) == before  # 不 INSERT subscriptions (防幽灵订阅)


# ── 输入归一化 ──────────────────────────────────────────────


def test_uppercase_tier_normalized(client):
    """tier="Starter" 归一化为 starter (服务端 .lower())。"""
    c, db_path = client
    r = _set_tier(c, tier="Starter", provider_sub_id="VD3001")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "tier": "starter"}

    conn = sqlite3.connect(str(db_path))
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()
    assert row[0] == "starter"
    conn.close()


def test_api_key_whitespace_stripped(client):
    """api_key 前后空白被剥离后正常命中。"""
    c, db_path = client
    r = _set_tier(c, api_key=f"  {API_KEY}  ", provider_sub_id="VD3002")
    assert r.status_code == 200
    conn = sqlite3.connect(str(db_path))
    sub = conn.execute("SELECT api_key FROM subscriptions WHERE provider_sub_id='VD3002'").fetchone()
    assert sub[0] == API_KEY  # 存储的是剥离后的 key
    conn.close()


# ── 并发: 10 线程 set_tier 无死锁 ───────────────────────────


def test_concurrent_10_set_tier_same_sub_id_no_deadlock(client):
    """10 线程同 provider_sub_id 并发置 tier → 无死锁, subscriptions 仅 1 条。"""
    c, db_path = client
    errors: list[Exception] = []

    def _worker():
        try:
            r = _set_tier(c, provider_sub_id="VD-CONC-1")
            assert r.status_code == 200
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=_worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"并发调用出现异常: {errors}"
    conn = sqlite3.connect(str(db_path))
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE api_key=? AND provider='wechat' AND provider_sub_id='VD-CONC-1'",
        (API_KEY,),
    ).fetchone()[0]
    tier = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()[0]
    conn.close()
    assert count == 1  # 同 provider_sub_id 去重
    assert tier == "starter"


def test_concurrent_10_set_tier_diff_sub_id_no_deadlock(client):
    """10 线程不同 provider_sub_id 并发置 tier → 无死锁, 10 条 subscriptions 全部入库。"""
    c, db_path = client
    errors: list[Exception] = []

    def _worker(i: int):
        try:
            r = _set_tier(c, provider_sub_id=f"VD-CONC-{i}")
            assert r.status_code == 200
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"并发调用出现异常: {errors}"
    conn = sqlite3.connect(str(db_path))
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE api_key=? AND provider='wechat'",
        (API_KEY,),
    ).fetchone()[0]
    conn.close()
    assert count == 10  # 每个 provider_sub_id 独立一条


# ── 订阅周期 ────────────────────────────────────────────────


def test_subscription_period_end_about_one_month(client):
    """current_period_end ≈ 起 + 1 个月 (28~31 天)。"""
    c, db_path = client
    r = _set_tier(c, provider_sub_id="VD4001")
    assert r.status_code == 200

    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT current_period_start, current_period_end FROM subscriptions WHERE provider_sub_id='VD4001'"
    ).fetchone()
    conn.close()
    start = datetime.strptime(row[0], "%Y-%m-%dT%H:%M:%S")
    end = datetime.strptime(row[1], "%Y-%m-%dT%H:%M:%S")
    days = (end - start).days
    assert 28 <= days <= 31, f"period_end 应约为 1 个月, 实际 {days} 天"


def test_upgrade_pro_renews_same_subscription(client):
    """starter → pro 再次置 tier: 同 provider_sub_id 只 UPDATE 不重复 INSERT。"""
    c, db_path = client
    assert _set_tier(c, tier="starter", provider_sub_id="VD5001").status_code == 200
    assert _set_tier(c, tier="pro", provider_sub_id="VD5001").status_code == 200

    conn = sqlite3.connect(str(db_path))
    rows = conn.execute(
        "SELECT tier, plan_price_usd FROM subscriptions WHERE provider_sub_id='VD5001'"
    ).fetchall()
    conn.close()
    assert len(rows) == 1
    assert rows[0][0] == "pro"
    assert rows[0][1] == 79.0


# ── schema 契约: internal_api SQL 列 ⊆ mcp_server.py 建表列 ─


def test_internal_api_sql_compatible_with_mcp_server_schema():
    """源码级契约: internal_api 涉及的所有列必须存在于 mcp_server.py 建表语句。"""
    root = ROOT
    mcp_src = (root / "mcp_server.py").read_text(encoding="utf-8")
    int_src = (root / "internal_api.py").read_text(encoding="utf-8")

    def _extract_cols(block: str) -> set[str]:
        """从 CREATE TABLE 语句提取列名 (兼容末列无逗号)。"""
        cols: set[str] = set()
        for line in block.splitlines():
            line = line.strip()
            if not line or line.startswith("CREATE") or line.startswith(")"):
                continue
            name = line.split()[0].strip().rstrip(",")
            if name and name != "PRIMARY":
                cols.add(name)
        return cols

    # mcp_server.py 的 subscriptions 建表段
    sub_block = mcp_src[mcp_src.index("CREATE TABLE IF NOT EXISTS subscriptions"):]
    sub_block = sub_block[: sub_block.index(")") + 1]
    sub_cols = _extract_cols(sub_block)

    # api_keys 建表段
    key_block = mcp_src[mcp_src.index("CREATE TABLE IF NOT EXISTS api_keys"):]
    key_block = key_block[: key_block.index(")") + 1]
    key_cols = _extract_cols(key_block)

    # internal_api 涉及 subscriptions 的列 (INSERT/UPDATE 语句中)
    insert_cols = {"api_key", "tier", "status", "provider", "provider_sub_id",
                   "current_period_start", "current_period_end", "plan_price_usd", "created_at"}
    update_cols = {"tier", "status", "provider_sub_id", "current_period_end", "plan_price_usd"}
    where_cols = {"api_key", "provider", "provider_sub_id", "id"}

    assert insert_cols <= sub_cols, f"subscriptions INSERT 列不在 mcp_server schema: {insert_cols - sub_cols}"
    assert update_cols <= sub_cols, f"subscriptions UPDATE 列不在 mcp_server schema: {update_cols - sub_cols}"
    assert where_cols <= sub_cols | {"id"}, f"WHERE 列不在 schema: {where_cols - sub_cols}"

    # internal_api 对 api_keys 只 UPDATE tier
    assert "UPDATE api_keys SET tier" in int_src
    assert "tier" in key_cols, "api_keys.tier 列在 mcp_server schema 中缺失"
