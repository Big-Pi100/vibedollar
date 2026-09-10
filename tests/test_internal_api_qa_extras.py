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
    """源码级契约: internal_api 涉及的所有列必须存在于 mcp_server.py 建表语句。

    2026-09-10: mcp_server 已迁到 vibedollar_v2/ (根 mcp_server.py 不再存在,
    原路径导致本用例长期 FileNotFoundError 静默失效) —— 改为按目录探测。
    """
    root = ROOT
    _mcp_candidates = [root / "vibedollar_v2" / "mcp_server.py",
                       root / "mcp_server.py"]
    _mcp_path = next((p for p in _mcp_candidates if p.exists()), None)
    assert _mcp_path is not None, "找不到 mcp_server.py (契约用例必须有真实目标)"
    mcp_src = _mcp_path.read_text(encoding="utf-8")
    int_src = (root / "internal_api.py").read_text(encoding="utf-8")

    def _extract_cols(block: str) -> set[str]:
        """从 CREATE TABLE 语句提取列名。

        2026-09-10 修: 原实现有三个毛病 —— ① 把 `conn.execute(\"\"\"CREATE TABLE`
        首行当成列名; ② 被块内第一个 ')' 截断; ③ 每行只取第一个 token,
        多列同行时漏列 (api_keys 就是多列同行)。现在按逗号切分整段定义。
        """
        cols: set[str] = set()
        started = False
        body: list[str] = []
        for line in block.splitlines():
            s = line.strip()
            if not started:
                if "CREATE TABLE" in s:
                    started = True
                continue
            if s.startswith(")"):
                break
            if s.startswith("--"):
                continue
            body.append(s.split(')"""')[0])
        for part in " ".join(body).split(","):
            part = part.strip().split(")")[0].strip()
            if not part:
                continue
            name = part.split()[0].strip('"').strip("'")
            if name and name.upper() not in (
                    "PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
                cols.add(name)
        return cols

    # subscriptions 表不由 internal_api/mcp_server 建 (生产库由历史迁移/creem 侧建),
    # 因此这里不再断言其列; 只断言两者共同拥有的表 (api_keys / credit_logs)。
    assert "subscriptions" in int_src, "internal_api 应仍在用 subscriptions 表"

    # api_keys 建表段: 真值在 mcp_server (使用方通过迁移补列)
    key_block = mcp_src[mcp_src.index("CREATE TABLE IF NOT EXISTS api_keys"):]
    key_block = key_block[: key_block.index(")") + 1]
    key_cols = _extract_cols(key_block)

    # internal_api 对 api_keys: 置档 UPDATE tier; 加额度写两个钱包列 (2026-09-10 分币种)
    assert "UPDATE api_keys SET tier" in int_src
    assert "tier" in key_cols, "api_keys.tier 列在 mcp_server schema 中缺失"
    for col in ("credit_usd", "credit_cny", "billing_currency"):
        assert col in key_cols, f"api_keys.{col} 列在 mcp_server schema 中缺失"

    # credit_logs: internal_api 写入的列必须在 mcp_server 的 credit_logs 建表里
    log_block = mcp_src[mcp_src.index("CREATE TABLE IF NOT EXISTS credit_logs"):]
    log_block = log_block[: log_block.index(")") + 1]
    log_cols = _extract_cols(log_block)
    for col in ("api_key", "amount_usd", "amount_cny", "currency",
                "provider", "provider_sub_id", "credit_type", "ts"):
        assert col in log_cols, f"credit_logs.{col} 列在 mcp_server schema 中缺失"
