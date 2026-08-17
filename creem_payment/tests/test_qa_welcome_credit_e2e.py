"""QA 独立补充测试 (严过关, Round 1) — Creem 渠道 welcome_credit 资金安全端到端。

工程师覆盖 (test_creem_event_handlers.py) 使用 FakeInternal, 且双事件幂等仅验证
starter/pro 置 tier; 本文件独立补充 **真实 internal_api** 端到端:

  1. T02 回归点: checkout.completed + subscription.active 同 sub_id (welcome_credit)
     → 真实 credit_logs 只入账一次, 第二次 reason=idempotent (绝不误报 already_used,
     不触发"重复购买退款"告警)
  2. add_credit 5xx → 500 + pending 可重试 (welcome_credit 路径显式覆盖)

零网络: internal 用 httpx.ASGITransport → 真实 internal_api.app (同库 SQLite)。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest

import internal_api  # noqa: E402

from creem_payment.events_store import EventsStore  # noqa: E402
from creem_payment.internal_client import InternalSetTierClient, SetTierResult  # noqa: E402
from creem_payment.subscriptions_store import SubscriptionsStore  # noqa: E402
from creem_payment.tests.conftest import (  # noqa: E402
    API_KEY,
    MCP_SCHEMA,
    SECRET,
    build_webhook,
)
from creem_payment.webhook_service import WebhookService  # noqa: E402

WC_SUB_ID = "sub_wc_e2e_001"


async def test_real_internal_e2e_creem_dual_event_welcome_credit(settings, monkeypatch):
    """T02 回归点端到端: checkout.completed + subscription.active 同 sub_id (welcome_credit)
    → 真实 internal_api 只入账一次, 第二次 reason=idempotent (非 already_used), 无退款告警。"""
    monkeypatch.setattr(internal_api, "INTERNAL_TOKEN", "test-internal-token")
    monkeypatch.setattr(internal_api, "DB_PATH", Path(settings.mcp_store_db_path))

    subs_store = SubscriptionsStore(settings.mcp_store_db_path)
    conn = sqlite3.connect(settings.mcp_store_db_path)
    conn.executescript(MCP_SCHEMA)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        (API_KEY, "buyer@example.com", "2026-08-10T00:00:00", "active", "free"),
    )
    conn.commit()
    conn.close()

    # 真实 internal client (ASGITransport → internal_api.app, 同库)
    transport = httpx.ASGITransport(app=internal_api.app)
    http = httpx.AsyncClient(transport=transport, base_url="http://internal.test")
    real_internal = InternalSetTierClient(
        "http://internal.test", "test-internal-token", http_client=http
    )

    alerts: list[tuple[str, dict]] = []

    def _alert(message: str, **ctx) -> None:
        alerts.append((message, ctx))

    events = EventsStore(settings.db_path)
    service = WebhookService(real_internal, subs_store, events, secret=SECRET, alert=_alert)

    # 事件 1: checkout.completed (sub id 在 object.subscription.id)
    raw1, h1 = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_wc_e2e_1",
            "status": "completed",
            "subscription": {"id": WC_SUB_ID},
            "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
        },
        event_id="evt_wc_e2e_cc",
    )
    # 事件 2: subscription.active (同 sub id, onetime 若触发订阅事件)
    raw2, h2 = build_webhook(
        SECRET,
        "subscription.active",
        obj={
            "id": WC_SUB_ID,
            "status": "active",
            "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
        },
        event_id="evt_wc_e2e_act",
    )

    s1, r1 = await service.handle_event(raw1, h1)
    s2, r2 = await service.handle_event(raw2, h2)
    assert s1 == 200 and r1["summary"] == "credit_added"
    assert s2 == 200 and r2["summary"] == "credit_duplicate"

    # 关键断言: 双事件只入账一次; 第二次是幂等命中, 绝不触发"重复购买退款"告警
    assert not any("退款" in msg for msg, _ in alerts), f"不应告警退款, got {alerts}"
    conn = sqlite3.connect(settings.mcp_store_db_path)
    count = conn.execute(
        "SELECT COUNT(*) FROM credit_logs WHERE provider='creem' AND provider_sub_id=?",
        (WC_SUB_ID,),
    ).fetchone()[0]
    balance = float(
        conn.execute("SELECT credit_usd FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()[0]
        or 0.0
    )
    conn.close()
    assert count == 1, f"双事件应只 1 条 credit_logs, got {count}"
    assert balance == 1.0, f"余额应为 1.0, got {balance}"


async def test_creem_welcome_credit_add_credit_5xx_retryable(webhook_ctx):
    """welcome_credit add_credit 5xx → 500 + pending 可重试 (显式覆盖 welcome_credit 5xx 路径)。"""
    wc_obj = {
        "id": "sub_wc_5xx_1",
        "status": "active",
        "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
    }
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=500, error="internal boom")
    raw, headers = build_webhook(SECRET, "subscription.active", obj=wc_obj, event_id="evt_wc_5xx_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert "retryable" in resp["error"]
    rec = webhook_ctx["events"].get("evt_wc_5xx_1")
    assert rec is not None and rec["summary"] == "pending"


async def test_creem_welcome_credit_add_credit_502_retryable(webhook_ctx):
    """welcome_credit add_credit 502 (网关错误) → 500 + pending 可重试。"""
    wc_obj = {
        "id": "sub_wc_502_1",
        "status": "active",
        "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
    }
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=502, error="bad gateway")
    raw, headers = build_webhook(SECRET, "subscription.active", obj=wc_obj, event_id="evt_wc_502_1")
    status, _ = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    rec = webhook_ctx["events"].get("evt_wc_502_1")
    assert rec is not None and rec["summary"] == "pending"
