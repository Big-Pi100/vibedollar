#!/usr/bin/env python3
"""GrowjoProvider — revenue 交叉验证 (P2, 设计 §3.3)。

growjo.com/company/{name} 年收入 (Annual Revenue) → 对比 knowledge/cases
revenue_mrr (LLM 桶估计) → 差异报告 (不自动改 — 审计用途)。

用法:
  python -m case_sources.growjo_provider --limit 10      # 验证前 10 案例
  python -m case_sources.growjo_provider --case activecampaign
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
import time
from pathlib import Path

import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CASES = ROOT / "knowledge" / "cases"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _fetch(url: str) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(200_000).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def fetch_revenue(name: str) -> dict:
    """growjo 公司页 → 年收入 (Annual Revenue 值)。"""
    url = f"https://growjo.com/company/{name}"
    html = _fetch(url) or ""
    m = re.search(r"Revenue &amp; Valuation.{0,400}?\\?$([0-9][0-9,.]*[MK]?)",
                  html, re.S)
    if not m:
        m = re.search(r"\$([0-9][0-9,.]*[MK]?)", html)
    rev = m.group(1) if m else None
    return {"name": name, "url": url, "annual_revenue": rev,
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def _to_monthly(rev: str) -> float | None:
    """年收入 → 月收入 ($179.2M → 14.93M/月)。"""
    if not rev:
        return None
    num = float(re.sub(r"[^\d.]", "", rev))
    mult = {"K": 1_000, "M": 1_000_000}.get(rev[-1], 1)
    return num * mult / 12


def verify_case(case_id: str) -> dict:
    """单个案例交叉验证 (知识库 revenue_mrr vs Growjo 年收入/12)。"""
    import yaml
    f = CASES / f"{case_id}.yaml"
    if not f.exists():
        return {"case": case_id, "error": "案例不存在"}
    case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    name = (case.get("name") or case_id).split()[0]
    gj = fetch_revenue(name)
    kb_mrr = (case.get("business") or {}).get("revenue_mrr")
    gj_mrr = _to_monthly(gj.get("annual_revenue"))
    ratio = (kb_mrr / gj_mrr) if (kb_mrr and gj_mrr) else None
    return {"case": case_id, "kb_name": name,
            "kb_revenue_mrr": kb_mrr, "growjo_annual": gj.get("annual_revenue"),
            "growjo_mrr": round(gj_mrr, 1) if gj_mrr else None,
            "ratio_kb_gj": round(ratio, 2) if ratio else None,
            "match": (0.3 <= ratio <= 3) if ratio else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="", help="单案例验证")
    ap.add_argument("--limit", type=int, default=10, help="批量验证数")
    args = ap.parse_args()

    if args.case:
        r = verify_case(args.case)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0

    cases = sorted(Path(f).stem for f in glob.glob(str(CASES / "*.yaml")))
    out = []
    n_match = n_diff = n_none = 0
    for i, cid in enumerate(cases[:args.limit], 1):
        r = verify_case(cid)
        out.append(r)
        if r.get("match") is True:
            n_match += 1
        elif r.get("match") is False:
            n_diff += 1
        else:
            n_none += 1
        print(f"[{i}/{min(args.limit, len(cases))}] {cid}: "
              f"kb={r.get('kb_revenue_mrr')} growjo={r.get('growjo_mrr')} "
              f"match={r.get('match')}")
        time.sleep(0.5)
    print(f"\n验证 {len(out)} | 一致 {n_match} | 差异 {n_diff} | 无数据 {n_none}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
