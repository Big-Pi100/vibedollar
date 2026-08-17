"""13 类事件映射全覆盖测试 (mock internal_client + 临时 DB)。

覆盖 (架构 §4.2):
  支付事件: checkout.completed / subscription.active / subscription.paid → 置 tier
  状态事件: scheduled_cancel / canceled → marked_cancelled (tier 不变)
            past_due / unpaid → 标状态不降级
            expired → 标状态 (置 free 由 reconcile 做)
            paused → 标状态 + 告警
            update → 按 object.status 分发
  只记录:   trialing / refund.created / dispute.created
  异常:     未知事件回 200 / api_key not found 透出 / 5xx 网络失败返回 500 (可重试)
            / 双事件幂等 / 同 event_id 重发幂等
"""

from __future__ import annotations

import pytest

from creem_payment.internal_client import SetTierResult
from creem_payment.tests.conftest import (
    API_KEY,
    SECRET,
    SUB_ID,
    build_webhook,
)

# 标准 subscription 对象 (subscription 事件: object.id = subscription id)
SUB_OBJ = {
    "id": SUB_ID,
    "status": "active",
    "metadata": {"api_key": API_KEY, "plan": "pro"},
    "current_period_start": "2026-08-01T00:00:00Z",
    "current_period_end": "2026-09-01T00:00:00Z",
}


# ── 支付事件: 置 tier ───────────────────────────────────────


async def test_checkout_completed_sets_tier(webhook_ctx):
    raw, headers = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_123",
            "status": "completed",
            "subscription": {"id": SUB_ID},  # checkout 对象: sub id 在 object.subscription.id
            "metadata": {"api_key": API_KEY, "plan": "pro"},
        },
        event_id="evt_checkout_123",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    assert webhook_ctx["internal"].calls == [
        {"api_key": API_KEY, "tier": "pro", "provider_sub_id": SUB_ID, "provider": "creem"}
    ]


async def test_subscription_active_sets_tier(webhook_ctx):
    raw, headers = build_webhook(SECRET, "subscription.active", obj=SUB_OBJ, event_id="evt_active_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == SUB_ID
    assert webhook_ctx["internal"].calls[0]["provider"] == "creem"


async def test_subscription_paid_renews(webhook_ctx):
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_paid_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    # 续费: 同一 subscription id 幂等顺延
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == SUB_ID


# ── 状态事件: 标状态 (tier 不变) ────────────────────────────


@pytest.mark.parametrize(
    ("event_name", "expected_status", "expected_summary"),
    [
        ("subscription.scheduled_cancel", "cancelled", "marked_cancelled"),
        ("subscription.canceled", "cancelled", "marked_cancelled"),
        ("subscription.past_due", "past_due", "marked_past_due"),
        ("subscription.unpaid", "unpaid", "marked_unpaid"),
        ("subscription.expired", "expired", "marked_expired"),
        ("subscription.paused", "paused", "marked_paused"),
    ],
)
async def test_status_events_mark_only(webhook_ctx, event_name, expected_status, expected_summary):
    raw, headers = build_webhook(SECRET, event_name, obj=SUB_OBJ, event_id=f"evt_{event_name.replace('.', '_')}")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == expected_summary
    # internal_api 不被调用 (状态事件不置 tier)
    assert webhook_ctx["internal"].calls == []
    # subscriptions 状态已更新, tier 保留 pro (不降级)
    row = webhook_ctx["subs"].get_by_provider_sub_id(SUB_ID)
    assert row["status"] == expected_status
    assert row["tier"] == "pro"


async def test_status_event_no_internal_call(webhook_ctx):
    """标状态事件绝不触发 internal set_tier。"""
    raw, headers = build_webhook(SECRET, "subscription.canceled", obj=SUB_OBJ, event_id="evt_cancel_1")
    await webhook_ctx["service"].handle_event(raw, headers)
    assert webhook_ctx["internal"].calls == []


async def test_scheduled_cancel_keeps_period_end(webhook_ctx):
    """scheduled_cancel 只标 cancelled, period_end 保留 (用户用到当期结束)。"""
    raw, headers = build_webhook(SECRET, "subscription.scheduled_cancel", obj=SUB_OBJ, event_id="evt_sc_1")
    await webhook_ctx["service"].handle_event(raw, headers)
    row = webhook_ctx["subs"].get_by_provider_sub_id(SUB_ID)
    assert row["status"] == "cancelled"
    assert row["current_period_end"] == "2026-09-01T00:00:00"


async def test_status_event_missing_subscription_still_200(webhook_ctx):
    """订阅行不存在 (webhook 先于 active 到达): 标 0 行, 告警, 仍回 200。"""
    raw, headers = build_webhook(
        SECRET,
        "subscription.canceled",
        obj={"id": "sub_not_exist", "metadata": {"api_key": API_KEY, "plan": "pro"}},
        event_id="evt_cancel_none",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "marked_cancelled"
    assert any("订阅不存在" in msg for msg, _ in webhook_ctx["alerts"])


# ── subscription.update 按 status 分发 ──────────────────────


@pytest.mark.parametrize(
    ("status", "expected_summary"),
    [
        # P1-3 修复: update(active/paid) 是通用状态变更, 非支付事件 → 只同步状态
        # (marked_active), 不调 set_tier, 避免免费顺延订阅周期
        ("active", "marked_active"),
        ("paid", "marked_active"),
        ("canceled", "marked_cancelled"),
        ("cancelled", "marked_cancelled"),
        ("past_due", "marked_past_due"),
        ("unpaid", "marked_unpaid"),
        ("expired", "marked_expired"),
        ("paused", "marked_paused"),
        ("trialing", "recorded"),
        ("weird_status", "unhandled_status"),
    ],
)
async def test_subscription_update_dispatches_by_status(webhook_ctx, status, expected_summary):
    obj = dict(SUB_OBJ)
    obj["status"] = status
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id=f"evt_upd_{status}")
    resp_status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert resp_status == 200
    assert resp["summary"] == expected_summary
    # P1-3: active/paid 的 update 事件绝不触发 internal set_tier
    if status in ("active", "paid"):
        assert webhook_ctx["internal"].calls == []


# ── 只记录 / 告警事件 ───────────────────────────────────────


async def test_trialing_records_only(webhook_ctx):
    raw, headers = build_webhook(SECRET, "subscription.trialing", obj=SUB_OBJ, event_id="evt_trial_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "recorded"
    assert webhook_ctx["internal"].calls == []


async def test_refund_created_alert_only(webhook_ctx):
    raw, headers = build_webhook(SECRET, "refund.created", obj=SUB_OBJ, event_id="evt_refund_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "refund_recorded"
    assert webhook_ctx["internal"].calls == []  # 不自动降级
    assert any("退款事件" in msg for msg, _ in webhook_ctx["alerts"])


async def test_dispute_created_alert_only(webhook_ctx):
    raw, headers = build_webhook(SECRET, "dispute.created", obj=SUB_OBJ, event_id="evt_dispute_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "dispute_recorded"
    assert webhook_ctx["internal"].calls == []  # 不自动降级
    assert any("拒付事件" in msg for msg, _ in webhook_ctx["alerts"])


# ── 异常 / 边界 ─────────────────────────────────────────────


async def test_unknown_event_returns_200(webhook_ctx):
    """未知事件: 记录 unhandled 并回 200 (防 Creem 重试风暴)。"""
    raw, headers = build_webhook(SECRET, "payment.failed", obj={"id": "x"}, event_id="evt_unknown_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "unhandled"
    assert webhook_ctx["internal"].calls == []
    # 事件已记录
    assert webhook_ctx["events"].count() == 1


async def test_api_key_not_found_passthrough(webhook_ctx):
    """internal 404 → 记录 api_key_not_found, 回 200 (人工核查退款, 不重试)。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=404, error="api_key not found")
    raw, headers = build_webhook(SECRET, "subscription.active", obj=SUB_OBJ, event_id="evt_404_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "api_key_not_found"
    assert any("api_key not found" in msg for msg, _ in webhook_ctx["alerts"])


async def test_internal_network_error_returns_500_retryable(webhook_ctx):
    """internal 网络错误 (status_code=0) → 500 + pending, 让 Creem 重试。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=0, error="network error")
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_retry_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert "retryable" in resp["error"]
    # 事件记录为 pending (不算已处理)
    rec = webhook_ctx["events"].get("evt_retry_1")
    assert rec is not None and rec["summary"] == "pending"


async def test_retry_after_pending_succeeds(webhook_ctx):
    """第一次 500 (pending) → 修复后 Creem 重发同 event_id → 成功处理 (pending 不算重复)。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=0, error="network error")
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_retry_2")
    status, _ = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500

    # 修复 internal, 重发同 event_id
    webhook_ctx["internal"].result = SetTierResult(ok=True, status_code=200, error="")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    assert len(webhook_ctx["internal"].calls) == 2  # 重试后再次调用置 tier
    assert webhook_ctx["events"].get("evt_retry_2")["summary"] == "tier_set"


async def test_duplicate_event_id_processed_once(webhook_ctx):
    """同 event_id 重发 (成功处理过) → 直接回 200 duplicate, 不重复置 tier。"""
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_dup_1")
    s1, r1 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s1 == 200 and r1["summary"] == "tier_set"

    s2, r2 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s2 == 200
    assert r2["duplicate"] is True
    assert len(webhook_ctx["internal"].calls) == 1  # 只处理一次


async def test_dual_event_checkout_active_idempotent(webhook_ctx):
    """首单双事件 (checkout.completed + subscription.active) → 都处理, internal 幂等兜底。"""
    raw1, h1 = build_webhook(
        SECRET,
        "checkout.completed",
        obj={"id": "checkout_1", "subscription": {"id": SUB_ID},
             "metadata": {"api_key": API_KEY, "plan": "starter"}},
        event_id="evt_cc_1",
    )
    raw2, h2 = build_webhook(SECRET, "subscription.active", obj=SUB_OBJ, event_id="evt_act_1")

    s1, r1 = await webhook_ctx["service"].handle_event(raw1, h1)
    s2, r2 = await webhook_ctx["service"].handle_event(raw2, h2)
    assert s1 == 200 and r1["summary"] == "tier_set"
    assert s2 == 200 and r2["summary"] == "tier_set"
    assert len(webhook_ctx["internal"].calls) == 2  # 两个不同事件都处理
    # events.db 两条记录 (不同 event_id)
    assert webhook_ctx["events"].count() == 2


async def test_missing_metadata_no_tier(webhook_ctx):
    """metadata 缺失 → 记录 invalid_metadata, 不置 tier, 回 200。"""
    raw, headers = build_webhook(SECRET, "subscription.active", obj={"id": SUB_ID}, event_id="evt_nometa_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "invalid_metadata"
    assert webhook_ctx["internal"].calls == []


async def test_bad_api_key_prefix_no_tier(webhook_ctx):
    """api_key 非 vibedollar_ 前缀 → invalid_metadata (共享知识 §8 事实标准)。"""
    obj = dict(SUB_OBJ)
    obj["metadata"] = {"api_key": "hacker_key_123", "plan": "pro"}
    raw, headers = build_webhook(SECRET, "subscription.active", obj=obj, event_id="evt_badkey_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "invalid_metadata"
    assert webhook_ctx["internal"].calls == []


# ══════════════════════════════════════════════════════════
# Welcome Credit (T02): plan=welcome_credit 事件分流
# ══════════════════════════════════════════════════════════

WC_OBJ = {
    "id": "sub_wc_001",
    "status": "active",
    "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
}


async def test_welcome_credit_checkout_completed_calls_add_credit(webhook_ctx):
    """checkout.completed(plan=welcome_credit) → 调 add_credit (provider='creem', credit_type='welcome_credit')。"""
    raw, headers = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_wc_1",
            "status": "completed",
            "metadata": {"api_key": API_KEY, "plan": "welcome_credit"},
        },
        event_id="evt_wc_cc_1",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "credit_added"
    assert webhook_ctx["internal"].calls == [
        {
            "api_key": API_KEY,
            "amount_usd": 1.0,
            "provider_sub_id": "checkout_wc_1",
            "provider": "creem",
            "credit_type": "welcome_credit",
        }
    ]
    # 不置 tier / 不写 subscriptions (welcome_credit 与订阅解耦)
    assert webhook_ctx["subs"].get_by_provider_sub_id("checkout_wc_1") is None


async def test_welcome_credit_subscription_active_calls_add_credit(webhook_ctx):
    """subscription.active(plan=welcome_credit) → add_credit (onetime 若触发订阅事件也不漏发)。"""
    raw, headers = build_webhook(SECRET, "subscription.active", obj=WC_OBJ, event_id="evt_wc_act_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "credit_added"
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == "sub_wc_001"
    assert webhook_ctx["internal"].calls[0]["provider"] == "creem"
    assert webhook_ctx["internal"].calls[0]["credit_type"] == "welcome_credit"


async def test_welcome_credit_subscription_update_active_calls_add_credit(webhook_ctx):
    """subscription.update(status=active, plan=welcome_credit) → add_credit。"""
    obj = dict(WC_OBJ)
    obj["status"] = "active"
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_wc_upd_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "credit_added"
    assert webhook_ctx["internal"].calls[0]["credit_type"] == "welcome_credit"


async def test_welcome_credit_duplicate_event_id_processed_once(webhook_ctx):
    """同 event_id 重发 (welcome_credit 成功处理过) → 200 duplicate, 不重复调 add_credit。"""
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=WC_OBJ, event_id="evt_wc_dup_evt")
    s1, r1 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s1 == 200 and r1["summary"] == "credit_added"

    s2, r2 = await webhook_ctx["service"].handle_event(raw, headers)
    assert s2 == 200
    assert r2["duplicate"] is True
    assert len(webhook_ctx["internal"].calls) == 1  # 只处理一次


async def test_welcome_credit_idempotent_duplicate_no_refund_alert(webhook_ctx):
    """add_credit 幂等命中 (duplicate=true, reason=idempotent) → 200 credit_duplicate, 不告警退款。"""
    webhook_ctx["internal"].result = SetTierResult(
        ok=True, status_code=200, credit_added=False, duplicate=True, reason="idempotent"
    )
    raw, headers = build_webhook(SECRET, "subscription.active", obj=WC_OBJ, event_id="evt_wc_idem_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "credit_duplicate"
    assert not any("退款" in msg for msg, _ in webhook_ctx["alerts"])


async def test_welcome_credit_already_used_alerts_refund(webhook_ctx):
    """限次命中 (duplicate=true, reason=already_used) → 200 credit_duplicate + 告警人工退款。"""
    webhook_ctx["internal"].result = SetTierResult(
        ok=True, status_code=200, credit_added=False, duplicate=True, reason="already_used"
    )
    raw, headers = build_webhook(SECRET, "subscription.active", obj=WC_OBJ, event_id="evt_wc_used_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "credit_duplicate"
    assert any("退款" in msg for msg, _ in webhook_ctx["alerts"])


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
async def test_welcome_credit_status_event_skipped(webhook_ctx, event_name):
    """状态事件对 welcome_credit 跳过 → 'recorded': 不标状态、不调 internal、不告警。"""
    raw, headers = build_webhook(
        SECRET, event_name, obj=WC_OBJ, event_id=f"evt_wc_{event_name.replace('.', '_')}"
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "recorded"
    assert webhook_ctx["internal"].calls == []
    assert webhook_ctx["alerts"] == []
    # 无订阅行可标 (onetime), subscriptions 表无变化
    assert webhook_ctx["subs"].get_by_provider_sub_id("sub_wc_001") is None


async def test_welcome_credit_update_status_event_skipped(webhook_ctx):
    """subscription.update 状态类 (canceled 等) 对 welcome_credit → 'recorded'。"""
    obj = dict(WC_OBJ)
    obj["status"] = "canceled"
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_wc_upd_cancel")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "recorded"
    assert webhook_ctx["internal"].calls == []
    assert webhook_ctx["alerts"] == []


async def test_welcome_credit_missing_sub_id(webhook_ctx):
    """welcome_credit 事件无 checkout/subscription id → missing_sub_id, 不调 internal。"""
    obj = {"id": "", "metadata": {"api_key": API_KEY, "plan": "welcome_credit"}}
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_wc_nosub_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "missing_sub_id"
    assert webhook_ctx["internal"].calls == []
    assert any("缺少" in msg for msg, _ in webhook_ctx["alerts"])


async def test_welcome_credit_api_key_not_found(webhook_ctx):
    """add_credit 404 → api_key_not_found, 回 200 (人工核查退款, 不重试)。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=404, error="api_key not found")
    raw, headers = build_webhook(SECRET, "subscription.active", obj=WC_OBJ, event_id="evt_wc_404_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "api_key_not_found"
    assert any("api_key not found" in msg for msg, _ in webhook_ctx["alerts"])


async def test_welcome_credit_internal_network_error_retryable(webhook_ctx):
    """add_credit 网络错误 (status_code=0) → 500 + pending, 让 Creem 重试。"""
    webhook_ctx["internal"].result = SetTierResult(ok=False, status_code=0, error="network error")
    raw, headers = build_webhook(SECRET, "subscription.active", obj=WC_OBJ, event_id="evt_wc_retry_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 500
    assert "retryable" in resp["error"]
    rec = webhook_ctx["events"].get("evt_wc_retry_1")
    assert rec is not None and rec["summary"] == "pending"
