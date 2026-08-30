"""QA 独立补充测试 (严过关, Round 1) — 微信渠道 welcome_credit 轮询路径 (存量订单)。

入口已禁 (2026-08-30 取消) 后, 本文件改为种存量 welcome_credit 订单 (NOTPAY)
验证**轮询路径兼容**: GET /api/pay/orders/{no}: NOTPAY → 向微信 query_order →
SUCCESS → mark_paid → _apply_credit_flow → add_credit。该路径是回调之外的第二个
入账入口, 同样可能重复触发, 必须断言 add_credit 请求体正确 + 幂等 + already_used 告警。

零网络: 微信 API monkeypatch 假实现; internal add_credit 用 httpx.MockTransport 捕获。
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import API_V3_KEY, MCH_ID, build_notify
from internal_client import InternalSetTierClient
from models import Order
from order_service import PaymentService
from wechat_pay import NativeOrderResp

CODE_URL = "weixin://wxpay/bizpayurl?pr=WC_POLL"
API_KEY = "vibedollar_test0000000000"
INTERNAL_TOKEN = "test-internal-token"
BASE_URL = "http://internal.test"

OUT_TRADE_NO = "wc_poll_seed_0001"  # 存量订单固定单号


def _seed_wc_order(store, out_trade_no: str = OUT_TRADE_NO) -> None:
    """种存量 welcome_credit 订单 (NOTPAY), 模拟入口禁用前已创建、待支付回执的订单。"""
    store.create(
        Order(
            out_trade_no=out_trade_no,
            api_key=API_KEY,
            email="buyer@example.com",
            tier="welcome_credit",
            amount_cents=1,
            status="NOTPAY",
            created_at="2026-08-29T12:00:00+08:00",
        )
    )


class _CaptureInternal:
    """MockTransport 内部客户端: 捕获 add_credit 请求体 + 可编程响应。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.response = httpx.Response(
            200, json={"ok": True, "credit_added": True, "credit_usd": 1.0}
        )

    def _handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/add_credit":
            self.calls.append(json.loads(request.content.decode("utf-8")))
        return self.response

    def build(self) -> InternalSetTierClient:
        return InternalSetTierClient(
            BASE_URL,
            INTERNAL_TOKEN,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(self._handler)),
        )


@pytest.fixture
def wc_service(store, wechat, settings, monkeypatch):
    """PaymentService: 微信 API 假实现 + MockTransport 内部客户端。"""
    capture = _CaptureInternal()
    svc = PaymentService(store, wechat, capture.build(), settings)
    svc._capture = capture

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        return NativeOrderResp(prepay_id="prepay_poll", code_url=CODE_URL)

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    svc._wechat_query_result = "SUCCESS"

    async def fake_query_order(out_trade_no):
        return svc._wechat_query_result

    monkeypatch.setattr(wechat, "query_order", fake_query_order)
    return svc


async def test_welcome_credit_polling_triggers_add_credit(wc_service, store):
    """轮询路径: 存量订单 NOTPAY → 微信 query SUCCESS → add_credit (断言请求体字段)。"""
    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    # NOTPAY 状态轮询 → 触发 _apply_credit_flow
    poll_status, poll = await wc_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is True

    # add_credit 请求体: provider / credit_type / amount_usd / provider_sub_id 全对齐
    assert len(wc_service._capture.calls) == 1
    call = wc_service._capture.calls[0]
    assert call["api_key"] == API_KEY
    assert call["amount_usd"] == 1.0
    assert call["provider"] == "wechat"
    assert call["provider_sub_id"] == out_trade_no
    assert call["credit_type"] == "welcome_credit"

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True


async def test_welcome_credit_polling_already_used_success_alert(wc_service, store, capsys):
    """轮询路径限次命中: already_used → 订单 SUCCESS + 退款告警, 不重试不加钱。"""
    wc_service._capture.response = httpx.Response(
        200,
        json={
            "ok": True, "credit_added": False, "credit_usd": 1.0,
            "duplicate": True, "reason": "already_used",
        },
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    poll_status, poll = await wc_service.get_order_status(out_trade_no)
    assert poll_status == 200
    # v2.4: 重复购买 → ok=False + error 透出 (前端弹"已领取"提示), 不加钱
    assert poll["ok"] is False
    assert "already claimed" in poll.get("error", "")
    assert poll["tier_applied"] is True

    captured = capsys.readouterr().out
    assert "welcome_credit_already_used_refund_required" in captured
    assert "人工核对退款" in captured
    assert API_KEY not in captured  # 完整 key 不落日志


async def test_welcome_credit_polling_5xx_need_retry(wc_service, store):
    """轮询路径 add_credit 5xx → 订单 NEED_RETRY, 轮询响应透出 error。"""
    wc_service._capture.response = httpx.Response(
        500, json={"ok": False, "error": "internal error"}
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    poll_status, poll = await wc_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["status"] == "NEED_RETRY"
    assert poll["ok"] is False
    assert "add_credit failed" in poll["error"]
    assert store.get(out_trade_no).tier_applied is False
