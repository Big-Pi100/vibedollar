"""Checkout 流程测试: CreemCheckoutClient (MockTransport) + CheckoutService + App 端点。

覆盖:
  - create_checkout 请求形状: URL / x-api-key header / variantId / successUrl / metadata / customer
  - plan → variant id 映射 + 非法 plan 拒绝
  - CheckoutService 入参校验 + successUrl 拼 plan 参数
  - GET /creem/checkout → 405 (P1-10: 已下线, api_key 禁入 URL; 仅 POST 传 body)
  - POST /creem/checkout → {ok, url}
  - 全流程: checkout → webhook → set_tier(provider='creem')
"""

from __future__ import annotations

import json

import httpx
import pytest

from creem_payment.checkout_service import CheckoutService
from creem_payment.creem import CreemCheckoutClient, CreemError
from creem_payment.tests.conftest import API_KEY, SECRET, build_webhook, sign_body

CREEM_URL = "https://checkout.creem.io/test-checkout-1"


def _mock_creem_client(captured: dict, *, status_code: int = 201, body: dict | None = None):
    """构造 MockTransport 的 CreemCheckoutClient, 捕获请求。

    默认响应按 sandbox 实测校准 (2026-08-12): 字段为 checkout_url 而非 url。
    """
    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            status_code, json=body or {"id": "checkout_test", "checkout_url": CREEM_URL}
        )

    client = CreemCheckoutClient(
        "creem_test_key",
        {
            "starter": "variant_starter_test",
            "pro": "variant_pro_test",
            "welcome_credit": "variant_welcome_credit_test",
        },
        api_base="https://api.creem.io",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    return client


# ── CreemCheckoutClient.create_checkout ─────────────────────


async def test_create_checkout_request_shape():
    """请求形状: POST /v1/checkouts + x-api-key + product_id + metadata + customer。

    字段名按 sandbox 实测校准 (2026-08-12): snake_case product_id / success_url,
    响应字段 checkout_url; Creem checkout 不支持 cancel_url 字段 (取消跳转由 Creem 默认处理)。
    """
    captured: dict = {}
    client = _mock_creem_client(captured)
    url = await client.create_checkout(
        API_KEY,
        "pro",
        "https://vibedollar.net/upgrade-success?plan=pro",
        cancel_url="https://vibedollar.net/pricing",
        email="buyer@example.com",
    )
    assert url == CREEM_URL
    assert captured["url"] == "https://api.creem.io/v1/checkouts"
    assert captured["headers"]["x-api-key"] == "creem_test_key"
    assert captured["headers"]["content-type"].startswith("application/json")
    assert captured["body"]["product_id"] == "variant_pro_test"
    assert captured["body"]["success_url"] == "https://vibedollar.net/upgrade-success?plan=pro"
    assert "cancel_url" not in captured["body"]  # 实测校准: Creem 400 拒绝该字段
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "pro"}
    assert captured["body"]["customer"] == {"email": "buyer@example.com"}


async def test_create_checkout_starter_variant_mapping():
    """starter plan → starter variant id。"""
    captured: dict = {}
    client = _mock_creem_client(captured)
    await client.create_checkout(API_KEY, "starter", "https://vibedollar.net/upgrade-success?plan=starter")
    assert captured["body"]["product_id"] == "variant_starter_test"
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "starter"}


async def test_create_checkout_invalid_plan_raises():
    client = _mock_creem_client({})
    with pytest.raises(ValueError):
        await client.create_checkout(API_KEY, "enterprise", "https://vibedollar.net/success")


async def test_create_checkout_missing_variant_raises():
    """plan 合法但 variant id 未配置 → ValueError。"""
    client = CreemCheckoutClient(
        "creem_test_key",
        {"starter": "variant_starter_test"},  # pro 未配置
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(201, json={}))),
    )
    with pytest.raises(ValueError):
        await client.create_checkout(API_KEY, "pro", "https://vibedollar.net/success")


async def test_create_checkout_creem_error_raises():
    """Creem 4xx → CreemError (含状态码)。"""
    captured: dict = {}
    client = _mock_creem_client(captured, status_code=422, body={"error": "invalid variant"})
    with pytest.raises(CreemError) as exc:
        await client.create_checkout(API_KEY, "pro", "https://vibedollar.net/success")
    assert exc.value.status_code == 422


async def test_create_checkout_response_missing_checkout_url_raises():
    captured: dict = {}
    client = _mock_creem_client(captured, body={"id": "checkout_test"})  # 无 checkout_url
    with pytest.raises(CreemError):
        await client.create_checkout(API_KEY, "pro", "https://vibedollar.net/success")


async def test_create_checkout_welcome_credit_variant_mapping():
    """welcome_credit plan → welcome_credit onetime variant id (T02)。"""
    captured: dict = {}
    client = _mock_creem_client(captured)
    await client.create_checkout(
        API_KEY, "welcome_credit", "https://vibedollar.net/upgrade-success?plan=welcome_credit"
    )
    assert captured["body"]["product_id"] == "variant_welcome_credit_test"
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "welcome_credit"}


# ── CheckoutService ─────────────────────────────────────────


def _service(captured: dict) -> CheckoutService:
    return CheckoutService(
        _mock_creem_client(captured),
        success_url="https://vibedollar.net/upgrade-success",
        cancel_url="https://vibedollar.net/pricing",
    )


async def test_checkout_service_ok():
    captured: dict = {}
    svc = _service(captured)
    result = await svc.create_checkout("pro", API_KEY)
    assert result == {"ok": True, "url": CREEM_URL}
    # success_url 自动拼 plan 参数
    assert captured["body"]["success_url"] == "https://vibedollar.net/upgrade-success?plan=pro"


async def test_checkout_service_invalid_plan():
    svc = _service({})
    result = await svc.create_checkout("enterprise", API_KEY)
    assert result == {"ok": False, "error": "invalid plan"}


async def test_checkout_service_invalid_api_key():
    svc = _service({})
    assert await svc.create_checkout("pro", "") == {"ok": False, "error": "api_key required"}
    assert await svc.create_checkout("pro", "hacker_key") == {"ok": False, "error": "invalid api_key"}


async def test_checkout_service_welcome_credit_ok():
    """welcome_credit checkout 创建成功 (白名单已扩展, T02)。"""
    captured: dict = {}
    svc = _service(captured)
    result = await svc.create_checkout("welcome_credit", API_KEY)
    assert result == {"ok": True, "url": CREEM_URL}
    # success_url 自动拼 plan 参数
    assert captured["body"]["success_url"] == "https://vibedollar.net/upgrade-success?plan=welcome_credit"
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "welcome_credit"}


async def test_checkout_service_creem_error_maps_to_ok_false():
    """Creem 4xx/5xx → CheckoutService 返回 {ok: False}, 不抛异常。"""
    captured: dict = {}
    svc = _service(captured)
    svc._creem = _mock_creem_client(captured, status_code=500, body={"error": "boom"})
    result = await svc.create_checkout("pro", API_KEY)
    assert result["ok"] is False
    assert "creem checkout failed" in result["error"]


# ── App 端点 ────────────────────────────────────────────────


def _install_fake_creem(app_client, captured: dict):
    """把 app.state.checkout 的 creem client 换成 MockTransport 版。"""
    app_client.app.state.checkout._creem = _mock_creem_client(captured)


def _install_fake_internal(app_client, fake):
    """把 app.state.webhook 的 internal client 换成 FakeInternal。"""
    app_client.app.state.webhook._internal = fake


def test_app_get_checkout_405(app_client):
    """P1-10: GET /creem/checkout 已下线 → 405, 不创建 checkout (api_key 禁入 URL)。

    原 v1 落地页直链 (?plan=&api_key=) 会把凭据放进 URL (隧道/访问日志/
    浏览器历史泄漏, 生产已 7 条完整 key), 前端/文档一律改 POST。
    """
    captured: dict = {}
    _install_fake_creem(app_client, captured)
    resp = app_client.get(f"/creem/checkout?plan=pro&api_key={API_KEY}")
    assert resp.status_code == 405
    assert "location" not in resp.headers  # 无 302 跳转
    # 未触发 Creem checkout 创建 (fake client 未被调用)
    assert captured == {}


def test_app_get_checkout_invalid_plan_405(app_client):
    """GET 参数校验已由方法门禁拦截: 非法 plan 的 GET 同样 405 (不是 400)。"""
    _install_fake_creem(app_client, {})
    resp = app_client.get(f"/creem/checkout?plan=enterprise&api_key={API_KEY}")
    assert resp.status_code == 405


def test_app_post_checkout_ok(app_client):
    captured: dict = {}
    _install_fake_creem(app_client, captured)
    resp = app_client.post("/creem/checkout", json={"plan": "starter", "api_key": API_KEY, "email": "buyer@example.com"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "url": CREEM_URL}
    assert captured["body"]["metadata"]["plan"] == "starter"


def test_app_post_checkout_welcome_credit_ok(app_client):
    """App 端点: welcome_credit checkout 创建 (T02)。"""
    captured: dict = {}
    _install_fake_creem(app_client, captured)
    resp = app_client.post("/creem/checkout", json={"plan": "welcome_credit", "api_key": API_KEY})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "url": CREEM_URL}
    assert captured["body"]["product_id"] == "variant_welcome_credit_test"
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "welcome_credit"}


def test_app_webhook_valid_signature_200(app_client, monkeypatch):
    """App 级: 合法签名 → 200; 替换 internal 为 fake → 断言 provider='creem'。"""
    from creem_payment.tests.conftest import FakeInternal

    fake = FakeInternal()
    _install_fake_internal(app_client, fake)

    payload = {
        "id": "evt_app_1",
        "type": "subscription.paid",
        "data": {
            "object": {
                "id": "sub_app_1",
                "status": "active",
                "metadata": {"api_key": API_KEY, "plan": "pro"},
            }
        },
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    resp = app_client.post(
        "/creem/webhook",
        content=raw,
        headers={"creem-signature": sign_body(SECRET, raw)},
    )
    assert resp.status_code == 200
    assert resp.json()["summary"] == "tier_set"
    assert fake.calls[0]["provider"] == "creem"
    assert fake.calls[0]["provider_sub_id"] == "sub_app_1"


def test_app_healthz(app_client):
    resp = app_client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
