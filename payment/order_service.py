"""vibedollar 支付网关业务层 — 创建订单 / 处理回调 / 幂等状态机 / 调置 tier / 调加额度。

状态机 (本地订单为唯一事实源):
  NOTPAY → SUCCESS (回调验签+金额核对通过) → tier_applied=1 (业务动作成功)
  SUCCESS → NEED_RETRY (置 tier / 加额度可重试失败, 微信重试回调)
  api_key not found (404) → 订单保持 SUCCESS + last_error, 决策 4 透出给客户端

P1-1 订单恢复 (2026-08 review 修复):
  _apply_tier_flow 抛未捕获异常 (进程被杀 / SQLite 锁 / internal 意外异常) 时,
  订单不再卡 SUCCESS+tier_applied=0 假象:
    - 回调路径: try/except → mark_need_retry → 仍回 200 (微信不再重试, 避免重复处理);
      NEED_RETRY 照旧由微信重试回调触发
    - 轮询路径: SUCCESS/NEED_RETRY + tier_applied=0 (非 api_key not found)
      → 重新执行 _apply_tier_flow (用户轮询即触发补偿, 节流防打爆)
    - 定时补偿: scripts/reconcile_orders.py 扫描并重试 (部署方 cron 可配)
  重试幂等: internal set_tier / add_credit 均幂等 (subscriptions 去重 /
  credit_logs UNIQUE), 重复执行无副作用。

业务动作分流 (v1.3 Welcome Credit / v1.1 自由充值):
  - tier=welcome_credit → _apply_credit_flow: 调 internal add_credit 入账 $1 额度
    (amount_usd=1.0, provider=wechat, credit_type=welcome_credit; 幂等/限次由
    credit_logs 兜底, 重复购买 credit_added=false → 订单 SUCCESS + 告警人工退款)
  - tier=topup         → _apply_topup_flow: 调 internal add_credit 按订单实付入账
    (amount_usd = order.amount_cents / 720, provider=wechat, credit_type="" 不限次;
    入账金额用落库 amount_cents, 不用前端值/回调报文 → 防篡改闭环)
  - tier=starter|pro    → _apply_set_tier_flow: 原置 tier 逻辑, 零改动
  tier_applied 列名保留, 语义扩展为"业务动作已执行" (零迁移)。

幂等原则:
  - 回调处理: status==SUCCESS 且 tier_applied=1 直接短路返回
  - 置 tier / 加额度: UPDATE 相同值无害; mark_paid/mark_tier_applied 均条件更新
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Mapping

import config as cfg
from db import OrderStore
from internal_client import InternalSetTierClient, SetTierResult
from models import Order
from wechat_pay import WechatPayClient, WechatPayError

# 微信回调事件 (非此事件直接应答成功, 与参考实现一致)
EVENT_TRANSACTION_SUCCESS = "TRANSACTION.SUCCESS"

# 置 tier 404 错误标记 (决策 4: 透出给客户端, 不做人工退款)
ERR_API_KEY_NOT_FOUND = "api_key not found"

# 轮询补偿重试节流 (P1-1): 同一订单两次补偿至少间隔 N 秒, 防止内部服务故障期间
# 客户端高频轮询打爆 internal (实例级内存节流, 网关单进程部署足够; 测试互不干扰)
RETRY_MIN_INTERVAL_SECONDS = 60.0

# 微信应答固定格式 (架构 §3.1 ②)
NOTIFY_OK = {"code": "SUCCESS"}
NOTIFY_FAIL = {"code": "FAIL"}


def _now_str() -> str:
    """本地时间 %Y-%m-%dT%H:%M:%S (与 mcp_server.py / 架构约定一致)。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def mask_key(api_key: str) -> str:
    """api_key 脱敏: 只保留前 12 位 (架构 §7.8)。"""
    api_key = api_key or ""
    return api_key[:12] + "…" if len(api_key) > 12 else api_key


def log_json(event: str, **fields) -> None:
    """JSON 行日志; 调用方保证不记录密钥/签名原文/完整回调明文。"""
    record = {"ts": _now_str(), "event": event}
    record.update(fields)
    print(json.dumps(record, ensure_ascii=False), flush=True)


def _hget(headers: Mapping[str, str], name: str) -> str:
    """从请求头取值 (兼容大小写; FastAPI Headers 本身大小写不敏感)。"""
    for key in (name, name.lower(), name.title(), "-".join(p.capitalize() for p in name.split("-"))):
        val = headers.get(key)
        if val:
            return val
    return ""


class PaymentService:
    """支付编排服务 (类图 PaymentService)。

    handle_notify 返回 (http_status, resp_dict): 200=成功应答 / 401=验签失败 /
    400=业务错误 / 404=订单不存在 / 500=可重试 (微信自动重试)。
    """

    def __init__(
        self,
        store: OrderStore,
        wechat: WechatPayClient,
        internal: InternalSetTierClient,
        settings: cfg.Settings,
    ) -> None:
        self._store = store
        self._wechat = wechat
        self._internal = internal
        self._settings = settings
        # P1-1: 轮询补偿重试节流表 {out_trade_no: last_attempt_monotonic}
        self._retry_last_attempt: dict[str, float] = {}

    # ── ① 下单 ──────────────────────────────────────────────
    async def create_payment(
        self,
        api_key: str,
        email: str,
        tier: str,
        amount_cents: int | None = None,
        test_token: str | None = None,
    ) -> tuple[int, dict]:
        """POST /api/pay/native: 校验 tier → 算金额 → 微信下单 → 落库 NOTPAY。

        Welcome Credit (v1.3): tier="welcome_credit" → 金额固定 1 分 (¥0.01,
        不走 test_token 覆盖路径, 防漏洞), description 更新为解锁文案。
        自由充值 (v1.1): tier="topup" → 金额由前端 amount_cents 提供 (人民币分),
        **专门放行** (不走 test_token 路径), 服务端白名单范围校验 [100, 100000]
        (¥1 ~ ¥1000), 越界 400; description 更新为充值文案。
        内部测试金额覆盖 (防漏洞): 订阅场景 amount_cents 非空时必须携带有效
        PAY_TEST_TOKEN (配置为空=功能禁用), 否则 403; 生产路径零变化。
        """
        api_key = (api_key or "").strip()
        tier = (tier or "").strip().lower()
        email = (email or "").strip()

        if not api_key:
            return 400, {"ok": False, "error": "api_key required"}
        # 2026-08-30: welcome_credit 取消 — 入口禁 (仅 topup 非 tier 放行 —
        # 自由充值保留)。WELCOME_CREDIT_ORDER_TYPE 常量保留 (存量 webhook)。
        if (
            tier != cfg.TOPUP_PLAN
            and tier not in self._settings.tier_prices
        ):
            return 400, {"ok": False, "error": f"invalid tier: {tier}"}

        # 金额: welcome_credit 固定 1 分; topup 自由输入 (白名单范围校验, 不走 test_token);
        # 订阅走测试覆盖 (amount_cents + test_token) 或 tier 定价 (原路径)
        if tier == cfg.WELCOME_CREDIT_ORDER_TYPE:
            amount = cfg.WELCOME_CREDIT_AMOUNT_CENTS
            test_amount = False
        elif tier == cfg.TOPUP_PLAN:
            # 自由充值: 前端传人民币分, 服务端白名单范围校验 [100, 100000] (¥1 ~ ¥1000)
            if amount_cents is None:
                return 400, {"ok": False, "error": "amount_cents required for topup"}
            try:
                amount = int(amount_cents)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "invalid amount_cents"}
            if amount < cfg.WECHAT_TOPUP_MIN_CENTS or amount > cfg.WECHAT_TOPUP_MAX_CENTS:
                return 400, {"ok": False, "error": "amount_cents out of range (100-100000)"}
            test_amount = False
        else:
            test_amount = amount_cents is not None
            if test_amount:
                # 仅内部测试 token 可覆盖金额; 恒时比较防时序侧信道
                if not self._test_token_valid(test_token):
                    return 403, {"ok": False, "error": "test amount requires valid test token"}
                try:
                    amount = int(amount_cents) if amount_cents is not None else 0
                except (TypeError, ValueError):
                    amount = 0
                # HTTP 层 Pydantic 已校验 gt=0 / le=上限; 直调服务层二次防线
                if amount <= 0 or amount > cfg.MAX_TEST_AMOUNT_CENTS:
                    return 400, {"ok": False, "error": "invalid amount_cents"}
            else:
                try:
                    amount = cfg.price_cny(
                        tier, self._settings.cny_per_usd, self._settings.tier_prices
                    )
                except ValueError as e:
                    return 400, {"ok": False, "error": str(e)}

        out_trade_no = self._gen_out_trade_no()
        if tier == cfg.WELCOME_CREDIT_ORDER_TYPE:
            description = "vibedollar Welcome Credit（解锁 $1 测试额度）"
        elif tier == cfg.TOPUP_PLAN:
            description = f"vibedollar 钱包充值 ¥{amount / 100:.2f}"
        else:
            description = f"vibedollar {tier} 月付"

        try:
            resp = await self._wechat.create_native_order(
                out_trade_no, description, amount
            )
        except WechatPayError as e:
            log_json(
                "create_payment_wechat_error",
                out_trade_no=out_trade_no, tier=tier, error=str(e),
            )
            return 500, {"ok": False, "error": "微信下单失败"}

        order = Order(
            out_trade_no=out_trade_no,
            api_key=api_key,
            email=email,
            tier=tier,
            amount_cents=amount,
            status="NOTPAY",
            created_at=_now_str(),
        )
        self._store.create(order)

        log_json(
            "order_created",
            out_trade_no=out_trade_no, tier=tier,
            amount_cents=amount, api_key=mask_key(api_key),
            test_amount=test_amount,
        )
        return 200, {
            "ok": True,
            "out_trade_no": out_trade_no,
            "code_url": resp.code_url,
            "amount_cents": amount,
        }

    # ── ② 回调 ──────────────────────────────────────────────
    async def handle_notify(
        self, headers: Mapping[str, str], body: str
    ) -> tuple[int, dict]:
        """POST /api/pay/notify: 验签 → 解密 → 幂等 → 金额核对 → 置 tier。"""
        signature = _hget(headers, "Wechatpay-Signature")
        timestamp = _hget(headers, "Wechatpay-Timestamp")
        nonce = _hget(headers, "Wechatpay-Nonce")
        if not signature or not timestamp or not nonce:
            return 400, {**NOTIFY_FAIL, "message": "缺少签名头"}

        # ① 验签 (微信支付公钥)
        try:
            event_type = self._wechat.verify_notify(signature, timestamp, nonce, body)
        except WechatPayError as e:
            log_json("notify_verify_failed", error=str(e))
            return 401, {**NOTIFY_FAIL, "message": "验签失败"}

        # 非支付成功事件: 直接应答成功 (参考实现)
        if event_type != EVENT_TRANSACTION_SUCCESS:
            return 200, dict(NOTIFY_OK)

        # ② AES-256-GCM 解密 resource
        try:
            payload = json.loads(body)
            resource = payload.get("resource") or {}
            pay_data = self._wechat.decrypt_resource(self._settings.api_v3_key, resource)
        except (WechatPayError, ValueError) as e:
            log_json("notify_decrypt_failed", error=str(e))
            return 400, {**NOTIFY_FAIL, "message": "解密失败"}

        out_trade_no = (pay_data.get("out_trade_no") or "").strip()
        transaction_id = (pay_data.get("transaction_id") or "").strip()
        if not out_trade_no or not transaction_id:
            return 400, {**NOTIFY_FAIL, "message": "缺少 out_trade_no/transaction_id"}

        order = self._store.get(out_trade_no)
        if order is None:
            log_json("notify_order_not_found", out_trade_no=out_trade_no)
            return 404, {**NOTIFY_FAIL, "message": "order not found"}

        # ③ 幂等: 已成功且已置 tier (或 404 已透出) → 短路
        if order.status == "SUCCESS" and (
            order.tier_applied or order.last_error == ERR_API_KEY_NOT_FOUND
        ):
            return 200, dict(NOTIFY_OK)

        # ④ 金额 / mchid / appid 核对 (与本地订单一致)
        amount = pay_data.get("amount") or {}
        try:
            total_cents = int(amount.get("total", -1))
        except (TypeError, ValueError):
            total_cents = -1
        if total_cents != order.amount_cents:
            log_json(
                "notify_amount_mismatch",
                out_trade_no=out_trade_no,
                expected=order.amount_cents, actual=total_cents,
            )
            return 400, {**NOTIFY_FAIL, "message": "金额不一致"}
        if pay_data.get("mchid") != self._settings.mch_id or \
                pay_data.get("appid") != self._settings.app_id:
            log_json(
                "notify_merchant_mismatch",
                out_trade_no=out_trade_no,
                mchid=pay_data.get("mchid"), appid=pay_data.get("appid"),
            )
            return 400, {**NOTIFY_FAIL, "message": "商户信息不一致"}

        # ⑤ NOTPAY → SUCCESS (条件更新, 防竞态; claimed=True 表示本次调用赢得置 tier 权)
        claimed = False
        if order.status == "NOTPAY":
            claimed = self._store.mark_paid(out_trade_no, transaction_id)
            order = self._store.get(out_trade_no) or order

        # ⑥ 置 tier (幂等; 并发重复回调仅 claimed 方执行, 其余短路 → 架构 §7.5)
        if order.tier_applied:
            return 200, dict(NOTIFY_OK)
        # P1-1: _apply_tier_flow 包 try/except (未捕获异常 → NEED_RETRY, 仍回 200
        # 终止微信重试); NEED_RETRY 照旧由微信重试回调触发。恢复/补偿由轮询路径
        # (get_order_status) 与 scripts/reconcile_orders.py 定时任务执行。
        if claimed or order.status == "NEED_RETRY":
            return await self._safe_apply_tier_flow(order, out_trade_no)
        return 200, dict(NOTIFY_OK)

    # ── ③ 轮询 ──────────────────────────────────────────────
    async def get_order_status(self, out_trade_no: str) -> tuple[int, dict]:
        """GET /api/pay/orders/{out_trade_no}: 本地状态 + NOTPAY 时向微信兜底同步。

        P1-1 修复: SUCCESS/NEED_RETRY + tier_applied=0 (非 api_key not found)
        的订单在轮询时触发补偿重试, 用户刷新/轮询即自动恢复, 不再永久卡死。
        """
        order = self._store.get(out_trade_no)
        if order is None:
            return 404, {"ok": False, "error": "order not found"}

        # NOTPAY 时向微信查询实际状态并同步 (参考实现 order_status_handler 兜底)
        if order.status == "NOTPAY":
            try:
                wechat_status = await self._wechat.query_order(out_trade_no)
            except WechatPayError as e:
                log_json("query_order_failed", out_trade_no=out_trade_no, error=str(e))
                wechat_status = "NOTPAY"

            if wechat_status == "SUCCESS":
                # 轮询与回调并发时同样用 claimed 门闩, 避免重复置 tier
                claimed = self._store.mark_paid(out_trade_no, "")
                order = self._store.get(out_trade_no) or order
                if claimed and not order.tier_applied:
                    # 记录本次尝试时间: 后续恢复分支在节流窗口内不再重复尝试
                    self._retry_last_attempt[out_trade_no] = time.monotonic()
                    await self._safe_apply_tier_flow(order, out_trade_no)
                    order = self._store.get(out_trade_no) or order
            elif wechat_status in ("CLOSED", "REVOKED"):
                self._store.mark_closed(out_trade_no)
                order = self._store.get(out_trade_no) or order

        # P1-1 修复: 业务动作未执行的订单 → 轮询即触发补偿重试 (节流防打爆)
        if (
            order.status in ("SUCCESS", "NEED_RETRY")
            and not order.tier_applied
            and order.last_error != ERR_API_KEY_NOT_FOUND
        ):
            last = self._retry_last_attempt.get(out_trade_no, 0.0)
            now = time.monotonic()
            if now - last >= RETRY_MIN_INTERVAL_SECONDS:
                self._retry_last_attempt[out_trade_no] = now
                await self._safe_apply_tier_flow(order, out_trade_no)
                order = self._store.get(out_trade_no) or order

        # 组装响应; 决策 4: 404 场景 HTTP 200 + body error 透出给客户端
        error = ""
        if order.status == "NEED_RETRY":
            error = order.last_error or "置tier失败，系统将自动重试"
        elif order.status == "SUCCESS" and not order.tier_applied:
            if order.last_error == ERR_API_KEY_NOT_FOUND:
                error = "api_key not found: 请联系服务方处理"
            elif order.last_error:
                error = order.last_error
        elif order.status == "SUCCESS" and order.last_error == "welcome_credit already claimed":
            # v2.4: 重复购买 welcome_credit → 透出可读错误 (前端弹"已领取"提示)
            error = "welcome_credit already claimed: 该福利每人仅限一次"

        ok = order.status == "SUCCESS" and order.tier_applied and not error
        return 200, {
            "ok": ok,
            "status": order.status,
            "tier": order.tier,
            "paid_at": order.paid_at or None,
            "tier_applied": order.tier_applied,
            "error": error,
        }

    # ── 业务动作编排 (回调/轮询统一入口) ─────────────────────
    async def _apply_tier_flow(self, order: Order, out_trade_no: str) -> tuple[int, dict]:
        """按订单类型分流 (幂等, 回调/轮询共用)。

        - welcome_credit → _apply_credit_flow (调 add_credit 入账 $1 额度)
        - topup         → _apply_topup_flow (调 add_credit 按实付入账, 不限次)
        - starter/pro    → _apply_set_tier_flow (原置 tier 逻辑, 零改动)
        tier_applied 列名保留, 语义扩展为"业务动作已执行" (零迁移)。
        """
        if order.tier == cfg.WELCOME_CREDIT_ORDER_TYPE:
            return await self._apply_credit_flow(order, out_trade_no)
        if order.tier == cfg.TOPUP_PLAN:
            return await self._apply_topup_flow(order, out_trade_no)
        return await self._apply_set_tier_flow(order, out_trade_no)

    async def _safe_apply_tier_flow(self, order: Order, out_trade_no: str) -> tuple[int, dict]:
        """调用 _apply_tier_flow 并兜底未捕获异常 (P1-1 修复)。

        mark_paid (状态置 SUCCESS) 先提交后, _apply_tier_flow 内任何未捕获异常
        (mark_tier_applied 遇 SQLite 锁 / internal_client 意外异常 / 进程被杀)
        都会让订单卡在 SUCCESS+tier_applied=0 假象, 永久无补偿。
        这里 catch 所有异常 → mark_need_retry 置可重试状态, 仍回 200 终止微信
        重试 (避免重试风暴), 由轮询路径 / scripts/reconcile_orders.py 补偿重试。
        """
        try:
            return await self._apply_tier_flow(order, out_trade_no)
        except Exception as e:  # noqa: BLE001 — 兜底任何未捕获异常
            log_json(
                "tier_flow_unexpected_error",
                out_trade_no=out_trade_no, tier=order.tier,
                api_key=mask_key(order.api_key), error=str(e),
            )
            try:
                self._store.mark_need_retry(out_trade_no, f"apply_tier_flow error: {e}")
            except Exception:  # noqa: BLE001 — 状态标记失败不掩盖原始异常
                pass
            return 200, dict(NOTIFY_OK)

    async def _apply_set_tier_flow(self, order: Order, out_trade_no: str) -> tuple[int, dict]:
        """调境外置 tier; 按结果流转订单状态 (幂等)。"""
        result: SetTierResult = await self._internal.set_tier(
            order.api_key, order.tier, provider_sub_id=out_trade_no
        )

        if result.ok:
            self._store.mark_tier_applied(out_trade_no)
            log_json(
                "tier_applied",
                out_trade_no=out_trade_no, tier=order.tier,
                api_key=mask_key(order.api_key),
            )
            return 200, dict(NOTIFY_OK)

        if result.status_code == 404:
            # 决策 4: api_key not found → 订单保持 SUCCESS + last_error,
            # 应答 SUCCESS 终止微信重试; 客户端轮询可见可读错误, 由客户联系服务方
            self._store.mark_api_key_not_found(out_trade_no)
            log_json(
                "api_key_not_found",
                out_trade_no=out_trade_no, tier=order.tier,
                api_key=mask_key(order.api_key),
            )
            return 200, dict(NOTIFY_OK)

        # 网络 / 401 / 5xx: 可重试 → 订单 NEED_RETRY, 返回 500 让微信重试
        self._store.mark_need_retry(out_trade_no, f"set_tier failed: {result.error}")
        log_json(
            "tier_apply_failed",
            out_trade_no=out_trade_no, tier=order.tier,
            status_code=result.status_code, error=result.error,
        )
        return 500, {**NOTIFY_FAIL, "message": "置tier失败，微信将重试"}

    async def _apply_credit_flow(self, order: Order, out_trade_no: str) -> tuple[int, dict]:
        """Welcome Credit: 调境外 add_credit 入账 $1 额度 (幂等/限次由 internal 兜底)。

        状态流转与置 tier 完全一致 (tier_applied=1 表示"业务动作已执行"):
          - ok (含 credit_added=false: 幂等 idempotent / 限次 already_used)
            → 订单 SUCCESS, 终止渠道重试
            · already_used: 日志告警「重复购买 welcome_credit, 实付 ¥0.01 需人工退款」
              (订单记 SUCCESS, 不加钱, 不阻塞; 金额极小不做自动退款)
            · idempotent: 同支付单重复回调, 正常幂等
          - 404 api_key not found → SUCCESS + last_error (透出), 终止重试
          - 5xx/401/网络 → NEED_RETRY + 500 (微信自动重试回调)
        """
        result: SetTierResult = await self._internal.add_credit(
            order.api_key,
            cfg.WELCOME_CREDIT_CREDIT_USD,
            provider_sub_id=out_trade_no,
            provider="wechat",
            credit_type=cfg.WELCOME_CREDIT_ORDER_TYPE,
        )

        if result.ok:
            if result.credit_added is False:
                if result.reason == "already_used":
                    # v2.4: 重复购买 → 订单 SUCCESS + tier_applied=1 + last_error 透出
                    # (前端轮询可见 "welcome_credit already claimed" → 弹"已领取"提示)
                    self._store.mark_credit_already_claimed(out_trade_no)
                    log_json(
                        "welcome_credit_already_used_refund_required",
                        out_trade_no=out_trade_no, tier=order.tier,
                        api_key=mask_key(order.api_key),
                        amount_cents=order.amount_cents,
                        alert="重复购买 welcome_credit, 实付 ¥0.01 需人工核对退款",
                    )
                else:
                    self._store.mark_tier_applied(out_trade_no)
                    log_json(
                        "welcome_credit_duplicate",
                        out_trade_no=out_trade_no, tier=order.tier,
                        api_key=mask_key(order.api_key),
                        reason=result.reason or "idempotent",
                    )
            else:
                self._store.mark_tier_applied(out_trade_no)
                log_json(
                    "welcome_credit_applied",
                    out_trade_no=out_trade_no, tier=order.tier,
                    api_key=mask_key(order.api_key),
                    credit_usd=cfg.WELCOME_CREDIT_CREDIT_USD,
                )
            return 200, dict(NOTIFY_OK)

        if result.status_code == 404:
            # 决策 4 同款语义: api_key not found → 订单保持 SUCCESS + last_error,
            # 应答 SUCCESS 终止微信重试; 客户端轮询可见可读错误, 由客户联系服务方
            self._store.mark_api_key_not_found(out_trade_no)
            log_json(
                "api_key_not_found",
                out_trade_no=out_trade_no, tier=order.tier,
                api_key=mask_key(order.api_key),
            )
            return 200, dict(NOTIFY_OK)

        # 网络 / 401 / 5xx: 可重试 → 订单 NEED_RETRY, 返回 500 让微信重试
        self._store.mark_need_retry(out_trade_no, f"add_credit failed: {result.error}")
        log_json(
            "welcome_credit_apply_failed",
            out_trade_no=out_trade_no, tier=order.tier,
            status_code=result.status_code, error=result.error,
        )
        return 500, {**NOTIFY_FAIL, "message": "加额度失败，微信将重试"}

    async def _apply_topup_flow(self, order: Order, out_trade_no: str) -> tuple[int, dict]:
        """自由充值: 调境外 add_credit 按订单实付金额入账 (credit_type='' 不限次)。

        入账金额 = 订单落库 amount_cents 换算 (amount_cents / 720), 不用前端值 /
        回调报文 (回调金额核对 total_cents == order.amount_cents 已保证实付 = 订单
        金额 → 防篡改闭环, 用户不可能"少付多入账")。
        状态流转与 _apply_credit_flow 完全一致 (tier_applied=1 表示"业务动作已执行"):
          - ok (含 credit_added=false: 幂等 idempotent, 同单重复回调)
            → 订单 SUCCESS, 终止渠道重试
          - 404 api_key not found → SUCCESS + last_error (透出), 终止重试
          - 5xx/401/网络 → NEED_RETRY + 500 (微信自动重试回调)
        """
        amount_usd = round(order.amount_cents / cfg.TOPUP_USD_PER_CNY_DIVISOR, 6)
        result: SetTierResult = await self._internal.add_credit(
            order.api_key,
            amount_usd,
            provider_sub_id=out_trade_no,
            provider="wechat",
            credit_type="",  # 关键: 绕过 welcome_credit 限次, 任意次数充值
        )

        if result.ok:
            self._store.mark_tier_applied(out_trade_no)
            if result.credit_added is False:
                # 同单重复回调 (credit_type='' 无限次键, 只可能幂等命中)
                log_json(
                    "topup_duplicate",
                    out_trade_no=out_trade_no, tier=order.tier,
                    api_key=mask_key(order.api_key),
                    reason=result.reason or "idempotent",
                )
            else:
                log_json(
                    "topup_applied",
                    out_trade_no=out_trade_no, tier=order.tier,
                    api_key=mask_key(order.api_key),
                    amount_cents=order.amount_cents,
                    credit_usd=amount_usd,
                )
            return 200, dict(NOTIFY_OK)

        if result.status_code == 404:
            # 决策 4 同款语义: api_key not found → 订单保持 SUCCESS + last_error,
            # 应答 SUCCESS 终止微信重试; 客户端轮询可见可读错误, 由客户联系服务方
            self._store.mark_api_key_not_found(out_trade_no)
            log_json(
                "api_key_not_found",
                out_trade_no=out_trade_no, tier=order.tier,
                api_key=mask_key(order.api_key),
            )
            return 200, dict(NOTIFY_OK)

        # 网络 / 401 / 5xx: 可重试 → 订单 NEED_RETRY, 返回 500 让微信重试
        self._store.mark_need_retry(out_trade_no, f"add_credit failed: {result.error}")
        log_json(
            "topup_apply_failed",
            out_trade_no=out_trade_no, tier=order.tier,
            status_code=result.status_code, error=result.error,
        )
        return 500, {**NOTIFY_FAIL, "message": "加额度失败，微信将重试"}

    # ── 工具 ────────────────────────────────────────────────
    def _test_token_valid(self, test_token: str | None) -> bool:
        """内部测试 token 校验: 配置为空=功能禁用; 恒时比较 (secrets) 防时序侧信道。"""
        expected = (self._settings.pay_test_token or "").strip()
        if not expected:
            return False
        return bool(test_token) and secrets.compare_digest(test_token, expected)

    @staticmethod
    def _gen_out_trade_no() -> str:
        """网关订单号: 'VD' + 20 位随机 hex (架构 §3.2)。"""
        return "VD" + secrets.token_hex(10)
