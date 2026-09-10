"""境外内部接口客户端 (网关 → 新加坡主服务): set_tier + add_credit。

POST {base_url}/internal/set_tier
Header: X-Internal-Token
Body: {"api_key", "tier", "provider_sub_id"}
Resp 200: {"ok": true, "tier": "starter"}
Resp 400: {"ok": false, "error": "invalid tier"}
Resp 401: {"ok": false, "error": "unauthorized"}
Resp 404: {"ok": false, "error": "api_key not found"}   # 决策 4: 网关透出给客户端

POST {base_url}/internal/add_credit   (Welcome Credit 入账, v1.3 新增)
Header: X-Internal-Token
Body: {"api_key", "amount_usd", "provider": "wechat", "provider_sub_id", "credit_type"}
Resp 200: {"ok": true, "credit_added": true,  "credit_usd": <新余额>}   # 首次入账
Resp 200: {"ok": true, "credit_added": false, "credit_usd": <当前余额>,
           "duplicate": true, "reason": "idempotent"|"already_used"}   # 幂等/限次命中, 视为成功
Resp 400/401/404: {"ok": false, "error": "..."}

base_url 规范化: __init__ 会剥离尾斜杠与可选的 /internal 后缀 (大小写不敏感),
因此配置 https://mcp.vibedollar.net、https://mcp.vibedollar.net/internal、
https://mcp.vibedollar.net/internal/ 均可生成正确请求 /internal/set_tier,
避免生产出现的 /internal/internal/set_tier → 404 (api_key not found)。
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass
class SetTierResult:
    """内部接口调用结果。status_code=0 表示网络/超时类错误 (可重试)。

    credit_added / duplicate / reason 仅 add_credit 填充 (set_tier 保持 None/False/""):
      - credit_added=False 且 reason="already_used" → 限次命中 (同一 api_key 已购过
        welcome_credit), 需渠道侧告警 + 人工退款实付 ¥0.01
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

          https://mcp.vibedollar.net            → https://mcp.vibedollar.net
          https://mcp.vibedollar.net/           → https://mcp.vibedollar.net
          https://mcp.vibedollar.net/internal   → https://mcp.vibedollar.net
          https://mcp.vibedollar.net/internal/  → https://mcp.vibedollar.net

        大小写不敏感 (Internal/INTERNAL 同样视为内网前缀, 避免运维配置大小写
        差异再次踩坑); 仅剥离作为末段路径的 internal, 不误伤 foo_internal 等。
        """
        base = (base_url or "").rstrip("/")
        while base.lower().endswith("/internal"):
            base = base[: -len("/internal")].rstrip("/")
        return base

    async def set_tier(
        self, api_key: str, tier: str, provider_sub_id: str = ""
    ) -> SetTierResult:
        """调用内部置 tier 接口。

        返回 SetTierResult:
          - ok=True            → 200 {"ok": true}
          - status_code=404    → api_key not found (决策 4: 由网关透出给客户端)
          - status_code=401    → token 错误
          - status_code=0/5xx  → 网络或服务端错误 (可重试, 微信会重试回调)
        """
        url = f"{self._base_url}/internal/set_tier"
        payload = {"api_key": api_key, "tier": tier, "provider_sub_id": provider_sub_id}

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
        amount_usd: float = 0.0,
        provider_sub_id: str = "",
        provider: str = "wechat",
        credit_type: str = "welcome_credit",
        amount_cny: float = 0.0,
        currency: str = "",
    ) -> SetTierResult:
        """调用内部加额度接口 (钱包入账)。

        2026-09-10 晚 (钱包分币种): 微信充值走 **CNY 钱包** (¥1=¥1, 不折汇率) ——
        传 `amount_cny` 且 `currency="cny"`; 美元场景传 `amount_usd`。

        与 set_tier 的关键差异:
          - 显式 provider="wechat": 保证 credit_logs 渠道隔离 (set_tier 不传走默认,
            add_credit 必须显式传, 防止渠道混淆)
          - 显式 credit_type: welcome_credit 是限次键; 普通充值传 '' (不限次)

        错误语义对齐 (架构 §7.6):
          - ok=True (含 credit_added=False: 幂等 idempotent / 限次 already_used)
            → 一律视为成功, 不触发微信重试 (否则回调重试造成告警风暴)
          - status_code=404 → api_key not found (告警 + 人工核查退款, 终止重试)
          - status_code=401 → token 配置错误
          - status_code=0/5xx → 网络或服务端错误 (可重试, 微信会重试回调)
        """
        url = f"{self._base_url}/internal/add_credit"
        payload = {
            "api_key": api_key,
            "amount_usd": amount_usd,
            "amount_cny": amount_cny,
            "currency": currency,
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
