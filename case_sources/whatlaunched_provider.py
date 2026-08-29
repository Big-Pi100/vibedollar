#!/usr/bin/env python3
"""WhatLaunchedProvider — whatlaunched.today 新品采集 (冷门轨①, 设计 §3.3 P1)。

JSON-LD 45+ SoftwareApplication: name/url/description/datePublished。
→ 落盘 data/source_lists/whatlaunched.json (冷门轨 L1 — id/name/url/desc)。

用法:
  python -m case_sources.whatlaunched_provider            # 抓取落盘
  python -m case_sources.whatlaunched_provider --dry-run  # 预览不落盘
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

SOURCE_URL = "https://whatlaunched.today/en"
OUT = ROOT / "data" / "source_lists" / "whatlaunched.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return s[:60] or f"wl_{int(time.time())}"


def fetch_products() -> list[dict]:
    """抓 whatlaunched → 解析 JSON-LD SoftwareApplication。"""
    import urllib.request
    req = urllib.request.Request(SOURCE_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", errors="replace")
    apps = []
    for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                        html, re.S):
        try:
            d = json.loads(b)
        except json.JSONDecodeError:
            continue
        for it in (d if isinstance(d, list) else [d]):
            if isinstance(it, dict) and it.get("@type") == "SoftwareApplication":
                apps.append(it)
    out = []
    seen = set()
    for a in apps:
        name = (a.get("name") or "").strip()
        url = (a.get("url") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({
            "id": _slug(name),
            "name": name,
            "url": url,
            "description": (a.get("description") or "")[:2000],
            "category": a.get("applicationCategory", ""),
            "datePublished": a.get("datePublished", ""),
            "source": "whatlaunched.today",
            "track": "cold",  # 冷门轨① (新品 — 刚发布)
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="预览不落盘")
    args = ap.parse_args()
    products = fetch_products()
    print(f"抓取: {len(products)} 个新品")
    if args.dry_run:
        for p in products[:5]:
            print(f" - {p['id']}: {p['name']} | {p['url']} | "
                  f"{str(p['description'])[:40]}")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(products, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"落盘: {OUT} ({len(products)} 个)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
