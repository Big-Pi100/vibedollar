#!/usr/bin/env python3
"""营销订阅接入 cron 队列 — 纯公网 MCP v2 (2026-08-30)。

v1 用 sudo -u postgres psql 直连 DB 读 product_subs — 与管线公网化
红线冲突。v2: vibe_list_subscriptions (公网) 按账号列出 active 订阅
→ 生成队列 products.json (desc=product 完整, api_key=所属账号,
track=track_type)。

用法:
  python scripts/gen_queue.py            # 生成/合并队列 (保留已有 sub 278 等)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path = [p for p in sys.path if p != str(Path(__file__).resolve().parent)]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "/opt/vibedollar")

QPATH = ROOT / "data" / "materials" / ".queue" / "products.json"
if not QPATH.exists() and Path("/opt/vibedollar/data/materials/.queue/products.json").exists():
    QPATH = Path("/opt/vibedollar/data/materials/.queue/products.json")

# comp_01 自订阅 (sub 278 — vibedollar 领域热度内容源 — SEO 样板文数据源)
# 2026-08-30 review 修复: v2 账号池缺 comp_01 — 278 从队列丢失 — 素材停更
COMP_01_KEY = "vibedollar_comp_01_mmmmmmmmmmmmmmmmmmmmmmmm"

ACCOUNT_POOL = [
    COMP_01_KEY,
    "vibedollar_mkt_01_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_02_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_03_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_04_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_05_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_06_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_07_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_08_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_09_mmmmmmmmmmmmmmmmmmmmmmmm",
    "vibedollar_mkt_10_mmmmmmmmmmmmmmmmmmmmmmmm",
]


def main() -> int:
    from case_sources.material.collector import MaterialCollector

    items = []
    seen = set()
    for key in ACCOUNT_POOL:
        try:
            mc = MaterialCollector(api_keys=[key])
            subs = mc.list_subscriptions(key)  # 公网 vibe_list_subs
            for s in subs or []:
                if str(s.get("status") or "") != "active":
                    continue
                sid = int(s.get("subscription_id") or s.get("id") or 0)
                prod = str(s.get("product") or "")
                if not sid or not prod or sid in seen:
                    continue
                seen.add(sid)
                track = "hot_content" if key == COMP_01_KEY else "outreach"
                items.append({
                    "desc": prod[:4000], "track": track,
                    "sub_id": sid, "api_key": key,
                    "threshold": {"relevant": 10, "score90": 5}})
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:16]}... list 异常 {str(e)[:60]}")
        time.sleep(0.3)

    # 2026-08-30 修正: 以公网 active 订阅为准 — 直接覆盖 (合并会残留已退订
    # 订阅 — 实测 262/267/268/273/274 退订后仍在队列 — scheduler 每轮浪费)
    QPATH.parent.mkdir(parents=True, exist_ok=True)
    QPATH.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                     encoding="utf-8")
    short = [i["sub_id"] for i in items
             if len(str(i.get("desc") or "")) < 40]
    if short:
        print(f"⚠️ 短描述订阅 {short} (desc<40 字符 — 词表会泛化 — "
              f"建议重建订阅带完整描述)")
    print(f"✅ 队列写入: {len(items)} 条 (公网 active 订阅 — 权威覆盖) "
          f"→ {QPATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
