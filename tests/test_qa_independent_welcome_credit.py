"""QA 独立补充测试 (严过关, Round 1) — Welcome Credit 资金安全重点攻击。

不重复工程师自带用例, 独立补充工程师未覆盖/未端到端的资金关键路径:

A. internal_api 层 (真实 SQLite + 真实 add_credit 端点):
   1. 并发: 同一 api_key 并发 N 个 add_credit (不同 sub_id) → BEGIN IMMEDIATE 串行化,
      只加一次钱 (credit_logs 1 条, balance +1.0) —— 工程师未覆盖并发
   2. 事务原子性: INSERT credit_logs 成功但 UPDATE api_keys 失败 (SQLite trigger 强制)
      → ROLLBACK 无残留 (credit_logs 0 条, balance 不变) —— 工程师未覆盖
   3. 限次反向: Creem 先解锁 → 微信再付 (不同 provider_sub_id) → already_used 不加钱
      (工程师仅覆盖 wechat→creem 单向)
   4. 老账号 $1 不回收: 预置 credit_usd=1.0 → 再购 welcome_credit → balance=2.0
   5. 幂等优先于限次: 同 provider_sub_id 重复回调 → reason=idempotent (绝不误报 already_used)
      —— T02 回归点, 工程师仅在 FakeInternal 层验证, 未用真实 internal_api 端到端

B. Creem 渠道端到端 (真实 internal_api):
   6. checkout.completed + subscription.active 同 sub_id → 真实 credit_logs 仅 1 条,
      balance +1.0, 第二次 summary=credit_duplicate(reason=idempotent), 无退款告警
      —— T02 回归点端到端 (工程师 test_dual_event_* 仅覆盖 starter/pro set_tier)
   7. add_credit 5xx → 500 + pending 可重试 (welcome_credit 路径显式覆盖)

零网络: internal 用 httpx.ASGITransport → 真实 internal_api.app (同库 SQLite)。
"""

from __future__ import annotations

import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

# 项目根目录 (internal_api.py 所在)
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import internal_api  # noqa: E402

TOKEN = "secret-token-123"
API_KEY = "vibedollar_test0000000000"

# 与 mcp_server.py _init_db 相同的表结构 (仅测试所需两张表; credit_logs 由 internal_api 幂等建表)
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
    """TestClient + 临时 DB (含一个 free 用户, credit_usd=0.0)。"""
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
    return TestClient(internal_api.app)


def _add_credit(client, api_key=API_KEY, amount_usd=1.0, provider_sub_id="WC1",
                token=TOKEN, provider="wechat", credit_type="welcome_credit",
                currency="usd"):
    """调 add_credit 便捷封装。

    2026-09-10 晚 (钱包分币种): 本文件断言的都是**美元额度** (welcome_credit 历史
    路径 credit_usd +1.0), 而 add_credit 缺省会按 provider 推导 (wechat→cny)
    → 这里显式 currency='usd'; 人民币钱包路径见 tests/test_internal_api.py。
    """
    body = {
        "api_key": api_key,
        "amount_usd": amount_usd,
        "currency": currency,
        "provider": provider,
        "provider_sub_id": provider_sub_id,
        "credit_type": credit_type,
    }
    return client.post(
        "/internal/add_credit",
        json=body,
        headers={"X-Internal-Token": token},
    )


def _db_balance() -> float:
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT credit_usd FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()
    conn.close()
    return float(row[0] or 0.0)


def _db_credit_logs(api_key=API_KEY) -> list:
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    rows = conn.execute(
        "SELECT api_key, amount_usd, provider, provider_sub_id, credit_type FROM credit_logs "
        "WHERE api_key=? ORDER BY id",
        (api_key,),
    ).fetchall()
    conn.close()
    return [tuple(r) for r in rows]


# ══════════════════════════════════════════════════════════
# A. internal_api 层资金安全
# ══════════════════════════════════════════════════════════


def test_concurrent_add_credit_same_api_key_only_once(client):
    """并发攻击: 同一 api_key 并发 8 个 add_credit (不同 sub_id) → 只加一次钱。

    依赖 BEGIN IMMEDIATE 写锁串行化: 首个事务成功, 其余在限次检查 (COUNT>1) 命中
    already_used 并 ROLLBACK。若实现未用 BEGIN IMMEDIATE / 未做限次检查,
    多个事务可能同时通过检查 → balance > 1.0 或 credit_logs > 1 条, 本测试抓住。
    """
    n = 8
    barrier = threading.Barrier(n)

    def worker(i: int):
        # 每线程独立 TestClient (TestClient 非线程安全, 独立实例隔离)
        c = TestClient(internal_api.app)
        barrier.wait()
        r = _add_credit(c, provider_sub_id=f"CONC_{i}")
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=n) as pool:
        results = list(pool.map(worker, range(n)))

    added = [r for r in results if r[0] == 200 and r[1].get("credit_added") is True]
    dup = [r for r in results if r[0] == 200 and r[1].get("duplicate") is True]

    assert len(added) == 1, f"并发 8 单应只有 1 单入账, got {len(added)}: {added}"
    assert len(dup) == 7, f"其余 7 单应 duplicate, got {len(dup)}"
    assert all(r[1]["reason"] == "already_used" for r in dup)
    assert _db_balance() == 1.0, f"余额应为 1.0, got {_db_balance()}"
    assert len(_db_credit_logs()) == 1, f"credit_logs 应只 1 条, got {len(_db_credit_logs())}"


def test_update_failure_rollback_no_residue(client, monkeypatch):
    """事务原子性: INSERT credit_logs 成功但 UPDATE api_keys 失败 → ROLLBACK 无残留。

    用 SQLite trigger 在 UPDATE api_keys 时强制 RAISE(ABORT), 模拟"流水已写、
    余额更新失败"的故障注入; add_credit 必须整体回滚 (credit_logs 0 条, 余额不变)。
    若实现是"先 INSERT 后 UPDATE 且不回滚", credit_logs 会残留 1 条幽灵流水。

    raise_server_exceptions=False: 生产环境未捕获异常由 Starlette 转 500,
    TestClient 默认会重新抛出, 这里关闭以断言 HTTP 500 + DB 状态。
    """
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    conn.execute(
        """CREATE TRIGGER fail_update AFTER UPDATE ON api_keys
           BEGIN
             SELECT RAISE(ABORT, 'forced update failure');
           END"""
    )
    conn.commit()
    conn.close()

    c = TestClient(internal_api.app, raise_server_exceptions=False)
    resp = _add_credit(c, provider_sub_id="ATOM_1")
    assert resp.status_code == 500, f"UPDATE 失败应 500, got {resp.status_code}"

    assert _db_balance() == 0.0, "余额必须不变 (回滚)"
    assert _db_credit_logs() == [], "credit_logs 必须无残留 (回滚)"


def test_cross_channel_limit_reverse_creem_then_wechat(client):
    """限次反向: Creem 先解锁 → 微信再付 (不同 provider_sub_id) → already_used, 不加钱。"""
    r1 = _add_credit(client, provider_sub_id="SUB_CREEM_1", provider="creem", credit_type="welcome_credit")
    r2 = _add_credit(client, provider_sub_id="VDWX_1", provider="wechat", credit_type="welcome_credit")
    assert r1.json()["credit_added"] is True
    assert r1.json()["credit_usd"] == 1.0
    assert r2.status_code == 200
    assert r2.json()["credit_added"] is False
    assert r2.json()["credit_usd"] == 1.0
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "already_used"
    assert _db_balance() == 1.0
    assert len(_db_credit_logs()) == 1


def test_old_account_credit_not_reclaimed(client):
    """老账号已送 $1 不回收: 预置 credit_usd=1.0 → 购 welcome_credit → balance=2.0。"""
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    conn.execute("UPDATE api_keys SET credit_usd=1.0 WHERE api_key=?", (API_KEY,))
    conn.commit()
    conn.close()

    resp = _add_credit(client, provider_sub_id="OLD_1")
    assert resp.status_code == 200
    assert resp.json()["credit_added"] is True
    assert resp.json()["credit_usd"] == 2.0  # 老 $1 保留 + 新入账 $1
    assert _db_balance() == 2.0


def test_same_sub_id_never_reported_already_used(client):
    """幂等优先于限次 (T02 回归点): 同 provider_sub_id 重复回调 → idempotent, 绝不误报 already_used。

    checkout.completed + subscription.active 同 sub_id 时, 第二次必须命中幂等键
    (INSERT ON CONFLICT rowcount=0 → reason=idempotent), 而不是走到限次检查
    误判 already_used (否则渠道会错误告警"重复购买需退款")。
    """
    r1 = _add_credit(client, provider_sub_id="SUB_SAME_1", provider="creem", credit_type="welcome_credit")
    r2 = _add_credit(client, provider_sub_id="SUB_SAME_1", provider="creem", credit_type="welcome_credit")
    assert r1.json()["credit_added"] is True
    assert r2.status_code == 200
    assert r2.json()["credit_added"] is False
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "idempotent", f"同 sub 重复必须 idempotent, got {r2.json()}"
    assert _db_balance() == 1.0
    assert len(_db_credit_logs()) == 1


def test_empty_credit_type_accumulates_documented(client):
    """文档化当前行为: credit_type='' (非 welcome_credit) 不受每人一次限次 (普通加钱)。

    设计契约 (design §2.2) 中 credit_type 默认应为 "welcome_credit", 实现默认 ""。
    两渠道均显式传 credit_type, 生产安全; 此处固化当前语义防无意识回归。
    """
    r1 = _add_credit(client, provider_sub_id="EMPTY_1", credit_type="")
    r2 = _add_credit(client, provider_sub_id="EMPTY_2", credit_type="")
    assert r1.json()["credit_added"] is True
    assert r2.json()["credit_added"] is True
    assert _db_balance() == 2.0
    assert len(_db_credit_logs()) == 2


# ══════════════════════════════════════════════════════════
# B. Creem 渠道端到端 (真实 internal_api) → 见 creem_payment/tests/test_qa_welcome_credit_e2e.py
#    (依赖 creem_payment/tests/conftest 的 settings/webhook_ctx fixtures)
# ══════════════════════════════════════════════════════════
