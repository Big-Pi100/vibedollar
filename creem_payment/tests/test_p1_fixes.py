"""P1-2 / P1-3 修复测试 (Creem 渠道, docs/review-pay.md 2026-08)。

P1-2: topup 双事件 (checkout.completed + subscription.active) 双入账风险
  - 修复: 所有 topup 入账统一用 checkout id 作为幂等键 → internal 幂等去重
  - 覆盖: 模拟真实 internal 去重 (同 provider_sub_id 只入一次) → 双事件单入账
P1-3: subscription.update(active/paid) 非支付事件免费顺延订阅周期
  - 修复: update(active/paid) 只同步状态 (marked_active), 不调 set_tier
  - 覆盖: update 不延长周期 / 不调 internal; checkout.completed 与
    subscription.paid 仍置 tier (延长周期路径保留)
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


class _DedupInternal:
    """模拟 internal add_credit 幂等: 同 provider_sub_id 只入账一次, 重复返回 duplicate。

    与真实 internal_api.add_credit (credit_logs UNIQUE(provider, provider_sub_id)) 语义一致。
    """

    def __init__(self) -> None:
        self.credited_keys: set[str] = set()
        self.calls: list[dict] = []

    async def set_tier(
        self, api_key: str, tier: str, provider_sub_id: str = "", provider: str = "creem"
    ) -> SetTierResult:
        return SetTierResult(ok=True, status_code=200, error="")

    async def add_credit(
        self,
        api_key: str,
        amount_usd: float,
        provider_sub_id: str = "",
        provider: str = "creem",
        credit_type: str = "welcome_credit",
    ) -> SetTierResult:
        self.calls.append(
            {
                "api_key": api_key,
                "amount_usd": amount_usd,
                "provider_sub_id": provider_sub_id,
                "provider": provider,
                "credit_type": credit_type,
            }
        )
        if provider_sub_id in self.credited_keys:
            return SetTierResult(
                ok=True, status_code=200, credit_added=False,
                duplicate=True, reason="idempotent",
            )
        self.credited_keys.add(provider_sub_id)
        return SetTierResult(
            ok=True, status_code=200, credit_added=True, duplicate=False,
        )


# ══════════════════════════════════════════════════════════
# P1-2: topup 双事件单入账
# ══════════════════════════════════════════════════════════


async def test_topup_dual_event_single_credit(webhook_ctx):
    """P1-2 核心场景: checkout.completed (无嵌套 subscription) + subscription.active
    双事件 → 幂等键统一为 checkout id → 只入账一次。"""
    dedup = _DedupInternal()
    webhook_ctx["service"]._internal = dedup

    # 场景: Creem checkout webhook 未携带 object.subscription (字段拼写不同/缺失)
    raw1, h1 = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_dup_1",
            "status": "completed",
            "metadata": {"api_key": API_KEY, "plan": "topup"},
            "amount": 500,   # 分: $5
        },
        event_id="evt_dup_cc",
    )
    # subscription.active 事件: 引用同一 checkout id
    raw2, h2 = build_webhook(
        SECRET,
        "subscription.active",
        obj={
            "id": "sub_dup_1",
            "status": "active",
            "checkout_id": "checkout_dup_1",
            "metadata": {"api_key": API_KEY, "plan": "topup"},
            "total": 500,   # 分: $5
        },
        event_id="evt_dup_act",
    )

    s1, r1 = await webhook_ctx["service"].handle_event(raw1, h1)
    s2, r2 = await webhook_ctx["service"].handle_event(raw2, h2)

    assert s1 == 200 and r1["summary"] == "topup_credited"
    assert s2 == 200 and r2["summary"] == "topup_duplicate"  # 幂等命中 → 单入账

    # 两次 add_credit 都映射到同一 checkout id → internal 去重
    assert len(dedup.calls) == 2
    assert all(c["provider_sub_id"] == "checkout_dup_1" for c in dedup.calls)
    assert len(dedup.credited_keys) == 1  # 实际入账一次
    assert dedup.calls[0]["amount_usd"] == 5.0


async def test_topup_dual_event_no_checkout_ref_falls_back_to_sub(webhook_ctx):
    """subscription 事件无 checkout 引用 → 回退 sub id + 告警 (sandbox 实测前防静默)。"""
    obj = {
        "id": "sub_no_ref_1",
        "status": "active",
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "total": 500,   # 分: $5
    }
    raw, headers = build_webhook(SECRET, "subscription.active", obj=obj, event_id="evt_no_ref_1")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_credited"
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == "sub_no_ref_1"
    assert any("缺 checkout 引用" in msg for msg, _ in webhook_ctx["alerts"])


# ══════════════════════════════════════════════════════════
# P1-3: subscription.update 不延长周期
# ══════════════════════════════════════════════════════════


async def test_subscription_update_active_does_not_extend_period(webhook_ctx):
    """P1-3: subscription.update(active) 只同步状态 → 不调 set_tier, 周期不变。"""
    obj = dict(SUB_OBJ)
    obj["status"] = "active"
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_p13_upd_act")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "marked_active"
    assert webhook_ctx["internal"].calls == []  # 未调 set_tier → 不延长周期

    row = webhook_ctx["subs"].get_by_provider_sub_id(SUB_ID)
    assert row["current_period_end"] == "2026-09-01T00:00:00"  # 原周期未被顺延
    assert row["status"] == "active"
    assert row["tier"] == "pro"  # tier 不被降级/改动


async def test_subscription_update_paid_does_not_extend_period(webhook_ctx):
    """P1-3: subscription.update(paid) 同样只同步状态, 不延长周期。"""
    obj = dict(SUB_OBJ)
    obj["status"] = "paid"
    raw, headers = build_webhook(SECRET, "subscription.update", obj=obj, event_id="evt_p13_upd_paid")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "marked_active"
    assert webhook_ctx["internal"].calls == []

    row = webhook_ctx["subs"].get_by_provider_sub_id(SUB_ID)
    assert row["current_period_end"] == "2026-09-01T00:00:00"  # 未被免费顺延


async def test_checkout_completed_still_sets_tier(webhook_ctx):
    """回归: checkout.completed (首付) 仍置 tier → 允许延长周期。"""
    raw, headers = build_webhook(
        SECRET,
        "checkout.completed",
        obj={
            "id": "checkout_p13_1",
            "status": "completed",
            "subscription": {"id": SUB_ID},
            "metadata": {"api_key": API_KEY, "plan": "pro"},
        },
        event_id="evt_p13_cc",
    )
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    assert webhook_ctx["internal"].calls == [
        {"api_key": API_KEY, "tier": "pro", "provider_sub_id": SUB_ID, "provider": "creem"}
    ]


async def test_subscription_paid_still_sets_tier(webhook_ctx):
    """回归: subscription.paid (续费扣款) 仍置 tier → 允许延长周期。"""
    raw, headers = build_webhook(SECRET, "subscription.paid", obj=SUB_OBJ, event_id="evt_p13_paid")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "tier_set"
    assert webhook_ctx["internal"].calls[0]["provider_sub_id"] == SUB_ID
