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


def plan_claim(*, claimed_quota: int, over_price_per_1k: float,
               month_claimed: int, today_claimed: int, daily_cap: int,
               want: int, wallet_usd: float) -> dict:
    """决定本批实际可交付条数、免费/计费拆分与费用。

    claimed_quota       档位月含额度 (条)
    over_price_per_1k   超出单价 ($/千条; 0 = 无超额能力, 如 free)
    month_claimed       本月已领取 (含本批之前)
    today_claimed       今日已领取
    daily_cap           每日交付硬上限 (条/日)
    want                本批希望领取的条数 (已受单次上限约束)
    wallet_usd          当前钱包余额
    """
    want = max(0, int(want))
    claimed_quota = max(0, int(claimed_quota))
    month_claimed = max(0, int(month_claimed))
    today_claimed = max(0, int(today_claimed))
    daily_cap = max(0, int(daily_cap))
    wallet_usd = max(0.0, float(wallet_usd or 0.0))
    price_per_item = max(0.0, float(over_price_per_1k or 0.0)) / 1000.0

    daily_left = max(0, daily_cap - today_claimed)
    if daily_left <= 0:
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge_usd": 0.0, "wallet_after": wallet_usd,
                "status": "daily_cap",
                "message": (f"今日交付上限已满 ({today_claimed}/{daily_cap} 条) — "
                            "剩余条目已保留, 明日 00:00 自动继续")}
    if want == 0:
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge_usd": 0.0, "wallet_after": wallet_usd,
                "status": "no_candidates", "message": ""}

    quota_left = max(0, claimed_quota - month_claimed)
    # 金额一律换算成"毫美元"(mills, 1/1000 美元) 做整数预算, 规避浮点误差:
    # over_price_per_1k 的数值恰好等于"每条多少毫美元" ($5/千条 = 5 mills/条)。
    price_mills = float(over_price_per_1k or 0.0)
    wallet_mills = round(wallet_usd * 1000.0, 6)
    affordable_over = (int(wallet_mills // price_mills) if price_mills > 0 else 0)
    capacity = quota_left + affordable_over
    if capacity <= 0:
        msg = ("本月免费额度已用完 — 升级 starter/pro 可继续领取"
               if price_mills == 0 else
               "本月含额度已用完且钱包余额不足 — 请充值或升级档位")
        return {"deliver": 0, "free_items": 0, "billable_items": 0,
                "charge_usd": 0.0, "wallet_after": wallet_usd,
                "status": "quota_exhausted", "message": msg}

    deliver = min(want, daily_left, capacity)
    free_items = min(deliver, quota_left)
    billable_items = deliver - free_items
    charge = round(billable_items * price_mills / 1000.0, PRICE_ROUND)
    # 防浮点边界: 扣费不得超过余额
    if charge > wallet_usd:
        charge = round(wallet_usd, PRICE_ROUND)
    return {"deliver": deliver, "free_items": free_items,
            "billable_items": billable_items, "charge_usd": charge,
            "wallet_after": round(wallet_usd - charge, PRICE_ROUND),
            "status": "ok", "message": ""}


def split_charge(*, n: int, claimed_quota: int, over_price_per_1k: float,
                 month_claimed: int) -> dict:
    """按**实际交付条数**拆分 免费/计费 与费用 (抢占后回填真实条数用)。"""
    n = max(0, int(n))
    quota_left = max(0, int(claimed_quota) - int(month_claimed))
    free_items = min(n, quota_left)
    billable_items = n - free_items
    price_mills = float(over_price_per_1k or 0.0)
    return {"free_items": free_items, "billable_items": billable_items,
            "charge_usd": round(billable_items * price_mills / 1000.0, PRICE_ROUND)}


def month_prefix(ts: str | None = None) -> str:
    """自然月前缀 (YYYY-MM); ts 形如 'YYYY-MM-DD HH:MM:SS' 或 ISO 'YYYY-MM-DDTHH:MM:SS'。"""
    import time
    return (ts or time.strftime("%Y-%m-%d"))[:7]


def day_prefix(ts: str | None = None) -> str:
    """自然日前缀 (YYYY-MM-DD)。"""
    import time
    return (ts or time.strftime("%Y-%m-%d"))[:10]
