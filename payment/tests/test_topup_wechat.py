"""自由充值 (v1.1) 微信渠道全流程测试。

覆盖 (设计 §1.3 / §7 T02 验收):
  - topup 下单: amount_cents 白名单范围校验 [100, 100000] (¥1 ~ ¥1000),
    边界 99/100/100000/100001; 缺失/非法 amount_cents 拒绝
  - topup 专门放行 amount_cents: 即使无 test_token / 错误 test_token 也可下单 (不走 test_token 路径)
  - description: "vibedollar 钱包充值 ¥36.00" (amount=3600)
  - 回调 → _apply_topup_flow → add_credit: 断言 amount_cny=36.0 (¥1=¥1, 不折汇率)、
    credit_type=""、provider="wechat"、provider_sub_id=out_trade_no (防篡改闭环)
  - 回调金额核对: 微信实付 ≠ 订单落库金额 → 400 金额不一致 (不加钱)
  - 幂等: 同单重复回调只处理一次 (add_credit 仅 1 次调用)
  - add_credit 5xx → 订单 NEED_RETRY + 回调 500 → 微信重试 → SUCCESS
  - 404 api_key not found → 订单 SUCCESS + last_error 透出 (决策 4 同款语义)
  - starter/pro 置 tier 回归零影响 (分流不破坏原路径)
  - welcome_credit 限次逻辑不受影响 (credit_type 仍为 welcome_credit)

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

CODE_URL = "weixin://wxpay/bizpayurl?pr=TOPUP_TEST"
API_KEY = "vibedollar_test0000000000"
INTERNAL_TOKEN = "test-internal-token"
BASE_URL = "http://internal.test"

# 入账: CNY 钱包 ¥1=¥1 (2026-09-10 分币种后不再折汇率)
TOPUP_DIVISOR = 720   # 保留仅为历史断言参考 (已不参与入账)


class _CaptureInternal:
    """MockTransport 内部客户端: 捕获 add_credit 请求体 + 可编程响应。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.response = httpx.Response(
            200, json={"ok": True, "credit_added": True, "credit_usd": 5.0}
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
def topup_service(store, wechat, settings, monkeypatch):
    """PaymentService: 微信 API 假实现 + MockTransport 内部客户端 (topup 专用)。"""
    capture = _CaptureInternal()
    svc = PaymentService(store, wechat, capture.build(), settings)
    svc._capture = capture

    created: list[tuple[str, str, int]] = []

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        created.append((out_trade_no, description, amount_cents))
        return NativeOrderResp(prepay_id="prepay_topup", code_url=CODE_URL)

    async def fake_query_order(out_trade_no):
        return "NOTPAY"

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    monkeypatch.setattr(wechat, "query_order", fake_query_order)
    svc._created = created
    return svc


# ── 下单: 金额范围校验 (边界 99/100/100000/100001) ──────────


@pytest.mark.parametrize(
    ("amount_cents", "ok"),
    [
        (99, False),      # 低于最低 ¥1 → 拒绝
        (100, True),      # 最低 ¥1 边界 → 放行
        (100000, True),   # 最高 ¥1000 边界 → 放行
        (100001, False),  # 超过最高 ¥1000 → 拒绝
    ],
)
async def test_topup_amount_cents_boundary(topup_service, amount_cents, ok):
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=amount_cents)
    if ok:
        assert status == 200 and resp["ok"] is True
        assert resp["amount_cents"] == amount_cents
    else:
        assert status == 400 and resp["ok"] is False
        assert resp["error"] == "amount_cents out of range (100-100000)"


async def test_topup_amount_cents_required(topup_service):
    """topup 缺 amount_cents → 400。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup")
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "amount_cents required for topup"


async def test_topup_amount_cents_invalid_type(topup_service):
    """amount_cents 非数字 → 400。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents="abc")
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "invalid amount_cents"


async def test_topup_bypasses_test_token(topup_service):
    """topup 专门放行 amount_cents: 带错误 test_token 也可下单 (不走 test_token 路径)。"""
    status, resp = await topup_service.create_payment(
        API_KEY, "buyer@example.com", "topup", amount_cents=3600, test_token="wrong-token"
    )
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 3600


async def test_topup_requires_api_key(topup_service):
    """topup 同样要求 api_key。"""
    status, resp = await topup_service.create_payment("", "buyer@example.com", "topup", amount_cents=3600)
    assert status == 400 and resp["ok"] is False
    assert resp["error"] == "api_key required"


async def test_topup_description_and_amount(topup_service):
    """topup 下单: description = 钱包充值文案, 传给微信金额 = amount_cents。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 3600
    assert resp["code_url"] == CODE_URL
    assert resp["out_trade_no"].startswith("VD")
    assert topup_service._created == [(resp["out_trade_no"], "vibedollar 钱包充值 ¥36.00", 3600)]


async def test_topup_case_insensitive(topup_service):
    """tier 大小写归一: TopUp → topup。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "TopUp", amount_cents=100)
    assert status == 200 and resp["ok"] is True
    assert resp["amount_cents"] == 100


# ── 回调 → add_credit (入账换算 + 防篡改) ────────────────────


async def test_topup_notify_calls_add_credit(topup_service, store, rsa_keypair, settings):
    """回调 → _apply_topup_flow → add_credit: 3600 分 → ¥36.0 入 CNY 钱包, credit_type='', provider='wechat'。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    assert status == 200
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    notify_status, notify_resp = await topup_service.handle_notify(headers, body)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    # add_credit 请求体: amount_cny=36.0 + currency='cny', credit_type='' (不限次), provider='wechat'
    assert len(topup_service._capture.calls) == 1
    call = topup_service._capture.calls[0]
    assert call["api_key"] == API_KEY
    assert call["amount_cny"] == pytest.approx(36.0)
    assert call["provider"] == "wechat"
    assert call["provider_sub_id"] == out_trade_no
    assert call["credit_type"] == ""

    # 订单: SUCCESS + tier_applied=1 (业务动作已执行)
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True

    # 轮询: ok=true, tier=topup
    poll_status, poll = await topup_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["tier"] == "topup"
    assert poll["tier_applied"] is True


async def test_topup_conversion_100_cents(topup_service, store, rsa_keypair, settings):
    """入账: 100 分 (¥1) → amount_cny = 1.0 (¥1=¥1)。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=100)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200002",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=100,
    )
    assert (await topup_service.handle_notify(headers, body))[0] == 200
    call = topup_service._capture.calls[0]
    assert call["amount_cny"] == pytest.approx(1.0)
    assert call["currency"] == "cny"


async def test_topup_notify_amount_mismatch_rejected(topup_service, store, rsa_keypair, settings):
    """防篡改: 回调实付 ≠ 订单落库金额 → 400 金额不一致, 不加钱。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    # 微信实付 100 分, 订单金额 3600 分 → 不一致
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200003",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=100,
    )
    notify_status, notify_resp = await topup_service.handle_notify(headers, body)
    assert notify_status == 400
    assert notify_resp["message"] == "金额不一致"
    assert topup_service._capture.calls == []  # 未调 add_credit
    order = store.get(out_trade_no)
    assert order.status == "NOTPAY"


async def test_topup_duplicate_notify_once(topup_service, store, rsa_keypair, settings):
    """幂等: 同单重复回调只处理一次 (add_credit 仅 1 次调用, 第二次短路)。"""
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    assert (await topup_service.handle_notify(headers, body))[0] == 200
    assert (await topup_service.handle_notify(headers, body))[0] == 200

    assert len(topup_service._capture.calls) == 1  # 第二次短路
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True


# ── add_credit 5xx → NEED_RETRY → 重试成功 ───────────────────


async def test_topup_add_credit_5xx_then_retry(topup_service, store, rsa_keypair, settings):
    """add_credit 5xx → 订单 NEED_RETRY + 回调 500; 微信重试成功 → SUCCESS + tier_applied=1。"""
    topup_service._capture.response = httpx.Response(
        500, json={"ok": False, "error": "internal error"}
    )

    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    notify_status, _ = await topup_service.handle_notify(headers, body)
    assert notify_status == 500
    order = store.get(out_trade_no)
    assert order.status == "NEED_RETRY"
    assert "add_credit failed" in order.last_error

    topup_service._capture.response = httpx.Response(
        200, json={"ok": True, "credit_added": True, "credit_usd": 5.0}
    )
    notify_status2, _ = await topup_service.handle_notify(headers, body)
    assert notify_status2 == 200
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True
    assert order.last_error == ""
    assert len(topup_service._capture.calls) == 2


# ── 幂等命中 (credit_type='' 只可能 idempotent) ─────────────


async def test_topup_idempotent_duplicate_log(topup_service, store, rsa_keypair, settings, capsys):
    """同单重复 (internal 幂等命中 reason=idempotent) → 订单 SUCCESS + duplicate 日志。"""
    topup_service._capture.response = httpx.Response(
        200,
        json={
            "ok": True, "credit_added": False, "credit_usd": 5.0,
            "duplicate": True, "reason": "idempotent",
        },
    )
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    assert (await topup_service.handle_notify(headers, body))[0] == 200
    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True
    captured = capsys.readouterr().out
    assert "topup_duplicate" in captured
    assert "welcome_credit_already_used_refund_required" not in captured  # 非限次逻辑


# ── 404: api_key not found (决策 4 同款语义) ─────────────────


async def test_topup_api_key_not_found(topup_service, store, rsa_keypair, settings):
    """add_credit 404 → 订单 SUCCESS + tier_applied=0, 轮询透出可读错误 (HTTP 200)。"""
    topup_service._capture.response = httpx.Response(
        404, json={"ok": False, "error": "api_key not found"}
    )
    status, resp = await topup_service.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    notify_status, _ = await topup_service.handle_notify(headers, body)
    assert notify_status == 200  # 终止微信重试

    order = store.get(out_trade_no)
    assert order.status == "SUCCESS"
    assert order.tier_applied is False
    assert order.last_error == "api_key not found"

    poll_status, poll = await topup_service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is False
    assert "api_key not found" in poll["error"]


# ── starter/pro / welcome_credit 回归 (分流零影响) ──────────


async def test_starter_pro_regression_still_set_tier(topup_service, store, rsa_keypair, settings, monkeypatch):
    """starter 走原置 tier 路径 (set_tier 调用, 不触发 add_credit), 零回归。"""
    from internal_client import SetTierResult

    calls: list[tuple[str, str, str]] = []

    class _FakeInternal:
        async def set_tier(self, api_key, tier, provider_sub_id=""):
            calls.append((api_key, tier, provider_sub_id))
            return SetTierResult(ok=True, status_code=200, error="")

    svc = PaymentService(store, topup_service._wechat, _FakeInternal(), settings)
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 200 and resp["amount_cents"] == 9900
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=9900,
    )
    assert (await svc.handle_notify(headers, body))[0] == 200
    assert calls == [(API_KEY, "starter", out_trade_no)]  # 走 set_tier, 非 add_credit
    assert len(topup_service._capture.calls) == 0          # add_credit 零调用


async def test_topup_does_not_break_welcome_credit(topup_service, store, rsa_keypair, settings):
    """welcome_credit 取消后 (入口禁) 存量订单限次逻辑不受影响: credit_type 仍为 welcome_credit。"""
    # 种存量 welcome_credit 订单 (入口禁用前已创建), 验证 webhook 兼容路径仍限次
    store.create(
        Order(
            out_trade_no="wc_legacy_0001",
            api_key=API_KEY,
            email="buyer@example.com",
            tier="welcome_credit",
            amount_cents=1,
            status="NOTPAY",
            created_at="2026-08-29T12:00:00+08:00",
        )
    )
    out_trade_no = "wc_legacy_0001"

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    assert (await topup_service.handle_notify(headers, body))[0] == 200
    call = topup_service._capture.calls[0]
    assert call["credit_type"] == "welcome_credit"  # 福利仍限次
    # 存量 welcome 单历史入的是美元额度 (¥0.01 促销, 非汇率折算) → 走 USD 钱包
    assert call["amount_usd"] == 1.0
    assert call["currency"] == "usd"
