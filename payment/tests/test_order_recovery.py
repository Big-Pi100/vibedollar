"""P1-1 修复测试: 微信回调业务动作中断 → 订单自动恢复 (NEED_RETRY + 轮询补偿)。

覆盖 (docs/review-pay.md P1-1, 2026-08 修复):
  - _apply_tier_flow 抛未捕获异常 → 订单置 NEED_RETRY (而非卡 SUCCESS+tier_applied=0),
    回调仍回 200 (微信不再重试, 避免重复处理)
  - 轮询路径: NEED_RETRY 订单 → 触发补偿重试 → 成功恢复 SUCCESS+tier_applied=1
  - 轮询路径: 卡死 SUCCESS+tier_applied=0 (模拟进程被杀) → 触发补偿重试 → 恢复
  - 回调恢复分支: SUCCESS+tier_applied=0 (非 api_key not found) 再次回调 → 重试
  - api_key not found (决策 4) 订单不触发轮询重试 (保持人工核查语义)

零网络: 微信 API monkeypatch 假实现; 内部接口用 FakeInternal。
"""

from __future__ import annotations

import pytest

from conftest import API_V3_KEY, MCH_ID, build_notify, FakeInternal
from internal_client import SetTierResult
from models import Order
from order_service import PaymentService
from wechat_pay import NativeOrderResp, WechatPayClient

CODE_URL = "weixin://wxpay/bizpayurl?pr=RECOVERY"
API_KEY = "vibedollar_test0000000000"


@pytest.fixture
def service(store, wechat, settings, monkeypatch):
    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)
    svc._fake_internal = fake_internal

    async def fake_create_native_order(out_trade_no, description, amount_cents, time_expire=None):
        return NativeOrderResp(prepay_id="prepay_rec", code_url=CODE_URL)

    async def fake_query_order(out_trade_no):
        return "NOTPAY"

    monkeypatch.setattr(wechat, "create_native_order", fake_create_native_order)
    monkeypatch.setattr(wechat, "query_order", fake_query_order)
    return svc


def _seed_order(store, out_trade_no, *, status="NOTPAY", tier="starter",
                last_error="", tier_applied=False):
    """直接落库一个订单 (绕过 create_payment, 便于构造卡死状态)。"""
    store.create(
        Order(
            out_trade_no=out_trade_no,
            api_key=API_KEY,
            tier=tier,
            amount_cents=28080,
            status=status,
            last_error=last_error,
            tier_applied=tier_applied,
            paid_at="2026-08-13T00:00:00" if status != "NOTPAY" else "",
        )
    )


async def _notify(service, store, rsa_keypair, settings, out_trade_no, amount_cents=28080):
    """构造并发送一次合法微信回调, 返回 (http_status, resp)。"""
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=amount_cents,
    )
    return await service.handle_notify(headers, body)


# ── ① 未捕获异常 → NEED_RETRY + 回调 200 ────────────────────


async def test_unexpected_exception_marks_need_retry_and_200(
    service, store, rsa_keypair, settings, monkeypatch
):
    """_apply_tier_flow 抛未捕获异常 (模拟 SQLite 锁/进程被杀) → NEED_RETRY + 回 200。"""
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    out_trade_no = resp["out_trade_no"]

    orig_set_tier = service._fake_internal.set_tier

    async def boom(api_key, tier, provider_sub_id=""):
        raise RuntimeError("sqlite database is locked")

    monkeypatch.setattr(service._fake_internal, "set_tier", boom)

    notify_status, notify_resp = await _notify(service, store, rsa_keypair, settings, out_trade_no)
    # 回调仍 200 (微信不再重试, 避免重复处理)
    assert notify_status == 200 and notify_resp == {"code": "SUCCESS"}

    order = store.get(out_trade_no)
    assert order.tier_applied is False
    # 关键: 订单进入可重试状态 NEED_RETRY (而非卡 SUCCESS+tier_applied=0 假象)
    assert order.status == "NEED_RETRY"
    assert "apply_tier_flow error" in order.last_error

    # 修复 internal → 轮询触发补偿重试 → 成功恢复
    monkeypatch.setattr(service._fake_internal, "set_tier", orig_set_tier)
    service._fake_internal.result = SetTierResult(ok=True, status_code=200, error="")

    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is True

    order = store.get(out_trade_no)
    assert order.tier_applied is True
    assert order.last_error == ""


# ── ② 轮询补偿: NEED_RETRY → 成功恢复 ───────────────────────


async def test_poll_recovers_need_retry_order(service, store, rsa_keypair, settings):
    """置 tier 5xx → NEED_RETRY; 修复后轮询触发补偿重试 → SUCCESS+tier_applied=1。"""
    service._fake_internal.result = SetTierResult(ok=False, status_code=500, error="internal error")
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    out_trade_no = resp["out_trade_no"]

    notify_status, _ = await _notify(service, store, rsa_keypair, settings, out_trade_no)
    assert notify_status == 500  # 微信重试路径
    order = store.get(out_trade_no)
    assert order.status == "NEED_RETRY"

    # 修复 internal; 轮询 (不依赖微信重试) 触发补偿重试
    service._fake_internal.result = SetTierResult(ok=True, status_code=200, error="")
    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is True


# ── ③ 轮询补偿: 卡死 SUCCESS+tier_applied=0 (进程被杀) ───────


async def test_poll_recovers_stuck_success_order(service, store):
    """订单卡在 SUCCESS+tier_applied=0 (模拟 mark_paid 后进程被杀) → 轮询即恢复。"""
    out_trade_no = "VDSTUCK0000000000000001"
    _seed_order(store, out_trade_no, status="SUCCESS", tier_applied=False)

    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["status"] == "SUCCESS"
    assert poll["tier_applied"] is True

    order = store.get(out_trade_no)
    assert order.tier_applied is True
    assert order.last_error == ""
    assert len(service._fake_internal.calls) == 1


# ── ④ 回调不破坏并发幂等 (架构 §7.5): 卡死 SUCCESS 单靠回调不恢复 ──


async def test_callback_does_not_break_concurrent_idempotency(
    service, store, rsa_keypair, settings
):
    """卡死 SUCCESS+tier_applied=0 订单收到回调 → 仍回 200, 不触发 internal。

    恢复由轮询路径 / reconcile 定时任务执行; 回调路径保持 claimed 门闩语义
    (并发重复回调不重复置 tier, 架构 §7.5)。
    """
    out_trade_no = "VDSTUCK0000000000000002"
    _seed_order(store, out_trade_no, status="SUCCESS", tier_applied=False)

    notify_status, notify_resp = await _notify(service, store, rsa_keypair, settings, out_trade_no)
    assert notify_status == 200
    assert notify_resp == {"code": "SUCCESS"}
    assert len(service._fake_internal.calls) == 0  # 回调不重试 (恢复交给轮询/reconcile)

    # 随后轮询触发补偿重试 → 恢复
    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is True
    assert poll["tier_applied"] is True
    assert store.get(out_trade_no).tier_applied is True


# ── ⑤ api_key not found 不触发轮询重试 (决策 4 语义) ─────────


async def test_poll_does_not_retry_api_key_not_found(service, store):
    """SUCCESS+tier_applied=0 + last_error=api_key not found → 轮询不重试, 透出错误。"""
    out_trade_no = "VD404000000000000000001"
    _seed_order(store, out_trade_no, status="SUCCESS", tier_applied=False,
                last_error="api_key not found")

    poll_status, poll = await service.get_order_status(out_trade_no)
    assert poll_status == 200
    assert poll["ok"] is False
    assert "api_key not found" in poll["error"]
    assert len(service._fake_internal.calls) == 0  # 不重试 (人工核查语义)
