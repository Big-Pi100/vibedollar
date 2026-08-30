#!/usr/bin/env python3
"""P1b: 看 vibe_leads 返回结构 + 试领候选。临时诊断工具 (P1b 探测用 —
结构确认后正式评分由 mkt_scoring.py 承担 — 可留作结构自查)。"""
import sys
sys.path.insert(0, "/opt/vibedollar")
sys.path.insert(0, "/opt/vibedollar/case_sources")

from case_sources.material.collector import MaterialCollector

KEY = "vibedollar_mkt_01_" + "m" * 24
mc = MaterialCollector(api_keys=[KEY])

for sub_id in (282, 291):
    print(f"=== sub {sub_id} ===")
    try:
        r = mc.claim_leads(sub_id, limit=3, key=KEY, include_pending=True)
    except Exception as e:
        print(f"  失败: {type(e).__name__}: {str(e)[:80]}")
        continue
    print(f"  类型: {type(r).__name__}")
    if isinstance(r, dict):
        print(f"  键: {list(r.keys())}")
        posts = r.get("posts") or []
        pending = r.get("pending") or []
        print(f"  posts: {len(posts)} | pending: {len(pending)}")
        for name, arr in (("post", posts), ("pending", pending)):
            if arr and isinstance(arr, list) and arr:
                p0 = arr[0]
                if isinstance(p0, dict):
                    print(f"  {name}[0] 字段: {list(p0.keys())}")
                    print(f"  {name}[0]: {str(p0)[:250]}")
                else:
                    print(f"  {name}[0] 类型: {type(p0).__name__}")
                break
    elif isinstance(r, list):
        print(f"  list len: {len(r)}")
        if r:
            print(f"  r[0]: {str(r[0])[:250]}")
