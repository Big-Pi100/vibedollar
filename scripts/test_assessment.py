"""交付评估纯函数自测 (2026-09-10, 计费对齐版)。

跑法: python scripts\\test_assessment.py   期望末行: ALL OK (交付评估 N 例)
只测纯函数 compute_assessment / days_left_in_month — 不连库、不联网。
口径: 主判据 = **候选条目** (与计费单位一致) vs 档位月含领取额度;
      质量侧 (其中预计相关) 仅作参考字段。
"""

import calendar
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline.assessment import (  # noqa: E402
    compute_assessment, days_left_in_month)

FAILS = []
COUNT = 0


def check(name, got, want):
    global COUNT
    COUNT += 1
    if got != want:
        FAILS.append(f"{name}: got={got!r} want={want!r}")


# ── 1. dog #367 (pro, 供给顶: 填不满 30,000 额度) ──
a = compute_assessment(quota=30000, claimed_month=0, backlog_stock=1085,
                       pass_rate=0.284, supply_per_day=188.1, days_left=20,
                       daily_cap=3000, scored=232)
check("dog.commitment_remaining", a["commitment_remaining"], 30000)
check("dog.daily_need", a["daily_need"], 1500.0)                 # 30000 / 20
check("dog.projected_items", a["projected_items_month"], 4847)   # 1085 + 188.1×20
check("dog.gap", a["gap"], -25153)
check("dog.status", a["status"], "shortfall")
check("dog.reason", a["gap_reason"], "supply_ceiling")           # 188.1 < 1500
check("dog.backlog_sweep", a["backlog_sweep"], 308)              # 1085 × 0.284
check("dog.projected_relevant", a["projected_relevant_month"], 1376)  # 308 + 53.4×20

# ── 2. SaaS #371 (pro, 填得满 30,000 额度) ──
b = compute_assessment(quota=30000, claimed_month=6, backlog_stock=8685,
                       pass_rate=0.2, supply_per_day=1242.1, days_left=20,
                       daily_cap=3000, scored=30)
check("saas.commitment_remaining", b["commitment_remaining"], 29994)
check("saas.projected_items", b["projected_items_month"], 33527)  # 8685 + 1242.1×20
check("saas.gap", b["gap"], 3533)
check("saas.status", b["status"], "committed_ok")
check("saas.reason", b["gap_reason"], "ok")
check("saas.projected_relevant", b["projected_relevant_month"], 6705)  # 1737 + 248.4×20

# ── 3. 达标但质量风险: 供给/节流都够, 通过率过低 → word_face ──
c = compute_assessment(quota=30000, claimed_month=0, backlog_stock=0,
                       pass_rate=0.05, supply_per_day=2000, days_left=20,
                       daily_cap=3000, scored=50)
check("wordface.status", c["status"], "committed_ok")     # 2000×20 = 40,000 ≥ 30,000
check("wordface.reason", c["gap_reason"], "word_face")    # 5% < 15%

# ── 4. 节流成为瓶颈: 需求速度 > 每日硬上限 → capacity ──
d = compute_assessment(quota=30000, claimed_month=23000, backlog_stock=0,
                       pass_rate=0.3, supply_per_day=5000, days_left=2,
                       daily_cap=3000, scored=20)
check("capacity.daily_need", d["daily_need"], 3500.0)     # (30000-23000)/2
check("capacity.reason", d["gap_reason"], "capacity")     # supply 够, 但 need > cap

# ── 5. 采集异常 / 无数据 ──
e = compute_assessment(quota=5000, claimed_month=0, backlog_stock=100,
                       pass_rate=0.0, supply_per_day=50, days_left=20,
                       collecting_ok=False, daily_cap=1000, scored=10)
check("collecting.reason", e["gap_reason"], "collecting")
check("collecting.status", e["status"], "shortfall")

f = compute_assessment(quota=5000, claimed_month=0, backlog_stock=0,
                       pass_rate=0.0, supply_per_day=0, days_left=20,
                       daily_cap=1000, scored=0)
check("nodata.reason", f["gap_reason"], "no_data")

# ── 6. free 档 (1,000 额度 / 1,000 日上限) ──
g = compute_assessment(quota=1000, claimed_month=0, backlog_stock=200,
                       pass_rate=0.3, supply_per_day=300, days_left=20,
                       daily_cap=1000, scored=20)
check("free.commitment_remaining", g["commitment_remaining"], 1000)
check("free.daily_need", g["daily_need"], 50.0)           # 1000/20
check("free.status", g["status"], "committed_ok")         # 200+300×20 = 6,200 ≥ 1,000
check("free.reason", g["gap_reason"], "ok")

# ── 7. starter 档 (5,000 额度) ──
h = compute_assessment(quota=5000, claimed_month=0, backlog_stock=0,
                       pass_rate=0.3, supply_per_day=150, days_left=20,
                       daily_cap=1000, scored=20)
check("starter.daily_need", h["daily_need"], 250.0)       # 5000/20
check("starter.status", h["status"], "shortfall")         # 150×20 = 3,000 < 5,000
check("starter.reason", h["gap_reason"], "supply_ceiling")

# ── 8. 边界 ──
i = compute_assessment(quota=30000, claimed_month=30000, backlog_stock=0,
                       pass_rate=0.3, supply_per_day=5000, days_left=10,
                       daily_cap=3000, scored=20)
check("quota_used.commitment_remaining", i["commitment_remaining"], 0)
check("quota_used.gap", i["gap"], 50000)
check("quota_used.status", i["status"], "committed_ok")

j = compute_assessment(quota=1000, claimed_month=1000, backlog_stock=0,
                       pass_rate=0.0, supply_per_day=0, days_left=0,
                       daily_cap=1000, scored=0)
check("daysleft0.daily_need", j["daily_need"], 0.0)
check("daysleft0.status", j["status"], "committed_ok")    # gap 0 ≥ 0

# ── 9. 自然月剩余天数契约 ──
check("days_left.type", isinstance(days_left_in_month(), int), True)
check("days_left.range", 0 <= days_left_in_month() <= 30, True)
t = time.localtime()
last = calendar.monthrange(t.tm_year, t.tm_mon)[1]
month_end = time.struct_time((t.tm_year, t.tm_mon, last, 12, 0, 0, 0, 0, -1))
check("days_left.month_end", days_left_in_month(month_end), 0)

if FAILS:
    print("FAILED:")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print(f"ALL OK (交付评估 {COUNT} 例)")
