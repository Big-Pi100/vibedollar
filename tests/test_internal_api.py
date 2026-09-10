"""境外内部接口单测: set_tier (token / tier 白名单 / 幂等 / 404) + add_credit (加额度 / 幂等 / 限次 / 404)。

使用临时 mcp_store.db (复制 mcp_server.py 的 api_keys / subscriptions 表结构 + credit_logs),
通过 monkeypatch 覆盖 internal_api 的模块级 DB_PATH / INTERNAL_TOKEN。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 项目根目录 (internal_api.py 所在)
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import internal_api  # noqa: E402

TOKEN = "secret-token-123"
API_KEY = "vibedollar_test0000000000"

# 与 mcp_server.py _init_db 相同的表结构 (仅测试所需两张表)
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
CREATE TABLE IF NOT EXISTS credit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key TEXT NOT NULL,
    amount_usd REAL NOT NULL,
    provider TEXT NOT NULL,
    provider_sub_id TEXT NOT NULL,
    credit_type TEXT DEFAULT '',
    ts TEXT NOT NULL,
    UNIQUE(provider, provider_sub_id)
);
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    """TestClient + 临时 DB (含一个 free 用户)。"""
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


def _set_tier(client, api_key=API_KEY, tier="starter", provider_sub_id="VD1", token=TOKEN, provider=None):
    body = {"api_key": api_key, "tier": tier, "provider_sub_id": provider_sub_id}
    if provider is not None:
        body["provider"] = provider
    return client.post(
        "/internal/set_tier",
        json=body,
        headers={"X-Internal-Token": token},
    )


# ── token 校验 ──────────────────────────────────────────────


def test_missing_token_401(client):
    resp = client.post("/internal/set_tier", json={"api_key": API_KEY, "tier": "starter"})
    assert resp.status_code == 401
    assert resp.json() == {"ok": False, "error": "unauthorized"}


def test_wrong_token_401(client):
    resp = _set_tier(client, token="wrong-token")
    assert resp.status_code == 401
    assert resp.json() == {"ok": False, "error": "unauthorized"}


# ── tier 白名单 ─────────────────────────────────────────────


def test_invalid_tier_400(client):
    resp = _set_tier(client, tier="ultra")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "invalid tier"}


def test_missing_api_key_400(client):
    resp = _set_tier(client, api_key="")
    assert resp.status_code == 400


# ── 成功置 tier ─────────────────────────────────────────────


def test_set_tier_ok_updates_db(client):
    resp = _set_tier(client, tier="starter", provider_sub_id="VD1001")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tier": "starter"}

    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()
    assert row[0] == "starter"

    sub = conn.execute(
        "SELECT api_key, tier, status, provider, provider_sub_id, plan_price_usd FROM subscriptions"
    ).fetchone()
    assert sub[0] == API_KEY
    assert sub[1] == "starter"
    assert sub[2] == "active"
    assert sub[3] == "wechat"
    assert sub[4] == "VD1001"
    assert sub[5] == 19.0  # starter $19 (2026-09-10 降价)
    conn.close()


def test_set_tier_pro_price(client):
    resp = _set_tier(client, tier="pro", provider_sub_id="VD1002")
    assert resp.status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    sub = conn.execute("SELECT plan_price_usd FROM subscriptions").fetchone()
    assert sub[0] == 79.0  # pro $79
    conn.close()


# ── 404: api_key not found ──────────────────────────────────


def test_api_key_not_found_404(client):
    resp = _set_tier(client, api_key="vibedollar_no_such_key")
    assert resp.status_code == 404
    assert resp.json() == {"ok": False, "error": "api_key not found"}


# ── 幂等 ────────────────────────────────────────────────────


def test_idempotent_same_provider_sub_id(client):
    """同 provider_sub_id 重复调用 → 只一条 subscriptions (UPDATE 不重复 INSERT)。"""
    r1 = _set_tier(client, provider_sub_id="VD2001")
    r2 = _set_tier(client, provider_sub_id="VD2001")
    assert r1.status_code == 200 and r2.status_code == 200

    conn = sqlite3.connect(str(internal_api.DB_PATH))
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE api_key=? AND provider='wechat' AND provider_sub_id='VD2001'",
        (API_KEY,),
    ).fetchone()[0]
    assert count == 1
    conn.close()


def test_idempotent_no_provider_sub_id(client):
    """无 provider_sub_id 重复调用 → 同 api_key 的 wechat 订阅去重为一条。"""
    r1 = _set_tier(client, provider_sub_id="")
    r2 = _set_tier(client, provider_sub_id="")
    assert r1.status_code == 200 and r2.status_code == 200

    conn = sqlite3.connect(str(internal_api.DB_PATH))
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE api_key=? AND provider='wechat'",
        (API_KEY,),
    ).fetchone()[0]
    assert count == 1
    conn.close()


def test_same_tier_update_is_harmless(client):
    """置相同 tier (free→starter→starter) 幂等, 无副作用。"""
    assert _set_tier(client, tier="starter").status_code == 200
    assert _set_tier(client, tier="starter").status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()
    assert row[0] == "starter"
    conn.close()


# ── provider 字段 (Creem 双轨扩展) ───────────────────────────


def test_provider_default_wechat_zero_regression(client):
    """请求不带 provider → 默认 wechat (微信网关零回归)。"""
    resp = _set_tier(client, provider_sub_id="VD6001")
    assert resp.status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    sub = conn.execute(
        "SELECT provider FROM subscriptions WHERE provider_sub_id='VD6001'"
    ).fetchone()
    assert sub[0] == "wechat"
    conn.close()


def test_provider_creem_ok(client):
    """provider='creem' → subscriptions 写入 provider='creem'。"""
    resp = _set_tier(client, tier="pro", provider_sub_id="sub_creem_001", provider="creem")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tier": "pro"}
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    sub = conn.execute(
        "SELECT provider, provider_sub_id, tier FROM subscriptions WHERE provider_sub_id='sub_creem_001'"
    ).fetchone()
    assert sub[0] == "creem"
    assert sub[1] == "sub_creem_001"
    assert sub[2] == "pro"
    conn.close()


def test_invalid_provider_400(client):
    """provider 不在白名单 {wechat, creem} → 400 invalid provider, 无 DB 副作用。"""
    resp = _set_tier(client, provider_sub_id="VD6002", provider="lemon_squeezy")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "invalid provider"}
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    count = conn.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
    assert count == 0  # 错误路径不产生任何 DB 副作用
    conn.close()


def test_provider_case_insensitive_normalized(client):
    """provider="Creem" 归一化为 creem (服务端 .lower())。"""
    resp = _set_tier(client, provider_sub_id="VD6003", provider="Creem")
    assert resp.status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    sub = conn.execute(
        "SELECT provider FROM subscriptions WHERE provider_sub_id='VD6003'"
    ).fetchone()
    assert sub[0] == "creem"
    conn.close()


def test_provider_creem_idempotent_same_sub_id(client):
    """同 provider='creem' + 同 provider_sub_id 重复置 tier → 只一条 subscriptions。"""
    r1 = _set_tier(client, tier="starter", provider_sub_id="sub_creem_002", provider="creem")
    r2 = _set_tier(client, tier="pro", provider_sub_id="sub_creem_002", provider="creem")
    assert r1.status_code == 200 and r2.status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE provider='creem' AND provider_sub_id='sub_creem_002'"
    ).fetchone()[0]
    tier = conn.execute(
        "SELECT tier FROM subscriptions WHERE provider='creem' AND provider_sub_id='sub_creem_002'"
    ).fetchone()[0]
    assert count == 1
    assert tier == "pro"
    conn.close()


def test_provider_wechat_creem_isolated(client):
    """同 api_key + 同 provider_sub_id 分属 wechat/creem 两渠道 → 两条订阅天然隔离。"""
    assert _set_tier(client, provider_sub_id="sub_same_001", provider="wechat").status_code == 200
    assert _set_tier(client, provider_sub_id="sub_same_001", provider="creem").status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    rows = conn.execute(
        "SELECT provider FROM subscriptions WHERE provider_sub_id='sub_same_001' ORDER BY provider"
    ).fetchall()
    assert [r[0] for r in rows] == ["creem", "wechat"]
    conn.close()


# ══════════════════════════════════════════════════════════
# P1-9: set_tier 只升不降 (跨渠道订阅并存不降级)
# ══════════════════════════════════════════════════════════


def _db_tier(api_key=API_KEY) -> str:
    """读当前 api_keys.tier。"""
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return str(row[0] or "free")


def test_set_tier_upgrade_free_to_starter(client):
    """free → starter 升档: api_keys.tier 更新 + 订阅记录。"""
    resp = _set_tier(client, tier="starter", provider_sub_id="VD_UP_1")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tier": "starter"}
    assert _db_tier() == "starter"


def test_set_tier_upgrade_starter_to_pro(client):
    """starter → pro 升档正常 (升档响应保持旧契约 {ok, tier})。"""
    assert _set_tier(client, tier="starter", provider_sub_id="VD_UP_2").status_code == 200
    resp = _set_tier(client, tier="pro", provider_sub_id="VD_UP_3")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tier": "pro"}
    assert _db_tier() == "pro"


def test_set_tier_downgrade_pro_to_starter_rejected(client):
    """pro → starter 降档被拒 (只升不降): api_keys.tier 保持 pro, 订阅仍记录。

    P1-5 原始 bug 场景: 微信 pro 已生效, Creem starter 回调不得覆盖成 starter。
    """
    assert _set_tier(client, tier="pro", provider_sub_id="VD_DN_1").status_code == 200
    resp = _set_tier(client, tier="starter", provider_sub_id="VD_DN_2")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["tier"] == "pro"  # 有效档 = 较高档
    assert resp.json()["tier_applied"] is False
    assert resp.json()["reason"] == "not_an_upgrade"
    # api_keys.tier 保持 pro (不被覆盖)
    assert _db_tier() == "pro"
    # 订阅仍记录 (用户确实支付了 Creem starter, 便于对账)
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    sub = conn.execute(
        "SELECT tier, provider, status FROM subscriptions WHERE provider_sub_id='VD_DN_2'"
    ).fetchone()
    assert sub is not None
    assert sub[0] == "starter"
    assert sub[1] == "wechat"
    assert sub[2] == "active"
    conn.close()


def test_set_tier_cross_channel_no_downgrade(client):
    """跨渠道: 微信 pro + Creem starter → 不降级; Creem pro 再升回 pro 档幂等。"""
    assert _set_tier(client, tier="pro", provider_sub_id="VD_CC_1", provider="wechat").status_code == 200
    # Creem starter 回调: 不得把 pro 覆盖成 starter
    r = _set_tier(client, tier="starter", provider_sub_id="sub_cc_1", provider="creem")
    assert r.status_code == 200
    assert r.json()["tier"] == "pro"
    assert r.json()["tier_applied"] is False
    assert _db_tier() == "pro"


def test_set_tier_same_tier_keeps_harmless(client):
    """同档 (starter → starter) 幂等: 保持, tier_applied=false, 无副作用。"""
    assert _set_tier(client, tier="starter", provider_sub_id="VD_SAME_1").status_code == 200
    resp = _set_tier(client, tier="starter", provider_sub_id="VD_SAME_2")
    assert resp.status_code == 200
    assert resp.json()["tier"] == "starter"
    assert resp.json()["tier_applied"] is False
    assert _db_tier() == "starter"


def test_set_tier_upgrade_after_reconcile_downgrade(client):
    """reconcile 置 free 后 (明确降级路径) 再付费 → 重新升档正常。"""
    assert _set_tier(client, tier="pro", provider_sub_id="VD_RC_1").status_code == 200
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    conn.execute("UPDATE api_keys SET tier='free' WHERE api_key=?", (API_KEY,))  # 模拟 reconcile
    conn.commit()
    conn.close()
    assert _db_tier() == "free"
    resp = _set_tier(client, tier="starter", provider_sub_id="VD_RC_2")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tier": "starter"}
    assert _db_tier() == "starter"


# ══════════════════════════════════════════════════════════
# POST /internal/add_credit (Welcome Credit, v1.3)
# ══════════════════════════════════════════════════════════


def _add_credit(client, api_key=API_KEY, amount_usd=1.0, provider_sub_id="WC1",
                token=TOKEN, provider="wechat", credit_type="welcome_credit",
                currency="usd", amount_cny=None):
    """调 add_credit 便捷封装 (默认 USD 钱包场景, 可覆盖各字段)。

    2026-09-10 晚: currency 默认显式 'usd' —— 缺省按 provider 推导时
    provider='wechat' 会落到 CNY 钱包 (¥1=¥1), 本文件的历史断言都是美元口径,
    故这里显式指定; CNY 路径另见 test_add_credit_cny_wallet_*。
    """
    body = {
        "api_key": api_key,
        "amount_usd": amount_usd,
        "currency": currency,
        "provider": provider,
        "provider_sub_id": provider_sub_id,
        "credit_type": credit_type,
    }
    if amount_cny is not None:
        body["amount_cny"] = amount_cny
    return client.post(
        "/internal/add_credit",
        json=body,
        headers={"X-Internal-Token": token},
    )


def _add_credit_cny(client, amount_cny=36.0, provider_sub_id="WCCNY1",
                    provider="wechat", credit_type="", token=TOKEN):
    """CNY 钱包入账 (微信充值 ¥1=¥1)。"""
    return _add_credit(client, amount_usd=0.0, amount_cny=amount_cny,
                       currency="cny", provider_sub_id=provider_sub_id,
                       provider=provider, credit_type=credit_type, token=token)


def _db_credit_cny(api_key=API_KEY) -> float:
    """读当前 api_keys.credit_cny。"""
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT credit_cny FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return float(row[0] or 0.0)


def _db_credit(api_key=API_KEY) -> float:
    """读当前 api_keys.credit_usd。"""
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    row = conn.execute("SELECT credit_usd FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
    conn.close()
    return float(row[0] or 0.0)


def _db_credit_logs(api_key=API_KEY, credit_type=None) -> list:
    """读 credit_logs 行 (可选按 credit_type 过滤)。"""
    conn = sqlite3.connect(str(internal_api.DB_PATH))
    if credit_type is None:
        rows = conn.execute(
            "SELECT api_key, amount_usd, provider, provider_sub_id, credit_type FROM credit_logs "
            "WHERE api_key=? ORDER BY id",
            (api_key,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT api_key, amount_usd, provider, provider_sub_id, credit_type FROM credit_logs "
            "WHERE api_key=? AND credit_type=? ORDER BY id",
            (api_key, credit_type),
        ).fetchall()
    conn.close()
    return [tuple(r) for r in rows]


# ── token 校验 ──────────────────────────────────────────────


def test_add_credit_missing_token_401(client):
    resp = client.post("/internal/add_credit", json={"api_key": API_KEY, "amount_usd": 1.0, "provider_sub_id": "WC1"})
    assert resp.status_code == 401
    assert resp.json() == {"ok": False, "error": "unauthorized"}


def test_add_credit_wrong_token_401(client):
    resp = _add_credit(client, token="wrong-token")
    assert resp.status_code == 401
    assert resp.json() == {"ok": False, "error": "unauthorized"}


# ── 参数校验 ────────────────────────────────────────────────


def test_add_credit_missing_api_key_400(client):
    resp = _add_credit(client, api_key="")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "api_key required"}


def test_add_credit_invalid_amount_400(client):
    for bad in (0.0, -1.0):
        resp = _add_credit(client, amount_usd=bad)
        assert resp.status_code == 400
        assert resp.json() == {"ok": False, "error": "amount_usd must be > 0"}
    # 缺省 amount_usd=0.0 (模型默认) 同样拒绝 —— 缺省 provider=wechat → 币种推导为 cny,
    # 故报 amount_cny (2026-09-10 分币种后: 微信渠道入人民币钱包)
    resp = client.post(
        "/internal/add_credit",
        json={"api_key": API_KEY, "provider_sub_id": "WC1"},
        headers={"X-Internal-Token": TOKEN},
    )
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "amount_cny must be > 0"}
    # 显式 USD 时仍报 amount_usd
    resp = client.post(
        "/internal/add_credit",
        json={"api_key": API_KEY, "provider_sub_id": "WC1", "currency": "usd"},
        headers={"X-Internal-Token": TOKEN},
    )
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "amount_usd must be > 0"}


def test_add_credit_invalid_provider_400(client):
    resp = _add_credit(client, provider="lemon_squeezy")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "invalid provider"}
    # 错误路径无 DB 副作用
    assert _db_credit() == 0.0
    assert _db_credit_logs() == []


# ── P1-8: 金额上限 (0 < amount_usd <= 200, 纵深防御) ────────


def test_add_credit_amount_lower_boundary_ok(client):
    """金额下边界 0.01 可入账 (微信 welcome_credit 场景)。"""
    resp = _add_credit(client, amount_usd=0.01, provider_sub_id="WC_CAP_LO", credit_type="")
    assert resp.status_code == 200
    assert resp.json()["credit_added"] is True
    assert resp.json()["credit_usd"] == 0.01
    assert _db_credit() == 0.01


def test_add_credit_amount_max_boundary_ok(client):
    """金额上边界 200 (含端点) 可入账 (Creem topup 上限)。"""
    resp = _add_credit(client, amount_usd=200.0, provider_sub_id="WC_CAP_HI", credit_type="")
    assert resp.status_code == 200
    assert resp.json()["credit_added"] is True
    assert resp.json()["credit_usd"] == 200.0
    assert _db_credit() == 200.0


def test_add_credit_amount_over_max_400(client):
    """金额 200.01 超上限 → 400, 无 DB 副作用 (P0-1 分/元误判的最后防线)。"""
    resp = _add_credit(client, amount_usd=200.01, provider_sub_id="WC_CAP_OVER", credit_type="")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "amount_usd must be <= 200"}
    assert _db_credit() == 0.0
    assert _db_credit_logs() == []


def test_add_credit_amount_large_over_max_400(client):
    """金额 10000 (100 分误当 100 元场景) 超上限 → 400, 不加钱。"""
    resp = _add_credit(client, amount_usd=10000.0, provider_sub_id="WC_CAP_BIG", credit_type="")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "amount_usd must be <= 200"}
    assert _db_credit() == 0.0
    assert _db_credit_logs() == []


def test_add_credit_missing_provider_sub_id_400(client):
    resp = _add_credit(client, provider_sub_id="")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "provider_sub_id required"}


def test_add_credit_api_key_not_found_404(client):
    resp = _add_credit(client, api_key="vibedollar_no_such_key", provider_sub_id="WC404")
    assert resp.status_code == 404
    assert resp.json() == {"ok": False, "error": "api_key not found"}
    # 404 必须回滚: credit_logs 无残留, 余额不变
    assert _db_credit_logs(api_key="vibedollar_no_such_key") == []
    assert _db_credit() == 0.0


# ── 正常加钱 ────────────────────────────────────────────────


def test_add_credit_ok_updates_db(client):
    resp = _add_credit(client, provider_sub_id="WC1001")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["credit_added"] is True
    assert body["duplicate"] is False
    assert body["currency"] == "usd"
    assert body["credit_usd"] == 1.0 and body["credit"] == 1.0
    assert _db_credit() == 1.0

    logs = _db_credit_logs()
    assert len(logs) == 1
    api_key, amount_usd, provider, sub_id, credit_type = logs[0]
    assert api_key == API_KEY
    assert amount_usd == 1.0
    assert provider == "wechat"
    assert sub_id == "WC1001"
    assert credit_type == "welcome_credit"


def test_add_credit_multiple_accumulates(client):
    """不同支付单 → 每次累加 (非 welcome_credit 限次场景, credit_type='')。"""
    assert _add_credit(client, provider_sub_id="WC2001", credit_type="").json()["credit_usd"] == 1.0
    assert _add_credit(client, provider_sub_id="WC2002", credit_type="").json()["credit_usd"] == 2.0
    assert _db_credit() == 2.0
    assert len(_db_credit_logs()) == 2


# ── 幂等: 同 provider+provider_sub_id ───────────────────────


def test_add_credit_duplicate_provider_sub_id_idempotent(client):
    """同 provider_sub_id 重复回调 → 200 credit_added=false + duplicate/idempotent, 不加钱。"""
    r1 = _add_credit(client, provider_sub_id="WC3001", credit_type="welcome_credit")
    r2 = _add_credit(client, provider_sub_id="WC3001", credit_type="welcome_credit")
    assert r1.status_code == 200 and r1.json()["credit_added"] is True
    assert r2.status_code == 200 and r2.json()["credit_added"] is False
    assert r2.json()["credit_usd"] == 1.0  # 余额不变
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "idempotent"
    assert _db_credit() == 1.0
    assert len(_db_credit_logs()) == 1


# ── welcome_credit 每人一次限次 (策略 B) ─────────────────────


def test_add_credit_welcome_credit_once_per_user(client):
    """同一 api_key 第二次 welcome_credit (不同支付单) → 200 credit_added=false + already_used, 不加钱。"""
    r1 = _add_credit(client, provider_sub_id="WC4001", credit_type="welcome_credit")
    r2 = _add_credit(client, provider_sub_id="WC4002", credit_type="welcome_credit")  # 新支付单
    assert r1.status_code == 200 and r1.json()["credit_added"] is True
    assert r1.json()["credit_usd"] == 1.0
    assert r2.status_code == 200
    assert r2.json()["credit_added"] is False
    assert r2.json()["credit_usd"] == 1.0  # 余额不变
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "already_used"
    assert _db_credit() == 1.0
    # 限次命中不落新流水 (credit_logs 只记真正入账的 1 条)
    assert len(_db_credit_logs(credit_type="welcome_credit")) == 1


def test_add_credit_plain_topup_does_not_consume_welcome_quota(client):
    """welcome_credit 限次按 credit_type='welcome_credit' 判定: 普通加钱 (credit_type='') 不限次、不占名额。"""
    assert _add_credit(client, provider_sub_id="WC5001", credit_type="").json()["credit_added"] is True
    assert _add_credit(client, provider_sub_id="WC5002", credit_type="welcome_credit").json()["credit_added"] is True
    assert _db_credit() == 2.0


def test_add_credit_cross_provider_isolated(client):
    """同 provider_sub_id 分属 wechat/creem (credit_type='') → 互不影响 (渠道隔离), 各加一次。"""
    r1 = _add_credit(client, provider_sub_id="sub_wc_x", provider="wechat", credit_type="")
    r2 = _add_credit(client, provider_sub_id="sub_wc_x", provider="creem", credit_type="")
    assert r1.json()["credit_added"] is True
    assert r2.json()["credit_added"] is True
    assert _db_credit() == 2.0
    assert len(_db_credit_logs()) == 2


def test_add_credit_welcome_credit_limited_across_providers(client):
    """每人一次限次跨渠道生效: 微信已解锁 → Creem 再解锁 (不同支付单) → credit_added=false + already_used。"""
    r1 = _add_credit(client, provider_sub_id="WC6001", provider="wechat", credit_type="welcome_credit")
    r2 = _add_credit(client, provider_sub_id="WC6002", provider="creem", credit_type="welcome_credit")
    assert r1.json()["credit_added"] is True
    assert r1.json()["credit_usd"] == 1.0
    assert r2.status_code == 200
    assert r2.json()["credit_added"] is False
    assert r2.json()["credit_usd"] == 1.0
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "already_used"
    assert _db_credit() == 1.0
    assert len(_db_credit_logs(credit_type="welcome_credit")) == 1


def test_add_credit_default_credit_type_is_welcome_credit(client):
    """fail-safe: 请求体不传 credit_type → 服务端默认 welcome_credit (每人一次限次), 而非绕过限次。"""
    r1 = client.post(
        "/internal/add_credit",
        json={"api_key": API_KEY, "amount_usd": 1.0, "currency": "usd",
              "provider": "wechat", "provider_sub_id": "WC7001"},
        headers={"X-Internal-Token": TOKEN},
    )
    assert r1.status_code == 200 and r1.json()["credit_added"] is True
    assert r1.json()["credit_usd"] == 1.0
    # 第二单 (不同支付单, 仍不传 credit_type) → 默认 welcome_credit 限次命中, 不加钱
    r2 = client.post(
        "/internal/add_credit",
        json={"api_key": API_KEY, "amount_usd": 1.0, "currency": "usd",
              "provider": "wechat", "provider_sub_id": "WC7002"},
        headers={"X-Internal-Token": TOKEN},
    )
    assert r2.status_code == 200
    assert r2.json()["credit_added"] is False
    assert r2.json()["credit_usd"] == 1.0  # 余额不变
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "already_used"
    assert _db_credit() == 1.0
    assert len(_db_credit_logs(credit_type="welcome_credit")) == 1


# ── 2026-09-10 晚: 钱包分币种 (CNY 钱包 = 微信充值 ¥1=¥1) ──


def test_add_credit_cny_wallet_credits_cny_not_usd(client):
    """CNY 入账 → credit_cny 增; credit_usd 不动; 幂等键同样生效。"""
    resp = _add_credit_cny(client, amount_cny=36.0, provider_sub_id="WCCNY_1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["credit_added"] is True
    assert body["currency"] == "cny"
    assert body["credit_cny"] == 36.0 and body["credit"] == 36.0
    assert body["credit_usd"] == 0.0
    assert _db_credit_cny() == 36.0
    assert _db_credit() == 0.0          # 美元钱包未被污染
    again = _add_credit_cny(client, amount_cny=36.0, provider_sub_id="WCCNY_1")
    assert again.json()["credit_added"] is False
    assert again.json()["reason"] == "idempotent"
    assert _db_credit_cny() == 36.0


def test_add_credit_currency_derived_from_provider(client):
    """不传 currency 时: provider=wechat → cny 钱包; provider=creem → usd 钱包。"""
    r1 = _add_credit(client, amount_usd=0.0, amount_cny=10.0, currency="",
                     provider="wechat", provider_sub_id="WCDERIVE_1", credit_type="")
    assert r1.status_code == 200 and r1.json()["currency"] == "cny"
    assert _db_credit_cny() == 10.0
    r2 = _add_credit(client, amount_usd=5.0, currency="",
                     provider="creem", provider_sub_id="CRDERIVE_1", credit_type="")
    assert r2.status_code == 200 and r2.json()["currency"] == "usd"
    assert _db_credit() == 5.0
    assert _db_credit_cny() == 10.0     # 人民币钱包不受影响


def test_add_credit_cny_amount_limits(client):
    """人民币单次上限 ¥1000 (与微信充值一致); 超限/非法均 400 且无副作用。"""
    ok = _add_credit_cny(client, amount_cny=1000.0, provider_sub_id="WCCNY_MAX")
    assert ok.status_code == 200 and ok.json()["credit_cny"] == 1000.0
    over = _add_credit_cny(client, amount_cny=1000.01, provider_sub_id="WCCNY_OVER")
    assert over.status_code == 400
    assert over.json() == {"ok": False, "error": "amount_cny must be <= 1000"}
    bad = _add_credit_cny(client, amount_cny=-1.0, provider_sub_id="WCCNY_NEG")
    assert bad.status_code == 400
    assert bad.json() == {"ok": False, "error": "amount_cny must be > 0"}
    assert _db_credit_cny() == 1000.0   # 只有合法那笔入账


def test_add_credit_invalid_currency_400(client):
    resp = _add_credit(client, currency="eur")
    assert resp.status_code == 400
    assert resp.json() == {"ok": False, "error": "invalid currency"}


def test_add_credit_cny_welcome_credit_once_guard(client):
    """CNY 路径同样受 welcome_credit 每人一次保护。"""
    r1 = _add_credit_cny(client, amount_cny=1.0, provider_sub_id="WCCNY_WC1",
                         credit_type="welcome_credit")
    assert r1.json()["credit_added"] is True
    r2 = _add_credit_cny(client, amount_cny=1.0, provider_sub_id="WCCNY_WC2",
                         credit_type="welcome_credit")
    assert r2.json()["credit_added"] is False
    assert r2.json()["reason"] == "already_used"
    assert _db_credit_cny() == 1.0
