#!/usr/bin/env python3
"""批量退订不符合订阅 — 纯公网 MCP (2026-08-30 修正: 不依赖 VPS/DB)。

用户指正 (2026-08-30): 退订 = vibe_unsubscribe 公网 MCP — 无需 SSH/VPS。
v2: 去掉 _init_db (DB 依赖) — 用 vibe_list_subs (公网) 按账号列出订阅
→ 对照 audit 淘汰清单 → vibe_unsubscribe 逐个。
保留 (audit-subscription-screening-20260830): 269 Kommodo / 270 Gymdesk。
用法:
  python batch_unsub_invalid.py --dry-run   # 打印将退清单 (公网 list)
  python batch_unsub_invalid.py             # 执行退订 (公网)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path = [p for p in sys.path if p != str(Path(__file__).resolve().parent)]
sys.path.insert(0, str(ROOT))

KEEP = {269, 270}  # audit 保留: Kommodo / Gymdesk

# 账号池 (merge_case_to_sub 同源 — 本地硬编码 — 不碰 DB)
ACCOUNT_POOL = [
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from case_sources.material.collector import MaterialCollector

    to_unsub = []  # (sub_id, product, key)
    kept = []
    for key in ACCOUNT_POOL:
        try:
            mc = MaterialCollector(api_keys=[key])
            subs = mc.list_subscriptions(key)  # 公网 vibe_list_subs
            for s in subs or []:
                if str(s.get("status") or "") != "active":
                    continue  # 只退 active (cancelled 已退 — 跳过)
                sid = int(s.get("subscription_id") or s.get("id") or 0)
                prod = str(s.get("product") or "")[:38]
                if not sid:
                    continue
                if sid in KEEP:
                    kept.append((sid, prod, key))
                else:
                    to_unsub.append((sid, prod, key))
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:16]}... list 异常 {str(e)[:60]}")

    print(f"公网 list 汇总: 订阅 {len(to_unsub) + len(kept)} | 保留 "
          f"{len(kept)} | 将退 {len(to_unsub)}")
    for sid, prod, key in kept:
        print(f"  [保] sub{sid} {prod} ({key[:14]}...)")
    for sid, prod, key in to_unsub:
        print(f"  [退] sub{sid} {prod} ({key[:14]}...)")

    if args.dry_run:
        print("\n--dry-run: 未执行退订 (确认后去掉 --dry-run)")
        return 0

    ok = fail = 0
    for key in ACCOUNT_POOL:
        items = [(s, p) for s, p, k in to_unsub if k == key]
        if not items:
            continue
        mc = MaterialCollector(api_keys=[key])
        for sid, prod in items:
            r = mc.unsubscribe(sid, key)  # 公网 vibe_unsubscribe
            good = bool(r.get("ok"))
            ok += good
            fail += not good
            print(f"  {'✅' if good else '❌'} sub{sid} {prod[:22]} | "
                  f"{str(r)[:55]}")
            time.sleep(0.3)
    print(f"\n退订完成: 成功 {ok} / 失败 {fail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
