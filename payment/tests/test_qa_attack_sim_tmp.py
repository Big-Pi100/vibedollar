"""QA 独立攻击模拟 (临时文件, 不入库): 微信防篡改闭环 + 金额边界 fuzz。

验证目标 (设计 §6 S1/S2):
  - S2 少付多入账: 前端传 amount_cents 落库 → 回调金额核对 total_cents == order.amount_cents
    → 入账用落库金额换算 (amount_cents/720), 与回调报文/前端值解耦。
  - 攻击 1: 前端传 3600 落库 3600, 回调报文实付 1 分 → 必须 400 拒绝 (实付≠落库), 不加钱。
    (若实现错误地"用回调报文 1 分入账" 或 "无视回调报文直接入账 $5" 都算漏洞)
  - 攻击 2: 落库 100 分 (¥1), 回调报文伪造 3600 → 必须 400 拒绝, 不加钱。
    (若实现错误地"用回调报文 3600 入账 $5" 则构成"伪造回调多入账"漏洞)
  - 合法: 落库 3600 + 回调 3600 → 入账 $5.00 且 credit_type='' (入账值 = 落库/720)
  - 边界 fuzz: 0/负数/非数字/超上限 → 400 拒绝

Run: python -m pytest payment/tests/test_qa_attack_sim_tmp.py -q  (验证后删除本文件)
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import API_V3_KEY, MCH_ID, build_notify
from internal_client import InternalSetTierClient
from order_service import PaymentService
from wechat_pay import NativeOrderResp

API_KEY = "vibedollar_qaattack000000"
INTERNAL_TOKEN = "test-internal-token"
BASE_URL = "http://internal.test"
CODE_URL = "weixin://wxpay/bizpayurl?pr=QA_ATTACK"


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
def svc(store, wechat, settings, monkeypatch):
    capture = _CaptureInternal()
    s = PaymentService(store, wechat, capture.build(), settings)
    s._capture = capture

    async def fake_create(out_trade_no, description, amount_cents, time_expire=None):
        return NativeOrderResp(prepay_id="prepay_qa", code_url=CODE_URL)

    async def fake_query(out_trade_no):
        return "NOTPAY"

    monkeypatch.setattr(wechat, "create_native_order", fake_create)
    monkeypatch.setattr(wechat, "query_order", fake_query)
    return s


# ── 攻击 1: 前端传 3600, 回调报文实付 1 分 ─────────────────


async def test_attack_frontend_3600_notify_1_cent_rejected(svc, store, rsa_keypair, settings):
    """前端传 3600 落库 3600, 回调报文实付 1 分 → 400 金额不一致, 不加钱 (不能入账 $5.00)。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    assert status == 200
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="QA_ATTACK_1",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=1,
    )
    ns, nr = await svc.handle_notify(headers, body)
    assert ns == 400
    assert nr["message"] == "金额不一致"
    assert svc._capture.calls == []  # 未入账
    order = store.get(out_trade_no)
    assert order.status == "NOTPAY"  # 订单未标记成功


# ── 攻击 2: 落库 100 分, 回调报文伪造 3600 ─────────────────


async def test_attack_notify_3600_order_100_rejected(svc, store, rsa_keypair, settings):
    """落库 100 分 (¥1), 回调报文伪造 3600 → 400 金额不一致, 不加钱 (不能按回调报文多入账)。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=100)
    assert status == 200
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="QA_ATTACK_2",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    ns, nr = await svc.handle_notify(headers, body)
    assert ns == 400
    assert nr["message"] == "金额不一致"
    assert svc._capture.calls == []
    assert store.get(out_trade_no).status == "NOTPAY"


# ── 合法场景: 入账用落库金额 (防篡改闭环正确路径) ───────────


async def test_legit_stored_amount_used_for_credit(svc, store, rsa_keypair, settings):
    """合法: 落库 3600 + 回调 3600 → 入账 amount_usd=5.0 (落库值换算), credit_type=''。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=3600)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="QA_LEGIT_1",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=3600,
    )
    ns, _ = await svc.handle_notify(headers, body)
    assert ns == 200
    assert len(svc._capture.calls) == 1
    call = svc._capture.calls[0]
    assert call["amount_usd"] == pytest.approx(5.0)   # 3600/720
    assert call["credit_type"] == ""                  # 不限次
    assert call["provider"] == "wechat"
    assert call["provider_sub_id"] == out_trade_no
    assert store.get(out_trade_no).status == "SUCCESS"


async def test_legit_100_cents_credit_precision(svc, store, rsa_keypair, settings):
    """合法: ¥1 (100 分) → amount_usd = 0.138889 (round 6, 精度符合设计)。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=100)
    out_trade_no = resp["out_trade_no"]

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="QA_LEGIT_2",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=100,
    )
    assert (await svc.handle_notify(headers, body))[0] == 200
    assert svc._capture.calls[0]["amount_usd"] == pytest.approx(round(100 / 720, 6))


# ── 边界 fuzz: 金额 0/负数/非数字/超上限 ────────────────────


@pytest.mark.parametrize(
    ("bad", "err_substr"),
    [
        (None, "amount_cents required for topup"),
        ("abc", "invalid amount_cents"),
        (0, "out of range"),
        (-100, "out of range"),
        (99, "out of range"),
        (100001, "out of range"),
        (1_000_000, "out of range"),
        (10**9, "out of range"),
    ],
)
async def test_topup_fuzz_bad_amounts(svc, bad, err_substr):
    """金额 fuzz: 缺失/非数字/0/负数/越界 → 400 拒绝, 不发微信下单。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "topup", amount_cents=bad)
    assert status == 400
    assert resp["ok"] is False
    assert err_substr in resp["error"]
    assert not hasattr(svc, "_created") or svc._created == []


# ── 非 topup 订单金额不可用 (防止借订阅路径传金额) ──────────


async def test_subscription_amount_without_token_rejected(svc):
    """订阅 starter 传 amount_cents 但无 test_token → 403 (topup 专用放行不泄漏到订阅)。"""
    status, resp = await svc.create_payment(API_KEY, "buyer@example.com", "starter", amount_cents=3600)
    assert status == 403
    assert "test token" in resp["error"]
