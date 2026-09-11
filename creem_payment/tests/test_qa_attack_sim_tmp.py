"""QA 独立攻击模拟 (临时文件, 不入库): Creem 实付金额边界 fuzz + 防篡改补充。

验证目标 (设计 §6 S3/S4):
  - S3: webhook 按实付入账, 不信任前端值 (前端请求体根本不含金额字段, 已代码核对)
  - S4: 实付 ∉ [$1, $200] → 不加钱 + 告警人工退款 + 回 200 (钱已收, 不重试风暴)
  - 补充: 0 / 负值 / 超大值 / 字符串非法 / 金额为 None → 全部不加钱

Run: python -m pytest creem_payment/tests/test_qa_attack_sim_tmp.py -q (验证后删除)
"""

from __future__ import annotations

import pytest

from creem_payment.tests.conftest import API_KEY, SECRET, build_webhook


def _obj(paid, **extra):
    return {
        "id": "checkout_qa_attack",
        "status": "completed",
        "subscription": {"id": "sub_qa_attack"},
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        "amount": paid,
        **extra,
    }


@pytest.mark.parametrize(
    ("paid", "expected_summary"),
    [
        (0, "topup_amount_out_of_range"),        # 0 分 → 不加钱
        (-500, "topup_amount_out_of_range"),     # 负值 → 不加钱
        (1, "topup_amount_out_of_range"),        # 低于 $1 (1 分) → 不加钱
        (99, "topup_amount_out_of_range"),       # 低于 $1 边界 (99 分) → 不加钱
        (100, "topup_credited"),                 # $1 边界 (100 分) → 入账
        (20000, "topup_credited"),               # $200 边界 (20000 分) → 入账
        (20001, "topup_amount_out_of_range"),    # 超 $200 (20001 分) → 不加钱
        (99999900, "topup_amount_out_of_range"), # 超大值 (99999900 分) → 不加钱
    ],
)
async def test_qa_creem_amount_fuzz(webhook_ctx, paid, expected_summary):
    obj = _obj(paid)
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id=f"evt_qa_fuzz_{paid}")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == expected_summary
    if expected_summary == "topup_credited":
        assert webhook_ctx["internal"].calls[0]["amount_usd"] == pytest.approx(paid / 100)   # paid 是分
    else:
        assert webhook_ctx["internal"].calls == []  # 不加钱
        assert any("退款" in msg for msg, _ in webhook_ctx["alerts"])


async def test_qa_creem_string_amount_invalid(webhook_ctx):
    """金额为非法字符串 → topup_amount_missing (不加钱, 告警人工核查)。"""
    obj = _obj("not-a-number")
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_qa_str")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_amount_missing"
    assert webhook_ctx["internal"].calls == []


async def test_qa_creem_amount_absent_all_fields(webhook_ctx):
    """所有金额候选字段缺失 → topup_amount_missing (不加钱)。"""
    obj = {
        "id": "checkout_qa_noamount",
        "status": "completed",
        "subscription": {"id": "sub_qa_noamount"},
        "metadata": {"api_key": API_KEY, "plan": "topup"},
        # 无 amount/total/amount_paid/payment
    }
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_qa_noamount")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    assert resp["summary"] == "topup_amount_missing"
    assert webhook_ctx["internal"].calls == []
    assert any("实付金额字段缺失" in msg for msg, _ in webhook_ctx["alerts"])


async def test_qa_creem_tampered_metadata_plan(webhook_ctx):
    """metadata.plan 被篡改为非 topup → 走其他分流, 不误入账 (白名单校验)。"""
    obj = {
        "id": "checkout_qa_tamper",
        "status": "completed",
        "subscription": {"id": "sub_qa_tamper"},
        "metadata": {"api_key": API_KEY, "plan": "starter"},  # 篡改为 starter
        "amount": 500,   # 分: $5
    }
    raw, headers = build_webhook(SECRET, "checkout.completed", obj=obj, event_id="evt_qa_tamper")
    status, resp = await webhook_ctx["service"].handle_event(raw, headers)
    assert status == 200
    # starter 走置 tier 路径 (set_tier), 不是 topup add_credit 入账
    assert resp["summary"] in ("tier_set", "invalid_metadata", "missing_sub_id")
    # 若走了 set_tier: 记录是 tier 键而非 amount_usd 键 (FakeInternal 结构), 证明没有 topup 金额入账
    if webhook_ctx["internal"].calls:
        call = webhook_ctx["internal"].calls[0]
        assert "tier" in call  # set_tier 记录
        assert "amount_usd" not in call  # 非 add_credit 入账
