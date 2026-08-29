#!/usr/bin/env python3
"""SidehuntProvider — sidehunt.io launches 采集 (冷门轨③, 设计 §3.3 P2)。

注 (2026-08-29 实测): 详情页为 BlogPosting 文章式 (产品字段混杂) —
简化实现: 只取 launches 页产品 slug + 名称 (L1 级)。
Product Hunt (冷门②) 403 (Cloudflare 拦 — 数据源受阻, 标注不可用)。

用法:
  python -m case_sources.sidehunt_provider            # 抓取落盘
  python -m case_sources.sidehunt_provider --dry-run  # 预览
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LAUNCHES_URL = "https://sidehunt.io/launches"
OUT = ROOT / "data" / "source_lists" / "sidehunt.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
PH_NOTE = ("Product Hunt (冷门②) 2026-08-29 实测 403 (Cloudflare) — "
           "数据源暂不可用 — 冷门轨由 whatlaunched + Sidehunt 补充")


def _slug_to_name(slug: str) -> str:
    """project-ai-pdf-reader-active-reading-companion → AI PDF Reader..."""
    parts = slug.removeprefix("project-").replace("-", " ").split()
    return " ".join(w.capitalize() for w in parts)[:80]


def fetch_launches() -> list[dict]:
    """launches 页 → 产品 slug 列表 (L1)。"""
    import urllib.request
    req = urllib.request.Request(LAUNCHES_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", errors="replace")
    slugs = sorted(set(re.findall(r'href="/launches/(project-[a-z0-9-]+)"',
                                  html)))
    out = []
    for s in slugs:
        out.append({
            "id": s,
            "name": _slug_to_name(s),
            "url": f"https://sidehunt.io/launches/{s}",
            "description": "",
            "source": "sidehunt.io",
            "track": "cold",
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    items = fetch_launches()
    print(f"抓取: {len(items)} 个新品 (Sidehunt)")
    print(f"注: {PH_NOTE}")
    if args.dry_run:
        for it in items[:5]:
            print(f" - {it['id']}: {it['name']}")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"落盘: {OUT} ({len(items)} 个)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
