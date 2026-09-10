"""Creem 支付服务测试公共 fixtures。

所有测试零网络: Creem API 用 httpx.MockTransport, internal_api 用 FakeInternal,
本地 DB (creem_events.db / mcp_store.db) 用 tmp_path。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import sys
from pathlib import Path

import pytest

# 项目根 (creem_payment 包所在), 使 `import creem_payment` 可用
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from creem_payment.config import Settings  # noqa: E402
from creem_payment.events_store import EventsStore  # noqa: E402
from creem_payment.internal_client import SetTierResult  # noqa: E402
from creem_payment.subscriptions_store import SubscriptionsStore  # noqa: E402
from creem_payment.webhook_service import WebhookService  # noqa: E402

SECRET = "test-creem-webhook-secret"
API_KEY = "vibedollar_test0000000000"
SUB_ID = "sub_test_001"

# mcp_store.db 最小表结构 (与 mcp_server.py 建表一致, 测试内复制)
MCP_SCHEMA = """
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


def sign_body(secret: str, raw_body: bytes) -> str:
    """Creem 验签: HMAC-SHA256(secret, raw_body) hex (与 creem.verify_signature 同算法)。"""
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def build_payload(event_name: str, *, obj: dict | None = None, event_id: str | None = None) -> dict:
    """构造 Creem webhook 报文 dict。"""
    return {
        "id": event_id or f"evt_{event_name.replace('.', '_')}",
        "type": event_name,
        "data": {"object": obj if obj is not None else {}},
    }


def build_webhook(secret: str, event_name: str, *, obj: dict | None = None, event_id: str | None = None):
    """构造完整 webhook: 返回 (raw_body_bytes, headers) 含合法 creem-signature。"""
    payload = build_payload(event_name, obj=obj, event_id=event_id)
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = sign_body(secret, raw)
    return raw, {"creem-signature": sig}


@pytest.fixture
def settings(tmp_path) -> Settings:
    """指向临时 DB 的配置 (不含真实凭据)。"""
    return Settings(
        creem_api_key="creem_test_key",
        creem_webhook_secret=SECRET,
        variant_starter_id="variant_starter_test",
        variant_pro_id="variant_pro_test",
        variant_welcome_credit_id="variant_welcome_credit_test",
        success_url="https://vibedollar.net/upgrade-success",
        cancel_url="https://vibedollar.net/pricing",
        internal_base_url="http://internal.test",
        internal_token="test-internal-token",
        db_path=str(tmp_path / "creem_events.db"),
        mcp_store_db_path=str(tmp_path / "mcp_store.db"),
    )


@pytest.fixture
def events_store(settings) -> EventsStore:
    """临时 creem_events.db。"""
    return EventsStore(settings.db_path)


@pytest.fixture
def subs_store(settings) -> SubscriptionsStore:
    """临时 mcp_store.db, 预置一个 free 用户 + 一条 creem 订阅 (sub_test_001)。"""
    store = SubscriptionsStore(settings.mcp_store_db_path)
    conn = sqlite3.connect(settings.mcp_store_db_path)
    conn.executescript(MCP_SCHEMA)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        (API_KEY, "buyer@example.com", "2026-08-10T00:00:00", "active", "free"),
    )
    conn.execute(
        """INSERT INTO subscriptions
           (api_key, tier, status, provider, provider_sub_id,
            current_period_start, current_period_end, plan_price_usd, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (API_KEY, "pro", "active", "creem", SUB_ID,
         "2026-08-01T00:00:00", "2026-09-01T00:00:00", 79.0, "2026-08-01T00:00:00"),
    )
    conn.commit()
    conn.close()
    return store


class FakeInternal:
    """可编程的内部置 tier / 加额度客户端 (记录调用, 返回预设结果)。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = SetTierResult(ok=True, status_code=200, error="")

    async def set_tier(
        self, api_key: str, tier: str, provider_sub_id: str = "", provider: str = "creem"
    ) -> SetTierResult:
        self.calls.append(
            {
                "api_key": api_key,
                "tier": tier,
                "provider_sub_id": provider_sub_id,
                "provider": provider,
            }
        )
        return self.result

    async def add_credit(
        self,
        api_key: str,
        amount_usd: float,
        provider_sub_id: str = "",
        provider: str = "creem",
        credit_type: str = "welcome_credit",
    ) -> SetTierResult:
        self.calls.append(
            {
                "api_key": api_key,
                "amount_usd": amount_usd,
                "provider_sub_id": provider_sub_id,
                "provider": provider,
                "credit_type": credit_type,
            }
        )
        return self.result


@pytest.fixture
def fake_internal() -> FakeInternal:
    return FakeInternal()


@pytest.fixture
def webhook_ctx(fake_internal, subs_store, events_store):
    """WebhookService + 可断言上下文 (alerts / internal / subs / events)。"""
    alerts: list[tuple[str, dict]] = []

    def _alert(message: str, **ctx) -> None:
        alerts.append((message, ctx))

    service = WebhookService(
        fake_internal, subs_store, events_store, secret=SECRET, alert=_alert
    )
    service.alerts = alerts  # type: ignore[attr-defined] — 测试上下文附加
    return {
        "service": service,
        "internal": fake_internal,
        "subs": subs_store,
        "events": events_store,
        "alerts": alerts,
    }


@pytest.fixture
def app_client(monkeypatch, tmp_path):
    """App 级 TestClient: 通过 monkeypatch env 配置真实 lifespan; 返回后可用
    app.state 替换 webhook/checkout 依赖 (fake_internal / fake_creem)。
    """
    monkeypatch.setenv("CREEM_API_KEY", "creem_test_key")
    monkeypatch.setenv("CREEM_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("CREEM_VARIANT_STARTER_ID", "variant_starter_test")
    monkeypatch.setenv("CREEM_VARIANT_PRO_ID", "variant_pro_test")
    monkeypatch.setenv("CREEM_VARIANT_WELCOME_CREDIT_ID", "variant_welcome_credit_test")
    monkeypatch.setenv("CREEM_SUCCESS_URL", "https://vibedollar.net/upgrade-success")
    monkeypatch.setenv("CREEM_CANCEL_URL", "https://vibedollar.net/pricing")
    monkeypatch.setenv("VIBEDOLLAR_INTERNAL_BASE_URL", "http://internal.test")
    monkeypatch.setenv("VIBEDOLLAR_INTERNAL_TOKEN", "test-internal-token")
    monkeypatch.setenv("CREEM_DB_PATH", str(tmp_path / "creem_events.db"))
    monkeypatch.setenv("VIBEDOLLAR_DB_PATH", str(tmp_path / "mcp_store.db"))

    from fastapi.testclient import TestClient

    from creem_payment.app import app

    # follow_redirects=False: POST /creem/checkout 返回 JSON 无需跟随; GET 已下线 (405)
    with TestClient(app, follow_redirects=False) as client:
        yield client
