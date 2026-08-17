"""vibedollar 支付网关 Pydantic 模型 (API 请求/响应) 与订单数据类。

字段与架构方案 §3 类图 / §3.2 本地订单表一致。
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field


class NativeOrderRequest(BaseModel):
    """POST /api/pay/native 请求体: {api_key, email, tier, amount_cents?, test_token?}"""

    api_key: str = Field(..., min_length=1, description="要升级的 MCP API key")
    email: str = Field(default="", description="下单邮箱 (可选)")
    # tier 语义扩展 (v1.3/v1.1): 除订阅档位 starter|pro 外, 还承载订单类型:
    #   welcome_credit (花 ¥0.01 解锁 $1 测试额度, 非订阅, 不置 tier/quota)
    #   topup         (自由充值, 金额由 amount_cents 提供, 入账换算美元额度, 非订阅)
    # 字段名/契约不变, 复用 orders.tier 列承载"订单类型", 不加列。
    tier: str = Field(..., min_length=1, description="订阅档位/订单类型: starter | pro | welcome_credit | topup")
    # 金额语义扩展 (v1.1): 普通订阅场景为"内部测试金额覆盖" (防漏洞: 仅持有有效
    # PAY_TEST_TOKEN 的请求可用, 服务层校验, 否则 403; 上限 1_000_000 分 = ¥10000);
    # topup 订单专门放行 (自由充值, 不走 test_token 路径, 服务层白名单校验
    # [100, 100000] = ¥1 ~ ¥1000, 越界 400)。
    amount_cents: int | None = Field(
        default=None,
        gt=0,
        le=1_000_000,
        description="金额 (分): topup=用户输入人民币×100; 订阅=测试金额覆盖, 需携带有效 test_token",
    )
    test_token: str | None = Field(
        default=None, description="内部测试 token (仅内部使用, 可经 Header X-Test-Token 携带)"
    )


class NativeOrderResponse(BaseModel):
    """POST /api/pay/native 响应: {ok, out_trade_no, code_url, amount_cents}"""

    ok: bool = False
    out_trade_no: str = ""
    code_url: str = ""
    amount_cents: int = 0
    error: str = ""


class OrderStatusResponse(BaseModel):
    """GET /api/pay/orders/{out_trade_no} 响应: {ok, status, tier, paid_at}"""

    ok: bool = False
    status: str = "NOTPAY"
    tier: str = ""
    paid_at: str | None = None
    tier_applied: bool = False
    error: str = ""


class NotifyResource(BaseModel):
    """微信回调 resource (加密块): ciphertext / nonce / associated_data"""

    ciphertext: str = ""
    nonce: str = ""
    associated_data: str = ""


class NotifyPayload(BaseModel):
    """微信支付回调报文 (加密): {id, event_type, resource}"""

    id: str = ""
    create_time: str = ""
    event_type: str = ""
    resource_type: str = ""
    summary: str = ""
    resource: NotifyResource = Field(default_factory=NotifyResource)


@dataclass
class Order:
    """本地订单 (payments.db orders 表一行)。

    字段与架构 §3.2 建表语句一致; last_error 为置 tier 失败原因
    (决策 4: api_key not found 需透出给客户端可读错误)。
    """

    out_trade_no: str
    api_key: str
    email: str = ""
    tier: str = ""               # 订阅档位 starter|pro, 或订单类型 welcome_credit (v1.3) / topup (v1.1)
    amount_cents: int = 0
    currency: str = "CNY"
    status: str = "NOTPAY"          # NOTPAY | SUCCESS | CLOSED | NEED_RETRY
    transaction_id: str = ""
    tier_applied: bool = False
    last_error: str = ""
    created_at: str = ""
    paid_at: str = ""
