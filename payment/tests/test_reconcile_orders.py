"""scripts/reconcile_orders.py 补偿脚本测试 (P1-1 配套)。

覆盖:
  - find_stuck_orders: 只挑 NEED_RETRY / SUCCESS+tier_applied=0 (非 404),
    排除 api_key not found / 已应用 / 未支付 / 过新订单
  - run(dry_run): 只报告不重试
  - run(实际): 重试恢复卡死订单; api_key not found 不重试
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

# 项目根 (scripts 为 namespace package)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conftest import FakeInternal  # noqa: E402
from models import Order  # noqa: E402
from order_service import PaymentService  # noqa: E402

from scripts.reconcile_orders import find_stuck_orders, run  # noqa: E402

API_KEY = "vibedollar_test0000000000"


def _ts(minutes_ago: int) -> str:
    return (datetime.now() - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S")


def _seed(store) -> dict:
    """落库 4 类订单: NEED_RETRY / SUCCESS 卡死 / 404 / 健康。返回 out_trade_no 映射。"""
    nos = {
        "need_retry": "VD_REC_NEEDRETRY",
        "stuck": "VD_REC_STUCK",
        "api404": "VD_REC_404",
        "healthy": "VD_REC_HEALTHY",
        "recent": "VD_REC_RECENT",
    }
    store.create(Order(out_trade_no=nos["need_retry"], api_key=API_KEY, tier="starter",
                       amount_cents=28080, status="NEED_RETRY",
                       last_error="set_tier failed: internal error", paid_at=_ts(30)))
    store.create(Order(out_trade_no=nos["stuck"], api_key=API_KEY, tier="pro",
                       amount_cents=56880, status="SUCCESS", paid_at=_ts(30)))
    store.create(Order(out_trade_no=nos["api404"], api_key=API_KEY, tier="starter",
                       amount_cents=28080, status="SUCCESS",
                       last_error="api_key not found", paid_at=_ts(30)))
    store.create(Order(out_trade_no=nos["healthy"], api_key=API_KEY, tier="starter",
                       amount_cents=28080, status="SUCCESS", tier_applied=True,
                       paid_at=_ts(30)))
    store.create(Order(out_trade_no=nos["recent"], api_key=API_KEY, tier="starter",
                       amount_cents=28080, status="NEED_RETRY",
                       last_error="set_tier failed", paid_at=_ts(1)))
    return nos


def test_find_stuck_orders_filters(store):
    nos = _seed(store)
    stuck = find_stuck_orders(store, min_age_min=5)
    got = {o.out_trade_no for o in stuck}
    assert nos["need_retry"] in got
    assert nos["stuck"] in got
    assert nos["api404"] not in got      # 决策 4: 不重试
    assert nos["healthy"] not in got     # 已应用
    assert nos["recent"] not in got      # 过新 (min_age_min 过滤)


async def test_run_dry_run_reports_only(store, wechat, settings):
    nos = _seed(store)
    fake = FakeInternal()
    svc = PaymentService(store, wechat, fake, settings)

    report = await run(Path(settings.db_path), dry_run=True, min_age_min=0, service=svc)
    assert report["dry_run"] is True
    assert report["scanned"] == 3  # need_retry + stuck + recent (min_age=0 无过滤)
    assert fake.calls == []        # 不实际调用


async def test_run_recovers_stuck_orders(store, wechat, settings):
    nos = _seed(store)
    fake = FakeInternal()
    svc = PaymentService(store, wechat, fake, settings)

    report = await run(Path(settings.db_path), dry_run=False, min_age_min=0, service=svc)
    assert report["scanned"] == 3  # need_retry + stuck + recent
    assert store.get(nos["need_retry"]).tier_applied is True
    assert store.get(nos["need_retry"]).status == "SUCCESS"
    assert store.get(nos["stuck"]).tier_applied is True
    assert store.get(nos["recent"]).tier_applied is True
    assert store.get(nos["api404"]).tier_applied is False  # 404 不重试
    assert len(fake.calls) == 3
