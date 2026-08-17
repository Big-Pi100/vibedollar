"""回调处理测试: 验签 + 解密 + 幂等 + 金额核对 (mock 内部置 tier)。

对齐参考实现 pay_notify_handler 语义:
  - status==SUCCESS 且 tier_applied=1 → 短路应答, 不重复置 tier
  - 验签失败 → 401 (微信重试)
  - 金额不一致 → 400, 不置 tier
  - 非支付成功事件 → 直接应答成功
"""

from __future__ import annotations

import pytest

from conftest import API_V3_KEY, MCH_ID, build_notify, FakeInternal
from db import OrderStore
from models import Order
from order_service import PaymentService
from wechat_pay import WechatPayClient


def _make_order(store: OrderStore, out_trade_no: str = "VD12345678901234567890",
                amount_cents: int = 28080, tier: str = "starter") -> Order:
    order = Order(
        out_trade_no=out_trade_no,
        api_key="vibedollar_test0000000000",
        email="buyer@example.com",
        tier=tier,
        amount_cents=amount_cents,
        status="NOTPAY",
        created_at="2026-08-10T10:00:00",
    )
    store.create(order)
    return order


@pytest.fixture
def service(store, wechat, settings):
    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)
    svc._fake_internal = fake_internal
    return svc


async def test_notify_full_flow_success(store, service, rsa_keypair, settings):
    """回调 → 验签/解密/金额核对 → 置 tier → SUCCESS + tier_applied=1。"""
    _make_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
    )
    status, resp = await service.handle_notify(headers, body)
    assert status == 200 and resp == {"code": "SUCCESS"}

    order = store.get("VD12345678901234567890")
    assert order.status == "SUCCESS"
    assert order.transaction_id == "4200001"
    assert order.tier_applied is True
    assert len(service._fake_internal.calls) == 1
    assert service._fake_internal.calls[0][0] == "vibedollar_test0000000000"
    assert service._fake_internal.calls[0][1] == "starter"
    assert service._fake_internal.calls[0][2] == "VD12345678901234567890"  # provider_sub_id=out_trade_no


async def test_notify_idempotent_short_circuit(store, service, rsa_keypair, settings):
    """重复回调: 第二次短路, 不重复置 tier。"""
    _make_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
    )
    status1, _ = await service.handle_notify(headers, body)
    status2, _ = await service.handle_notify(headers, body)
    assert status1 == 200 and status2 == 200
    assert len(service._fake_internal.calls) == 1  # 只置一次 tier


async def test_notify_bad_signature_401(store, service, rsa_keypair, settings):
    """篡改 body → 验签失败 → 401, 订单不变, 不置 tier。"""
    _make_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
    )
    tampered = body + " "  # 末尾追加字符 → 验签串变化 → 验签失败
    status, resp = await service.handle_notify(headers, tampered)
    assert status == 401
    assert store.get("VD12345678901234567890").status == "NOTPAY"
    assert len(service._fake_internal.calls) == 0


async def test_notify_amount_mismatch_400(store, service, rsa_keypair, settings):
    """金额与本地订单不一致 → 400, 不置 tier (架构 §4.1 告警分支)。"""
    _make_order(store, amount_cents=28080)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28081,  # 差 1 分
    )
    status, _ = await service.handle_notify(headers, body)
    assert status == 400
    assert store.get("VD12345678901234567890").status == "NOTPAY"
    assert len(service._fake_internal.calls) == 0


async def test_notify_non_success_event_ok(store, service, rsa_keypair, settings):
    """非 TRANSACTION.SUCCESS 事件 → 直接应答成功 (参考实现)。"""
    _make_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
        event_type="TRANSACTION.CLOSED",
    )
    status, resp = await service.handle_notify(headers, body)
    assert status == 200 and resp == {"code": "SUCCESS"}
    assert store.get("VD12345678901234567890").status == "NOTPAY"
    assert len(service._fake_internal.calls) == 0


async def test_notify_missing_headers_400(store, service):
    """缺少签名头 → 400。"""
    _make_order(store)
    status, _ = await service.handle_notify({}, "{}")
    assert status == 400


async def test_notify_order_not_found_404(service, rsa_keypair, settings):
    """订单不存在 → 404 (不置 tier)。"""
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD99999999999999999999", transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
    )
    status, _ = await service.handle_notify(headers, body)
    assert status == 404
    assert len(service._fake_internal.calls) == 0


async def test_notify_merchant_mismatch_400(store, service, rsa_keypair, settings):
    """appid/mchid 与网关配置不一致 → 400, 不置 tier。"""
    _make_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id="wx_OTHER_APP", amount_cents=28080,
    )
    status, _ = await service.handle_notify(headers, body)
    assert status == 400
    assert len(service._fake_internal.calls) == 0
