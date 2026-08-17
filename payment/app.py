"""vibedollar 支付网关 FastAPI 入口。

端点:
  POST /api/pay/native               创建支付订单 (返回二维码 code_url)
  POST /api/pay/notify               微信支付回调 (验签+解密+置tier)
  GET  /api/pay/orders/{out_trade_no} 前端轮询支付结果
  GET  /healthz                      健康检查 (nginx 探活)

错误语义: 200=成功 / 400=业务错误 / 401=验签失败 / 500=可重试 (微信会重试)。
运行: uvicorn app:app --host 127.0.0.1 --port 8100
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import Settings
from db import OrderStore
from internal_client import InternalSetTierClient
from models import NativeOrderRequest
from order_service import PaymentService, log_json
from wechat_pay import WechatPayClient


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时组装依赖 (配置缺失时进程可启动, 支付端点返回 500 未配置)。"""
    try:
        settings = Settings.from_env()
        store = OrderStore(settings.db_path)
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
        internal = InternalSetTierClient(
            settings.internal_base_url, settings.internal_token
        )
        app.state.service = PaymentService(store, wechat, internal, settings)
        app.state.configured = True
        log_json("gateway_started", db_path=settings.db_path)
    except Exception as e:  # noqa: BLE001 — 启动不因缺配置而崩溃, healthz 可用
        app.state.service = None
        app.state.configured = False
        log_json("gateway_config_error", error=str(e))
    yield


app = FastAPI(title="vibedollar payment gateway", version="1.0.0", lifespan=lifespan)

# 网页自助链路 CORS (设计 §2.4): 仅放行 vibedollar.net 静态站浏览器来源。
# 服务端到服务端调用 (微信 notify / 内部 API / nginx 探活) 不携带 Origin, 不受影响。
# 不开启 allow_credentials (无跨域 cookie 凭据), 白名单精确到生产域名。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://vibedollar.net"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    allow_credentials=False,
)


def _service() -> PaymentService:
    if not getattr(app.state, "configured", False) or app.state.service is None:
        raise RuntimeError("gateway not configured")
    return app.state.service


@app.get("/healthz")
async def healthz() -> dict:
    """健康检查 (nginx 探活)。"""
    return {"ok": True}


@app.post("/api/pay/native")
async def native_order(
    req: NativeOrderRequest,
    x_test_token: str | None = Header(default=None, alias="X-Test-Token"),
) -> JSONResponse:
    """创建支付订单。

    内部测试金额覆盖: 携带 amount_cents 时需提供有效 PAY_TEST_TOKEN,
    可经请求体 test_token 字段或 Header X-Test-Token 携带 (Header 优先, 更隐蔽)。
    无有效 token → 服务层 403; 生产路径 (无 amount_cents) 零变化。
    """
    try:
        service = _service()
    except RuntimeError as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})
    test_token = x_test_token or req.test_token
    status, resp = await service.create_payment(
        req.api_key, req.email, req.tier,
        amount_cents=req.amount_cents, test_token=test_token,
    )
    return JSONResponse(status_code=status, content=resp)


@app.post("/api/pay/notify")
async def pay_notify(request: Request) -> JSONResponse:
    """微信回调: 必须用原始 body 验签, 失败返回非 2xx 触发微信重试。"""
    try:
        service = _service()
    except RuntimeError as e:
        log_json("notify_not_configured", error=str(e))
        return JSONResponse(status_code=500, content={"code": "FAIL", "message": "not configured"})

    body = (await request.body()).decode("utf-8")
    status, resp = await service.handle_notify(request.headers, body)
    return JSONResponse(status_code=status, content=resp)


@app.get("/api/pay/orders/{out_trade_no}")
async def order_status(out_trade_no: str) -> JSONResponse:
    try:
        service = _service()
    except RuntimeError as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})
    status, resp = await service.get_order_status(out_trade_no)
    return JSONResponse(status_code=status, content=resp)
