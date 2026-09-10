"""计费核心自测 (2026-09-10) — 纯函数, 不连库不联网。

跑法: python scripts\\test_billing.py   期望末行: ALL OK (计费 N 例)
覆盖: 额度内免费 / 超出按条 / 钱包不足卡量 / 每日硬上限 / free 用尽即停 /
      边界 (恰好用尽, 恰好 1 条超出, 单价 0, want=0), 以及条款给出的算例。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline.billing import (  # noqa: E402
    ingest_allowed, next_day_start, plan_claim)

FAILS = []
COUNT = 0


def check(name, got, want):
    global COUNT
    COUNT += 1
    if got != want:
        FAILS.append(f"{name}: got={got!r} want={want!r}")


def P(**kw):
    base = dict(claimed_quota=5000, over_price_per_1k=5.0, month_claimed=0,
                today_claimed=0, daily_cap=1000, want=100, wallet_usd=0.0)
    base.update(kw)
    return plan_claim(**base)


# ── 1. 额度内: 免费 ──
r = P()
check("in_quota.deliver", r["deliver"], 100)
check("in_quota.free", r["free_items"], 100)
check("in_quota.billable", r["billable_items"], 0)
check("in_quota.charge", r["charge_usd"], 0.0)
check("in_quota.status", r["status"], "ok")

# 恰好用尽 (4000 + 1000 = 5000)
r = P(month_claimed=4000, want=1000)
check("exact_quota.free", r["free_items"], 1000)
check("exact_quota.billable", r["billable_items"], 0)
check("exact_quota.charge", r["charge_usd"], 0.0)

# ── 2. 超出额度: 按 $5/千条 (starter) ──
# 额度已用尽, 领 1000 条 → 1000 × $5/1000 = $5
r = P(month_claimed=5000, want=1000, wallet_usd=10.0)
check("over.deliver", r["deliver"], 1000)
check("over.free", r["free_items"], 0)
check("over.billable", r["billable_items"], 1000)
check("over.charge", r["charge_usd"], 5.0)
check("over.wallet_after", r["wallet_after"], 5.0)

# 部分额度 + 部分超出: 额度剩 300, 领 1000 → 300 免费 + 700 计费 = $3.5
r = P(month_claimed=4700, want=1000, wallet_usd=10.0)
check("partial.free", r["free_items"], 300)
check("partial.billable", r["billable_items"], 700)
check("partial.charge", r["charge_usd"], 3.5)

# ── 3. 钱包不足: 卡量 (不欠账, 条目不丢) ──
# 额度用尽, 钱包 $2 → 只能负担 400 条 ($2 ÷ $0.005)
r = P(month_claimed=5000, want=1000, wallet_usd=2.0)
check("wallet_cap.deliver", r["deliver"], 400)
check("wallet_cap.charge", r["charge_usd"], 2.0)
check("wallet_cap.wallet_after", r["wallet_after"], 0.0)
check("wallet_cap.status", r["status"], "ok")

# 钱包为零且在额度外 → 停付
r = P(month_claimed=5000, want=100, wallet_usd=0.0)
check("wallet_zero.deliver", r["deliver"], 0)
check("wallet_zero.status", r["status"], "quota_exhausted")

# ── 4. 每日硬上限 (超出顺延次日) ──
r = P(today_claimed=1000, want=100)
check("daily.deliver", r["deliver"], 0)
check("daily.status", r["status"], "daily_cap")

# 日上限只剩 30 条
r = P(today_claimed=970, want=100)
check("daily_partial.deliver", r["deliver"], 30)

# ── 5. free 档: 无超额能力, 用尽即停 ──
r = plan_claim(claimed_quota=1000, over_price_per_1k=0.0, month_claimed=1000,
               today_claimed=0, daily_cap=1000, want=100, wallet_usd=50.0)
check("free_exhausted.deliver", r["deliver"], 0)
check("free_exhausted.status", r["status"], "quota_exhausted")
check("free_exhausted.no_wallet_charge", r["charge_usd"], 0.0)

r = plan_claim(claimed_quota=1000, over_price_per_1k=0.0, month_claimed=0,
               today_claimed=0, daily_cap=1000, want=1000, wallet_usd=0.0)
check("free_full.deliver", r["deliver"], 1000)
check("free_full.free", r["free_items"], 1000)

# ── 6. pro 档: $3.5/千条 + 日上限 3000 ──
r = plan_claim(claimed_quota=30000, over_price_per_1k=3.5, month_claimed=30000,
               today_claimed=0, daily_cap=3000, want=3000, wallet_usd=20.0)
check("pro_over.deliver", r["deliver"], 3000)
check("pro_over.charge", r["charge_usd"], 10.5)      # 3000 × 0.0035
check("pro_over.wallet_after", r["wallet_after"], 9.5)

# ── 7. 条款算例: 升级激励 (starter 领 60,000 条 vs pro) ──
# starter: 含 5,000 → 55,000 计费 × $5/1000 = $275 + $19 月费 = $294
r = plan_claim(claimed_quota=5000, over_price_per_1k=5.0, month_claimed=5000,
               today_claimed=0, daily_cap=1000, want=55000, wallet_usd=1000.0)
check("upgrade_case.starter_deliver", r["deliver"], 1000)     # 受日上限 1000 约束
check("upgrade_case.starter_charge", r["charge_usd"], 5.0)

# ── 8. 边界 ──
r = P(want=0)
check("want_zero.status", r["status"], "no_candidates")
r = P(month_claimed=5000, want=1, wallet_usd=0.004)   # 不足半条 ($0.005/条)
check("sub_item_wallet.deliver", r["deliver"], 0)
check("sub_item_wallet.status", r["status"], "quota_exhausted")
r = P(month_claimed=5000, want=1, wallet_usd=0.005)   # 恰好 1 条
check("exact_item_wallet.deliver", r["deliver"], 1)
check("exact_item_wallet.charge", r["charge_usd"], 0.005)

# ── 9. 公平使用闸 (入库上限, 不计费) ──
r = ingest_allowed(used=49999, cap=50000)
check("ingest.under_allowed", r["allowed"], True)
check("ingest.under_remaining", r["remaining"], 1)
r = ingest_allowed(used=50000, cap=50000)
check("ingest.at_cap_blocked", r["allowed"], False)
check("ingest.at_cap_remaining", r["remaining"], 0)
r = ingest_allowed(used=90000, cap=50000)
check("ingest.over_blocked", r["allowed"], False)
r = ingest_allowed(used=999999, cap=0)          # cap=0 → 不限
check("ingest.no_cap_allowed", r["allowed"], True)
check("ingest.no_cap_remaining", r["remaining"], -1)

# ── 10. 顺延时间: 次日 00:00 (含跨月/跨年) ──
check("nextday.normal", next_day_start("2026-09-10 22:30:00"), "2026-09-11 00:00:00")
check("nextday.month_end", next_day_start("2026-09-30 23:59:59"), "2026-10-01 00:00:00")
check("nextday.year_end", next_day_start("2026-12-31 12:00:00"), "2027-01-01 00:00:00")

if FAILS:
    print("FAILED:")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print(f"ALL OK (计费 {COUNT} 例)")
