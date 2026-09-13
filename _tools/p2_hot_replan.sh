#!/bin/bash
# 2026-09-13 复测: P2 真实口径 (tier=hot) 的新旧对比 + 那 20 个 sub 的新状态
cd /opt/vibedollar
./venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline.db import db_conn
from scripts.shallow_pool_sweep import plan

conn = db_conn()
try:
    pl = plan(conn, override_cap=3000, comment_cap=3000, days=90, tier="hot")
    all_pl = plan(conn, override_cap=3000, comment_cap=3000, days=90)
finally:
    conn.close()
mode = {}
for p in pl:
    mode[p.get("comment_mode") or "-"] = mode.get(p.get("comment_mode") or "-", 0) + 1
req = sum(p["requests_all"] for p in pl)
preq = sum(p["requests"] for p in pl)
creq = sum(p["comment_requests"] for p in pl)
print("=== P2 (tier=hot) 新口径:")
print("plan 条数=%d  请求合计=%d (帖 %d / 评 %d)  ETA≈%.2fh @1400rph"
      % (len(pl), req, preq, creq, req / 1400.0))
print("对比: 改前 subs=137 requests=6145 (帖 2788 / 评 3357) ETA≈4.4h")
print("评论口径分布:", mode)
d = [p for p in pl if p.get("comment_mode") == "depth"]
print("depth 口径 sub=%d (评论 req 合计 %d); count 口径 sub=%d"
      % (len(d), sum(p["comment_requests"] for p in d),
         sum(1 for p in pl if p.get("comment_mode") == "count")))
targets = ["wicked_edge", "bjj", "handyman", "pcmasterrace", "unity3d",
           "skincareaddiction", "artificialinteligence", "selfimprovement",
           "roverpetsitting", "askgaybros", "lgbt", "fashionreps", "army",
           "techsupport", "vancouver"]
by = {p["sub"].lower(): p for p in pl}
print("=== 那 20 个 (在 plan 内的 15 个) 现在的口径:")
for t in targets:
    p = by.get(t)
    if p:
        print("  %-24s 帖缺=%-5s 评论have=%-5s 口径=%-6s 评论req=%-3s raw=%-6s"
              % (t, p["deficit"], p["comment_have"], p.get("comment_mode") or "-",
                 p["comment_requests"], p.get("comment_raw")))
    else:
        print("  %-24s 不在 plan (不在 sub_catalog)" % t)
notin = [t for t in targets if t.lower() not in by]
print("不在 plan 内的: %s" % (notin or "无"))
PY
