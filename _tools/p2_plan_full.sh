#!/bin/bash
# 2026-09-13: 直接调 plan() 取全量 — 那 20 个 sub 在不在 P2 队列、评论通道状态
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
cd /opt/vibedollar
./venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline.db import db_conn
from scripts.shallow_pool_sweep import plan

conn = db_conn()
try:
    pl = plan(conn, small_cap=1500, tier="hot", limit=0, override_cap=3000,
              comment_cap=3000)
finally:
    conn.close()
by = {str(p.get("sub", "")).lower(): p for p in pl}
targets = ["wicked_edge", "bjj", "handyman", "pcmasterrace", "unity3d", "dogadvice",
           "skincareaddiction", "artificialinteligence", "selfimprovement",
           "malegrooming", "roverpetsitting", "askgaybros", "puppy101", "lgbt",
           "fashionreps", "newtubers", "army", "techsupport", "dogs", "vancouver"]
print("P2 plan 全量条数: %d" % len(pl))
print("%-24s %-10s %-10s %-10s %s" % ("sub", "帖缺", "评论have", "评论缺", "在plan"))
inn = 0
for t in targets:
    p = by.get(t)
    if p:
        inn += 1
        print("%-24s %-10s %-10s %-10s %s" % (t, p.get("deficit"), p.get("comment_have"),
                                              p.get("comment_deficit"), "是"))
    else:
        print("%-24s %-10s %-10s %-10s %s" % (t, "-", "-", "-", "**否**"))
print("→ 20 个里在 plan 内的: %d" % inn)
z = [p for p in pl if (p.get("comment_deficit") or 0) == 0]
print("plan 内 评论缺口=0 (评论通道会被跳过): %d / %d" % (len(z), len(pl)))
small = [p for p in pl if 0 < (p.get("comment_deficit") or 0) < 100]
print("plan 内 评论缺口 1..99 (只拉 1 页, 且极易全是 dupes): %d" % len(small))
PY
