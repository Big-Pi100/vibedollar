"""Welcome Credit 微信渠道测试 (取消后语义, 2026-08-30)。

覆盖:
  - 下单入口已禁: tier="welcome_credit" → 400 invalid tier (含大小写/带金额变体)
  - 存量订单 webhook 兼容 (入口禁不影响历史订单): 直接种存量 welcome_credit
    订单 → notify → _apply_credit_flow → add_credit 入账 (credit_type=welcome_credit)
  - 幂等 / 5xx 重试 / 限次告警 / 404 透出 (存量订单路径不变)
  - starter/pro 置 tier 回归零影响 (分流不破坏原路径)

零网络: 微信 API monkeypatch 假实现; internal add_credit 用 httpx.MockTransport。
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

CODE_URL = "weixin://wxpay/bizpayurl?pr=WC_TEST"
API_KEY = "vibedollar_test0000000000"
INTERNAL_TOKEN = "test-internal-token"
BASE_URL = "http://internal.test"

OUT_TRADE_NO = "wc_seed_0001"  # 存量订单固定单号 (入口已禁后模拟历史订单)


def _seed_wc_order(store, out_trade_no: str = OUT_TRADE_NO) -> None:
    """种存量 welcome_credit 订单 (NOTPAY), 模拟入口禁用前已创建、待支付回执的订单。

    入口已禁后 create_payment 不再接受 welcome_credit, 但存量订单的
    webhook/轮询路径 (_apply_credit_flow) 必须继续可用 — 这是本文件的兼容回归测试。
    """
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
    """PaymentService: 微信 API 假实现 + MockTransport 内部客户端 (welcome_credit 专用)。"""
    capture = _CaptureInternal()
    svc = PaymentService(store, wechat, capture.build(), settings)
    svc._capture = capture

    created: list[tuple[str, str, int]] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append((out_trade_no, description, amount_cents))
        return NativeOrderResp(prepay_id="prepay_wc", code_url=CODE_URL)

    async def fake_query_order(out_trade_no):
        return "NOTPAY"

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    monkeypatch.setattr(wechat, "query_order", fake_query_order)
    svc._created = created
    return svc


# ── 下单入口已禁 (2026-08-30 取消) ─────────────────────────


async def test_create_payment_welcome_credit_rejected(wc_service):
    """welcome_credit 取消: 下单入口拒绝 (400 invalid tier), 不创建订单。"""
    status, resp = await wc_service.create_payment(API_KEY, "buyer@example.com", "welcome_credit")
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "invalid tier: welcome_credit"


async def test_create_payment_welcome_credit_rejected_even_with_amount(wc_service):
    """即使携带 amount_cents/test_token, welcome_credit 入口仍拒绝 (400)。"""
    status, resp = await wc_service.create_payment(
        API_KEY, "buyer@example.com", "welcome_credit",
        amount_cents=999_999, test_token="any-token",
    )
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "invalid tier: welcome_credit"


async def test_create_payment_welcome_credit_case_insensitive(wc_service):
    """tier 大小写归一后 welcome_credit 仍被拒 (400, error 含归一后值)。"""
    status, resp = await wc_service.create_payment(API_KEY, "buyer@example.com", "Welcome_Credit")
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "invalid tier: welcome_credit"


async def test_create_payment_welcome_credit_requires_api_key(wc_service):
    """welcome_credit 同样要求 api_key。"""
    status, resp = await wc_service.create_payment("", "buyer@example.com", "welcome_credit")
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "api_key required"


# ── 回调 → add_credit ───────────────────────────────────────


async def test_welcome_credit_notify_calls_add_credit(wc_service, store, rsa_keypair, settings):
    """存量订单回调 → _apply_credit_flow → add_credit (断言请求体字段)。"""
    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    notify_status, notify_resp = await wc_service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    # add_credit 请求体: provider / credit_type / amount_usd / provider_sub_id 全对齐
    assert len(wc_service._capture.calls) == 1
    call = wc_service._capture.calls[0]
    assert call["api_key"] == API_KEY
    assert call["amount_usd"] == 1.0
    assert call["provider"] == "wechat"
    assert call["provider_sub_id"] == out_trade_no
    assert call["credit_type"] == "welcome_credit"

    # 订单: SUCCESS + tier_applied=1 (业务动作已执行)
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True

    # 轮询: ok=true (与设计时序图 4.2 一致)
    poll_status, poll = await wc_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["tier"] == "welcome_credit"
    assert poll["tier_applied"] is True


async def test_welcome_credit_duplicate_notify_once(wc_service, store, rsa_keypair, settings):
    """幂等: 同单重复回调只处理一次 (add_credit 仅 1 次调用, 第二次短路)。"""
    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    assert (await wc_service.handle_notify(headers, body))[0] == 200
    assert (await wc_service.handle_notify(headers, body))[0] == 200

    assert len(wc_service._capture.calls) == 1  # 第二次短路, 不重复调 add_credit
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True


# ── add_credit 5xx → NEED_RETRY → 重试成功 ───────────────────


async def test_welcome_credit_add_credit_5xx_then_retry(wc_service, store, rsa_keypair, settings):
    """add_credit 5xx → 订单 NEED_RETRY + 回调 500; 微信重试成功 → SUCCESS + tier_applied=1。"""
    wc_service._capture.response = httpx.Response(
        500, json={"ok": False, "error": "internal error"}
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    # 第一次: add_credit 失败 → 500 (微信重试)
    notify_status, notify_resp = await wc_service.handle_notify(headers, body)
    assert notify_status == 500
    order = store.get(out_trade_no)
    assert order.status == "NEED_RETRY"
    assert "add_credit failed" in order.last_error

    # 重试: add_credit 成功 → 订单 SUCCESS + tier_applied=1
    wc_service._capture.response = httpx.Response(
        200, json={"ok": True, "credit_added": True, "credit_usd": 1.0}
    )
    notify_status2, _ = await wc_service.handle_notify(headers, body)
    assert notify_status2 == 200
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True
    assert order.last_error == ""
    assert len(wc_service._capture.calls) == 2


# ── 限次命中 (already_used) → SUCCESS + 告警 ─────────────────


async def test_welcome_credit_already_used_success_with_alert(
    wc_service, store, rsa_keypair, settings, capsys
):
    """同一 api_key 二次购买 (限次命中) → 订单 SUCCESS + 告警 (人工退款 ¥0.01), 不重试不加钱。"""
    wc_service._capture.response = httpx.Response(
        200,
        json={
            "ok": True, "credit_added": False, "credit_usd": 1.0,
            "duplicate": True, "reason": "already_used",
        },
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    # 限次命中仍应答 200 (终止微信重试, 防告警风暴)
    notify_status, notify_resp = await wc_service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"       # 钱已收, 业务动作已执行 (已购过, 不加钱)
    assert order.tier_applied is True

    # 告警: 日志含 already_used + 人工退款提示; api_key 脱敏 (只记前 12 位)
    captured = capsys.readouterr().out
    assert "welcome_credit_already_used_refund_required" in captured
    assert "人工核对退款" in captured
    assert API_KEY not in captured                    # 完整 key 不落日志
    assert "vibedollar_t…" in captured               # 前 12 位脱敏 key 出现


async def test_welcome_credit_idempotent_duplicate_log(wc_service, store, rsa_keypair, settings, capsys):
    """幂等命中 (reason=idempotent, 同单重复) → SUCCESS + duplicate 日志 (非退款告警)。"""
    wc_service._capture.response = httpx.Response(
        200,
        json={
            "ok": True, "credit_added": False, "credit_usd": 1.0,
            "duplicate": True, "reason": "idempotent",
        },
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    assert (await wc_service.handle_notify(headers, body))[0] == 200
    captured = capsys.readouterr().out
    assert "welcome_credit_duplicate" in captured
    assert "welcome_credit_already_used_refund_required" not in captured  # 不是退款告警


# ── 404: api_key not found (决策 4 同款语义) ─────────────────


async def test_welcome_credit_api_key_not_found(wc_service, store, rsa_keypair, settings):
    """add_credit 404 → 订单 SUCCESS + tier_applied=0, 轮询透出可读错误 (HTTP 200)。"""
    wc_service._capture.response = httpx.Response(
        404, json={"ok": False, "error": "api_key not found"}
    )

    _seed_wc_order(store)
    out_trade_no = OUT_TRADE_NO

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    # 404 应答 SUCCESS 终止微信重试 (与置 tier 404 行为一致)
    notify_status, notify_resp = await wc_service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"       # 钱已收
    assert order.tier_applied is False     # 业务动作未执行
    assert order.last_error == "api_key not found"

    poll_status, poll = await wc_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is False
    assert "api_key not found" in poll["error"]


# ── starter/pro 回归 (分流零影响) ────────────────────────────


async def test_starter_pro_regression_still_set_tier(wc_service, store, rsa_keypair, settings, monkeypatch):
    """starter 走原置 tier 路径 (set_tier 调用, 不触发 add_credit), 零回归。"""
    from internal_client import SetTierResult

    # 捕获 set_tier 调用: 用 FakeInternal 风格替换内部客户端 (原路径)
    calls: list[tuple[str, str, str]] = []

    class _FakeInternal:
        async def set_tier(self, api_key, tier, provider_sub_id=""):
            calls.append((api_key, tier, provider_sub_id))
            return SetTierResult(ok=True, status_code=200, error="")

    svc = PaymentService(store, wc_service._wechat, _FakeInternal(), settings)
    # 复用已 monkeypatch 的微信假实现
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200 and resp["amount_cents"] == 28080
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=28080,
    )
    assert (await svc.handle_notify(headers, body))[0] == 200
    assert calls == [(API_KEY, "starter", out_trade_no)]  # 走 set_tier, 非 add_credit
    assert len(wc_service._capture.calls) == 0            # add_credit 零调用
