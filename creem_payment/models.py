"""vibedollar Creem 支付服务 Pydantic 模型 (API 请求/响应 + webhook 载荷)。

字段与架构 §4.1 契约一致; webhook 载荷以 dict 解析为主 (sandbox 字段拼写待实测校准),
Pydantic 模型用于 HTTP 层请求/响应校验与文档生成。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class CreemCheckoutRequest(BaseModel):
    """POST /creem/checkout 请求体: {plan, api_key, email?}"""

    plan: str = Field(..., min_length=1, description="订阅档位/订单类型: starter | pro | welcome_credit | topup")
    api_key: str = Field(..., min_length=1, description="要升级的 MCP API key (vibedollar_ 前缀)")
    email: str = Field(default="", description="预填邮箱 (可选)")


class CreemCheckoutResponse(BaseModel):
    """POST /creem/checkout 响应: {ok, url}"""

    ok: bool = False
    url: str = ""
    error: str = ""


class CreemWebhookObject(BaseModel):
    """Creem webhook data.object (subscription / checkout 对象通用最小字段)。"""

    id: str = ""
    status: str = ""
    metadata: dict = Field(default_factory=dict)
    current_period_start: str = ""
    current_period_end: str = ""
    cancel_at_period_end: bool = False
    subscription: dict = Field(default_factory=dict)  # checkout 对象关联的订阅 {id: ...}


class CreemWebhookData(BaseModel):
    """Creem webhook data 段。"""

    object: CreemWebhookObject = Field(default_factory=CreemWebhookObject)


class CreemWebhookPayload(BaseModel):
    """Creem webhook 顶层报文: {id, type, data}。"""

    id: str = ""
    type: str = ""
    data: CreemWebhookData = Field(default_factory=CreemWebhookData)
