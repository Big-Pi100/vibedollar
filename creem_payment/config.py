"""vibedollar Creem 支付服务配置加载。

所有真实凭据一律从环境变量 / .env 读取 (生产用 systemd EnvironmentFile=/opt/vibedollar/creem_payment/.env),
代码与文档不含任何真实密钥。.env.example 提供占位符模板。

已确认决策 (架构 §2.2):
  - Creem API base 默认 https://api.creem.io (sandbox/live 由 API key 前缀 creem_test_/creem_ 决定)
  - 本期只做月付 starter/pro 两个 SKU (variant id 在 Creem Dashboard Product/Variant 页获取)
  - successUrl/cancelUrl 指向 vibedollar.net 落地页 (产品待定, 支持 env 覆盖)
  - 本机 internal_api 默认 http://127.0.0.1:8771 (不走隧道, 零跨境)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# creem_payment 包目录 (本文件所在目录)
BASE_DIR = Path(__file__).resolve().parent

# 读取 .env (存在则加载; 生产环境由 systemd EnvironmentFile 注入, 二选一)
load_dotenv(BASE_DIR / ".env")

# ── 已拍板常量 ──────────────────────────────────────────────
# 2026-09-10: starter $39 → $19 (与官网/对外口径对齐)。
# 注意: Creem 实际扣款金额由 Creem Dashboard 上的 variant 定价决定 —— 本表用于
# 网关侧校验/展示; 改价必须同步在 Creem Dashboard 更新 starter variant 的 $19 定价。
TIER_PRICES: dict[str, float] = {
    "starter": 19.0,
    "pro": 79.0,
}
ALLOWED_TIERS: frozenset[str] = frozenset(TIER_PRICES.keys())

# Welcome Credit (v1.3 产品变更: 花 $0.01 解锁 $1 测试额度, 每人一次跨渠道)
# 注意: welcome_credit 不是 tier, 不进 ALLOWED_TIERS / tier 定价 (Creem onetime 产品)
WELCOME_CREDIT_PLAN = "welcome_credit"        # checkout plan 名 (metadata.plan)
WELCOME_CREDIT_PRICE_USD = 1.00               # Creem 实付: $1.00 (onetime 产品; 2026-08-12 实测 Creem 最低价 $1.00, 原 $0.01 会被固定费 $0.40 倒扣)
WELCOME_CREDIT_AMOUNT_USD = 1.0               # 入账额度: credit_usd +1.0 (固定, 不做汇率换算)

# 自由充值 (v1.1 产品决策: 双渠道自由输入金额, 替代固定档位 topup_5~topup_100)
# Creem 侧: 1 个 onetime PWYW 产品 (最低价 $1 / 建议价 $10), 用户在 Creem checkout
# 页面自行输入实付金额; webhook 按实付入账 (credit_type='' 不限次)。
TOPUP_PLAN = "topup"                          # checkout plan 名 (metadata.plan)
CREEM_TOPUP_MIN_USD = 1.0                     # 最低 $1 (PWYW 产品最低价)
CREEM_TOPUP_MAX_USD = 200.0                   # 最高 $200 (webhook 侧校验, 超范围告警人工退款)

# plan → variant id 环境变量名 (variant id 只进 .env, 不入代码/文档)
PLAN_TO_VARIANT_ENV: dict[str, str] = {
    "starter": "CREEM_VARIANT_STARTER_ID",
    "pro": "CREEM_VARIANT_PRO_ID",
    WELCOME_CREDIT_PLAN: "CREEM_VARIANT_WELCOME_CREDIT_ID",
    TOPUP_PLAN: "CREEM_VARIANT_TOPUP_ID",      # 新增: PWYW 充值产品 (用户后台创建后填入)
}

# checkout/price 白名单: tier ∪ {topup} (设计 §2.4.1)
# 2026-08-30: welcome_credit 取消 (cancel-welcome-credit-plan) — 入口禁
# — WELCOME_CREDIT_PLAN 常量保留 (存量订单 webhook 处理 + 历史记录)
ALLOWED_PLANS: frozenset[str] = frozenset(TIER_PRICES.keys()) | {TOPUP_PLAN}


@dataclass
class Settings:
    """Creem 支付服务运行配置。字段与架构 §3.1 config.py 一一对应。"""

    creem_api_key: str = ""          # creem_test_xxx (sandbox) / creem_xxx (live)
    creem_webhook_secret: str = ""   # Dashboard → Developers > Webhook
    creem_api_base: str = "https://api.creem.io"
    variant_starter_id: str = ""
    variant_pro_id: str = ""
    variant_welcome_credit_id: str = ""
    variant_topup_id: str = ""       # PWYW 充值产品 (onetime + Pay What You Want)
    success_url: str = "https://vibedollar.net/upgrade-success"
    cancel_url: str = "https://vibedollar.net/pricing"
    internal_base_url: str = "http://127.0.0.1:8771"  # 本机 internal_api
    internal_token: str = ""         # 与微信网关共用同一把内部密钥
    wechat_pay_base_url: str = ""    # 国内微信支付网关 (转发隐藏域名, 只进 .env 不进公开仓库)
    db_path: str = ""                # creem_events.db (webhook 事件流水)
    mcp_store_db_path: str = ""      # data/mcp_store.db (状态类事件直连)
    tier_prices: dict = field(default_factory=lambda: dict(TIER_PRICES))

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        """从环境变量构建配置; 缺必需凭据抛 RuntimeError (启动即失败, 不静默)。"""
        env = env if env is not None else os.environ

        def _get(name: str, default: str = "") -> str:
            return (env.get(name) or default).strip()

        settings = cls(
            creem_api_key=_get("CREEM_API_KEY"),
            creem_webhook_secret=_get("CREEM_WEBHOOK_SECRET"),
            creem_api_base=_get("CREEM_API_BASE", "https://api.creem.io"),
            variant_starter_id=_get("CREEM_VARIANT_STARTER_ID"),
            variant_pro_id=_get("CREEM_VARIANT_PRO_ID"),
            variant_welcome_credit_id=_get("CREEM_VARIANT_WELCOME_CREDIT_ID"),
            variant_topup_id=_get("CREEM_VARIANT_TOPUP_ID"),
            success_url=_get("CREEM_SUCCESS_URL", "https://vibedollar.net/upgrade-success"),
            cancel_url=_get("CREEM_CANCEL_URL", "https://vibedollar.net/pricing"),
            internal_base_url=_get("VIBEDOLLAR_INTERNAL_BASE_URL", "http://127.0.0.1:8771"),
            internal_token=_get("VIBEDOLLAR_INTERNAL_TOKEN"),
            wechat_pay_base_url=_get("WECHAT_PAY_BASE_URL"),
        )
        settings.db_path = _get("CREEM_DB_PATH") or str(BASE_DIR / "creem_events.db")
        # mcp_store.db 与 internal_api 同库: 默认项目根 data/ (internal_api 同款 VIBEDOLLAR_DB_PATH)
        settings.mcp_store_db_path = _get("VIBEDOLLAR_DB_PATH") or str(
            BASE_DIR.parent / "data" / "mcp_store.db"
        )
        return settings

    def require_credentials(self) -> None:
        """校验必需凭据; 缺失抛 RuntimeError (app 启动时调用, 缺配置则 webhook 返回 500)。"""
        missing = []
        if not self.creem_api_key:
            missing.append("CREEM_API_KEY")
        if not self.creem_webhook_secret:
            missing.append("CREEM_WEBHOOK_SECRET")
        if missing:
            raise RuntimeError(f"缺少必需环境变量: {', '.join(missing)}")

    def variant_id_for(self, plan: str) -> str:
        """plan → Creem variant id (白名单校验; 未配置抛 RuntimeError)。

        白名单 = tier ∪ {welcome_credit, topup} (设计 §2.4.1); welcome_credit / topup
        是 onetime 产品, variant id 由 CREEM_VARIANT_WELCOME_CREDIT_ID /
        CREEM_VARIANT_TOPUP_ID 提供。
        """
        plan = (plan or "").strip().lower()
        if plan not in ALLOWED_PLANS:
            raise ValueError(f"invalid plan: {plan}")
        vid = {
            "starter": self.variant_starter_id,
            "pro": self.variant_pro_id,
            WELCOME_CREDIT_PLAN: self.variant_welcome_credit_id,
            TOPUP_PLAN: self.variant_topup_id,
        }.get(plan, "")
        if not vid:
            raise RuntimeError(
                f"variant id 未配置: {PLAN_TO_VARIANT_ENV[plan]} (Creem Dashboard Product/Variant 页获取)"
            )
        return vid

    def price_usd_for(self, plan: str) -> float:
        """plan → 定价 USD (starter $19 / pro $79; welcome_credit 实付 $1.00 onetime)。

        topup 是 PWYW 产品无固定价 → 抛 ValueError (webhook 按实付入账, 不适用本方法)。
        """
        plan = (plan or "").strip().lower()
        if plan not in ALLOWED_PLANS:
            raise ValueError(f"invalid plan: {plan}")
        if plan == TOPUP_PLAN:
            raise ValueError(f"topup 无固定定价 (PWYW), 金额以 webhook 实付为准: {plan}")
        if plan == WELCOME_CREDIT_PLAN:
            return WELCOME_CREDIT_PRICE_USD
        return float(self.tier_prices.get(plan, 0.0))
