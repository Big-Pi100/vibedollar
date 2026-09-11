"""自由充值 (v1.1) Creem 渠道全流程测试。

覆盖 (设计 §1.2 / §7 T03 验收):
  - checkout: plan=topup 白名单放行 → variant_topup_id; 未配置 variant 抛 ValueError
  - CheckoutService / App 端点: topup checkout 创建成功 (metadata.plan=topup, 不传金额)
  - webhook 分流: plan=topup → _apply_topup (不置 tier, 走 add_credit)
  - 实付金额提取 _extract_paid_amount: 多候选字段 amount/total/amount_paid/payment.amount
    + 字符串数字; 全部缺失 → None (告警人工核查, 不加钱, 回 200)
  - 范围校验: 99/100/20000/20001 分 (=$0.99/$1/$200/$200.01) 边界; 超范围 → 告警人工退款, 不加钱, 回 200
  - 入账: amount_usd=实付 (round 6)、credit_type=''、provider='creem'、
    provider_sub_id=event sub id
  - 幂等: 同 event_id 重发只处理一次; status 事件对 topup 跳过 (recorded)
  - 错误语义: 404 → api_key_not_found (告警人工退款, 不重试); 5xx/网络 → 500 可重试

零网络: Creem API 用 httpx.MockTransport, internal_api 用 FakeInternal。
"""

from __future__ import annotations

import json

import httpx
import pytest

from creem_payment.checkout_service import CheckoutService
from creem_payment.creem import CreemCheckoutClient
from creem_payment.internal_client import SetTierResult
from creem_payment.tests.conftest import API_KEY, SECRET, build_webhook

CREEM_URL = "https://checkout.creem.io/test-topup-checkout"
TOPUP_VARIANT = "variant_topup_test"

TOPUP_OBJ = {
    "id": "checkout_topup_001",
    "status": "completed",
    "metadata": {"api_key": API_KEY, "plan": "topup"},
    "amount": 500,   # 分: $5
}


# ── 实付金额提取 (_extract_paid_amount) ─────────────────────


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        # 2026-09-11 修正 (review-pay P0-1): Creem 金额字段是**最小单位(分)** ——
        # 生产真实报文实证: 产品标价 $1.00 → order.amount = 100 / product.price = 100。
        # 所以这里全部按"分"给值, 期望值是"元"。
        ({"amount": 500}, 5.0),                      # 首选字段 amount (500 分 = $5)
        ({"total": 1000}, 10.0),                     # 候选 total
        ({"amount_paid": 2000}, 20.0),               # 候选 amount_paid
        ({"payment": {"amount": 3000}}, 30.0),       # 嵌套 payment.amount
        ({"amount": "750"}, 7.5),                    # 字符串数字兼容
        ({"total": 800}, 8.0),                       # int 金额
        ({"foo": "bar"}, None),                      # 全部缺失 → None
        ({"amount": "not-a-number"}, None),          # 非法字符串 → None
        ({"amount": 0}, 0.0),                        # 数值 0 可提取 (范围校验拦截)
    ],
)
def test_extract_paid_amount(obj, expected):
    from creem_payment.webhook_service import WebhookService

    assert WebhookService._extract_paid_amount(obj) == expected


# 2026-08-21 生产真实报文 (Welcome Credit, mode=prod, 标价 $1.00) 的金额结构快照
REAL_CHECKOUT_OBJ = {
    "object": "checkout",
    "id": "ch_1yG72PxdVLrz6ltYQVBAiv",
    "status": "completed",
    "order": {
        "object": "order",
        "id": "ord_3OyrmsM3df4wSgLTQ2KYpH",
        "amount": 100,
        "amount_paid": 100,
        "amount_due": 100,
        "sub_total": 100,
        "tax_amount": 0,
        "currency": "USD",
        "type": "onetime",
        "status": "paid",
    },
    "product": {"id": "prod_x", "price": 100, "currency": "USD", "billing_type": "onetime"},
}


@pytest.mark.parametrize(
    ("cents", "expected_usd"),
    [(100, 1.0), (500, 5.0), (2000, 20.0), (20000, 200.0), (50, 0.5), (99, 0.99)],
)
def test_extract_paid_amount_reads_order_amount_in_cents(cents, expected_usd):
    """金额在 `object.order.*` 且以分为单位 —— 旧实现两条都错 (取不到 / 100×)。"""
    from creem_payment.webhook_service import WebhookService

    obj = {"object": "checkout", "order": {"amount": cents, "amount_paid": cents, "currency": "USD"}}
    assert WebhookService._extract_paid_amount(obj) == expected_usd


def test_extract_paid_amount_real_prod_payload_is_one_dollar():
    """用 2026-08-21 的真实报文结构: $1.00 的订单必须提取出 1.0 而不是 None / 100。"""
    from creem_payment.webhook_service import WebhookService

    assert WebhookService._extract_paid_amount(REAL_CHECKOUT_OBJ) == 1.0
    assert WebhookService._raw_amount_fields(REAL_CHECKOUT_OBJ)["order.amount"] == 100


def test_raw_amount_fields_dumps_candidates_for_alerts():
    """金额缺失/超范围告警要带上原始字段, 便于一眼看出单位语义变化。"""
    from creem_payment.webhook_service import WebhookService

    raw = WebhookService._raw_amount_fields(REAL_CHECKOUT_OBJ)
    assert raw["order.amount"] == 100 and raw["product.price"] == 100
    assert raw["order.currency"] == "USD"


async def test_extract_paid_amount_prefers_first_present(webhook_ctx):
    """多字段同时存在时按候选顺序取第一个有效值 (amount 优先)。"""
    obj = {"amount": 500, "total": 600, "amount_paid": 700, "payment": {"amount": 800}}  # 分
    raw, headers = build_webhook(
        SECRET, "checkout.completed",
        obj={**TOPUP_OBJ, **obj},
        event_id="evt_topup_prio_1",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_credited"
    assert webhook_ctx["internal"].calls[0]["amount_usd"] == 5.0


# ── webhook 分流: plan=topup → _apply_topup ─────────────────


async def test_topup_checkout_completed_credits(webhook_ctx):
    """checkout.completed(plan=topup, order.amount=500 分) → add_credit (amount_usd=5.0, credit_type='')。

    P1-2 修复: 幂等键统一为 checkout id (object.id), 而非嵌套 subscription id —
    保证与 subscription.* 事件映射到同一 key, 由 internal UNIQUE 去重。
    """
    raw, headers = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_topup_1",
            "status": "completed",
            "subscription": {"id": "sub_topup_1"},
            "metadata": {"api_key": API_KEY, "plan": "topup"},
            "amount": 500,   # 分: $5
        },
        event_id="evt_topup_cc_1",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_credited"
    assert webhook_ctx["internal"].calls == [
        {
            "api_key": API_KEY,
            "amount_usd": 5.0,
            "provider_sub_id": "checkout_topup_1",  # 统一幂等键 = checkout id
            "provider": "creem",
            "credit_type": "",
        }
    ]
    # 不置 tier / 不写 subscriptions (topup 与订阅解耦)
    assert webhook_ctx["subs"].get_by_provider_sub_id("sub_topup_1") is None


async def test_topup_subscription_active_credits(webhook_ctx):
    """subscription.active(plan=topup) → add_credit; 引用 checkout id → 与 checkout.completed 同键。"""
    obj = {
        "id": "sub_topup_001",
        "status": "active",
        "checkout_id": "checkout_topup_001",  # P1-2: subscription 事件引用同一 checkout
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "total": 1000,   # 分: $10
    }
    raw, headers = build_webhook(SECRET, "subscription.active", obj=obj, event_id="evt_topup_act_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_credited"
    # 幂等键与 checkout.completed 对齐 (同一 checkout id), 杜绝双事件双入账
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == "checkout_topup_001"
    assert webhook_ctx["internal"].calls[0]["provider"] == "creem"
    assert webhook_ctx["internal"].calls[0]["credit_type"] == ""
    # 有 checkout 引用 → 不产生"缺 checkout 引用"告警
    assert not any("缺 checkout 引用" in msg for msg, _ in webhook_ctx["alerts"])


async def test_topup_subscription_update_active_credits(webhook_ctx):
    """subscription.update(status=active, plan=topup) → add_credit (引用 checkout id 同键)。"""
    obj = {
        "id": "sub_topup_upd_1",
        "status": "active",
        "checkout_id": "checkout_topup_upd_1",  # P1-2: 同一 checkout 引用
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "amount_paid": 2000,   # 分: $20
    }
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_topup_upd_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_credited"
    assert webhook_ctx["internal"].calls[0]["amount_usd"] == 20.0
    assert webhook_ctx["internal"].calls[0]["credit_type"] == ""
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == "checkout_topup_upd_1"


# ── 范围校验边界 (99/100/20000/20001 分) ────────────────────


@pytest.mark.parametrize(
    ("paid", "expected_summary"),
    [
        (99, "topup_amount_out_of_range"),   # 低于 $1 → 告警人工退款
        (100, "topup_credited"),               # 最低 $1 边界 → 入账
        (20000, "topup_credited"),               # 最高 $200 边界 (20000 分) → 入账
        (20001, "topup_amount_out_of_range"),   # 超过 $200 (20001 分) → 告警人工退款
    ],
)
async def test_topup_amount_range(webhook_ctx, paid, expected_summary):
    obj = dict(TOPUP_OBJ)
    obj["id"] = f"checkout_topup_{paid}"
    obj["amount"] = paid
    raw, headers = build_webhook(
        SECRET, "checkout.completed", obj=obj, event_id=f"evt_topup_range_{paid}"
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == expected_summary
    if expected_summary == "topup_credited":
        assert webhook_ctx["internal"].calls[0]["amount_usd"] == pytest.approx(paid / 100)   # paid 是分
    else:
        assert webhook_ctx["internal"].calls == []  # 不加钱
        assert any("退款" in msg for msg, _ in webhook_ctx["alerts"])  # 告警人工退款


async def test_topup_amount_missing_alerts_no_credit(webhook_ctx):
    """实付金额字段缺失 → topup_amount_missing, 告警人工核查, 不加钱, 回 200。"""
    obj = {
        "id": "checkout_topup_nomoney",
        "status": "completed",
        "metadata": {"api_key": API_KEY, "plan": "topup"},
    }
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_topup_nomoney_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_amount_missing"
    assert webhook_ctx["internal"].calls == []
    assert any("实付金额字段缺失" in msg for msg, _ in webhook_ctx["alerts"])


# ── 幂等 / 状态事件跳过 ─────────────────────────────────────


async def test_topup_duplicate_event_id_processed_once(webhook_ctx):
    """同 event_id 重发 (topup 成功处理过) → 200 duplicate, 不重复调 add_credit。"""
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=TOPUP_OBJ, event_id="evt_topup_dup_evt")
    s1, r1 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s1 == 200 and r1["summary"] == "topup_credited"

    s2, r2 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s2 == 200
    assert r2["duplicate"] is True
    assert len(webhook_ctx["internal"].calls) == 1  # 只处理一次


async def test_topup_idempotent_duplicate_no_refund_alert(webhook_ctx):
    """add_credit 幂等命中 (duplicate=true, reason=idempotent) → 200 topup_duplicate, 不告警退款。"""
    webhook_ctx["internal"].result = SetTierResult(
        ok=True, status_code=200, credit_added=False, duplicate=True, reason="idempotent"
    )
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=TOPUP_OBJ, event_id="evt_topup_idem_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_duplicate"
    assert not any("退款" in msg for msg, _ in webhook_ctx["alerts"])


@pytest.mark.parametrize(
    "event_name",
    [
        "subscription.scheduled_cancel",
        "subscription.canceled",
        "subscription.past_due",
        "subscription.unpaid",
        "subscription.expired",
        "subscription.paused",
    ],
)
async def test_topup_status_event_skipped(webhook_ctx, event_name):
    """状态事件对 topup 跳过 → 'recorded': 不标状态、不调 internal、不告警。"""
    obj = {
        "id": "sub_topup_001",
        "status": "active",
        "metadata": {"api_key": API_KEY, "plan": "topup"},
    }
    raw, headers = build_webhook(
        SECRET, event_name, obj=obj, event_id=f"evt_topup_{event_name.replace('.', '_')}"
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "recorded"
    assert webhook_ctx["internal"].calls == []
    assert webhook_ctx["alerts"] == []
    assert webhook_ctx["subs"].get_by_provider_sub_id("sub_topup_001") is None


async def test_topup_update_status_event_skipped(webhook_ctx):
    """subscription.update 状态类 (canceled 等) 对 topup → 'recorded'。"""
    obj = {
        "id": "sub_topup_001",
        "status": "canceled",
        "metadata": {"api_key": API_KEY, "plan": "topup"},
    }
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_topup_upd_cancel")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "recorded"
    assert webhook_ctx["internal"].calls == []
    assert webhook_ctx["alerts"] == []


# ── 错误语义 ────────────────────────────────────────────────


async def test_topup_missing_sub_id(webhook_ctx):
    """topup 事件无 checkout/subscription id → missing_sub_id, 不调 internal。"""
    obj = {"id": "", "metadata": {"api_key": API_KEY, "plan": "topup"}, "amount": 500}
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_topup_nosub_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "missing_sub_id"
    assert webhook_ctx["internal"].calls == []
    assert any("缺少" in msg for msg, _ in webhook_ctx["alerts"])


async def test_topup_api_key_not_found(webhook_ctx):
    """add_credit 404 → api_key_not_found, 回 200 (人工核查退款, 不重试)。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=404, error="api_key not found")
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=TOPUP_OBJ, event_id="evt_topup_404_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "api_key_not_found"
    assert any("api_key not found" in msg for msg, _ in webhook_ctx["alerts"])


async def test_topup_internal_network_error_retryable(webhook_ctx):
    """add_credit 网络错误 (status_code=0) → 500 + pending, 让 Creem 重试。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=0, error="network error")
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=TOPUP_OBJ, event_id="evt_topup_retry_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert "retryable" in resp["error"]
    rec = webhook_ctx["events"].get("evt_topup_retry_1")
    assert rec is not None and rec["summary"] == "pending"


# ── checkout 创建: plan=topup → variant_topup_id ────────────


def _mock_creem_client(captured: dict):
    """MockTransport 的 CreemCheckoutClient, 含 topup variant。"""
    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": "checkout_test", "checkout_url": CREEM_URL})

    return CreemCheckoutClient(
        "creem_test_key",
        {
            "starter": "variant_starter_test",
            "pro": "variant_pro_test",
            "welcome_credit": "variant_welcome_credit_test",
            "topup": TOPUP_VARIANT,
        },
        api_base="https://api.creem.io",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )


async def test_create_checkout_topup_variant_mapping():
    """topup plan → topup PWYW variant id; metadata.plan=topup; 不传金额字段。"""
    captured: dict = {}
    client = _mock_creem_client(captured)
    url = await client.create_checkout(
        API_KEY, "topup", "https://vibedollar.net/upgrade-success?plan=topup"
    )
    assert url == CREEM_URL
    assert captured["body"]["product_id"] == TOPUP_VARIANT
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "topup"}
    # PWYW: 创建 checkout 不传金额, 用户到 Creem 页面输入
    assert "amount" not in captured["body"]


async def test_create_checkout_topup_missing_variant_raises():
    """plan=topup 合法但 variant id 未配置 → ValueError (S6 不静默)。"""
    client = CreemCheckoutClient(
        "creem_test_key",
        {"starter": "variant_starter_test"},  # topup 未配置
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(201, json={}))),
    )
    with pytest.raises(ValueError):
        await client.create_checkout(API_KEY, "topup", "https://vibedollar.net/success")


async def test_checkout_service_topup_ok():
    """CheckoutService: plan=topup 白名单放行, success_url 自动拼 plan 参数。"""
    captured: dict = {}
    svc = CheckoutService(
        _mock_creem_client(captured),
        success_url="https://vibedollar.net/upgrade-success",
        cancel_url="https://vibedollar.net/pricing",
    )
    result = await svc.create_checkout("topup", API_KEY)
    assert result == {"ok": True, "url": CREEM_URL}
    assert captured["body"]["success_url"] == "https://vibedollar.net/upgrade-success?plan=topup"
    assert captured["body"]["metadata"] == {"api_key": API_KEY, "plan": "topup"}


async def test_config_variant_id_for_topup(settings):
    """Settings.variant_id_for('topup') → variant_topup_id; 未配置抛 RuntimeError。"""
    settings.variant_topup_id = TOPUP_VARIANT
    assert settings.variant_id_for("topup") == TOPUP_VARIANT

    settings.variant_topup_id = ""
    with pytest.raises(RuntimeError):
        settings.variant_id_for("topup")


async def test_config_price_usd_for_topup_raises(settings):
    """price_usd_for('topup') 不适用 (PWYW 无固定价) → ValueError。"""
    with pytest.raises(ValueError):
        settings.price_usd_for("topup")
