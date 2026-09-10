"""QA 补充测试 (严过关) — 决策 4 404 透出 / 幂等竞态 / 金额核对边界 / 网络错误重试 / HTTP 层语义。

新增测试, 不覆盖工程师自带用例; 重点暴露状态机边界与并发行为:
  1. 决策 4: 置 tier 404 (api_key not found) → 回调应答 SUCCESS 终止重试 → 轮询 HTTP 200 + ok:false + 可读错误
  2. NEED_RETRY (5xx) → 微信重试 → 置 tier 404: 状态机是否翻回 SUCCESS (决策 4 语义)
  3. 并发重复回调: 是否严格只置一次 tier
  4. 金额缺失/非数字 → 400 不置 tier; currency 不匹配的当前行为记录
  5. HTTP 层: 轮询 404 透出 / 订单不存在
  6. internal 网络错误 / 401 → 网关 500 + NEED_RETRY (微信重试)
  7. query_order 404 → NOTPAY; 微信下单失败 → 500 不落库
"""

from __future__ import annotations

import asyncio
import json

import pytest

from conftest import (
    API_V3_KEY,
    MCH_ID,
    build_notify,
    FakeInternal,
)
from internal_client import InternalSetTierClient, SetTierResult
from models import Order
from order_service import PaymentService
from wechat_pay import NativeOrderResp, WechatPayError

OUT_TRADE_NO = "VD12345678901234567890"
API_KEY = "vibedollar_test0000000000"


@pytest.fixture
def service(store, wechat, settings):
    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)
    svc._fake_internal = fake_internal
    return svc


def _seed_order(store, out_trade_no=OUT_TRADE_NO, amount_cents=13680, tier="starter",
                api_key=API_KEY) -> Order:
    order = Order(
        out_trade_no=out_trade_no,
        api_key=api_key,
        email="buyer@example.com",
        tier=tier,
        amount_cents=amount_cents,
        status="NOTPAY",
        created_at="2026-08-10T10:00:00",
    )
    store.create(order)
    return order


async def _notify_ok(service, store, rsa_keypair, settings, out_trade_no=OUT_TRADE_NO,
                     amount_cents=13680, transaction_id="4200001", app_id=None):
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=out_trade_no, transaction_id=transaction_id,
        mch_id=MCH_ID, app_id=app_id or settings.app_id, amount_cents=amount_cents,
    )
    return await service.handle_notify(headers, body)


# ── 决策 4: NEED_RETRY → 404 状态机回翻 ────────────────────


async def test_need_retry_then_api_key_not_found_flips_to_success(
    service, store, rsa_keypair, settings
):
    """回归: 置 tier 5xx → NEED_RETRY; 微信重试后置 tier 404 (决策 4)。

    预期: 订单应翻回 SUCCESS + last_error='api_key not found' (钱已收, tier 未置,
    回调已应答 SUCCESS 终止微信重试), 轮询返回 HTTP 200 + ok:false +
    "api_key not found: 请联系服务方处理", status=SUCCESS。
    """
    service._fake_internal.result = SetTierResult(ok=False, status_code=500, error="internal error")
    _seed_order(store)
    status1, _ = await _notify_ok(service, store, rsa_keypair, settings)
    assert status1 == 500  # 第一次: 可重试失败 → 微信重试
    order = store.get(OUT_TRADE_NO)
    assert order.status == "NEED_RETRY"

    # 微信重试回调, 此时置 tier 返回 404 (api_key 在境外 DB 不存在)
    service._fake_internal.result = SetTierResult(ok=False, status_code=404, error="api_key not found")
    status2, resp2 = await _notify_ok(service, store, rsa_keypair, settings)
    # 决策 4: 回调应答 SUCCESS 终止微信重试
    assert status2 == 200 and resp2 == {"code": "SUCCESS"}

    order = store.get(OUT_TRADE_NO)
    # 期望: 订单保持 SUCCESS (钱已收), last_error 标记 404, 不再处于 NEED_RETRY
    assert order.status == "SUCCESS", (
        f"期望 NEED_RETRY 翻回 SUCCESS (决策 4), 实际 status={order.status!r}"
    )
    assert order.last_error == "api_key not found"
    assert order.tier_applied is False

    # 轮询: HTTP 200 + ok:false + 可读错误 + status=SUCCESS
    poll_status, poll = await service.get_order_status(OUT_TRADE_NO)
    assert poll_status == 200
    assert poll["ok"] is False
    assert poll["status"] == "SUCCESS"
    assert "api_key not found: 请联系服务方处理" in poll["error"]

    # 重复回调仍应答 SUCCESS, 不再重复置 tier
    status3, _ = await _notify_ok(service, store, rsa_keypair, settings)
    assert status3 == 200
    assert len(service._fake_internal.calls) == 2  # 5xx 一次 + 404 一次


# ── 并发重复回调: 严格幂等 ──────────────────────────────────


class SlowInternal(FakeInternal):
    """置 tier 挂起 20ms, 让并发回调协程交错 (复现竞态)。"""

    async def set_tier(self, api_key: str, tier: str, provider_sub_id: str = "") -> SetTierResult:
        await asyncio.sleep(0.02)
        self.calls.append((api_key, tier, provider_sub_id))
        return self.result


async def test_concurrent_duplicate_notify_single_set_tier(
    store, wechat, settings, rsa_keypair
):
    """并发双回调同一订单: 期望只置一次 tier (架构 §7.5 '重复回调不重复置 tier')。"""
    slow = SlowInternal()
    svc = PaymentService(store, wechat, slow, settings)
    _seed_order(store)

    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=OUT_TRADE_NO, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=13680,
    )
    r1, r2 = await asyncio.gather(
        svc.handle_notify(headers, body),
        svc.handle_notify(headers, body),
    )
    assert r1[0] == 200 and r2[0] == 200

    order = store.get(OUT_TRADE_NO)
    assert order.status == "SUCCESS"
    assert order.tier_applied is True
    # 严格幂等: 重复回调不重复置 tier
    assert len(slow.calls) == 1, (
        f"并发重复回调应只置一次 tier, 实际 {len(slow.calls)} 次 (重复置 tier 虽幂等但违背 §7.5)"
    )


# ── 金额核对边界 ────────────────────────────────────────────


async def test_notify_amount_missing_400(store, service, rsa_keypair, settings):
    """解密后 amount.total 缺失/非数字 → 400, 不置 tier。"""
    _seed_order(store)

    # 构造 amount 缺失的加密 resource (手工构造)
    from conftest import encrypt_resource
    import base64

    resource_payload = {
        "out_trade_no": OUT_TRADE_NO,
        "transaction_id": "4200001",
        "mchid": MCH_ID,
        "appid": settings.app_id,
        "amount": {},  # total 缺失
    }
    resource = encrypt_resource(API_V3_KEY, resource_payload)
    body = json.dumps({
        "id": "EV-1", "event_type": "TRANSACTION.SUCCESS",
        "resource_type": "encrypt-resource", "resource": resource,
    }, separators=(",", ":"))
    from conftest import sign_notify_body
    ts, nc, sig = sign_notify_body(rsa_keypair["private_key"], body)
    headers = {"wechatpay-signature": sig, "wechatpay-timestamp": ts, "wechatpay-nonce": nc}

    status, resp = await service.handle_notify(headers, body)
    assert status == 400
    assert "金额不一致" in resp.get("message", "")
    assert store.get(OUT_TRADE_NO).status == "NOTPAY"
    assert len(service._fake_internal.calls) == 0


async def test_notify_currency_mismatch_current_behavior(store, service, rsa_keypair, settings):
    """当前行为记录: 只核对 total, 不核对 currency (已知风险, 文档化)。

    微信回调 currency=USD 与本地 CNY 不一致时, 当前实现不拦截 (仍置 tier)。
    若产品要求严格货币核对, 需源码增加检查。
    """
    _seed_order(store)
    # 手工构造 currency=USD 但 total 一致的密文
    from conftest import encrypt_resource, sign_notify_body
    import base64

    resource_payload = {
        "out_trade_no": OUT_TRADE_NO,
        "transaction_id": "4200001",
        "mchid": MCH_ID,
        "appid": settings.app_id,
        "amount": {"total": 13680, "currency": "USD"},  # 货币不一致
    }
    resource = encrypt_resource(API_V3_KEY, resource_payload)
    body = json.dumps({
        "id": "EV-1", "event_type": "TRANSACTION.SUCCESS",
        "resource_type": "encrypt-resource", "resource": resource,
    }, separators=(",", ":"))
    ts, nc, sig = sign_notify_body(rsa_keypair["private_key"], body)
    headers = {"wechatpay-signature": sig, "wechatpay-timestamp": ts, "wechatpay-nonce": nc}

    status, _ = await service.handle_notify(headers, body)
    # 记录当前实现: currency 不核对, 置 tier 照常
    assert status == 200
    assert len(service._fake_internal.calls) == 1


# ── HTTP 层: 决策 4 轮询透出 ────────────────────────────────


def test_http_poll_after_404_ok_false_200(store, wechat, settings, rsa_keypair):
    """HTTP 层: 置 tier 404 → 轮询 HTTP 200 + body ok:false + 可读错误 (决策 4)。"""
    from app import app
    from fastapi.testclient import TestClient

    fake_internal = FakeInternal()
    fake_internal.result = SetTierResult(ok=False, status_code=404, error="api_key not found")
    svc = PaymentService(store, wechat, fake_internal, settings)

    _seed_order(store)
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no=OUT_TRADE_NO, transaction_id="4200001",
        mch_id=MCH_ID, app_id=settings.app_id, amount_cents=13680,
    )
    # 注意: TestClient.__enter__ 会执行 lifespan (覆盖 app.state), 必须在进入后再注入
    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True

        r = client.post("/api/pay/notify", content=body, headers=headers)
        assert r.status_code == 200 and r.json() == {"code": "SUCCESS"}

        poll = client.get(f"/api/pay/orders/{OUT_TRADE_NO}")
        assert poll.status_code == 200  # 决策 4: 错误透出给客户端, 而非 HTTP 5xx
        data = poll.json()
        assert data["ok"] is False
        assert data["status"] == "SUCCESS"
        assert "api_key not found: 请联系服务方处理" in data["error"]


def test_http_poll_order_not_found_404(store, wechat, settings):
    """HTTP 层: 轮询不存在的订单 → 404。"""
    from app import app
    from fastapi.testclient import TestClient

    fake_internal = FakeInternal()
    svc = PaymentService(store, wechat, fake_internal, settings)

    with TestClient(app) as client:
        app.state.service = svc
        app.state.configured = True

        r = client.get("/api/pay/orders/VD_NO_SUCH_ORDER")
        assert r.status_code == 404
        assert r.json()["ok"] is False


# ── internal 网络错误 / 401 → 网关 500 + NEED_RETRY ─────────


async def test_internal_client_network_error_maps_retry(store, wechat, settings, rsa_keypair):
    """internal 网络错误 (status_code=0) → 回调 500, 订单 NEED_RETRY, 微信重试。"""
    import httpx

    def _raise_transport(request):
        raise httpx.ConnectError("boom", request=request)

    transport = httpx.MockTransport(_raise_transport)
    internal = InternalSetTierClient("http://internal.test", "tok", http_client=httpx.AsyncClient(transport=transport))
    svc = PaymentService(store, wechat, internal, settings)
    _seed_order(store)

    status, _ = await _notify_ok(svc, store, rsa_keypair, settings)
    assert status == 500
    order = store.get(OUT_TRADE_NO)
    assert order.status == "NEED_RETRY"
    assert "network error" in order.last_error


async def test_internal_client_401_maps_retry(store, wechat, settings, rsa_keypair):
    """internal 401 (token 错误) → 可重试 → 网关 500 + NEED_RETRY。"""
    import httpx

    def _handler(request):
        return httpx.Response(401, json={"ok": False, "error": "unauthorized"})

    internal = InternalSetTierClient(
        "http://internal.test", "wrong-token",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    svc = PaymentService(store, wechat, internal, settings)
    _seed_order(store)

    status, _ = await _notify_ok(svc, store, rsa_keypair, settings)
    assert status == 500
    assert store.get(OUT_TRADE_NO).status == "NEED_RETRY"


# ── 微信侧查询/下单边界 ─────────────────────────────────────


async def test_wechat_query_order_404_maps_notpay(wechat, settings, rsa_keypair, store, monkeypatch):
    """query_order 收到微信 404 (订单不存在) → 映射 NOTPAY (不抛错)。"""
    import httpx

    async def _fake_get(url, headers):
        return httpx.Response(404)

    monkeypatch.setattr(wechat._http, "get", _fake_get)
    assert await wechat.query_order("VD1") == "NOTPAY"


async def test_create_payment_wechat_down_500_no_order(service, wechat, monkeypatch, store):
    """微信统一下单失败 → 网关 500, 不落库 (无残留 NOTPAY 订单)。"""
    async def _boom(out_trade_no, description, amount_cents, time_expire=None):
        raise WechatPayError("wx api down")

    monkeypatch.setattr(wechat, "create_native_order", _boom)
    status, resp = await service.create_payment(API_KEY, "buyer@example.com", "starter")
    assert status == 500
    assert resp["ok"] is False
    # 不应有订单落库
    from db import OrderStore
    import sqlite3
    conn = sqlite3.connect(store.db_path)
    count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    conn.close()
    assert count == 0


async def test_get_order_status_need_retry_error(store, service, rsa_keypair, settings):
    """NEED_RETRY 轮询: HTTP 200 + ok:false + 错误信息 (前端可展示)。"""
    service._fake_internal.result = SetTierResult(ok=False, status_code=500, error="internal error")
    _seed_order(store)
    await _notify_ok(service, store, rsa_keypair, settings)

    poll_status, poll = await service.get_order_status(OUT_TRADE_NO)
    assert poll_status == 200
    assert poll["ok"] is False
    assert poll["status"] == "NEED_RETRY"
    assert "置tier失败" in poll["error"] or "set_tier failed" in poll["error"]


# ── 真实 API 兼容: time_expire RFC3339 (生产 PARAM_ERROR 回归) ──


async def test_create_native_order_time_expire_rfc3339(settings):
    """回归: 微信支付 v3 要求 time_expire 为 RFC3339 且带时区偏移 (如 +08:00)。

    生产曾用紧凑格式 yyyyMMddHHmmss (20260810150040) 被真实 API 以 PARAM_ERROR 拒绝;
    本地 mock (fake_create_native_order 不校验格式) 未暴露此问题。
    通过 MockTransport 捕获真实请求体, 断言:
      1. time_expire 匹配 RFC3339 正则 `YYYY-MM-DDTHH:MM:SS±HH:MM`
      2. 后缀为 +08:00 (北京时间固定 UTC+8)
      3. 为下单时刻 30 分钟后 (±1 分钟容差)
    """
    import re
    from datetime import datetime, timedelta, timezone

    import httpx

    from wechat_pay import WechatPayClient

    rfc3339_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
    captured: dict[str, dict] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "prepay_id": "prepay_rfc3339",
                "code_url": "weixin://wxpay/bizpayurl?pr=RFC3339",
            },
        )

    client = WechatPayClient(
        mch_id=settings.mch_id,
        app_id=settings.app_id,
        api_v3_key=settings.api_v3_key,
        api_client_cert_path=settings.api_client_cert_path,
        cert_serial_no=settings.cert_serial_no,
        pub_key_path=settings.pub_key_path,
        pub_key_id=settings.pub_key_id,
        notify_url=settings.notify_url,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )

    resp = await client.create_native_order(
        "VD_RFC3339_REGRESSION", "vibedollar regression", 100
    )
    assert resp.code_url == "weixin://wxpay/bizpayurl?pr=RFC3339"

    time_expire = captured["body"]["time_expire"]
    assert isinstance(time_expire, str), f"time_expire 应为字符串, 实际: {time_expire!r}"
    assert rfc3339_re.match(time_expire), (
        f"time_expire 应为 RFC3339 格式, 实际: {time_expire!r}"
    )
    assert time_expire.endswith("+08:00"), (
        f"time_expire 应带 +08:00 时区偏移, 实际: {time_expire!r}"
    )

    # 解析 RFC3339 (datetime.fromisoformat 支持 +08:00 偏移) 并断言为 30 分钟后
    expire_dt = datetime.fromisoformat(time_expire)
    now_dt = datetime.now(timezone(timedelta(hours=8)))
    delta_seconds = (expire_dt - now_dt).total_seconds()
    assert 29 * 60 <= delta_seconds <= 31 * 60, (
        f"time_expire 应为下单 30 分钟后, 实际相差 {delta_seconds:.0f}s"
    )
