"""vibedollar 支付网关配置加载。

所有真实凭据一律从环境变量 / .env 读取 (生产用 systemd EnvironmentFile),
代码与文档不含任何真实密钥。.env.example 提供占位符模板。

已确认决策 (用户拍板):
  - USD→CNY 固定汇率 7.2 (CNY_PER_USD)
  - 订阅只做月付 starter/pro 两个 SKU (年付 8 折不启用)
  - 自由充值 (v1.1): 微信自由输入 ¥1~¥1000 (amount_cents 白名单 [100, 100000]),
    入账按实付换算美元额度 (amount_cents/720), 充多少得多少, 任意次数
  - 网关不做 api_key 前置校验 (不直连境外 DB); 置 tier 404 原样返回客户端
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# 支付网关根目录 (本文件所在目录)
BASE_DIR = Path(__file__).resolve().parent

# 读取 .env (存在则加载; 生产环境由 systemd EnvironmentFile 注入, 二选一)
load_dotenv(BASE_DIR / ".env")

# ── 已拍板常量 ──────────────────────────────────────────────
CNY_PER_USD = 7.2  # USD→CNY 固定汇率 (用户拍板, 写死网关 config)

# TIERS 定价 (与官网/对外口径一致: starter $19 / pro $79 — 2026-09-10 起
# starter 由 $39 降为 $19, 人民币按 7.2 换算 = ¥136.8 / ¥568.8)
# 金额换算只在网关, 主服务不感知
TIER_PRICES: dict[str, float] = {
    "starter": 19.0,
    "pro": 79.0,
}
ALLOWED_TIERS = frozenset(TIER_PRICES.keys())

# 内部测试金额上限 (分): ¥10000。防误传巨款 (HTTP 层 Pydantic le + 服务层二次校验)。
MAX_TEST_AMOUNT_CENTS = 1_000_000

# Welcome Credit (v1.3): 花 ¥0.01 解锁 $1 测试额度 (产品决策, 与订阅档位解耦)
# 2026-08-30 取消: 下单入口禁 (Creem ALLOWED_PLANS / 微信 tier 白名单均拦截)。
# 以下常量仅供**存量订单 webhook 兼容** (历史 welcome_credit 订单入账走
# _apply_credit_flow), 不再用于新下单。
# 注意: welcome_credit 不是 tier, 不进 TIER_PRICES / price_cny (不走汇率换算)
WELCOME_CREDIT_ORDER_TYPE = "welcome_credit"   # 订单类型 (复用 orders.tier 列承载, 零迁移)
WELCOME_CREDIT_CREDIT_USD = 1.0               # 存量订单入账 $1 额度 (credit_logs 幂等)

# 自由充值 (v1.1 产品决策: 双渠道自由输入金额, 替代固定档位 topup_5~topup_100)
# 微信侧: 用户输入人民币金额 ¥1 ~ ¥1000, 金额来源 = 前端传 amount_cents (人民币分)。
# 订单类型统一 "topup" (复用 orders.tier 列承载, 零迁移); 不进 TIER_PRICES / price_cny。
TOPUP_PLAN = "topup"                          # 订单类型 (微信 tier / Creem plan 名)
WECHAT_TOPUP_MIN_CENTS = 100                  # 最低 ¥1
WECHAT_TOPUP_MAX_CENTS = 100_000              # 最高 ¥1000
# 微信入账换算: amount_usd = amount_cents / 100 / CNY_PER_USD = amount_cents / 720
# (1 分人民币 = 1/720 美元; 与 CNY_PER_USD 联动, 汇率调整自动跟随)
TOPUP_USD_PER_CNY_DIVISOR = int(round(100 * CNY_PER_USD))  # = 720


@dataclass
class Settings:
    """网关运行配置。字段与微信支付 v3 / 内部置 tier 接口一一对应。"""

    mch_id: str = ""
    app_id: str = ""
    api_v3_key: str = ""
    api_client_cert_path: str = ""   # 商户私钥 apiclient_key.pem (PKCS8)
    cert_serial_no: str = ""         # 商户证书序列号 (签名头 serial_no)
    pub_key_path: str = ""           # 微信支付公钥 pub_key.pem (公钥模式验签)
    pub_key_id: str = ""             # 微信支付公钥 ID (请求头 Wechatpay-Serial)
    notify_url: str = ""             # 微信回调地址 (已备案域名, 境内可达)
    internal_base_url: str = ""      # 境外主服务内部接口基地址 (走 Cloudflare 隧道)
    internal_token: str = ""         # X-Internal-Token (网关与主服务各持一份)
    pay_test_token: str = ""         # 内部测试金额覆盖 token (留空=功能禁用, 生产保持空)
    cny_per_usd: float = CNY_PER_USD
    tier_prices: dict = field(default_factory=lambda: dict(TIER_PRICES))
    db_path: str = ""

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        """从环境变量构建配置; 缺必需变量抛 RuntimeError (启动即失败, 不静默)。"""
        env = env if env is not None else os.environ

        def _get(name: str) -> str:
            val = (env.get(name) or "").strip()
            if not val:
                raise RuntimeError(f"缺少必需环境变量: {name}")
            return val

        settings = cls(
            mch_id=_get("WECHAT_MCH_ID"),
            app_id=_get("WECHAT_APP_ID"),
            api_v3_key=_get("WECHAT_API_V3_KEY"),
            api_client_cert_path=_get("WECHAT_API_CLIENT_CERT_PATH"),
            cert_serial_no=_get("WECHAT_CERT_SERIAL"),
            pub_key_path=_get("WECHAT_PUB_KEY_PATH"),
            pub_key_id=_get("WECHAT_PUB_KEY_ID"),
            notify_url=_get("WECHAT_NOTIFY_URL"),
            internal_base_url=_get("VIBEDOLLAR_INTERNAL_BASE_URL"),
            internal_token=_get("VIBEDOLLAR_INTERNAL_TOKEN"),
            # 内部测试金额覆盖 token: 可选, 缺省空串=功能禁用 (生产必须留空)
            pay_test_token=(env.get("PAY_TEST_TOKEN") or "").strip(),
        )
        # 可选覆盖
        if (env.get("CNY_PER_USD") or "").strip():
            try:
                settings.cny_per_usd = float(env["CNY_PER_USD"])
            except ValueError:
                raise RuntimeError("CNY_PER_USD 必须是数字") from None
        if (env.get("PAYMENT_DB_PATH") or "").strip():
            settings.db_path = env["PAYMENT_DB_PATH"].strip()
        else:
            settings.db_path = str(BASE_DIR / "payments.db")
        return settings


def price_cny(
    tier: str,
    cny_per_usd: float = CNY_PER_USD,
    tier_prices: dict | None = None,
) -> int:
    """把 USD 定价换算成人民币分: round(price_usd × rate × 100)。

    tier 不在白名单抛 ValueError (上层转 400 业务错误)。
    """
    prices = tier_prices or TIER_PRICES
    price_usd = prices.get(tier)
    if price_usd is None:
        raise ValueError(f"invalid tier: {tier}")
    return round(float(price_usd) * float(cny_per_usd) * 100)
