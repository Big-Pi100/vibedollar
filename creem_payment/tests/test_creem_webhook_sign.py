"""HMAC 验签向量测试 (架构 §4.1 ②)。

覆盖: 正确签名通过 / 错误 secret 拒绝 / 篡改 body 拒绝 / 空 header 拒绝 /
空 secret 拒绝 / header 大小写容忍 / 端点级 401。
验签格式: HMAC-SHA256(secret, raw_body), 无时间戳拼接 (与 LS 的 t,v1 不同)。
"""

from __future__ import annotations

import json

import pytest

from creem_payment.creem import verify_signature
from creem_payment.tests.conftest import SECRET, build_webhook, sign_body

# 固定的已知向量 (secret + raw body → 期望 hex), 防算法回归
KNOWN_SECRET = "known-secret"
KNOWN_BODY = b'{"id":"evt_1","type":"checkout.completed"}'


def _expected_hex() -> str:
    import hashlib
    import hmac

    return hmac.new(KNOWN_SECRET.encode("utf-8"), KNOWN_BODY, hashlib.sha256).hexdigest()


# ── verify_signature 函数级 ─────────────────────────────────


def test_verify_correct_signature():
    sig = sign_body(SECRET, b"hello")
    assert verify_signature(b"hello", sig, SECRET) is True


def test_verify_wrong_secret_rejected():
    sig = sign_body(SECRET, b"hello")
    assert verify_signature(b"hello", sig, "other-secret") is False


def test_verify_tampered_body_rejected():
    sig = sign_body(SECRET, b'{"id":"evt_1","type":"checkout.completed"}')
    tampered = b'{"id":"evt_1","type":"checkout.completed","extra":1}'
    assert verify_signature(tampered, sig, SECRET) is False


def test_verify_empty_header_rejected():
    assert verify_signature(b"hello", "", SECRET) is False


def test_verify_missing_header_none_rejected():
    assert verify_signature(b"hello", None, SECRET) is False  # type: ignore[arg-type]


def test_verify_empty_secret_rejected():
    sig = sign_body(SECRET, b"hello")
    assert verify_signature(b"hello", sig, "") is False


def test_verify_uppercase_header_accepted():
    """header 大小写容忍: 服务端 .lower() 后比较 (Creem 可能发大写 hex)。"""
    sig = sign_body(SECRET, b"hello")
    assert verify_signature(b"hello", sig.upper(), SECRET) is True


def test_known_vector_hex_matches():
    """已知向量: secret=known-secret, body 固定 → hex 恒定 (算法回归锁)。"""
    sig = sign_body(KNOWN_SECRET, KNOWN_BODY)
    assert sig == _expected_hex()
    assert len(sig) == 64  # SHA-256 hex = 64 字符


# ── WebhookService.handle_event 验签路径 ────────────────────


async def test_handle_event_bad_signature_401(webhook_ctx):
    raw, _ = build_webhook(SECRET, "subscription.paid", obj={"id": "sub_1"})
    bad_headers = {"creem-signature": "0" * 64}
    status, resp = await webhook_ctx["service"].handle_event(raw, bad_headers)
    assert status == 401
    assert resp == {"ok": False, "error": "invalid signature"}
    # 验签失败: events.db 不落
    assert webhook_ctx["events"].count() == 0
    # 告警关键词
    assert any("验签失败" in msg for msg, _ in webhook_ctx["alerts"])


async def test_handle_event_missing_signature_401(webhook_ctx):
    raw, _ = build_webhook(SECRET, "subscription.paid", obj={"id": "sub_1"})
    status, resp = await webhook_ctx["service"].handle_event(raw, {})
    assert status == 401


async def test_handle_event_valid_signature_200(webhook_ctx):
    raw, headers = build_webhook(
        SECRET,
        "subscription.paid",
        obj={
            "id": "sub_1",
            "status": "active",
            "metadata": {"api_key": "vibedollar_abc123456789", "plan": "pro"},
        },
        event_id="evt_paid_1",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["ok"] is True
    assert resp["summary"] == "tier_set"


async def test_handle_event_invalid_json_400(webhook_ctx):
    status, resp = await webhook_ctx["service"].handle_event(
        b"{not-json", {"creem-signature": sign_body(SECRET, b"{not-json")}
    )
    assert status == 400
    assert resp == {"ok": False, "error": "invalid json"}


# ── 端点级: POST /creem/webhook (验签失败 → 401) ────────────


def test_app_webhook_bad_signature_401(app_client):
    payload = json.dumps({"id": "evt_1", "type": "subscription.paid"}).encode("utf-8")
    resp = app_client.post(
        "/creem/webhook",
        content=payload,
        headers={"creem-signature": "0" * 64},
    )
    assert resp.status_code == 401
    assert resp.json() == {"ok": False, "error": "invalid signature"}


def test_app_webhook_missing_signature_401(app_client):
    resp = app_client.post(
        "/creem/webhook",
        content=b'{"id":"evt_1","type":"subscription.paid"}',
    )
    assert resp.status_code == 401
