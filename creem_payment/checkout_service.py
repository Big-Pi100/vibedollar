"""Checkout 业务层: 校验 plan/api_key → 调 Creem 创建 checkout → 返回 URL。

入口形态 (架构 §4.1 ④):
  - POST /creem/checkout → {"ok": true, "url": ...} (前端 JS 跳转)
P1-10 (2026-08-13): GET /creem/checkout 已下线 (原 ?api_key= 明文进 URL →
隧道/访问日志/浏览器历史泄漏, 生产已 7 条)。api_key 只经 body 传输;
日志脱敏仍强制 (共享知识 §8, 只记前 12 位)。
"""

from __future__ import annotations

import logging

from creem_payment.config import ALLOWED_PLANS
from creem_payment.creem import CreemCheckoutClient

logger = logging.getLogger("creem_payment.checkout")


class CheckoutService:
    """创建 Creem Checkout (类图 CheckoutService: create_checkout / _validate)。"""

    def __init__(
        self,
        creem_client: CreemCheckoutClient,
        *,
        success_url: str,
        cancel_url: str = "",
    ) -> None:
        self._creem = creem_client
        self._success_url = success_url
        self._cancel_url = cancel_url

    async def create_checkout(self, plan: str, api_key: str, email: str = "") -> dict:
        """校验入参 → 调 Creem 创建 checkout → 返回 {ok, url} 或 {ok: False, error}。"""
        error = self._validate(plan, api_key)
        if error:
            return {"ok": False, "error": error}

        success_url = self._success_url
        if "?" not in success_url:
            success_url = f"{success_url}?plan={plan}"

        try:
            url = await self._creem.create_checkout(
                api_key=api_key,
                plan=plan,
                success_url=success_url,
                cancel_url=self._cancel_url,
                email=email,
            )
        except Exception as e:  # noqa: BLE001 — Creem 网络/4xx/5xx 统一 502 给客户端
            logger.warning(
                "ALERT %s",
                f'{{"alert": "checkout 创建失败", "plan": "{plan}", '
                f'"api_key": "{self._mask(api_key)}", "error": "{e}"}}',
            )
            return {"ok": False, "error": f"creem checkout failed: {e}"}

        # 日志脱敏: 不落完整 api_key
        logger.info(
            '{"event": "checkout_created", "plan": "%s", "api_key": "%s"}',
            plan,
            self._mask(api_key),
        )
        return {"ok": True, "url": url}

    def _validate(self, plan: str, api_key: str) -> str:
        """入参校验; 返回错误描述 (空串=通过)。"""
        plan = (plan or "").strip().lower()
        if plan not in ALLOWED_PLANS:
            return "invalid plan"
        api_key = (api_key or "").strip()
        if not api_key:
            return "api_key required"
        if not api_key.startswith("vibedollar_"):
            return "invalid api_key"
        return ""

    @staticmethod
    def _mask(api_key: str) -> str:
        """日志脱敏: api_key 只记前 12 位 (共享知识 §8)。"""
        key = str(api_key or "")
        if len(key) <= 12:
            return key
        return key[:12] + "…"
