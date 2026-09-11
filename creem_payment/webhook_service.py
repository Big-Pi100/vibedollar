"""Creem webhook 事件处理: 验签 + 13 类事件分发 (置 tier / 标状态 / 告警)。

事件 → 动作映射 (架构 §4.2, 全量 13 类):

  支付事件 (置 tier, provider='creem', provider_sub_id=subscription id, 幂等):
    checkout.completed / subscription.active / subscription.paid
    ※ P1-3 修复 (2026-08 review): 仅 checkout.completed (首付) 与
      subscription.paid (续费扣款) 允许延长订阅周期; subscription.update
      (active/paid) 是通用状态变更 → 只同步状态, 不调 set_tier
  支付事件 (Welcome Credit 分流, v1.3): metadata.plan == "welcome_credit" →
    走 _apply_credit (调 internal add_credit, credit_type='welcome_credit'),
    onetime 产品若同时触发 subscription 支付事件也不漏发 (add_credit 幂等兜底)
  支付事件 (自由充值分流, v1.1): metadata.plan == "topup" →
    走 _apply_topup (提取实付金额 → 范围校验 [$1, $200] → add_credit, credit_type=''),
    金额超范围/缺失 → 告警人工核查退款, 不加钱, 回 200 终止重试
    ※ P1-2 修复 (2026-08 review): topup 入账幂等键统一用 checkout id
      (checkout.completed 取 object.id; subscription.* 优先引用其 checkout id),
      双事件映射同一 key → internal UNIQUE(provider, provider_sub_id) 去重
  状态事件 (subscriptions_store 标状态, 不动 api_keys.tier):
    subscription.scheduled_cancel / canceled → status='cancelled' (保留 period_end, tier 不变)
    subscription.past_due / unpaid           → 标状态 + 告警 (不降级, 用户已付当期费用)
    subscription.expired                     → 标 status='expired' (置 free 由 reconcile 统一做)
    subscription.paused                      → 标 status='paused' + 告警
    subscription.update                      → 按 object.status 分发 (P1-3: active/paid 只同步状态)
    ※ onetime 产品 (welcome_credit / topup) 状态事件直接跳过 (return "recorded") —
      onetime 无订阅记录, 不标状态、不误告警"订阅不存在"
  只记录不动作:
    subscription.trialing                    → 记录 (产品未配置试用)
    refund.created / dispute.created         → 只告警 + 记录 (不自动降级, 人工核查)
  未知事件                                    → 记录 unhandled, 回 200 (防重试风暴)

错误语义 (架构 §5.3):
  - 验签失败 → 401 (Creem 按 30s→1m→5m→1h 渐进退避重试, events.db 不落)
  - 置 tier 5xx/网络 → 500 + events.db 标 pending (让 Creem 重试, 重试成功前不重复置 tier)
  - api_key not found / 业务错误 → 记录 + 告警, 回 200 (人工核查退款)
"""

from __future__ import annotations

import json
import logging
from datetime import datetime

from creem_payment.config import (
    CREEM_TOPUP_MAX_USD,
    CREEM_TOPUP_MIN_USD,
    WELCOME_CREDIT_AMOUNT_USD,
)
from creem_payment.creem import verify_signature
from creem_payment.events_store import EventsStore
from creem_payment.internal_client import InternalSetTierClient
from creem_payment.subscriptions_store import SubscriptionsStore

logger = logging.getLogger("creem_payment.webhook")


class RetryableWebhookError(Exception):
    """webhook 处理遇到可重试错误 (内部置 tier 5xx/网络), 返回 500 让 Creem 重试。"""


class WebhookService:
    """Creem webhook 事件分发服务 (类图 WebhookService)。"""

    def __init__(
        self,
        internal_client: InternalSetTierClient,
        subscriptions_store: SubscriptionsStore,
        events_store: EventsStore,
        *,
        secret: str,
        alert=None,
    ) -> None:
        self._internal = internal_client
        self._subs = subscriptions_store
        self._events = events_store
        self._secret = secret
        self._alert = alert or self._default_alert

    # ── 入口 ────────────────────────────────────────────────

    async def handle_event(self, raw_body: bytes, headers: dict) -> tuple[int, dict]:
        """验签 + 幂等去重 + 分发。返回 (http_status, response_body)。

        Args:
            raw_body: 原始 request body 字节 (必须来自 await request.body()).
            headers: 请求头 dict (至少含 creem-signature).
        """
        signature = self._extract_signature(headers)
        if not verify_signature(raw_body, signature, self._secret):
            self._alert("验签失败", signature_present=bool(signature))
            return 401, {"ok": False, "error": "invalid signature"}

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:  # noqa: BLE001
            self._alert("webhook body 解析失败", error=str(e))
            return 400, {"ok": False, "error": "invalid json"}

        # 2026-08-21 修复: Creem payload 用 eventType 字段 (代码原只读 type → 事件名
        # 恒空 → 全部 unhandled → 付款成功但不置 tier/加 credit)
        event_name = str(payload.get("type") or payload.get("eventType") or "").strip()
        event_id = self._build_event_id(payload, event_name)
        obj = self._get_object(payload)

        # 幂等: 已成功处理过的事件直接回 200 (summary='pending' 不算重复, 允许重试)
        if self._events.is_duplicate(event_id):
            return 200, {"ok": True, "duplicate": True, "event": event_name}

        # P1-2 (review-sec, 2026-09-11): 入库前把 payload 里的 api_key 脱敏。
        # 原实现只对 api_key **列**做掩码, payload 原始报文整段落库 →
        # creem_events.db 一泄漏就是全部 Creem 渠道用户的可用 key。
        safe_payload = self._mask_payload(payload)
        try:
            summary = await self._dispatch(event_name, payload)
        except RetryableWebhookError as e:
            # 置 tier 失败: 记录 pending, 返回 500 让 Creem 重试
            self._events.record(event_id, event_name, "pending", payload=safe_payload)
            self._alert("置tier失败", event_name=event_name, error=str(e))
            return 500, {"ok": False, "error": f"retryable error: {e}"}

        metadata = self._extract_metadata(obj)
        sub_id = self._extract_sub_id(obj)
        period_end = self._to_local_ts(str(obj.get("current_period_end") or ""))
        self._events.record(
            event_id,
            event_name,
            summary,
            api_key=self._mask(str(metadata.get("api_key") or "")),
            provider_sub_id=sub_id,
            status=str(obj.get("status") or ""),
            period_end=period_end,
            payload=safe_payload,
        )
        return 200, {"ok": True, "summary": summary, "event": event_name}

    def _mask_payload(self, payload: dict) -> dict:
        """深拷贝 payload 并把 metadata.api_key 换成掩码 (P1-2)。

        处理路径与实际业务一致: data.object.metadata 或 object.metadata;
        找不到就原样返回 (不做无谓改动)。脱敏后的报文仍保留排查所需的
        金额/状态/订阅 id 等字段。
        """
        import copy

        try:
            safe = copy.deepcopy(payload)
        except Exception:  # noqa: BLE001 — 极端情况下宁可丢 payload 也不落明文
            return {"_redacted": "payload deepcopy failed"}
        targets = []
        data = safe.get("data")
        if isinstance(data, dict):
            targets.append(data.get("object"))
        targets.append(safe.get("object"))
        for obj in targets:
            if isinstance(obj, dict):
                md = obj.get("metadata")
                if isinstance(md, dict) and md.get("api_key"):
                    md["api_key"] = self._mask(str(md["api_key"]))
        return safe

    # ── 事件分发 ────────────────────────────────────────────

    async def _dispatch(self, event_name: str, payload: dict) -> str:
        """事件名 → handler, 返回 summary (处理结果描述)。"""
        handlers = {
            "checkout.completed": self._handle_checkout_completed,
            "subscription.active": self._handle_subscription_active,
            "subscription.paid": self._handle_subscription_paid,
            "subscription.update": self._handle_subscription_update,
            "subscription.scheduled_cancel": self._handle_subscription_scheduled_cancel,
            "subscription.canceled": self._handle_subscription_canceled,
            "subscription.past_due": self._handle_subscription_past_due,
            "subscription.unpaid": self._handle_subscription_unpaid,
            "subscription.expired": self._handle_subscription_expired,
            "subscription.trialing": self._handle_subscription_trialing,
            "subscription.paused": self._handle_subscription_paused,
            "refund.created": self._handle_refund_created,
            "dispute.created": self._handle_dispute_created,
        }
        handler = handlers.get(event_name)
        if handler is None:
            self._alert("未知事件", event_name=event_name)
            return "unhandled"
        return await handler(payload)

    # ── 支付事件: 置 tier / 加额度 (Welcome Credit 分流) ─────

    async def _handle_checkout_completed(self, payload: dict) -> str:
        """首单支付成功: object.metadata {api_key, plan}; sub_id = object.subscription.id。"""
        obj = self._get_object(payload)
        if self._is_welcome_credit(obj):
            return await self._apply_credit(obj, "checkout.completed")
        if self._is_topup(obj):
            return await self._apply_topup(obj, "checkout.completed")
        return await self._apply_tier(obj, "checkout.completed")

    async def _handle_subscription_active(self, payload: dict) -> str:
        """订阅激活 (与首单 checkout.completed 并行触发, 幂等无害)。

        onetime 产品 (welcome_credit / topup) 若 Creem 仍触发 subscription 事件
        也不漏发, 由 internal add_credit 幂等兜底 (设计 §2.4.3)。
        """
        obj = self._get_object(payload)
        if self._is_welcome_credit(obj):
            return await self._apply_credit(obj, "subscription.active")
        if self._is_topup(obj):
            return await self._apply_topup(obj, "subscription.active")
        return await self._apply_tier(obj, "subscription.active")

    async def _handle_subscription_paid(self, payload: dict) -> str:
        """续费成功: 同一 subscription id → internal 幂等顺延 period_end。"""
        obj = self._get_object(payload)
        if self._is_welcome_credit(obj):
            return await self._apply_credit(obj, "subscription.paid")
        if self._is_topup(obj):
            return await self._apply_topup(obj, "subscription.paid")
        return await self._apply_tier(obj, "subscription.paid")

    async def _apply_tier(self, obj: dict, event_name: str) -> str:
        """解析 metadata → 调 internal_api set_tier (provider='creem')。

        返回 summary:
          - tier_set            置 tier 成功
          - invalid_metadata    metadata 缺失或 api_key 非 vibedollar_ 前缀 (告警)
          - invalid_plan        plan 不在 {starter, pro} (告警)
          - missing_sub_id      无 subscription id (告警)
          - api_key_not_found   internal 404 (告警 + 人工核查退款, 不重试)
          - set_tier_failed     internal 400/401 (配置/契约错误, 告警, 不重试)
        抛 RetryableWebhookError: internal 5xx/网络 (可重试)。
        """
        metadata = self._extract_metadata(obj)
        api_key = str(metadata.get("api_key") or "").strip()
        plan = str(metadata.get("plan") or "").strip().lower()
        sub_id = self._extract_sub_id(obj)

        if not api_key or not api_key.startswith("vibedollar_"):
            self._alert("metadata 缺失或非法 api_key", event_name=event_name, api_key=self._mask(api_key))
            return "invalid_metadata"
        tier = self._map_tier(plan)
        if not tier:
            self._alert("metadata plan 非法", event_name=event_name, plan=plan)
            return "invalid_plan"
        if not sub_id:
            self._alert("缺少 subscription id", event_name=event_name)
            return "missing_sub_id"

        result = await self._internal.set_tier(api_key, tier, sub_id, provider="creem")
        if result.ok:
            return "tier_set"
        if result.status_code == 404:
            # 决策 4: api_key not found → 记录告警, 人工核查退款 (与微信一致)
            self._alert("api_key not found", event_name=event_name, api_key=self._mask(api_key))
            return "api_key_not_found"
        if result.status_code in (400, 401):
            self._alert(
                "置tier失败",
                event_name=event_name,
                status_code=result.status_code,
                error=result.error,
            )
            return "set_tier_failed"
        # 5xx / 0 (网络/超时) → 可重试
        raise RetryableWebhookError(f"set_tier {result.status_code}: {result.error}")

    async def _apply_credit(self, obj: dict, event_name: str) -> str:
        """Welcome Credit 入账: 调 internal_api add_credit (provider='creem', credit_type='welcome_credit')。

        返回 summary:
          - credit_added         入账成功 (首次)
          - credit_duplicate     幂等/限次命中 (同单重复回调 / 已购过), 视为成功回 200;
                                 reason=already_used 时告警"重复购买需人工退款" (设计 §7.7)
          - invalid_metadata     metadata 缺失或 api_key 非 vibedollar_ 前缀 (告警)
          - missing_sub_id       无 checkout/subscription id (告警)
          - api_key_not_found    internal 404 (告警 + 人工核查退款, 不重试)
          - add_credit_failed    internal 400/401 (配置/契约错误, 告警, 不重试)
        抛 RetryableWebhookError: internal 5xx/网络 (可重试, 让 Creem 重发)。
        """
        metadata = self._extract_metadata(obj)
        api_key = str(metadata.get("api_key") or "").strip()
        sub_id = self._extract_sub_id(obj)

        if not api_key or not api_key.startswith("vibedollar_"):
            self._alert("metadata 缺失或非法 api_key", event_name=event_name, api_key=self._mask(api_key))
            return "invalid_metadata"
        if not sub_id:
            self._alert("缺少 checkout/subscription id", event_name=event_name)
            return "missing_sub_id"

        result = await self._internal.add_credit(
            api_key,
            amount_usd=WELCOME_CREDIT_AMOUNT_USD,
            provider_sub_id=sub_id,
            provider="creem",
            credit_type="welcome_credit",
        )
        if result.ok:
            if result.duplicate:
                if result.reason == "already_used":
                    # 限次命中: 同 api_key 已购过 welcome_credit (跨渠道合计一次) →
                    # 本次实付 $0.01 已真实收款, 告警运营人工退款 (金额极小, 不自动退)
                    self._alert(
                        "重复购买 welcome_credit 需人工退款",
                        event_name=event_name,
                        api_key=self._mask(api_key),
                        provider_sub_id=sub_id,
                    )
                return "credit_duplicate"
            return "credit_added"
        if result.status_code == 404:
            # 决策 4: api_key not found → 记录告警, 人工核查退款 (与置 tier 一致)
            self._alert("api_key not found", event_name=event_name, api_key=self._mask(api_key))
            return "api_key_not_found"
        if result.status_code in (400, 401):
            self._alert(
                "add_credit 失败",
                event_name=event_name,
                status_code=result.status_code,
                error=result.error,
            )
            return "add_credit_failed"
        # 5xx / 0 (网络/超时) → 可重试
        raise RetryableWebhookError(f"add_credit {result.status_code}: {result.error}")

    async def _apply_topup(self, obj: dict, event_name: str) -> str:
        """自由充值入账 (v1.1): 提取实付金额 → 范围校验 [$1, $200] → add_credit (credit_type='')。

        金额以 **webhook 实付** 为准 (不信任任何前端传值, 设计 §3 S3); PWYW 最低价
        $1 由 Creem 强制, webhook 校验是第二道防线 (防 Creem 配置错误/字段解析错误)。
        幂等键 (P1-2 修复): provider_sub_id 统一为 checkout id (checkout.completed
        取 object.id; subscription.* 优先引用其 checkout id), 双事件映射同一 key
        → internal UNIQUE(provider, provider_sub_id) 去重, 杜绝双事件双入账。

        返回 summary:
          - topup_credited          入账成功 (首次)
          - topup_duplicate         幂等命中 (同单重复回调), 视为成功回 200
          - topup_amount_missing    实付金额字段缺失 (告警人工核查, 不加钱, 回 200)
          - topup_amount_out_of_range 实付 ∉ [$1, $200] (钱已收 → 告警人工退款, 不加钱, 回 200)
          - invalid_metadata        metadata 缺失或 api_key 非 vibedollar_ 前缀 (告警)
          - missing_sub_id          无 checkout/subscription id (告警)
          - api_key_not_found       internal 404 (告警 + 人工核查退款, 不重试)
          - add_credit_failed       internal 400/401 (配置/契约错误, 告警, 不重试)
        抛 RetryableWebhookError: internal 5xx/网络 (可重试, 让 Creem 重发)。
        """
        metadata = self._extract_metadata(obj)
        api_key = str(metadata.get("api_key") or "").strip()
        sub_id = self._extract_sub_id(obj)
        # P1-2 修复: topup 入账幂等键统一用 checkout id — 同一次付款的
        # checkout.completed 与 subscription.active/paid/update 事件都映射到同一
        # key → internal UNIQUE(provider, provider_sub_id) 去重, 杜绝双事件双入账。
        #   - checkout.completed: object.id 即 checkout id (恒存在)
        #   - subscription.*: 优先引用其 checkout id, 与 checkout.completed 对齐
        #     (object.checkout.id / object.checkout_id / metadata.checkout_id)
        idem_key = self._topup_idem_key(obj, event_name, sub_id)

        if not api_key or not api_key.startswith("vibedollar_"):
            self._alert("metadata 缺失或非法 api_key", event_name=event_name, api_key=self._mask(api_key))
            return "invalid_metadata"
        if not idem_key:
            self._alert("缺少 checkout/subscription id", event_name=event_name)
            return "missing_sub_id"

        paid_usd = self._extract_paid_amount(obj)
        if paid_usd is None:
            # 实付金额字段缺失: 钱可能已收但无法入账 → 告警人工核查, 不加钱, 回 200
            self._alert(
                "topup 实付金额字段缺失需人工核查",
                event_name=event_name,
                api_key=self._mask(api_key),
                provider_sub_id=sub_id,
                raw_amounts=self._raw_amount_fields(obj),
            )
            return "topup_amount_missing"

        if not (CREEM_TOPUP_MIN_USD <= paid_usd <= CREEM_TOPUP_MAX_USD):
            # 超范围: 钱已真实收款 → 不加钱, 告警人工退款, 回 200 终止重试 (防重试风暴)
            self._alert(
                "topup 实付金额超范围需人工退款",
                event_name=event_name,
                api_key=self._mask(api_key),
                provider_sub_id=sub_id,
                paid_usd=paid_usd,
                raw_amounts=self._raw_amount_fields(obj),
                alert=f"topup 实付金额 ∉ [${CREEM_TOPUP_MIN_USD:g}, ${CREEM_TOPUP_MAX_USD:g}], 不加钱, 请人工核查退款",
            )
            return "topup_amount_out_of_range"

        result = await self._internal.add_credit(
            api_key,
            amount_usd=round(paid_usd, 6),
            provider_sub_id=idem_key,
            provider="creem",
            credit_type="",  # 关键: 绕过 welcome_credit 限次, 任意次数充值
        )
        if result.ok:
            if result.duplicate:
                return "topup_duplicate"
            return "topup_credited"
        if result.status_code == 404:
            # 决策 4: api_key not found → 记录告警, 人工核查退款 (与置 tier 一致)
            self._alert("api_key not found", event_name=event_name, api_key=self._mask(api_key))
            return "api_key_not_found"
        if result.status_code in (400, 401):
            self._alert(
                "add_credit 失败",
                event_name=event_name,
                status_code=result.status_code,
                error=result.error,
            )
            return "add_credit_failed"
        # 5xx / 0 (网络/超时) → 可重试
        raise RetryableWebhookError(f"add_credit {result.status_code}: {result.error}")

    # ── 状态事件: 标状态 (不动 api_keys.tier) ────────────────

    async def _handle_subscription_scheduled_cancel(self, payload: dict) -> str:
        """计划周期末取消: 标 cancelled, 保留 period_end, tier 不变。"""
        return self._mark_status(payload, "cancelled", alert_word="订阅取消")

    async def _handle_subscription_canceled(self, payload: dict) -> str:
        """已取消: 同上 (到期由 reconcile 置 free)。"""
        return self._mark_status(payload, "cancelled", alert_word="订阅取消")

    async def _handle_subscription_past_due(self, payload: dict) -> str:
        """扣款失败, 催缴中: 标 past_due, 保留 tier (Creem 会重试扣款)。"""
        return self._mark_status(payload, "past_due", alert_word="扣款失败")

    async def _handle_subscription_unpaid(self, payload: dict) -> str:
        """扣款失败, 催缴结束: 标 unpaid, 保留 tier 至 period_end。"""
        return self._mark_status(payload, "unpaid", alert_word="扣款失败")

    async def _handle_subscription_expired(self, payload: dict) -> str:
        """订阅周期结束: 标 expired (置 free 由每日 reconcile 统一执行)。"""
        return self._mark_status(payload, "expired", alert=False)

    async def _handle_subscription_paused(self, payload: dict) -> str:
        """订阅暂停: 标 paused, 保留 tier (暂停期不扣费)。"""
        return self._mark_status(payload, "paused", alert_word="订阅暂停")

    async def _handle_subscription_update(self, payload: dict) -> str:
        """通用状态变更: 读 object.status 分发。

        P1-3 修复 (2026-08 review): 订阅档位 status in ('active','paid') 时
        **只同步状态**, 不调 set_tier — update 是通用状态变更 (改卡/元数据变更等),
        非支付事件, 调 set_tier 会无条件把 current_period_end 重置为 now+1 月,
        用户可借非续费事件免费顺延订阅周期。仅 checkout.completed (首付) 与
        subscription.paid (续费扣款) 允许延长周期 (对应 _handle_checkout_completed /
        _handle_subscription_paid, 仍走 _apply_tier)。
        onetime 产品 (welcome_credit / topup) 保持入账分流: onetime 无订阅周期,
        若 Creem 仅发 update 事件 (不发 active/paid) 也不漏发, 由 internal 幂等兜底。
        """
        obj = self._get_object(payload)
        status = str(obj.get("status") or "").strip().lower()
        if status in ("active", "paid"):
            if self._is_welcome_credit(obj):
                return await self._apply_credit(obj, "subscription.update")
            if self._is_topup(obj):
                return await self._apply_topup(obj, "subscription.update")
            return self._sync_status(payload, "active")
        if status in ("canceled", "cancelled", "scheduled_cancel"):
            return self._mark_status(payload, "cancelled", alert_word="订阅取消")
        if status == "past_due":
            return self._mark_status(payload, "past_due", alert_word="扣款失败")
        if status == "unpaid":
            return self._mark_status(payload, "unpaid", alert_word="扣款失败")
        if status == "expired":
            return self._mark_status(payload, "expired", alert=False)
        if status == "paused":
            return self._mark_status(payload, "paused", alert_word="订阅暂停")
        if status == "trialing":
            return "recorded"
        self._alert("未知状态", event_name="subscription.update", status=status)
        return "unhandled_status"

    def _mark_status(self, payload: dict, status: str, *, alert_word: str = "", alert: bool = True) -> str:
        """标状态: UPDATE subscriptions SET status=? WHERE provider='creem' AND provider_sub_id=?。

        onetime 产品 (welcome_credit / topup) 无订阅记录 → 状态类事件直接跳过
        (return "recorded"), 不标状态、不误告警"订阅不存在" (设计 §2.4.3)。
        """
        obj = self._get_object(payload)
        if self._is_onetime(obj):
            return "recorded"
        sub_id = self._extract_sub_id(obj)
        event_name = str(payload.get("type") or "")
        if not sub_id:
            self._alert("缺少 subscription id", event_name=event_name)
            return "missing_sub_id"
        rows = self._subs.mark_status(sub_id, status)
        if rows == 0:
            self._alert("订阅不存在", provider_sub_id=sub_id, status=status)
        if alert:
            self._alert(alert_word, provider_sub_id=sub_id, status=status)
        return f"marked_{status}"

    def _sync_status(self, payload: dict, status: str) -> str:
        """仅同步订阅状态 (P1-3: subscription.update 非支付事件, 不置 tier / 不延长周期)。

        与 _mark_status 的差异: 行不存在时不告警 (update 事件可能先于 active 到达,
        属正常时序, 不产生噪声); onetime 产品直接跳过 (return "recorded")。
        """
        obj = self._get_object(payload)
        if self._is_onetime(obj):
            return "recorded"
        sub_id = self._extract_sub_id(obj)
        if not sub_id:
            self._alert("缺少 subscription id", event_name=str(payload.get("type") or ""))
            return "missing_sub_id"
        self._subs.mark_status(sub_id, status)
        return f"marked_{status}"

    # ── 只记录 / 告警事件 ───────────────────────────────────

    async def _handle_subscription_trialing(self, payload: dict) -> str:
        """试用开始: 只记录 (vibedollar 产品未配置试用, 若未来启用再评估)。"""
        return "recorded"

    async def _handle_refund_created(self, payload: dict) -> str:
        """退款发起 (MoR 已处理): 只告警 + 记录, 不自动降级 (人工核查防误伤)。"""
        self._alert("退款事件", provider_sub_id=self._extract_sub_id(self._get_object(payload)))
        return "refund_recorded"

    async def _handle_dispute_created(self, payload: dict) -> str:
        """拒付发起 (风险高): 告警级别最高, 只告警 + 记录, 人工立即介入。"""
        self._alert("拒付事件", provider_sub_id=self._extract_sub_id(self._get_object(payload)))
        return "dispute_recorded"

    # ── 提取辅助 ────────────────────────────────────────────

    @staticmethod
    def _is_welcome_credit(obj: dict) -> bool:
        """metadata.plan == 'welcome_credit' (onetime 产品, 走 add_credit 而非置 tier)。"""
        meta = obj.get("metadata") or {}
        plan = str(meta.get("plan") or "").strip().lower() if isinstance(meta, dict) else ""
        return plan == "welcome_credit"

    @staticmethod
    def _is_topup(obj: dict) -> bool:
        """metadata.plan == 'topup' (自由充值 onetime 产品, 走 _apply_topup 按实付入账)。"""
        meta = obj.get("metadata") or {}
        plan = str(meta.get("plan") or "").strip().lower() if isinstance(meta, dict) else ""
        return plan == "topup"

    @staticmethod
    def _is_onetime(obj: dict) -> bool:
        """onetime 产品 (welcome_credit / topup): 无订阅记录, 状态事件直接跳过。"""
        meta = obj.get("metadata") or {}
        plan = str(meta.get("plan") or "").strip().lower() if isinstance(meta, dict) else ""
        return plan in ("welcome_credit", "topup")

    @staticmethod
    def _raw_amount_fields(obj: dict) -> dict:
        """把各候选金额字段的原始值摊平出来，专供告警/排查用。

        单位语义一旦变化（Creem 改字段或改单位），只有原始值能一眼看出问题，
        所以金额缺失/超范围时都带上它。
        """
        out: dict[str, object] = {}
        for label, holder in (("object", obj),
                              ("order", obj.get("order")),
                              ("payment", obj.get("payment"))):
            if not isinstance(holder, dict):
                continue
            for key in ("amount", "total", "amount_paid", "sub_total", "currency", "type"):
                if key in holder:
                    out[f"{label}.{key}"] = holder[key]
        product = obj.get("product")
        if isinstance(product, dict) and "price" in product:
            out["product.price"] = product["price"]
        return out

    @staticmethod
    def _extract_paid_amount(obj: dict) -> float | None:
        """从 webhook object 提取实付金额 (USD, 元)。

        2026-09-11 修正 (review-pay P0-1, 用 2026-08-21 **生产真实报文**定标):
          真实报文长这样 (checkout.completed, mode=prod, 产品标价 $1.00):
              object.order.amount      = 100
              object.order.amount_paid = 100
              object.order.sub_total   = 100
              object.order.currency    = USD
              object.product.price     = 100
          → 两条结论:
            ① Creem 的金额字段是**最小货币单位(分)**, 不是元 → 必须 /100;
            ② 金额位于 `object.order.*`, 旧实现只看 object 顶层的
               amount/total/amount_paid → 真实充值会取不到 → 走 topup_amount_missing,
               客户付了钱却拿不到额度 (静默漏入账, 另一侧的故障)。

        现在依次尝试 object.{amount,total,amount_paid} / object.order.{amount,amount_paid,
        sub_total} / object.payment.amount, 取第一个可用值, 统一按分 → 元。
        若上游某天改回"元"(如 1.00), 换算后会小于下限 $1 → 上层范围校验拦住并告警,
        不会错记 —— 失败方向是安全的一侧。
        """
        holders = [obj]
        for key in ("order", "payment"):
            sub = obj.get(key)
            if isinstance(sub, dict):
                holders.append(sub)
        keys_by_holder = (("amount", "total", "amount_paid"),
                          ("amount", "amount_paid", "sub_total"),
                          ("amount",))
        for holder, keys in zip(holders, keys_by_holder):
            for key in keys:
                val = holder.get(key)
                raw: float | None = None
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    raw = float(val)
                elif isinstance(val, str):
                    try:
                        raw = float(val.strip())
                    except ValueError:
                        raw = None
                if raw is not None:
                    return round(raw / 100.0, 6)   # Creem 金额是最小单位(分)
        return None

    @staticmethod
    def _extract_signature(headers: dict) -> str:
        """取 creem-signature header (大小写不敏感)。"""
        if not headers:
            return ""
        for key, value in headers.items():
            if str(key).lower() == "creem-signature":
                return str(value or "").strip()
        return ""

    @staticmethod
    def _get_object(payload: dict) -> dict:
        # 2026-08-21 修复: Creem payload 的 object 在顶层 (data.object 兼容保留)
        obj = payload.get("object") or (payload.get("data") or {}).get("object") or {}
        return obj if isinstance(obj, dict) else {}

    @staticmethod
    def _extract_metadata(obj: dict) -> dict:
        meta = obj.get("metadata") or {}
        return meta if isinstance(meta, dict) else {}

    @staticmethod
    def _extract_sub_id(obj: dict) -> str:
        """subscription id: subscription 事件取 object.id; checkout 事件取 object.subscription.id。"""
        sub = obj.get("subscription") or {}
        if isinstance(sub, dict):
            sid = str(sub.get("id") or "").strip()
            if sid:
                return sid
        return str(obj.get("id") or "").strip()

    @staticmethod
    def _extract_checkout_id(obj: dict) -> str:
        """提取 checkout id (topup 统一幂等键, P1-2 修复)。

        优先顺序:
          1. object.checkout.id  (subscription 事件嵌套 checkout 对象)
          2. object.checkout_id  (subscription 事件扁平字段)
          3. object.metadata.checkout_id (渠道配置 checkout 时注入的引用)
        """
        checkout = obj.get("checkout")
        if isinstance(checkout, dict):
            cid = str(checkout.get("id") or "").strip()
            if cid:
                return cid
        cid = str(obj.get("checkout_id") or "").strip()
        if cid:
            return cid
        meta = obj.get("metadata")
        if isinstance(meta, dict):
            cid = str(meta.get("checkout_id") or "").strip()
            if cid:
                return cid
        return ""

    def _topup_idem_key(self, obj: dict, event_name: str, sub_id: str) -> str:
        """topup 入账幂等键 (P1-2 修复)。

        - checkout.completed: object.id 即 checkout id (恒存在), 作为统一键
        - subscription.*: 优先 checkout id (与 checkout.completed 对齐);
          缺失回退 sub id 并告警 — 需 sandbox 实测确认 Creem subscription 事件
          是否携带 checkout 引用; 回退保持旧行为, 但告警运营核查防双入账。
        """
        if event_name == "checkout.completed":
            return str(obj.get("id") or "").strip() or sub_id
        checkout_id = self._extract_checkout_id(obj)
        if checkout_id:
            return checkout_id
        if sub_id:
            self._alert(
                "topup 订阅事件缺 checkout 引用, 幂等键回退 sub id",
                event_name=event_name,
                provider_sub_id=sub_id,
            )
        return sub_id

    @staticmethod
    def _map_tier(plan: str) -> str:
        plan = (plan or "").strip().lower()
        return plan if plan in ("starter", "pro") else ""

    @staticmethod
    def _build_event_id(payload: dict, event_name: str) -> str:
        """事件幂等键: payload.id (若 Creem 提供) 否则 event_name:object.id。"""
        pid = str(payload.get("id") or "").strip()
        if pid:
            return pid
        obj = WebhookService._get_object(payload)
        oid = WebhookService._extract_sub_id(obj) or str(obj.get("id") or "").strip()
        return f"{event_name}:{oid}" if oid else f"{event_name}:unknown"

    @staticmethod
    def _to_local_ts(iso_utc: str) -> str:
        """ISO 8601 UTC → 本地 %Y-%m-%dT%H:%M:%S (与 mcp_server/internal_api 一致)。"""
        if not iso_utc:
            return ""
        s = str(iso_utc).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt.astimezone().strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return s

    @staticmethod
    def _mask(api_key: str) -> str:
        """日志脱敏: api_key 只记前 12 位 (共享知识 §8)。"""
        key = str(api_key or "")
        if len(key) <= 12:
            return key
        return key[:12] + "…"

    @staticmethod
    def _default_alert(message: str, **ctx) -> None:
        """默认告警: 结构化 JSON 日志 (告警通道接入点, 复用微信网关通道待 T05)。"""
        record = {"alert": message, **ctx}
        logger.warning("ALERT %s", json.dumps(record, ensure_ascii=False, default=str))
