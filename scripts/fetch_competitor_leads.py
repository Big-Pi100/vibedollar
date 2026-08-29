#!/usr/bin/env python3
"""竞品订阅候选拉取 — 纯公网 MCP + 全字段保存 (2026-08-30 规范)。

教训 (2026-08-30 用户指出): vibedollar 功能一律走公网 MCP — 不直连
VPS DB。且拉取必须保存原始全部字段 (勿只选 5 字段 — 丢 body 等)。

用法:
  python scripts/fetch_competitor_leads.py              # 拉 comp_01 竞品订阅
  python scripts/fetch_competitor_leads.py --out x.json # 指定输出
输出: data/competitor-subscriptions-data-full.json (全字段 — 追加合并)

注意: claim 后候选归用户 (sent) — vibe_leads 不重复返回 — 全字段
需在首次拉取时保存 (cron 新候选积累后可重拉)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path = [p for p in sys.path if p != str(Path(__file__).resolve().parent)]
sys.path.insert(0, str(ROOT))

KEY = "vibedollar_comp_01_mmmmmmmmmmmmmmmmmmmmmmmm"
COMP_SUBS = {
    262: "Zyncli", 263: "LeadSleuth", 264: "F5Bot", 265: "Syften",
    266: "GummySearch", 267: "RankedByAI", 268: "Scalestack",
    273: "Nektr", 274: "Voris AI",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" /
                                          "competitor-subscriptions-data-full.json"))
    args = ap.parse_args()

    from case_sources.material.collector import MaterialCollector
    mc = MaterialCollector(api_keys=[KEY])

    all_leads = []
    for sid, name in sorted(COMP_SUBS.items()):
        try:
            leads = mc.claim_leads(sid, limit=50, key=KEY)
            if isinstance(leads, dict):
                leads = leads.get("leads", leads.get("data", []))
            for l in (leads or []):
                # 原始字段全保留 (教训: 勿选字段 — body/kw 等都要)
                all_leads.append({"comp": name, "sub_id": sid, **l})
            print(f"{name}({sid}): {len(leads or [])} 条")
        except Exception as e:  # noqa: BLE001
            print(f"{name}: 异常 {str(e)[:60]}")
        time.sleep(0.5)

    if not all_leads:
        print("⚠️ 无剩余候选 (已 claim 完 — 等 cron 新候选积累后重拉)")
        return 1

    # 合并 (去重 — 已存在的 comp+url 不重复)
    out_path = Path(args.out)
    existing = []
    if out_path.exists():
        existing = json.loads(out_path.read_text(encoding="utf-8"))
    seen = {(e.get("comp"), e.get("url")) for e in existing}
    for l in all_leads:
        if (l.get("comp"), l.get("url")) not in seen:
            existing.append(l)
    out_path.write_text(json.dumps(existing, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    fields = set()
    for l in existing:
        fields.update(l.keys())
    print(f"\n✅ 共 {len(existing)} 条 (新增 {len(all_leads)}) → {out_path}")
    print(f"   字段: {sorted(fields)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
