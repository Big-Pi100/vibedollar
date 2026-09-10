"""计费核心 (2026-09-10 定稿) — 按账号"首次领取候选条目"计费。

条款: docs/billing-spec-20260910.md
  · 计费单位 = 账号当月**首次领取**的候选条目数 (usage_log.leads_used 累计)
  · 档位: free 1,000/月 · starter $19 含 5,000/月 · pro $79 含 30,000/月
  · 超出单价: starter $5/千条 · pro $3.5/千条 (free 无超出 → 用尽即停)
  · 每日交付硬上限: free 1,000 · starter 1,000 · pro 3,000 (超出顺延次日, 不丢货)
  · 钱包余额不足 → 停止交付 (条目不丢, 明日/充值后继续)
  · 评分 / 重复查看 / 导出 —— 不计费

本模块是**纯函数** (无 DB/IO), 便于单测; DB 记账由调用方 (vibe_leads) 负责。
"""

from __future__ import annotations

PRICE_ROUND = 6

# ── 档位参数 (唯一定义 — mcp_server 与本模块共用; 避免循环导入) ──
# 2026-09-10 计费定稿 (docs/billing-spec-20260910.md):
#   claimed_quota        月含领取额度 (条)     daily_delivery_cap 每日交付硬上限 (条/日)
#   over_price_per_1k    超出单价 (USD/千条)   over_price_per_1k_cny 超出单价 (CNY/千条)
#   daily_ingest_cap     每日入库公平使用上限 (条/日, 不计费)
#   delivered_scope      仅旧客户端/展示兼容 (不再参与计费)
#
# 2026-09-10 晚 (owner 定调): 钱包分币种 —— USD 钱包(Creem) / CNY 钱包(微信, ¥1=¥1)。
# 超量单价按结算币种取用: 币种见 currency_of() / -cny 后缀。
TIER_LIMITS = {
    "free":    {"max_results": 20, "claimed_quota": 1000, "over_price_per_1k": 0.0,
                "over_price_per_1k_cny": 0.0,
                "daily_delivery_cap": 1000, "daily_ingest_cap": 5000,
                "delivered_scope": "demo"},
    "starter": {"max_results": 30, "claimed_quota": 5000, "over_price_per_1k": 5.0,
                "over_price_per_1k_cny": 25.0,
                "daily_delivery_cap": 1000, "daily_ingest_cap": 25000,
                "delivered_scope": "800/mo"},
    "pro":     {"max_results": 50, "claimed_quota": 30000, "over_price_per_1k": 3.5,
                "over_price_per_1k_cny": 18.0,
                "daily_delivery_cap": 3000, "daily_ingest_cap": 50000,
                "delivered_scope": "3000/mo"},
}

CURRENCIES = ("usd", "cny")


def limits_for(tier: str) -> dict:
    """档位参数 (未知档位回落 free, 与线上行为一致)。"""
    return TIER_LIMITS.get(tier or "", TIER_LIMITS["free"])


def over_price(tier: str, currency: str = "usd") -> float:
    """该档位在指定结算币种下的超出单价 (每千条)。

    币种与钱包一致: usd → Creem 钱包; cny → 微信钱包 (¥1=¥1, 不折汇率)。
    """
    lim = limits_for(tier)
    cur = (currency or "usd").lower()
    if cur == "cny":
        return float(lim.get("over_price_per_1k_cny") or 0.0)
    return float(lim.get("over_price_per_1k") or 0.0)


def ingest_allowed(*, used: int, cap: int, requested: int = 0) -> dict:
    """公平使用判定 (2026-09-10 owner 定稿): 账号当日入库量 vs 档位上限。

    入库 = 我方后台"拉取+匹配"工作量 (不计费, 客户不可见); 超出 → **顺延次日**
    (不丢货、不收费)。目的: 面/词不计费后, 防止"配超大面只领极少"造成的成本失控。
    """
    used = max(0, int(used or 0))
    cap = max(0, int(cap or 0))
    if cap and used >= cap:
        return {"allowed": False, "used": used, "cap": cap, "remaining": 0,
                "message": (f"今日入库额度已满 ({used}/{cap} 条) — "
                            "该 sub 已顺延至次日 00:00 自动拉取 (不丢货)")}
    return {"allowed": True, "used": used, "cap": cap,
            "remaining": (max(0, cap - used) if cap else -1), "message": ""}


def next_day_start(now: str | None = None) -> str:
    """次日 00:00:00 (text 时间戳) — 顺延入库用。"""
    import time
    base = time.strptime((now or time.strftime("%Y-%m-%d %H:%M:%S"))[:19],
                         "%Y-%m-%d %H:%M:%S")
    t = time.mktime(base) + 86400
    lt = time.localtime(t)
    return time.strftime("%Y-%m-%d 00:00:00", lt)


def plan_claim(*, claimed_quota: int, over_price_per_1k: float,
               month_claimed: int, today_claimed: int, daily_cap: int,
               want: int, wallet: float, currency: str = "usd") -> dict:
    """决定本批实际可交付条数、免费/计费拆分与费用。

    claimed_quota       档位月含额度 (条)
    over_price_per_1k   超出单价 (该币种每千条; 0 = 无超额能力, 如 free)
    month_claimed       本月已领取 (含本批之前)
    today_claimed       今日已领取
    daily_cap           每日交付硬上限 (条/日)
    want                本批希望领取的条数 (已受单次上限约束)
    wallet              当前钱包余额 (**该币种**: usd 用美元钱包, cny 用人民币钱包)
    currency            结算币种 (usd|cny) —— 只影响文案与回显, 算法与币种无关
    """
    want = max(0, int(want))
    claimed_quota = max(0, int(claimed_quota))
    month_claimed = max(0, int(month_claimed))
    today_claimed = max(0, int(today_claimed))
    daily_cap = max(0, int(daily_cap))
    currency = (currency or "usd").lower()
    wallet = max(0.0, float(wallet or 0.0))
    price_per_item = max(0.0, float(over_price_per_1k or 0.0)) / 1000.0

    daily_left = max(0, daily_cap - today_claimed)
    if daily_left <= 0:
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge": 0.0, "wallet_after": wallet, "currency": currency,
                "status": "daily_cap",
                "message": (f"今日交付上限已满 ({today_claimed}/{daily_cap} 条) — "
                            "剩余条目已保留, 明日 00:00 自动继续")}
    if want == 0:
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge": 0.0, "wallet_after": wallet, "currency": currency,
                "status": "no_candidates", "message": ""}

    quota_left = max(0, claimed_quota - month_claimed)
    # 金额一律换算成"毫"(mills, 1/1000 个币种单位) 做整数预算, 规避浮点误差:
    # over_price_per_1k 的数值恰好等于"每条多少毫" ($5/千条 = 5 mills/条;
    # ¥25/千条 = 25 mills/条 → 每条 ¥0.025)。算法与币种无关。
    price_mills = float(over_price_per_1k or 0.0)
    wallet_mills = round(wallet * 1000.0, 6)
    affordable_over = (int(wallet_mills // price_mills) if price_mills > 0 else 0)
    capacity = quota_left + affordable_over
    if capacity <= 0:
        unit = "¥" if currency == "cny" else "$"
        msg = ("本月免费额度已用完 — 升级 starter/pro 可继续领取"
               if price_mills == 0 else
               f"本月含额度已用完且钱包余额不足 ({unit}{wallet:.2f}) — 请充值或升级档位")
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge": 0.0, "wallet_after": wallet, "currency": currency,
                "status": "quota_exhausted", "message": msg}

    deliver = min(want, daily_left, capacity)
    free_items = min(deliver, quota_left)
    billable_items = deliver - free_items
    charge = round(billable_items * price_mills / 1000.0, PRICE_ROUND)
    # 防浮点边界: 扣费不得超过余额
    if charge > wallet:
        charge = round(wallet, PRICE_ROUND)
    return {"deliver": deliver, "free_items": free_items,
            "billable_items": billable_items, "charge": charge,
            "wallet_after": round(wallet - charge, PRICE_ROUND),
            "currency": currency, "status": "ok", "message": ""}


def split_charge(*, n: int, claimed_quota: int, over_price_per_1k: float,
                 month_claimed: int, currency: str = "usd") -> dict:
    """按**实际交付条数**拆分 免费/计费 与费用 (抢占后回填真实条数用)。"""
    n = max(0, int(n))
    quota_left = max(0, int(claimed_quota) - int(month_claimed))
    free_items = min(n, quota_left)
    billable_items = n - free_items
    price_mills = float(over_price_per_1k or 0.0)
    return {"free_items": free_items, "billable_items": billable_items,
            "charge": round(billable_items * price_mills / 1000.0, PRICE_ROUND),
            "currency": (currency or "usd").lower()}


def month_prefix(ts: str | None = None) -> str:
    """自然月前缀 (YYYY-MM); ts 形如 'YYYY-MM-DD HH:MM:SS' 或 ISO 'YYYY-MM-DDTHH:MM:SS'。"""
    import time
    return (ts or time.strftime("%Y-%m-%d"))[:7]


def day_prefix(ts: str | None = None) -> str:
    """自然日前缀 (YYYY-MM-DD)。"""
    import time
    return (ts or time.strftime("%Y-%m-%d"))[:10]
