# -*- coding: utf-8 -*-
"""检查 pull 事件在近 6h 的节奏变化点"""
import json
from datetime import datetime

dsn = None
with open("/opt/vibedollar/.env", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line.startswith("VIBEDOLLAR_PG_DSN="):
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
            break

import psycopg2
c = psycopg2.connect(dsn)
c.autocommit = True
cur = c.cursor()

FMT = "YYYY-MM-DD HH24:MI:SS"
H6 = f"to_char(now() - interval '6 hours', '{FMT}')"

cur.execute(f"SELECT ts FROM run_log WHERE event='pull' AND ts>={H6} ORDER BY ts ASC")
rows = [datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S") for r in cur.fetchall()]
print("total pull in 6h:", len(rows))
print("first:", rows[0].strftime("%H:%M:%S"), "last:", rows[-1].strftime("%H:%M:%S"))

# 分段统计每 30min 的 pull 次数，找出节奏变化点
from collections import Counter
buckets = Counter()
for r in rows:
    b = r.strftime("%H:%M")  # bucket by 30min: use (hour, minute//30)
    h, m = int(r.strftime("%H")), int(r.strftime("%M"))
    buckets[(h, m // 30 * 30)] += 1
for k in sorted(buckets):
    print(f"{k[0]:02d}:{k[1]:02d} -> {buckets[k]} pulls", end="  ")
print()

# 最近 60 个 gap 分布
gaps = [(rows[i + 1] - rows[i]).total_seconds() for i in range(len(rows) - 1)]
import statistics
print("gaps: min=%.0f max=%.0f mean=%.0f" % (min(gaps), max(gaps), statistics.mean(gaps)))
# 按时间窗口看平均 gap: 每 60min 一段
from itertools import groupby
last_h = None
acc, cnt = 0, 0
out = []
for i, r in enumerate(rows[:-1]):
    g = gaps[i]
    h = r.hour
    if last_h is None or h != last_h:
        if cnt:
            out.append((f"{last_h:02d}时", round(acc / cnt)))
        acc, cnt = 0, 0
        last_h = h
    acc += g
    cnt += 1
if cnt:
    out.append((f"{last_h:02d}时", round(acc / cnt)))
print("hourly mean gap(s):", out)

c.close()
