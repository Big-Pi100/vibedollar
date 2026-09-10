"""全流程测试: 下单 → 回调 → 置 tier → 轮询 (mock 微信 API 与主服务)。

覆盖:
  - starter/pro 人民币定档 (¥99 / ¥399, 不走汇率换算 —— 2026-09-10 owner 定调)
  - 汇率变动**不影响**档位金额 (定档解耦回归)
  - 下单 → 回调 → 置 tier → 轮询 SUCCESS 全链路
  - 决策 4: 置 tier 404 (api_key not found) → 网关透出客户端可读错误
  - 可重试失败 (5xx) → NEED_RETRY → 微信重试 → 成功
"""

from __future__ import annotations

import pytest

from conftest import API_V3_KEY, MCH_ID, build_notify, FakeInternal
from db import OrderStore
from internal_client import SetTierResult
from models import Order
from order_service import PaymentService
from wechat_pay import NativeOrderResp, WechatPayClient

CODE_URL = "weixin://wxpay/bizpayurl?pr=TEST123"

OUT_TRADE_NO = "VD12345678901234567890"
API_KEY = "vibedollar_test0000000000"


@pytest.fixture
def service(store, wechat, settings, monkeypatch):
    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)
    svc._fake_internal = fake_internal

    created: list[tuple[str, str, int]] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append((out_trade_no, description, amount_cents))
        return NativeOrderResp(prepay_id="prepay_test", code_url=CODE_URL)

    async def fake_query_order(out_trade_no):
        return "NOTPAY"  # 默认未支付; 用例可改

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    monkeypatch.setattr(wechat, "query_order", fake_query_order)
    svc._created = created
    return svc


# ── 下单 ────────────────────────────────────────────────────


async def test_create_payment_starter_amount(service):
    """starter: 定档 ¥99 = 9900 分。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 9900
    assert resp["code_url"] == CODE_URL
    assert resp["out_trade_no"].startswith("VD")
    assert len(resp["out_trade_no"]) == 22  # "VD" + 20 位随机


async def test_create_payment_pro_amount(service):
    """pro: 定档 ¥399 = 39900 分。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "pro")
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 39900


async def test_cny_price_ignores_exchange_rate(service, settings, monkeypatch):
    """回归(2026-09-10): 档位人民币金额是**定档**, 汇率怎么变都不动。

    此前 price_cny = USD × CNY_PER_USD × 100; 现在必须与此解耦, 否则改汇率会
    悄悄改收款金额。
    """
    import config as cfg

    monkeypatch.setattr(settings, "cny_per_usd", 3.0)   # 极端汇率
    monkeypatch.setattr(cfg, "CNY_PER_USD", 3.0)
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200
    assert resp["amount_cents"] == 9900, "汇率不该影响档位金额"
    # 充值入账换算仍跟随汇率 (1 分 = 1/(100×3) 美元)
    assert settings.topup_usd_per_cny_divisor == 300


async def test_create_payment_invalid_tier(service):
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "ultra")
    assert status == 400 and resp["ok"] is False
    assert "invalid tier" in resp["error"]


async def test_create_payment_missing_api_key(service):
    status, resp = await service.create_payment("", "buyer@example.com", "starter")
    assert status == 400 and resp["ok"] is False


# ── 全流程: 下单 → 回调 → 置 tier → 轮询 ────────────────────


async def test_full_flow_order_notify_poll(service, store, rsa_keypair, settings):
    """全链路: 下单落库 NOTPAY → 回调置 tier → 轮询 SUCCESS。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200
    out_trade_no = resp["out_trade_no"]

    order = store.get(out_trade_no)
    assert order.status == "NOTPAY"
    assert order.amount_cents == 9900

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=9900,
    )
    notify_status, notify_resp = await service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["status"] == "SUCCESS"
    assert poll["tier"] == "starter"
    assert poll["tier_applied"] is True
    assert poll["paid_at"] is not None
    assert poll["error"] == ""
    assert len(service._fake_internal.calls) == 1


# ── 决策 4: 置 tier 404 分支 ────────────────────────────────


async def test_api_key_not_found_404_branch(service, store, rsa_keypair, settings):
    """置 tier 返回 404 → 订单 SUCCESS + tier_applied=0, 轮询透出客户端可读错误 (HTTP 200)。"""
    service._fake_internal.result = SetTierResult(ok=False, status_code=404, error="api_key not found")

    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=9900,
    )
    # 回调应答 SUCCESS 终止微信重试 (决策 4: 不做人工退款, 由客户联系服务方)
    notify_status, notify_resp = await service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"       # 钱已收
    assert order.tier_applied is False     # tier 未置上
    assert order.last_error == "api_key not found"

    # 轮询: HTTP 200 + body error (决策 4 原样透出)
    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is False
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is False
    assert "api_key not found" in poll["error"]

    # 重复回调不重复置 tier, 仍应答 SUCCESS
    notify_status2, _ = await service.handle_notify(headers, body)
    assert notify_status2 == 200
    assert len(service._fake_internal.calls) == 1


# ── 可重试失败 → 重试成功 ───────────────────────────────────


async def test_need_retry_then_success(service, store, rsa_keypair, settings):
    """置 tier 5xx → 订单 NEED_RETRY + 回调 500; 微信重试成功 → SUCCESS + tier_applied=1。"""
    service._fake_internal.result = SetTierResult(ok=False, status_code=500, error="internal error")

    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "pro")
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=39900,
    )
    # 第一次: 置 tier 失败 → 500 (微信重试)
    notify_status, notify_resp = await service.handle_notify(headers, body)
    assert notify_status == 500
    order = store.get(out_trade_no)
    assert order.status == "NEED_RETRY"
    assert "set_tier failed" in order.last_error

    # 重试: 置 tier 成功 → 订单 SUCCESS + tier_applied=1
    service._fake_internal.result = SetTierResult(ok=True, status_code=200, error="")
    notify_status2, _ = await service.handle_notify(headers, body)
    assert notify_status2 == 200

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True
    assert order.last_error == ""
    assert len(service._fake_internal.calls) == 2


# ── 轮询兜底 (NOTPAY 时向微信查询) ──────────────────────────


async def test_get_order_status_not_found(service):
    poll_status, poll = await service.get_order_status("VD_NO_SUCH_ORDER")
    assert poll_status == 404 and poll["ok"] is False


async def test_get_order_status_notpay_queries_wechat(service, store, rsa_keypair, settings, monkeypatch):
    """轮询 NOTPAY 订单时向微信查询; 微信已支付 → 同步 SUCCESS 并置 tier。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    out_trade_no = resp["out_trade_no"]

    async def fake_query_success(out_trade_no):
        return "SUCCESS"

    monkeypatch.setattr(service._wechat, "query_order", fake_query_success)

    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is True
    assert len(service._fake_internal.calls) == 1
