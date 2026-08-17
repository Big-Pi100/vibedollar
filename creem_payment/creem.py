"""Creem.io API 核心封装: 验签 + 创建 checkout + 查订阅 (供 reconcile 用)。

验签算法 (架构 §4.1 ②, 与 LS 的 X-Signature: t,v1 不同):
  header: creem-signature
  HMAC-SHA256, key=CREEM_WEBHOOK_SECRET, message=原始 request body 字节
  (无时间戳拼接), hex 常量时间比较 (hmac.compare_digest)。

注意: 所有真实凭据只来自构造参数 (config.py 注入), 本模块不含密钥。
请求头名 / 字段名以 sandbox 实测为准 (架构 §10 #4): 当前按 Creem 官方文档
使用 `x-api-key` 头 + `variantId` 字段, T04 联调时校准。
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

import httpx


def verify_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Creem webhook 验签。

    Args:
        raw_body: 原始 request body 字节 (FastAPI 侧必须 await request.body() 取得,
            严禁用已解析 JSON 重新序列化——签名基于原始字节)。
        signature_header: header `creem-signature` 的值 (hex HMAC-SHA256)。
        secret: CREEM_WEBHOOK_SECRET (Dashboard → Developers > Webhook)。

    Returns:
        True=验签通过; False=缺 header / 缺 secret / 不匹配。
    """
    if not secret or not signature_header:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, signature_header.strip().lower())


class CreemError(Exception):
    """Creem API 调用错误 (含 HTTP 状态与响应体摘要)。"""

    def __init__(self, message: str, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class CreemCheckoutClient:
    """Creem Checkout 客户端 (类图 CreemCheckoutClient: api_key / variant_ids / create_checkout)。

    动态创建 checkout 并通过 metadata 携带 {api_key, plan} 关联用户 (架构 §2.2 决策 2)。
    """

    def __init__(
        self,
        api_key: str,
        variant_ids: dict[str, str],
        api_base: str = "https://api.creem.io",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._variant_ids = dict(variant_ids or {})
        self._api_base = (api_base or "https://api.creem.io").rstrip("/")
        self._http = http_client or httpx.AsyncClient(timeout=15.0)

    def _headers(self) -> dict[str, str]:
        """Creem API 请求头。

        认证头名: 按 Creem 官方文档使用 `x-api-key`; 若 sandbox 实测要求
        `Authorization: Bearer <key>` 则在此处校准 (架构 §10 #4)。
        """
        return {
            "x-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def create_checkout(
        self,
        api_key: str,
        plan: str,
        success_url: str,
        cancel_url: str = "",
        email: str = "",
    ) -> str:
        """创建 Creem 托管 Checkout, 返回 checkout URL (302 重定向目标)。

        Args:
            api_key: 用户 MCP API key (写入 metadata, webhook 侧据此关联)。
            plan: starter | pro (映射 variant id)。
            success_url: 支付成功落地页。
            cancel_url: 取消返回页 (可选)。
            email: 预填邮箱 (可选)。

        Returns:
            Creem Checkout URL (如 https://checkout.creem.io/...)。

        Raises:
            ValueError: plan 不在白名单 / variant id 未配置。
            CreemError: Creem API 非 2xx 或响应缺 url 字段。
        """
        plan = (plan or "").strip().lower()
        variant_id = self._variant_ids.get(plan)
        if not variant_id:
            raise ValueError(f"invalid plan or variant not configured: {plan}")

        body: dict[str, Any] = {
            "product_id": variant_id,  # 实测校准(2026-08-12): Creem 用 snake_case product_id, 非 variantId
            "success_url": success_url,  # 实测校准: success_url 非 successUrl
            "metadata": {"api_key": api_key, "plan": plan},
        }
        # 实测校准(2026-08-12): Creem checkout 不支持 cancel_url 字段(400 property cancel_url should not exist), 取消跳转由 Creem 默认处理
        # if cancel_url:
        #     body["cancel_url"] = cancel_url
        if email:
            body["customer"] = {"email": email}

        url = f"{self._api_base}/v1/checkouts"
        try:
            resp = await self._http.post(url, headers=self._headers(), json=body)
        except Exception as e:  # noqa: BLE001 — 网络错误向上抛 CreemError
            raise CreemError(f"create_checkout network error: {e}") from e

        try:
            data = resp.json()
        except Exception:  # noqa: BLE001 — 非 JSON 响应
            data = {}

        if resp.status_code >= 400:
            detail = data.get("error") or data.get("message") or resp.text[:200]
            raise CreemError(
                f"create_checkout http {resp.status_code}: {detail}", status_code=resp.status_code
            )

        checkout_url = (data.get("checkout_url") or "").strip()  # 实测校准: 响应字段 checkout_url 非 url
        if not checkout_url:
            raise CreemError("create_checkout response missing checkout_url", status_code=resp.status_code)
        return checkout_url

    async def get_subscription(self, sub_id: str) -> dict:
        """查询订阅详情 (reconcile 交叉核对用, 可选增强; 端点待 sandbox 确认)。"""
        url = f"{self._api_base}/v1/subscriptions/{sub_id}"
        try:
            resp = await self._http.get(url, headers=self._headers())
        except Exception as e:  # noqa: BLE001
            raise CreemError(f"get_subscription network error: {e}") from e
        if resp.status_code >= 400:
            raise CreemError(
                f"get_subscription http {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        return resp.json()
