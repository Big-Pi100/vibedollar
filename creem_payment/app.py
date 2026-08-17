"""vibedollar Creem 支付服务 FastAPI 入口 (境外 VPS, 127.0.0.1:8780)。

端点:
  POST /creem/webhook   Creem 回调 (验签 + 事件分发; 必须 await request.body() 取原始字节验签)
  POST /creem/checkout  前端 JS 跳转, 返回 {ok, url}  (api_key 只在 body, 不落 URL)
  GET  /healthz         健康检查 (systemd/隧道探活)

P1-10 (2026-08-13): GET /creem/checkout 已下线 (原 ?plan=&api_key= 把凭据放
URL, 进隧道/访问日志与浏览器历史, 生产已泄漏 7 条完整 key)。前端/文档一律走
POST (body 传 api_key)。GET 请求命中 POST 路由 → 405 Method Not Allowed。
uvicorn access log 增加 query string 脱敏 filter (兜底防任何 query 落日志)。

错误语义: 200=成功 / 400=业务错误 / 401=验签失败 (Creem 退避重试) / 500=可重试。
运行: uvicorn creem_payment.app:app --host 127.0.0.1 --port 8780 --workers 1
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from creem_payment.checkout_service import CheckoutService
from creem_payment.config import Settings, TOPUP_PLAN, WELCOME_CREDIT_PLAN
from creem_payment.creem import CreemCheckoutClient
from creem_payment.events_store import EventsStore
from creem_payment.internal_client import InternalSetTierClient
from creem_payment.models import CreemCheckoutRequest
from creem_payment.subscriptions_store import SubscriptionsStore
from creem_payment.webhook_service import WebhookService

logger = logging.getLogger("creem_payment.app")


class _AccessLogQueryRedactFilter(logging.Filter):
    """uvicorn access log 脱敏 (P1-10 兜底): 访问日志不落 query string。

    背景: GET /creem/checkout?api_key=... 曾明文进 uvicorn access log
    (生产 journalctl 已 7 条完整 key)。GET 端点已下线, 此 filter 保证今后
    任何含 query 的访问行 (如 405 探测、其它端点) 不再把 query 写入日志。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            if "?" not in msg:
                return True
            head, _, tail = msg.partition("?")
            rest = tail.split(" ", 1)
            redacted = f"{head}?<redacted>"
            if len(rest) == 2:
                redacted += f" {rest[1]}"
            record.msg = redacted
            record.args = ()
        except Exception:  # noqa: BLE001 — 日志脱敏失败不阻断主流程
            pass
        return True


# 兜底: 即便 GET 端点下线, uvicorn access log 也不再记录任何 query string
logging.getLogger("uvicorn.access").addFilter(_AccessLogQueryRedactFilter())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时组装依赖; 凭据缺失时进程可启动 (healthz 可用, webhook/checkout 返回 500)。"""
    settings = Settings.from_env()
    app.state.settings = settings
    try:
        settings.require_credentials()
        app.state.configured = True
    except RuntimeError as e:
        app.state.configured = False
        logger.warning("creem_payment 未配置: %s (webhook/checkout 将返回 500)", e)
        yield
        return

    internal = InternalSetTierClient(settings.internal_base_url, settings.internal_token)
    events = EventsStore(settings.db_path)
    subs = SubscriptionsStore(settings.mcp_store_db_path)
    webhook = WebhookService(
        internal, subs, events, secret=settings.creem_webhook_secret
    )
    creem = CreemCheckoutClient(
        api_key=settings.creem_api_key,
        variant_ids={
            "starter": settings.variant_starter_id,
            "pro": settings.variant_pro_id,
            WELCOME_CREDIT_PLAN: settings.variant_welcome_credit_id,
            TOPUP_PLAN: settings.variant_topup_id,   # PWYW 充值产品 (用户后台创建后填入)
        },
        api_base=settings.creem_api_base,
    )
    checkout = CheckoutService(
        creem,
        success_url=settings.success_url,
        cancel_url=settings.cancel_url,
    )
    app.state.webhook = webhook
    app.state.checkout = checkout
    app.state.events = events
    yield


app = FastAPI(title="vibedollar creem payment", version="1.0.0", lifespan=lifespan)

# 网页自助链路 CORS (设计 §2.3): 仅放行 vibedollar.net 静态站浏览器来源。
# webhook 为服务端回调 (无 Origin), 不受 CORS 影响; 不开启 allow_credentials。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://vibedollar.net"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    allow_credentials=False,
)


def _configured() -> bool:
    return bool(getattr(app.state, "configured", False))


def _not_configured() -> JSONResponse:
    return JSONResponse(status_code=500, content={"ok": False, "error": "creem_payment not configured"})


@app.get("/healthz")
async def healthz() -> dict:
    """健康检查 (systemd/隧道探活)。"""
    return {"ok": True}


@app.post("/creem/webhook")
async def creem_webhook(request: Request) -> JSONResponse:
    """Creem 回调: 原始 body 验签 + 事件分发。

    严禁用已解析 JSON 验签——签名基于原始字节 (await request.body())。
    """
    if not _configured():
        return _not_configured()
    raw_body = await request.body()
    headers = {k: v for k, v in request.headers.items()}
    status, resp = await app.state.webhook.handle_event(raw_body, headers)
    return JSONResponse(status_code=status, content=resp)


@app.post("/creem/checkout")
async def creem_checkout_post(req: CreemCheckoutRequest) -> JSONResponse:
    """前端 JS 跳转: 返回 {ok, url}。api_key 只在 body, 不落 URL (P1-10)。

    GET /creem/checkout 已下线 (原 ?api_key= 明文进 URL → 日志/历史泄漏):
    同路径 GET 请求由 FastAPI 自动回 405 Method Not Allowed。
    """
    if not _configured():
        return _not_configured()
    result = await app.state.checkout.create_checkout(req.plan, req.api_key, req.email)
    if result.get("ok"):
        return JSONResponse(status_code=200, content=result)
    status = 400 if result.get("error", "").startswith("invalid") else 502
    return JSONResponse(status_code=status, content=result)


@app.post("/pay/native")
async def pay_native_proxy(request: Request) -> JSONResponse:
    """微信支付下单转发 (隐藏国内网关真实域名)。

    公开仓库/SKILL 只暴露 mcp.vibedollar.net/pay/native, 境内支付网关地址
    由 WECHAT_PAY_BASE_URL env 配置 (只进 .env, 不进公开仓库)。请求体原样透传,
    响应原样返回。未配置时返回 500 (功能降级不崩)。
    """
    base = getattr(app.state, "settings", None)
    target = (base.wechat_pay_base_url if base else "").strip()
    if not target:
        return JSONResponse(status_code=500, content={"ok": False, "error": "wechat pay gateway not configured"})
    try:
        raw = await request.body()
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(
                f"{target}/api/pay/native",
                content=raw,
                headers={"Content-Type": "application/json"},
            )
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001 — 非 JSON 响应原样透传
            data = {"ok": False, "error": resp.text[:200]}
        return JSONResponse(status_code=resp.status_code, content=data)
    except Exception as e:  # noqa: BLE001 — 网络错误转 502
        logger.warning("pay/native 转发失败: %s", e)
        return JSONResponse(status_code=502, content={"ok": False, "error": f"proxy error: {e}"})


@app.get("/pay/orders/{out_trade_no}")
async def pay_order_proxy(out_trade_no: str) -> JSONResponse:
    """微信支付订单轮询转发 (隐藏国内网关真实域名)。与 /pay/native 同逻辑。"""
    base = getattr(app.state, "settings", None)
    target = (base.wechat_pay_base_url if base else "").strip()
    if not target:
        return JSONResponse(status_code=500, content={"ok": False, "error": "wechat pay gateway not configured"})
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{target}/api/pay/orders/{out_trade_no}")
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            data = {"ok": False, "error": resp.text[:200]}
        return JSONResponse(status_code=resp.status_code, content=data)
    except Exception as e:  # noqa: BLE001
        logger.warning("pay/orders 转发失败: %s", e)
        return JSONResponse(status_code=502, content={"ok": False, "error": f"proxy error: {e}"})
