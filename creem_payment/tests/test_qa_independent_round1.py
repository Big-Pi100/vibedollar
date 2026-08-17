"""QA 独立补充测试 (严过关, Round 1) — 关键路径验证。

不覆盖工程师自带用例, 独立补充:
  1. 验签攻击: raw body 验签关键验证 (重序列化不通过) / 部分篡改 / 空值 /
     header key 大小写 / 错误 secret / 签名空白容忍
  2. 事件映射补充: invalid_plan / missing_sub_id / internal 5xx → 500 可重试 /
     未知事件记录后同 event_id 重发 → duplicate (不重试)
  3. 幂等端到端: checkout.completed + subscription.active 双事件同 subscription
     → 真实 internal_api 幂等, subscriptions 仅一条
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from creem_payment.events_store import EventsStore
from creem_payment.internal_client import InternalSetTierClient, SetTierResult
from creem_payment.subscriptions_store import SubscriptionsStore
from creem_payment.tests.conftest import (
    API_KEY,
    FakeInternal,
    MCP_SCHEMA,
    SECRET,
    SUB_ID,
    build_webhook,
    sign_body,
)
from creem_payment.webhook_service import WebhookService


def _install_fake_internal(app_client) -> FakeInternal:
    """替换 app webhook 的 internal 为 FakeInternal (验签通过后返回 ok, 不触网)。"""
    fake = FakeInternal()
    app_client.app.state.webhook._internal = fake
    return fake

# 标准 subscription 对象 (与工程师用例同构)
SUB_OBJ = {
    "id": SUB_ID,
    "status": "active",
    "metadata": {"api_key": API_KEY, "plan": "pro"},
    "current_period_start": "2026-08-01T00:00:00Z",
    "current_period_end": "2026-09-01T00:00:00Z",
}


# ── 1. 验签攻击 ─────────────────────────────────────────────

def _paid_payload() -> dict:
    return {
        "id": "evt_raw_1",
        "type": "subscription.paid",
        "data": {"object": dict(SUB_OBJ, id="sub_raw_1")},
    }


def test_sign_raw_body_not_reserialized(app_client):
    """核心: 验签基于原始字节, 而非 JSON 重序列化。

    同一 payload 的 compact / pretty 两种序列化字节不同 → 签名不同;
    若实现是"解析 JSON 后重序列化验签", 则 cross-sig 会错误放行, 本测试抓住该反模式。
    """
    payload = _paid_payload()
    compact = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    pretty = json.dumps(payload, indent=2).encode("utf-8")
    assert compact != pretty

    sig_compact = sign_body(SECRET, compact)
    sig_pretty = sign_body(SECRET, pretty)

    _install_fake_internal(app_client)  # 验签通过后 internal 返回 ok, 不触网

    # 发送字节与签名严格匹配 → 200 (服务端不强制 compact)
    r1 = app_client.post("/creem/webhook", content=compact, headers={"creem-signature": sig_compact})
    assert r1.status_code == 200, f"compact body + compact sig 应通过, got {r1.status_code}"
    r2 = app_client.post("/creem/webhook", content=pretty, headers={"creem-signature": sig_pretty})
    assert r2.status_code == 200, f"pretty body + pretty sig 应通过, got {r2.status_code}"

    # 交叉: 字节不匹配 → 401 (证明按原始字节验签)
    r3 = app_client.post("/creem/webhook", content=compact, headers={"creem-signature": sig_pretty})
    assert r3.status_code == 401, "compact body + pretty sig 必须拒绝 (重序列化反模式)"
    r4 = app_client.post("/creem/webhook", content=pretty, headers={"creem-signature": sig_compact})
    assert r4.status_code == 401, "pretty body + compact sig 必须拒绝"


def test_sign_tampered_signature_one_char_rejected(app_client):
    """部分篡改签名 (仅改 1 字符) → 401。"""
    _install_fake_internal(app_client)
    raw = json.dumps(_paid_payload(), separators=(",", ":")).encode("utf-8")
    sig = sign_body(SECRET, raw)
    tampered = ("0" if sig[0] != "0" else "1") + sig[1:]
    assert tampered != sig
    resp = app_client.post("/creem/webhook", content=raw, headers={"creem-signature": tampered})
    assert resp.status_code == 401


def test_sign_empty_signature_value_rejected(app_client):
    """header 存在但值为空 → 401 (缺有效签名按失败处理)。"""
    _install_fake_internal(app_client)
    raw = json.dumps(_paid_payload(), separators=(",", ":")).encode("utf-8")
    resp = app_client.post(
        "/creem/webhook", content=raw, headers={"creem-signature": "   "}
    )
    assert resp.status_code == 401


def test_sign_header_key_case_insensitive(app_client):
    """header key 混合大小写 (Creem-Signature) → 服务端提取容忍 → 200。"""
    _install_fake_internal(app_client)
    raw = json.dumps(_paid_payload(), separators=(",", ":")).encode("utf-8")
    sig = sign_body(SECRET, raw)
    resp = app_client.post(
        "/creem/webhook", content=raw, headers={"Creem-Signature": sig}
    )
    assert resp.status_code == 200


def test_sign_wrong_secret_rejected(app_client):
    """用错误 secret 构造的签名 → 401。"""
    _install_fake_internal(app_client)
    raw = json.dumps(_paid_payload(), separators=(",", ":")).encode("utf-8")
    wrong_sig = sign_body("wrong-secret", raw)
    resp = app_client.post("/creem/webhook", content=raw, headers={"creem-signature": wrong_sig})
    assert resp.status_code == 401


def test_sign_whitespace_padded_accepted(app_client):
    """签名带前后空白 → .strip() 容忍 → 200 (代理/网关可能改写 header)。"""
    _install_fake_internal(app_client)
    raw = json.dumps(_paid_payload(), separators=(",", ":")).encode("utf-8")
    sig = sign_body(SECRET, raw)
    resp = app_client.post(
        "/creem/webhook", content=raw, headers={"creem-signature": f"  {sig}  "}
    )
    assert resp.status_code == 200


# ── 2. 事件映射补充 ─────────────────────────────────────────

async def test_invalid_plan_no_tier(webhook_ctx):
    """metadata.plan 不在 {starter, pro} → invalid_plan, 不置 tier, 回 200。"""
    obj = dict(SUB_OBJ)
    obj["metadata"] = {"api_key": API_KEY, "plan": "enterprise"}
    raw, headers = build_webhook(SECRET, "subscription.active", obj=obj, event_id="evt_badplan_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "invalid_plan"
    assert webhook_ctx["internal"].calls == []
    assert any("metadata plan 非法" in msg for msg, _ in webhook_ctx["alerts"])


async def test_missing_sub_id_no_tier(webhook_ctx):
    """订阅事件无 id → missing_sub_id, 不置 tier, 回 200 (防幽灵 tier)。"""
    obj = dict(SUB_OBJ)
    obj["id"] = ""
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=obj, event_id="evt_nosub_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "missing_sub_id"
    assert webhook_ctx["internal"].calls == []
    assert any("缺少 subscription id" in msg for msg, _ in webhook_ctx["alerts"])


async def test_internal_5xx_returns_500_retryable(webhook_ctx):
    """internal 5xx (500) → 500 + pending, 让 Creem 重试 (现有仅覆盖网络 0)。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=500, error="internal boom")
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_5xx_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert "retryable" in resp["error"]
    rec = webhook_ctx["events"].get("evt_5xx_1")
    assert rec is not None and rec["summary"] == "pending"


async def test_internal_502_returns_500_retryable(webhook_ctx):
    """internal 502 (网关错误) → 500 + pending, 可重试。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=502, error="bad gateway")
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_502_1")
    status, _ = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert webhook_ctx["events"].get("evt_502_1")["summary"] == "pending"


async def test_unknown_event_duplicate_no_retry(webhook_ctx):
    """未知事件: 首次记录 unhandled 回 200; 同 event_id 重发 → duplicate, 不触发 internal。"""
    raw, headers = build_webhook(SECRET, "payment.failed", obj={"id": "x"}, event_id="evt_unk_dup_1")
    s1, r1 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s1 == 200 and r1["summary"] == "unhandled"

    s2, r2 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s2 == 200
    assert r2["duplicate"] is True
    assert webhook_ctx["internal"].calls == []


# ── 3. 幂等端到端: 真实 internal_api ─────────────────────────

async def test_dual_event_single_subscription_row_e2e(settings, monkeypatch):
    """checkout.completed + subscription.active 双事件同 subscription:
    真实 internal_api → subscriptions 仅一条 (provider='creem'), api_keys.tier 置对。"""
    import internal_api as internal_api_mod

    monkeypatch.setattr(internal_api_mod, "INTERNAL_TOKEN", "test-internal-token")
    monkeypatch.setattr(internal_api_mod, "DB_PATH", Path(settings.mcp_store_db_path))

    # 建表 + 预置 free 用户
    subs_store = SubscriptionsStore(settings.mcp_store_db_path)
    conn = sqlite3.connect(settings.mcp_store_db_path)
    conn.executescript(MCP_SCHEMA)
    conn.execute(
        "INSERT INTO api_keys (api_key, email, created_at, status, tier) VALUES (?,?,?,?,?)",
        (API_KEY, "buyer@example.com", "2026-08-10T00:00:00", "active", "free"),
    )
    conn.commit()
    conn.close()

    # 真实 internal client (ASGITransport → internal_api.app)
    transport = httpx.ASGITransport(app=internal_api_mod.app)
    http = httpx.AsyncClient(transport=transport, base_url="http://internal.test")
    real_internal = InternalSetTierClient(
        "http://internal.test", "test-internal-token", http_client=http
    )

    events = EventsStore(settings.db_path)
    service = WebhookService(real_internal, subs_store, events, secret=SECRET)

    # 双事件: checkout.completed (sub id 在 object.subscription.id) + subscription.active
    raw1, h1 = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_e2e_1",
            "status": "completed",
            "subscription": {"id": SUB_ID},
            "metadata": {"api_key": API_KEY, "plan": "starter"},
        },
        event_id="evt_e2e_cc",
    )
    raw2, h2 = build_webhook(SECRET, "subscription.active", obj=SUB_OBJ, event_id="evt_e2e_act")

    s1, r1 = await service.handle_event(raw1, h1)
    s2, r2 = await service.handle_event(raw2, h2)
    assert s1 == 200 and r1["summary"] == "tier_set"
    assert s2 == 200 and r2["summary"] == "tier_set"

    # internal_api 幂等: subscriptions 仅一条 creem 订阅
    conn = sqlite3.connect(settings.mcp_store_db_path)
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE provider='creem' AND provider_sub_id=?",
        (SUB_ID,),
    ).fetchone()[0]
    tier = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (API_KEY,)).fetchone()[0]
    rows = conn.execute(
        "SELECT tier, status FROM subscriptions WHERE provider='creem' AND provider_sub_id=?",
        (SUB_ID,),
    ).fetchall()
    conn.close()

    assert count == 1, f"双事件应只产生一条 creem 订阅, got {count}"
    assert tier == "pro"  # 后到事件 (active, pro) 覆盖为最终值
    assert rows[0][0] == "pro"
    assert rows[0][1] == "active"
