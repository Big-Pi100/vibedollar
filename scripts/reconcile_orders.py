#!/usr/bin/env python3
"""vibedollar 微信支付订单补偿对账脚本 (P1-1 修复配套, 独立于网关进程)。

职责 (docs/review-pay.md P1-1): 扫描 payments.db 中"业务动作未执行"的订单并重试:
  - status='NEED_RETRY' (置 tier / 加额度可重试失败)
  - status='SUCCESS' 且 tier_applied=0 且 last_error != 'api_key not found'
    (进程被杀 / _apply_tier_flow 未捕获异常导致的卡死)

重试调用 PaymentService._safe_apply_tier_flow (与回调/轮询同一幂等入口):
  - internal set_tier / add_credit 幂等 (subscriptions 去重 / credit_logs UNIQUE),
    重复执行无副作用
  - api_key not found (决策 4) 订单**不**重试 (人工核查语义, 由客户端联系服务方)

用法:
  python3 scripts/reconcile_orders.py                  # 默认, 实际重试
  python3 scripts/reconcile_orders.py --dry-run        # 只报告不重试
  python3 scripts/reconcile_orders.py --db /path/payments.db
  python3 scripts/reconcile_orders.py --min-age-min 5  # 仅处理 paid_at 距今 > 5 分钟

依赖环境变量 (与支付网关同一份 .env / systemd EnvironmentFile):
  WECHAT_* / VIBEDOLLAR_INTERNAL_* / PAYMENT_DB_PATH(可选)

推荐 cron (每 5 分钟):
  */5 * * * * cd /opt/vibedollar && .venv/bin/python scripts/reconcile_orders.py >> /var/log/reconcile_orders.log 2>&1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

# 支付网关根目录 (order_service 等模块所在, 绝对导入约定, 无 __init__.py)
ROOT = Path(__file__).resolve().parents[1]
PAYMENT_DIR = ROOT / "payment"
if str(PAYMENT_DIR) not in sys.path:
    sys.path.insert(0, str(PAYMENT_DIR))

from config import Settings  # noqa: E402
from db import OrderStore  # noqa: E402
from internal_client import InternalSetTierClient  # noqa: E402
from models import Order  # noqa: E402
from order_service import ERR_API_KEY_NOT_FOUND, PaymentService  # noqa: E402
from wechat_pay import WechatPayClient  # noqa: E402


def _now_str() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def find_stuck_orders(store: OrderStore, *, min_age_min: float = 5.0) -> list[Order]:
    """扫描业务动作未执行的订单 (NEED_RETRY / SUCCESS+tier_applied=0 非 404)。

    min_age_min>0 时仅返回 paid_at 距今超过 N 分钟的订单 (防御刚支付成功、
    正在异步处理中的订单被本脚本抢先重试)。
    """
    conn = sqlite3.connect(store.db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT out_trade_no, status, tier_applied, last_error, paid_at
               FROM orders
               WHERE (status='NEED_RETRY'
                      OR (status='SUCCESS' AND tier_applied=0
                          AND last_error != ?))
                 AND paid_at IS NOT NULL AND paid_at != ''""",
            (ERR_API_KEY_NOT_FOUND,),
        ).fetchall()
    finally:
        conn.close()

    if min_age_min and min_age_min > 0:
        cutoff = (datetime.now() - timedelta(minutes=min_age_min)).strftime("%Y-%m-%dT%H:%M:%S")
        rows = [r for r in rows if (r["paid_at"] or "") <= cutoff]

    orders: list[Order] = []
    for r in rows:
        order = store.get(r["out_trade_no"])
        if order is not None:
            orders.append(order)
    return orders


def build_service(store: OrderStore) -> PaymentService:
    """从环境变量组装 PaymentService (网关同款依赖)。"""
    settings = Settings.from_env()
    wechat = WechatPayClient(
        mch_id=settings.mch_id,
        app_id=settings.app_id,
        api_v3_key=settings.api_v3_key,
        api_client_cert_path=settings.api_client_cert_path,
        cert_serial_no=settings.cert_serial_no,
        pub_key_path=settings.pub_key_path,
        pub_key_id=settings.pub_key_id,
        notify_url=settings.notify_url,
    )
    internal = InternalSetTierClient(settings.internal_base_url, settings.internal_token)
    return PaymentService(store, wechat, internal, settings)


async def run(
    db_path: Path,
    *,
    dry_run: bool = False,
    min_age_min: float = 5.0,
    service: PaymentService | None = None,
) -> dict:
    """执行补偿; 返回报告 dict (供调用/测试断言)。"""
    store = OrderStore(db_path)
    svc = service or build_service(store)
    stuck = find_stuck_orders(store, min_age_min=min_age_min)

    items: list[dict] = []
    for order in stuck:
        entry: dict = {
            "out_trade_no": order.out_trade_no,
            "tier": order.tier,
            "status_before": order.status,
            "last_error": order.last_error,
        }
        if dry_run:
            items.append(entry)
            continue
        status, resp = await svc._safe_apply_tier_flow(order, order.out_trade_no)
        after = store.get(order.out_trade_no) or order
        entry.update(
            {
                "callback_status": status,
                "callback_resp": resp,
                "status_after": after.status,
                "tier_applied_after": after.tier_applied,
                "last_error_after": after.last_error,
            }
        )
        items.append(entry)

    return {"dry_run": dry_run, "now": _now_str(), "scanned": len(items), "items": items}


def main() -> int:
    parser = argparse.ArgumentParser(description="微信支付订单补偿对账 (P1-1)")
    parser.add_argument("--db", default="", help="payments.db 路径 (缺省用 PAYMENT_DB_PATH 或 payment/payments.db)")
    parser.add_argument("--dry-run", action="store_true", help="只报告不重试")
    parser.add_argument("--min-age-min", type=float, default=5.0, help="仅处理 paid_at 距今超过 N 分钟")
    args = parser.parse_args()

    db_path = Path(args.db) if args.db else None
    if db_path is None:
        import os

        env_db = (os.environ.get("PAYMENT_DB_PATH") or "").strip()
        db_path = Path(env_db) if env_db else PAYMENT_DIR / "payments.db"

    report = asyncio.run(run(db_path, dry_run=args.dry_run, min_age_min=args.min_age_min))
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
