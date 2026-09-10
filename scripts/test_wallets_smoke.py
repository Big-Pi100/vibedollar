"""本地冒烟: 双钱包 + 结算币种 (2026-09-10 分币种改造)。

2026-09-06 起 DB 层仅 PG (vibedollar_v2/pipeline/db.py), 本机无本地 PG →
这里用**桩连接**验证与 DB 无关的解析/计费逻辑; 真实 DB 路径 (credit_cny 列、
vibe_leads 扣款、vibe_set_currency 持久化) 由部署后的线上 MCP 冒烟覆盖。

用法: python scripts/test_wallets_smoke.py
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import vibedollar_v2.mcp_server as M  # noqa: E402
from vibedollar_v2.pipeline.billing import plan_claim, split_charge  # noqa: E402

FAILS: list[str] = []
COUNT = 0


def check(name, got, want):
    global COUNT
    COUNT += 1
    if got != want:
        FAILS.append(f"{name}: got {got!r}, want {want!r}")


class _Row:
    def __init__(self, *vals):
        self._v = vals

    def __len__(self):
        return len(self._v)

    def __getitem__(self, i):
        return self._v[i]


class _Cur:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _Conn:
    """极简 conn 桩: 只认 _settlement_currency 用到的两条 SELECT。"""

    def __init__(self, key_row=None, sub_provider=None):
        self.key_row = key_row
        self.sub_provider = sub_provider

    def execute(self, sql, params=None):
        s = " ".join(str(sql).split())
        if "FROM api_keys" in s:
            return _Cur([_Row(*self.key_row)] if self.key_row else [])
        if "FROM subscriptions" in s:
            return _Cur([_Row(self.sub_provider)] if self.sub_provider else [])
        return _Cur([])


KEY = "vibedollar_wallettest000000"

# ── 1. 结算币种解析四来源 ─────────────────────────────────
r = M._settlement_currency(_Conn(key_row=(0.0, 0.0, "")), KEY)
check("default.currency", r["currency"], "usd")
check("default.source", r["source"], "default")

r = M._settlement_currency(_Conn(key_row=(0.0, 100.0, "")), KEY)
check("wallet_cny.currency", r["currency"], "cny")
check("wallet_cny.source", r["source"], "wallet")

r = M._settlement_currency(_Conn(key_row=(20.0, 0.0, "")), KEY)
check("wallet_usd.currency", r["currency"], "usd")
check("wallet_usd.source", r["source"], "wallet")

r = M._settlement_currency(_Conn(key_row=(10.0, 10.0, ""), sub_provider="wechat"), KEY)
check("provider_wechat.currency", r["currency"], "cny")
check("provider_wechat.source", r["source"], "provider")

r = M._settlement_currency(_Conn(key_row=(10.0, 10.0, ""), sub_provider="creem"), KEY)
check("provider_creem.currency", r["currency"], "usd")
check("provider_creem.source", r["source"], "provider")

# 用户显式选择 > 一切自动规则 (即使钱包只有人民币)
r = M._settlement_currency(_Conn(key_row=(0.0, 999.0, "usd")), KEY)
check("user_choice.currency", r["currency"], "usd")
check("user_choice.source", r["source"], "user")

# 空/非法存量值 → 回落自动
r = M._settlement_currency(_Conn(key_row=(0.0, 5.0, "eur")), KEY)
check("bad_stored_value.currency", r["currency"], "cny")
check("bad_stored_value.source", r["source"], "wallet")

# 账号不存在 → 兜底
r = M._settlement_currency(_Conn(key_row=None), "nope")
check("missing_account.currency", r["currency"], "usd")

# ── 2. 币种维度单价 ───────────────────────────────────────
check("over.usd.starter", M.over_price("starter", "usd"), 5.0)
check("over.usd.pro", M.over_price("pro", "usd"), 3.5)
check("over.cny.starter", M.over_price("starter", "cny"), 25.0)
check("over.cny.pro", M.over_price("pro", "cny"), 18.0)
check("over.cny.free", M.over_price("free", "cny"), 0.0)

# ── 3. 计费: 同规模条数在两种币种下的扣费 ─────────────────
p = plan_claim(claimed_quota=5000, over_price_per_1k=M.over_price("starter", "cny"),
               month_claimed=5000, today_claimed=0, daily_cap=1000,
               want=1000, wallet=100.0, currency="cny")
check("cny.plan.deliver", p["deliver"], 1000)
check("cny.plan.charge", p["charge"], 25.0)
check("cny.plan.wallet_after", p["wallet_after"], 75.0)
check("cny.plan.currency", p["currency"], "cny")

p = plan_claim(claimed_quota=5000, over_price_per_1k=M.over_price("starter", "usd"),
               month_claimed=5000, today_claimed=0, daily_cap=1000,
               want=1000, wallet=100.0, currency="usd")
check("usd.plan.charge", p["charge"], 5.0)
check("usd.plan.wallet_after", p["wallet_after"], 95.0)

# 人民币钱包不足时的口播文案用 ¥ (币种只影响文案, 不影响算法)
p = plan_claim(claimed_quota=5000, over_price_per_1k=25.0, month_claimed=5000,
               today_claimed=0, daily_cap=1000, want=10, wallet=0.0, currency="cny")
check("cny.exhausted.status", p["status"], "quota_exhausted")
check("cny.exhausted.mentions_cny", "¥" in p["message"], True)

s = split_charge(n=1200, claimed_quota=5000, over_price_per_1k=25.0,
                 month_claimed=5000, currency="cny")
check("cny.split.charge", s["charge"], 30.0)
check("cny.split.currency", s["currency"], "cny")

if FAILS:
    print("FAILED:")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print(f"ALL OK (钱包冒烟 {COUNT} 例)")
