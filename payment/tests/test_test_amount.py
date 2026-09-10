"""内部测试金额覆盖参数测试 (快速模式新增功能)。

覆盖 (需求拍板):
  1. 无 token 传 amount_cents → 403 (防生产用户 1 分钱买 starter)
  2. 错误 token 传 amount_cents → 403
  3. 正确 token + amount_cents=1 → 下单成功, 微信 API 收到 total=1 (MockTransport 断言)
  4. 不带 amount_cents → 原 tier 定价 13680 (生产路径回归, 零变化)
  5. amount_cents=0 / 负数 / 超上限 → 422 (Pydantic gt=0 / le 校验)
  6. PAY_TEST_TOKEN 未配置 (默认空) → 功能禁用, 即使带 token 也 403
  7. HTTP 层: Header X-Test-Token / 请求体 test_token 两种携带方式均生效
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import FakeInternal
from order_service import PaymentService
from wechat_pay import NativeOrderResp, WechatPayClient

CODE_URL = "weixin://wxpay/bizpayurl?pr=TEST123"
API_KEY = "vibedollar_test0000000000"
VALID_TOKEN = "test-pay-token"


@pytest.fixture
def service(store, wechat, settings, monkeypatch):
    """启用 PAY_TEST_TOKEN 的 service; 微信下单 monkeypatch 为假实现 (记录金额)。"""
    settings.pay_test_token = VALID_TOKEN
    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)
    svc._fake_internal = fake_internal

    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="prepay_test", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc._created = created
    return svc


# ── 1/2. 无 token / 错误 token → 403 ───────────────────────


async def test_amount_without_token_403(service):
    """请求带 amount_cents 但无 token → 403, 不产生微信下单。"""
    status, resp = await service.create_payment(
        API_KEY, "buyer@example.com", "starter", amount_cents=1
    )
    assert status == 403
    assert resp == {"ok": False, "error": "test amount requires valid test token"}
    assert service._created == []  # 未触达微信


async def test_amount_with_wrong_token_403(service):
    """错误 token + amount_cents → 403。"""
    status, resp = await service.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token="wrong-token",
    )
    assert status == 403
    assert "test amount requires valid test token" in resp["error"]
    assert service._created == []


async def test_amount_with_empty_string_token_403(service):
    """空字符串 token 视同无 token → 403 (需求: 无 token 或 token 错误均拒绝)。"""
    status, resp = await service.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token="",
    )
    assert status == 403
    assert "test amount requires valid test token" in resp["error"]


# ── 3. 正确 token + amount_cents → 微信收到 total=1 ─────────


async def test_valid_token_amount_override_wechat_total(store, settings, rsa_keypair):
    """正确 token + amount_cents=1 → 微信 API 收到 total=1, 订单落库 1 分。"""
    settings.pay_test_token = VALID_TOKEN
    captured: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"prepay_id": "prepay_test", "code_url": CODE_URL})

    wechat = WechatPayClient(
        mch_id=settings.mch_id, app_id=settings.app_id, api_v3_key=settings.api_v3_key,
        api_client_cert_path=settings.api_client_cert_path,
        cert_serial_no=settings.cert_serial_no, pub_key_path=settings.pub_key_path,
        pub_key_id=settings.pub_key_id, notify_url=settings.notify_url,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token=VALID_TOKEN,
    )
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 1
    assert captured["body"]["amount"]["total"] == 1  # 微信统一下单收到 total=1
    order = store.get(resp["out_trade_no"])
    assert order is not None and order.amount_cents == 1  # 测试订单正常落库


# ── 4. 不带 amount_cents → 原价 (生产路径回归) ──────────────


async def test_no_amount_uses_tier_price(service):
    """不带 amount_cents → 原 tier 定价 13680 (生产路径零变化)。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 13680
    assert service._created == [13680]


async def test_no_amount_ignores_stray_test_token(service):
    """生产路径携带多余 test_token 字段 (无 amount_cents) → 不受影响, 原价下单。"""
    status, resp = await service.create_payment(
        API_KEY, "buyer@example.com", "starter", test_token="whatever"
    )
    assert status == 200
    assert resp["amount_cents"] == 13680


# ── 5. amount_cents 非法值 → 422 (Pydantic) ────────────────


def test_http_amount_zero_or_negative_422():
    """amount_cents=0 / 负数 → 422 (Pydantic gt=0)。"""
    from app import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        for bad in (0, -1, -5):
            r = client.post(
                "/api/pay/native",
                json={"api_key": API_KEY, "tier": "starter", "amount_cents": bad},
            )
            assert r.status_code == 422, f"amount_cents={bad} 应 422, 实际 {r.status_code}"


def test_http_amount_over_max_422():
    """amount_cents 超上限 (1000001 分 = ¥10000.01) → 422 (Pydantic le 防误传巨款)。"""
    from app import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1_000_001},
        )
        assert r.status_code == 422


# ── 6. 功能禁用态: PAY_TEST_TOKEN 为空 → 即使带 token 也 403 ─


async def test_disabled_when_pay_test_token_empty(store, wechat, settings):
    """PAY_TEST_TOKEN 默认空 → 功能禁用: 带任意 token + amount_cents 也 403。"""
    settings.pay_test_token = ""  # 默认即空
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token=VALID_TOKEN,
    )
    assert status == 403
    assert "test amount requires valid test token" in resp["error"]


def test_settings_from_env_reads_pay_test_token(tmp_path):
    """config.from_env: PAY_TEST_TOKEN 可选读取; 缺失时默认为空 (功能禁用)。"""
    from config import Settings

    env = {
        "WECHAT_MCH_ID": "m",
        "WECHAT_APP_ID": "a",
        "WECHAT_API_V3_KEY": "k" * 32,
        "WECHAT_API_CLIENT_CERT_PATH": str(tmp_path / "c.pem"),
        "WECHAT_CERT_SERIAL": "s",
        "WECHAT_PUB_KEY_PATH": str(tmp_path / "p.pem"),
        "WECHAT_PUB_KEY_ID": "i",
        "WECHAT_NOTIFY_URL": "https://example.com/notify",
        "VIBEDOLLAR_INTERNAL_BASE_URL": "http://internal.test",
        "VIBEDOLLAR_INTERNAL_TOKEN": "tok",
        "PAY_TEST_TOKEN": "abc123",
    }
    assert Settings.from_env(env).pay_test_token == "abc123"

    env_without = dict(env)
    del env_without["PAY_TEST_TOKEN"]
    assert Settings.from_env(env_without).pay_test_token == ""


# ── 7. HTTP 层: Header / 请求体两种携带方式 ─────────────────


def test_http_header_token_ok(store, wechat, settings, monkeypatch):
    """Header X-Test-Token + amount_cents=1 → 200, 微信收到 1 分。"""
    from app import app
    from fastapi.testclient import TestClient

    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="prepay_test", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1},
            headers={"X-Test-Token": VALID_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["amount_cents"] == 1
        assert created == [1]


def test_http_body_token_ok(store, wechat, settings, monkeypatch):
    """请求体 test_token + amount_cents=1 → 200, 微信收到 1 分。"""
    from app import app
    from fastapi.testclient import TestClient

    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="prepay_test", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1,
                  "test_token": VALID_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["amount_cents"] == 1
        assert created == [1]


def test_http_amount_without_token_403(store, wechat, settings, monkeypatch):
    """HTTP 层: 无 token 传 amount_cents → 403 (防漏洞经 HTTP 端到端生效)。"""
    from app import app
    from fastapi.testclient import TestClient

    settings.pay_test_token = VALID_TOKEN
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1},
        )
        assert r.status_code == 403
        assert r.json() == {"ok": False, "error": "test amount requires valid test token"}
