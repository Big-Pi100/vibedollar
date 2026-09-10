"""交付评估纯函数自测 (2026-09-10)。

跑法: python scripts\\test_assessment.py    期望末行: ALL OK (交付评估 N 例)

只测纯函数 compute_assessment / days_left_in_month — 不连数据库、不联网。
用例取自今日两个真实订阅的实测输入 (dog #367 / SaaS #371)。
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


def check_close(name, got, want, tol=0.05):
    global COUNT
    COUNT += 1
    if abs(float(got) - float(want)) > tol:
        FAILS.append(f"{name}: got={got!r} want≈{want!r}")


# ── 1. dog #367 (窄垂直: 供给封顶 → shortfall / supply_ceiling) ──
a = compute_assessment(quota=3000, delivered_month=69, backlog_stock=1012,
                       pass_rate=0.35, supply_per_day=173.4, days_left=20, scored=40)
check("dog.line", a["line_per_day"], 200)
check("dog.backlog_sweep", a["backlog_sweep"], 354)                 # 1012 × 0.35
check_close("dog.increment_per_day", a["increment_per_day"], 60.7)  # 173.4 × 0.35
check("dog.increment_projection", a["increment_projection"], 1214)  # 60.7 × 20
check("dog.projected_month", a["projected_month"], 1568)
check("dog.commitment_remaining", a["commitment_remaining"], 2931)
check("dog.gap", a["gap"], -1363)
check("dog.status", a["status"], "shortfall")
check("dog.gap_reason", a["gap_reason"], "supply_ceiling")   # 35% ≥ 15% 且供给 < 线
check("dog.basis", a["basis"], "rolling")

# ── 2. SaaS #371 (热垂直: 供给充裕 → committed_ok) ──
b = compute_assessment(quota=3000, delivered_month=6, backlog_stock=8685,
                       pass_rate=0.2, supply_per_day=1242.1, days_left=20, scored=30)
check("saas.backlog_sweep", b["backlog_sweep"], 1737)               # 8685 × 0.2
check_close("saas.increment_per_day", b["increment_per_day"], 248.4)
check("saas.increment_projection", b["increment_projection"], 4968)
check("saas.projected_month", b["projected_month"], 6705)
check("saas.commitment_remaining", b["commitment_remaining"], 2994)
check("saas.gap", b["gap"], 3711)
check("saas.status", b["status"], "committed_ok")
check("saas.gap_reason", b["gap_reason"], "ok")

# ── 3. 归因分支 ──
c = compute_assessment(quota=3000, delivered_month=0, backlog_stock=100,
                       pass_rate=0.0, supply_per_day=50, days_left=20,
                       collecting_ok=False, scored=10)
check("collecting.reason", c["gap_reason"], "collecting")
check("collecting.status", c["status"], "shortfall")

d = compute_assessment(quota=3000, delivered_month=0, backlog_stock=100,
                       pass_rate=0.05, supply_per_day=500, days_left=20, scored=50)
check("wordface.reason", d["gap_reason"], "word_face")        # 5% < 15%

e = compute_assessment(quota=3000, delivered_month=0, backlog_stock=0,
                       pass_rate=0.0, supply_per_day=0, days_left=20, scored=0)
check("nodata.reason", e["gap_reason"], "no_data")            # 新订阅尚无评分样本
check("nodata.status", e["status"], "shortfall")

f = compute_assessment(quota=3000, delivered_month=0, backlog_stock=0,
                       pass_rate=0.3, supply_per_day=1000, days_left=20, scored=20)
check("supply_ok.reason", f["gap_reason"], "ok")              # 供给充裕直接达标

g = compute_assessment(quota=3000, delivered_month=0, backlog_stock=0,
                       pass_rate=0.2, supply_per_day=200, days_left=20, scored=20)
check("capacity.status", g["status"], "shortfall")            # 200×0.2×20=800 < 3000
check("capacity.reason", g["gap_reason"], "capacity")         # 供给 ≥ 线 200, 仍缺口

# ── 4. 档位差异 ──
h = compute_assessment(quota=800, delivered_month=0, backlog_stock=0,
                       pass_rate=0.3, supply_per_day=60, days_left=15, scored=10)
check("starter.line", h["line_per_day"], 52)                  # 2 × (800 // 30)
check("starter.commitment", h["commitment_remaining"], 800)

i = compute_assessment(quota=0, delivered_month=0, backlog_stock=0,
                       pass_rate=0.0, supply_per_day=0, days_left=10, scored=0)
check("free.line", i["line_per_day"], 0)
check("free.commitment", i["commitment_remaining"], 0)

# ── 5. 自然月剩余天数契约 ──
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
