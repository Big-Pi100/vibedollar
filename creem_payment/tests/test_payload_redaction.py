"""P1-2 (review-sec 2026-09-11): webhook payload 入库前必须脱敏 api_key。

原实现只对 `creem_webhook_events.api_key` **列**做掩码, payload 原始报文整段落库 →
事件库一泄漏就是全部 Creem 渠道用户可用的 key。
"""
import json

FULL_KEY = "vibedollar_" + "a" * 48


def test_mask_payload_masks_data_object_metadata(webhook_ctx):
    svc = webhook_ctx["service"]
    payload = {
        "type": "checkout.completed",
        "data": {"object": {"id": "ch_1", "amount": 20.0,
                            "metadata": {"api_key": FULL_KEY, "email": "u@example.com"}}},
    }
    safe = svc._mask_payload(payload)
    md = safe["data"]["object"]["metadata"]
    assert FULL_KEY not in json.dumps(safe), "payload 里仍含完整 key"
    assert md["api_key"] != FULL_KEY and md["api_key"], "api_key 应被换成非空掩码"
    # 其它字段与排查所需信息保持原样
    assert safe["data"]["object"]["amount"] == 20.0
    assert md["email"] == "u@example.com"
    # 原始对象不被改动（业务处理仍用原 payload）
    assert payload["data"]["object"]["metadata"]["api_key"] == FULL_KEY


def test_mask_payload_masks_top_level_object_metadata(webhook_ctx):
    svc = webhook_ctx["service"]
    payload = {"type": "subscription.paid", "object": {"id": "sub_1", "metadata": {"api_key": FULL_KEY}}}
    safe = svc._mask_payload(payload)
    assert FULL_KEY not in json.dumps(safe)
    assert safe["object"]["metadata"]["api_key"] != FULL_KEY


def test_mask_payload_passthrough_without_metadata(webhook_ctx):
    svc = webhook_ctx["service"]
    payload = {"type": "subscription.canceled", "object": {"id": "sub_2", "status": "canceled"}}
    safe = svc._mask_payload(payload)
    assert safe["object"]["status"] == "canceled"


def test_both_record_call_sites_use_masked_payload():
    """守住"所有 record 调用都传脱敏报文"这个不变式（源码级断言，防回退）。"""
    import inspect

    from creem_payment import webhook_service

    src = inspect.getsource(webhook_service)
    marker = "self._events.record("
    n, idx = 0, 0
    while True:
        i = src.find(marker, idx)
        if i < 0:
            break
        window = src[i:i + 400]          # 多行调用也覆盖得到
        assert "safe_payload" in window, f"有 record 调用未使用脱敏 payload:\n{window[:200]}"
        n += 1
        idx = i + 1
    assert n >= 2, f"预期至少两处 record 调用, 实际 {n}"

