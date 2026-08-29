#!/usr/bin/env python3
"""存量案例官网 URL 回填 (case-url-extraction-fix ① 存量 — 2026-08-29)。

对 knowledge/cases/*.yaml 中 url 为空的案例: 抓 Starter Story 页面
(slug=文件名) → 提取 Visit 链接 (同 starterstory_provider.parse_sections
的 website 规则) → 写回 case.url (幂等 — 只补空值)。

用法:
  python scripts/backfill_case_url.py              # 全量
  python scripts/backfill_case_url.py --limit 20   # 限量 (测试)
  python scripts/backfill_case_url.py --dry-run    # 只预览不写回
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CASES = ROOT / "knowledge" / "cases"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _fetch(url: str, retries: int = 2) -> str:
    import urllib.request
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read(300_000).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            if attempt == retries - 1:
                return ""
            time.sleep(2)
    return ""


def extract_website(html: str) -> str:
    """Starter Story 页面官网提取 (与 starterstory_provider 同规则)。

    title="Visit X" → aria-label="Open X" → 空 (不猜)。
    """
    m = re.search(r'title="Visit\s+[^"]*"[^>]*href="(https?://[^"]+)"',
                  html, re.I)
    if not m:
        m = re.search(r'aria-label="Open\s+[^"]*"[^>]*href="(https?://[^"]+)"',
                      html, re.I)
    if m:
        u = m.group(1).strip()
        if u and not u.endswith((".png", ".jpg", ".svg")):
            return u
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import yaml
    files = sorted(CASES.glob("*.yaml"))
    if args.limit:
        files = files[:args.limit]

    filled = skip = empty = fail = 0
    for i, f in enumerate(files, 1):
        case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        cur = str(case.get("url") or "").strip()
        if cur:
            skip += 1
            continue  # 已有 url — 幂等跳过
        slug = f.stem
        html = _fetch(f"https://www.starterstory.com/businesses/{slug}")
        if not html:
            empty += 1
            print(f"[{i}/{len(files)}] {slug}: 页面抓取失败 (留空)")
            continue
        site = extract_website(html)
        if not site:
            empty += 1
            print(f"[{i}/{len(files)}] {slug}: 无 Visit 链接 (留空 — 不猜)")
            continue
        if args.dry_run:
            filled += 1
            print(f"[{i}/{len(files)}] {slug}: → {site} (dry-run)")
            continue
        case["url"] = site
        f.write_text(yaml.safe_dump(case, allow_unicode=True,
                                    sort_keys=False), encoding="utf-8")
        filled += 1
        print(f"[{i}/{len(files)}] {slug}: OK -> {site}")
        time.sleep(1)  # 礼貌限速

    print(f"\n完成: 回填 {filled} / 已有跳过 {skip} / 留空 {empty} / 失败 {fail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
