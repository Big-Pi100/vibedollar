"""本机 internal_api 置 tier / 加额度客户端 (Creem 支付服务 → 新加坡主服务 :8771)。

POST {base_url}/internal/set_tier
Header: X-Internal-Token
Body: {"api_key", "tier", "provider_sub_id", "provider": "creem"}
Resp 200: {"ok": true, "tier": "starter"}
Resp 400: {"ok": false, "error": "invalid tier" | "invalid provider"}
Resp 401: {"ok": false, "error": "unauthorized"}
Resp 404: {"ok": false, "error": "api_key not found"}   # 决策 4: 透出 → 告警 + 人工核查退款

POST {base_url}/internal/add_credit   (Welcome Credit 入账, v1.3)
Header: X-Internal-Token
Body: {"api_key", "amount_usd", "provider": "creem", "provider_sub_id", "credit_type"}
Resp 200: {"ok": true, "credit_added": true,  "credit_usd": <新余额>,
           "duplicate": false}                          # 首次入账
Resp 200: {"ok": true, "credit_added": false, "credit_usd": <当前余额>,
           "duplicate": true, "reason": "idempotent"|"already_used"}  # 幂等/限次命中, 视为成功
Resp 400/401/404: {"ok": false, "error": "..."}

与 payment/internal_client.py 同款 URL 规范化 (剥离尾斜杠与可选 /internal 后缀, 大小写不敏感),
避免生产出现 /internal/internal/set_tier → 404。差异: 请求体显式携带 provider='creem'。
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass
class SetTierResult:
    """内部接口调用结果。status_code=0 表示网络/超时类错误 (可重试)。

    credit_added / duplicate / reason 仅 add_credit 填充 (set_tier 保持 None/False/""):
      - credit_added=False 且 reason="already_used" → 限次命中 (同一 api_key 已购过
        welcome_credit), 需渠道侧告警 + 人工退款实付 $0.01
      - credit_added=False 且 reason="idempotent"   → 同支付单重复回调, 正常幂等
    """

    ok: bool
    status_code: int = 0
    error: str = ""
    credit_added: bool | None = None
    duplicate: bool = False
    reason: str = ""


class InternalSetTierClient:
    """内部置 tier 客户端 (类图 InternalSetTierClient: base_url / token / set_tier)。"""

    def __init__(
        self,
        base_url: str,
        token: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = self._normalize_base_url(base_url)
        self._token = token
        self._http = http_client or httpx.AsyncClient(timeout=10.0)

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        """规范化 base_url, 防止 /internal 路径重复拼接 (生产 404 回归修复)。

        统一归一为: 无尾斜杠、无 /internal 后缀的 base。之后调用方固定拼接
        f"{base}/internal/set_tier" 即得到正确 URL。兼容形态:

          http://127.0.0.1:8771            → http://127.0.0.1:8771
          http://127.0.0.1:8771/           → http://127.0.0.1:8771
          http://127.0.0.1:8771/internal   → http://127.0.0.1:8771
          http://127.0.0.1:8771/internal/  → http://127.0.0.1:8771

        大小写不敏感; 仅剥离作为末段路径的 internal, 不误伤 foo_internal 等。
        """
        base = (base_url or "").rstrip("/")
        while base.lower().endswith("/internal"):
            base = base[: -len("/internal")].rstrip("/")
        return base

    async def set_tier(
        self,
        api_key: str,
        tier: str,
        provider_sub_id: str = "",
        provider: str = "creem",
    ) -> SetTierResult:
        """调用内部置 tier 接口 (provider 默认 'creem', Creem 渠道专用)。

        返回 SetTierResult:
          - ok=True            → 200 {"ok": true}
          - status_code=404    → api_key not found (决策 4: 告警 + 人工核查退款)
          - status_code=401    → token 错误 (配置问题, 告警)
          - status_code=0/5xx  → 网络或服务端错误 (可重试, Creem 会按退避重试 webhook)
        """
        url = f"{self._base_url}/internal/set_tier"
        payload = {
            "api_key": api_key,
            "tier": tier,
            "provider_sub_id": provider_sub_id,
            "provider": provider,
        }

        try:
            resp = await self._http.post(
                url,
                headers={"X-Internal-Token": self._token},
                json=payload,
            )
        except Exception as e:  # noqa: BLE001 — 网络错误可重试
            return SetTierResult(ok=False, status_code=0, error=f"network error: {e}")

        try:
            data = resp.json()
        except Exception:  # noqa: BLE001 — 非 JSON 响应按状态码处理
            data = {}

        if resp.status_code == 200 and data.get("ok"):
            return SetTierResult(ok=True, status_code=200, error="")
        return SetTierResult(
            ok=False,
            status_code=resp.status_code,
            error=data.get("error", f"http {resp.status_code}"),
        )

    async def add_credit(
        self,
        api_key: str,
        amount_usd: float,
        provider_sub_id: str = "",
        provider: str = "creem",
        credit_type: str = "welcome_credit",
    ) -> SetTierResult:
        """调用内部加额度接口 (Welcome Credit 入账, v1.3)。

        与 set_tier 的关键差异:
          - 显式 provider="creem": 保证 credit_logs 渠道隔离
          - 显式 credit_type="welcome_credit": 限次键 (同一 api_key 跨渠道合计一次)

        错误语义对齐 (设计 §7.6):
          - ok=True (含 credit_added=False: 幂等 idempotent / 限次 already_used)
            → 一律视为成功, 不触发 Creem 重试 (否则 webhook 重试造成告警风暴)
          - status_code=404 → api_key not found (告警 + 人工核查退款, 终止重试)
          - status_code=401 → token 配置错误
          - status_code=0/5xx → 网络或服务端错误 (可重试, Creem 会退避重试 webhook)
        """
        url = f"{self._base_url}/internal/add_credit"
        payload = {
            "api_key": api_key,
            "amount_usd": amount_usd,
            "provider": provider,
            "provider_sub_id": provider_sub_id,
            "credit_type": credit_type,
        }

        try:
            resp = await self._http.post(
                url,
                headers={"X-Internal-Token": self._token},
                json=payload,
            )
        except Exception as e:  # noqa: BLE001 — 网络错误可重试
            return SetTierResult(ok=False, status_code=0, error=f"network error: {e}")

        try:
            data = resp.json()
        except Exception:  # noqa: BLE001 — 非 JSON 响应按状态码处理
            data = {}

        if resp.status_code == 200 and data.get("ok"):
            return SetTierResult(
                ok=True,
                status_code=200,
                error="",
                credit_added=data.get("credit_added"),
                duplicate=bool(data.get("duplicate", False)),
                reason=data.get("reason", "") or "",
            )
        return SetTierResult(
            ok=False,
            status_code=resp.status_code,
            error=data.get("error", f"http {resp.status_code}"),
        )
