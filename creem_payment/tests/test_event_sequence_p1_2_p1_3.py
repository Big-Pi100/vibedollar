"""P1-2 / P1-3 复核回放（2026-09-11）—— 同一次付款会产生多个 Creem 事件，语义必须幂等。

review-pay 的两条担忧：
  P1-2  一次 topup 付款若同时触发 checkout.completed 与 subscription.*，两次事件的
        provider_sub_id 若不一致 → internal 幂等失效 → **双入账**；
  P1-3  subscription.update(status=active)（改卡/改元数据等**非支付**事件）若也调 set_tier，
        而 set_tier 会把 current_period_end 重置为 now+1 月 → 用户可借非支付事件**免费顺延周期**。

这里用**真实事件形状**（金额在 object.order.*、单位是分，见 2026-08-21 生产报文）回放事件序列，
并用一个模拟 internal UNIQUE(provider, provider_sub_id) 的 fake 断言最终效果：

  ① topup 一次付款的 4 个事件 → **只入账一次**，金额按分→元换算正确，且不碰 tier；
  ② subscription.update(active) → **不调 set_tier**（周期不动）；
  ③ subscription.paid（真续费）→ 允许 set_tier；
  ④ checkout.completed(订阅) + subscription.active → 两次调用**同一把幂等键** → 只置一次 tier。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from creem_payment.internal_client import SetTierResult  # noqa: E402
from creem_payment.tests.conftest import API_KEY, SECRET, build_webhook  # noqa: E402
from creem_payment.webhook_service import WebhookService  # noqa: E402


class DedupInternal:
    """模拟 internal_api: credit_logs UNIQUE(provider, provider_sub_id) / subscriptions 去重。

    记录每一次调用（便于断言"调了几次、键是什么"），同时按 UNIQUE 语义只让第一次真正生效。
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.credited: set[tuple[str, str]] = set()
        self.tiered: set[tuple[str, str]] = set()

    async def set_tier(self, api_key: str, tier: str, provider_sub_id: str = "",
                       provider: str = "creem") -> SetTierResult:
        key = (provider, provider_sub_id)
        dup = key in self.tiered
        self.tiered.add(key)
        self.calls.append({"kind": "set_tier", "tier": tier, "key": provider_sub_id, "duplicate": dup})
        return SetTierResult(ok=True, status_code=200, error="", duplicate=dup)

    async def add_credit(self, api_key: str, amount_usd: float, provider_sub_id: str = "",
                         provider: str = "creem", credit_type: str = "welcome_credit") -> SetTierResult:
        key = (provider, provider_sub_id)
        dup = key in self.credited
        self.credited.add(key)
        self.calls.append({"kind": "add_credit", "amount_usd": amount_usd, "key": provider_sub_id,
                           "credit_type": credit_type, "duplicate": dup})
        return SetTierResult(ok=True, status_code=200, error="", duplicate=dup)


@pytest.fixture
def ctx(settings, subs_store, events_store):
    internal = DedupInternal()
    alerts: list[tuple[str, dict]] = []
    service = WebhookService(internal, subs_store, events_store, secret=SECRET,
                             alert=lambda m, **c: alerts.append((m, c)))
    return {"service": service, "internal": internal, "alerts": alerts, "subs": subs_store}


def _topup_checkout(cid: str = "ch_seq_1", cents: int = 100) -> dict:
    return {
        "id": cid, "object": "checkout", "status": "completed",
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "order": {"amount": cents, "amount_paid": cents, "sub_total": cents,
                  "currency": "USD", "type": "onetime", "status": "paid"},
        "product": {"price": cents, "currency": "USD", "billing_type": "onetime"},
    }


def _topup_sub_event(sid: str = "sub_seq_1", cid: str = "ch_seq_1", cents: int = 100,
                     status: str = "active") -> dict:
    return {
        "id": sid, "object": "subscription", "status": status, "checkout_id": cid,
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "order": {"amount": cents, "amount_paid": cents, "currency": "USD", "type": "onetime"},
    }


def _sub_checkout(plan: str = "starter", cid: str = "ch_rec_1", sid: str = "sub_rec_1") -> dict:
    return {
        "id": cid, "object": "checkout", "status": "completed",
        "metadata": {"api_key": API_KEY, "plan": plan},
        "subscription": {"id": sid},
        "order": {"amount": 1900, "amount_paid": 1900, "currency": "USD", "type": "recurring"},
    }


def _sub_event(event_status: str = "active", plan: str = "starter", sid: str = "sub_rec_1",
               cid: str | None = "ch_rec_1") -> dict:
    obj = {
        "id": sid, "object": "subscription", "status": event_status,
        "metadata": {"api_key": API_KEY, "plan": plan},
        "amount_paid": 1900, "currency": "USD",
    }
    if cid:
        obj["checkout_id"] = cid
    return obj


async def _replay(ctx, events: list[tuple[str, dict]]) -> list[tuple[int, dict]]:
    out = []
    for i, (name, obj) in enumerate(events):
        raw, headers = build_webhook(SECRET, name, obj=obj, event_id=f"evt_seq_{name}_{i}")
        status, resp = await ctx["service"].handle_event(raw, headers)
        assert status == 200, f"{name} 返回 {status}: {resp}"
        out.append((status, resp))
    return out


# ── ① topup: 一次付款的 4 个事件 → 只入账一次 ──────────────────


async def test_topup_payment_four_events_credit_exactly_once(ctx):
    await _replay(ctx, [
        ("checkout.completed", _topup_checkout()),
        ("subscription.active", _topup_sub_event()),
        ("subscription.update", _topup_sub_event()),
        ("subscription.paid", _topup_sub_event()),
    ])
    credits = [c for c in ctx["internal"].calls if c["kind"] == "add_credit"]
    assert len(credits) == 4, "4 个事件都应走到入账调用（真正的去重发生在 internal）"
    # 关键: 4 次调用必须映射到**同一把幂等键**（checkout id），否则 internal 去不掉 → 双入账
    assert {c["key"] for c in credits} == {"ch_seq_1"}
    assert len(ctx["internal"].credited) == 1, "按 UNIQUE 语义最终只入账一次"
    assert credits[0]["amount_usd"] == 1.0, "100 分 = $1（分→元换算，见 P0-1）"
    # topup 与订阅解耦: 一次 tier 都不该置
    assert [c for c in ctx["internal"].calls if c["kind"] == "set_tier"] == []


async def test_topup_repeat_same_event_id_is_idempotent(ctx):
    """同一 event_id 重复投递 → 服务层直接短路（不再调 internal）。"""
    e = ("checkout.completed", _topup_checkout(cid="ch_seq_dup"))
    raw, headers = build_webhook(SECRET, e[0], obj=e[1], event_id="evt_dup_same")
    s1, r1 = await ctx["service"].handle_event(raw, headers)
    s2, r2 = await ctx["service"].handle_event(raw, headers)
    assert (s1, r1["summary"]) == (200, "topup_credited")
    assert s2 == 200 and r2.get("duplicate") is True
    credits = [c for c in ctx["internal"].calls if c["kind"] == "add_credit"]
    assert len(credits) == 1


# ── ② subscription.update(active) 不得顺延周期（不调 set_tier） ──


@pytest.mark.parametrize("status", ["active", "paid"])
async def test_subscription_update_does_not_set_tier(ctx, status):
    await _replay(ctx, [("subscription.update", _sub_event(event_status=status))])
    assert [c for c in ctx["internal"].calls if c["kind"] == "set_tier"] == [], \
        "非支付事件（改卡/改元数据等）不得调 set_tier —— 否则 current_period_end 被重置为 now+1 月"
    assert ctx["alerts"] == [], f"不应产生告警: {ctx['alerts']}"


# ── ③ subscription.paid（真续费）允许置 tier ────────────────────


async def test_subscription_paid_sets_tier(ctx):
    await _replay(ctx, [("subscription.paid", _sub_event(event_status="paid"))])
    tiered = [c for c in ctx["internal"].calls if c["kind"] == "set_tier"]
    assert len(tiered) == 1 and tiered[0]["tier"] == "starter"


# ── ④ checkout.completed + subscription.active → 同一键，只置一次 ─


async def test_subscription_checkout_and_active_share_one_key(ctx):
    await _replay(ctx, [
        ("checkout.completed", _sub_checkout()),
        ("subscription.active", _sub_event(event_status="active")),
    ])
    tiered = [c for c in ctx["internal"].calls if c["kind"] == "set_tier"]
    assert len(tiered) == 2
    assert {c["key"] for c in tiered} == {"sub_rec_1"}, "两次事件必须用同一把幂等键"
    assert len(ctx["internal"].tiered) == 1, "按 UNIQUE 语义只置一次 tier"


# ── 状态类事件不影响 tier / 不误告警 ────────────────────────────


@pytest.mark.parametrize("status", ["canceled", "past_due", "unpaid", "expired", "paused"])
async def test_subscription_status_events_never_touch_tier(ctx, status):
    await _replay(ctx, [("subscription.update", _sub_event(event_status=status))])
    assert [c for c in ctx["internal"].calls if c["kind"] == "set_tier"] == []
    assert [c for c in ctx["internal"].calls if c["kind"] == "add_credit"] == []
