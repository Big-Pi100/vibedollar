"""QA 独立补测 — 内部测试金额参数 (漏洞防护重点)。

与工程师的 test_test_amount.py 互补, 本文件独立从攻击者视角验证:

A. 攻击路径 (防 1 分钱买 tier 漏洞):
   1. 无 token + amount_cents=1 → 403, 不触达微信
   2. 错误 token → 403
   3. 禁用态 (PAY_TEST_TOKEN 空) 即使带正确 token → 403 (HTTP 层 + 服务层)
   4. 纯空白 token / token 带尾随空格 → 403 (compare_digest 严格相等)
B. 金额边界:
   5. amount_cents=1_000_000 (上限) → 200, 微信收到 1000000
   6. amount_cents=1000001 (超上限) 直调服务层 → 400 (Pydantic 之外的第二道防线)
   7. amount_cents=0 / 负数 直调服务层 → 400
   8. 配置 token 带前后空白 → 被 strip, 无空白 token 可用 (配置归一)
C. 生产路径回归 + 信息泄漏:
   9. 不带 amount_cents → 原价 28080, 响应精确三字段, 不含任何 test 相关字段
   10. 403 响应精确两字段, 不泄漏功能开关状态
D. Header / 请求体携带:
   11. Header 有效 + body 无效 → 200 (Header 优先)
   12. Header 无效 + body 有效 → 403 (Header 优先, 拒绝优先)
"""

from __future__ import annotations

from contextlib import contextmanager

import httpx
import pytest

from conftest import FakeInternal
from order_service import PaymentService
from wechat_pay import NativeOrderResp, WechatPayClient

CODE_URL = "weixin://wxpay/bizpayurl?pr=QA_VULN"
API_KEY = "vibedollar_qa_vuln_000000000"
VALID_TOKEN = "qa-vuln-pay-token"


# ── 公共 fixture: 启用 PAY_TEST_TOKEN + 假微信 (记录金额) ─────


@pytest.fixture
def svc(store, wechat, settings, monkeypatch):
    """启用 PAY_TEST_TOKEN 的 PaymentService; 微信下单记录金额。"""
    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="prepay_qa_vuln", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)
    svc._created = created
    return svc


@contextmanager
def _http_client(svc):
    """构造 TestClient 并注入已配置的 service。

    必须在进入 TestClient 上下文 (lifespan 执行) 之后再覆盖 state:
    lifespan 在缺环境变量时会重置 configured=False, 先注入会被覆盖。
    """
    from app import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True
        yield client


# ═══ A. 攻击路径 ═══════════════════════════════════════════


async def test_vuln_no_token_amount_1_403(svc):
    """无 token 传 amount_cents=1 → 403, 微信零调用 (防 1 分钱买 starter)。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter", amount_cents=1
    )
    assert status == 403
    assert resp == {"ok": False, "error": "test amount requires valid test token"}
    assert svc._created == []


async def test_vuln_wrong_token_403(svc):
    """错误 token → 403, 微信零调用。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token="attacker-token",
    )
    assert status == 403
    assert resp["error"] == "test amount requires valid test token"
    assert svc._created == []


async def test_vuln_disabled_even_with_correct_token_403(store, wechat, settings):
    """禁用态 (PAY_TEST_TOKEN 空): 即使带正确 token → 403 (服务层)。"""
    settings.pay_test_token = ""
    svc = PaymentService(store, wechat, FakeInternal(), settings)
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token=VALID_TOKEN,
    )
    assert status == 403
    assert "test amount requires valid test token" in resp["error"]


def test_vuln_http_disabled_even_with_correct_token_403(store, wechat, settings, monkeypatch):
    """禁用态 (PAY_TEST_TOKEN 空): 即使带正确 token → 403 (HTTP 层端到端)。"""
    settings.pay_test_token = ""  # 生产默认
    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)
    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1,
                  "test_token": VALID_TOKEN},
        )
        assert r.status_code == 403
        assert r.json() == {"ok": False, "error": "test amount requires valid test token"}


async def test_vuln_whitespace_only_token_403(svc):
    """纯空白 token ("   ") 视同无 token → 403。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token="   ",
    )
    assert status == 403
    assert svc._created == []


async def test_vuln_token_with_trailing_space_403(svc):
    """正确 token 带尾随空格 → 403 (compare_digest 严格相等, 拒绝宽松匹配)。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token=VALID_TOKEN + " ",
    )
    assert status == 403
    assert svc._created == []


# ═══ B. 金额边界 ═══════════════════════════════════════════


async def test_boundary_max_amount_1000000_ok(svc):
    """amount_cents=1_000_000 (上限) + 正确 token → 200, 微信收到 1000000。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1_000_000, test_token=VALID_TOKEN,
    )
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 1_000_000
    assert svc._created == [1_000_000]


def test_boundary_max_amount_http_1000000_ok(store, wechat, settings, monkeypatch):
    """HTTP 层: amount_cents=1_000_000 + Header token → 200 (Pydantic le 含等号)。"""
    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1_000_000},
            headers={"X-Test-Token": VALID_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["amount_cents"] == 1_000_000
        assert created == [1_000_000]


async def test_boundary_over_max_service_400(svc):
    """直调服务层 amount_cents=1_000_001 (绕过 Pydantic) → 400 第二道防线。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1_000_001, test_token=VALID_TOKEN,
    )
    assert status == 400
    assert resp == {"ok": False, "error": "invalid amount_cents"}
    assert svc._created == []


async def test_boundary_zero_service_400(svc):
    """直调服务层 amount_cents=0 (绕过 Pydantic) → 400。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=0, test_token=VALID_TOKEN,
    )
    assert status == 400
    assert resp == {"ok": False, "error": "invalid amount_cents"}
    assert svc._created == []


async def test_boundary_negative_service_400(svc):
    """直调服务层 amount_cents=-1 (绕过 Pydantic) → 400。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=-1, test_token=VALID_TOKEN,
    )
    assert status == 400
    assert resp == {"ok": False, "error": "invalid amount_cents"}
    assert svc._created == []


def test_boundary_http_amount_zero_and_over_422(store, wechat, settings, monkeypatch):
    """HTTP 层 Pydantic: amount_cents=0 / 1000001 → 422 (请求体校验拒绝)。"""
    settings.pay_test_token = VALID_TOKEN
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        for bad in (0, 1_000_001):
            r = client.post(
                "/api/pay/native",
                json={"api_key": API_KEY, "tier": "starter", "amount_cents": bad,
                      "test_token": VALID_TOKEN},
            )
            assert r.status_code == 422, f"amount_cents={bad} 应 422, 实际 {r.status_code}"


async def test_config_token_with_whitespace_stripped(store, wechat, settings, monkeypatch):
    """配置 token 带前后空白 → 被 strip; 无空白 token 可用 (配置归一)。"""
    settings.pay_test_token = f"  {VALID_TOKEN}  "
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token=VALID_TOKEN,
    )
    assert status == 200 and resp["ok"] is True
    assert created == [1]


# ═══ C. 生产路径回归 + 信息泄漏 ═════════════════════════════


async def test_prod_no_amount_no_test_field_leak(svc):
    """不带 amount_cents → 原价 28080; 响应精确三字段, 无 test 字段泄漏。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 28080
    assert set(resp.keys()) == {"ok", "out_trade_no", "code_url", "amount_cents"}
    body_str = str(resp)
    assert "test" not in body_str.lower(), f"响应不应含 test 相关字段: {resp}"


async def test_prod_403_no_config_leak(svc):
    """403 响应精确两字段, 不泄漏功能开关/金额信息。"""
    status, resp = await svc.create_payment(
        API_KEY, "buyer@example.com", "starter",
        amount_cents=1, test_token="nope",
    )
    assert status == 403
    assert set(resp.keys()) == {"ok", "error"}
    assert resp == {"ok": False, "error": "test amount requires valid test token"}


# ═══ D. Header / 请求体携带 ════════════════════════════════


def test_header_priority_valid_header_wins(store, wechat, settings, monkeypatch):
    """Header 有效 + body 无效 → 200 (Header 优先, 取有效值)。"""
    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1,
                  "test_token": "body-wrong-token"},
            headers={"X-Test-Token": VALID_TOKEN},
        )
        assert r.status_code == 200
        assert r.json()["amount_cents"] == 1
        assert created == [1]


def test_header_priority_invalid_header_denies(store, wechat, settings, monkeypatch):
    """Header 无效 + body 有效 → 403 (Header 优先, 拒绝优先, 防绕过)。"""
    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1,
                  "test_token": VALID_TOKEN},
            headers={"X-Test-Token": "header-wrong-token"},
        )
        assert r.status_code == 403
        assert created == []


def test_body_token_only_ok(store, wechat, settings, monkeypatch):
    """仅请求体 test_token → 200 (兜底路径)。"""
    settings.pay_test_token = VALID_TOKEN
    created: list[int] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append(amount_cents)
        return NativeOrderResp(prepay_id="x", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc = PaymentService(store, wechat, FakeInternal(), settings)

    with _http_client(svc) as client:
        r = client.post(
            "/api/pay/native",
            json={"api_key": API_KEY, "tier": "starter", "amount_cents": 1,
                  "test_token": VALID_TOKEN},
        )
        assert r.status_code == 200
        assert created == [1]
