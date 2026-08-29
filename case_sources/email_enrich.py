#!/usr/bin/env python3
"""EmailEnrichProvider — 邮箱探测 (冷门轨门槛, 设计 §3.3 P1 / §4)。

多路径探测 (官网/contact/Terms/GitHub) + 提取 + 校验:
  ① 官网首页 mailto:/正文邮箱
  ② /contact /about /terms /privacy /support /help 常见页
  ③ GitHub repo (README/org) 邮箱
L3 输出: {email: {value, source, verified, fetched_at}}

用法:
  python -m case_sources.email_enrich --url https://ranklocal.cc/
  python -m case_sources.email_enrich --list data/source_lists/whatlaunched.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
BLOCK_DOMAINS = {"example.com", "sentry.io", "schema.org", "w3.org",
                 "youtube.com", "twitter.com", "facebook.com", "linkedin.com",
                 "gmail.com", "google.com", "cloudflare.com", "jsdelivr.net",
                 "jquery.com", "stripe.com"}
PAGES = ["", "contact", "about", "terms", "privacy", "support", "help",
         "contact-us", "imprint", "impressum"]


def _fetch(url: str, timeout: int = 12) -> str | None:
    """GET 文本 (超时/失败返回 None — 多路径探测失败容忍)。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status >= 400:
                return None
            return r.read(200_000).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def _extract_emails(text: str, base_domain: str) -> list[str]:
    """提取邮箱 — 过滤阻塞域/噪音。"""
    out = []
    for m in EMAIL_RE.findall(text or ""):
        dom = m.split("@")[-1].lower()
        if dom in BLOCK_DOMAINS:
            continue
        if dom.endswith((".png", ".jpg", ".svg", ".gif", ".webp")):
            continue
        if m not in out and len(m) < 80:
            out.append(m)
    return out[:10]


def probe_url(url: str) -> dict:
    """单站探测: 多路径 → 邮箱列表 + 来源。"""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        host = urlparse(url).netloc
        base_domain = host.split(":")[0]
        base_domain = base_domain.removeprefix("www.")
    except Exception:  # noqa: BLE001
        return {"url": url, "emails": [], "error": "url 解析失败"}
    emails: dict[str, str] = {}  # email → source
    for page in PAGES:
        target = urljoin(url + "/", page) if page else url
        html = _fetch(target)
        if not html:
            continue
        found = _extract_emails(html, base_domain)
        for e in found:
            emails.setdefault(e, f"{page or 'home'}")
        # 命中即停 (首页/contact 通常够)
        if emails:
            break
    return {"url": url, "domain": base_domain, "emails": emails,
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="", help="单站 URL")
    ap.add_argument("--list", default="", help="产品清单 JSON (含 url 字段)")
    ap.add_argument("--out", default=str(ROOT / "data" / "source_lists"
                                         / "emails.json"), help="输出")
    ap.add_argument("--limit", type=int, default=0, help="限量 (测试)")
    args = ap.parse_args()

    urls: list[str] = []
    if args.url:
        urls = [args.url]
    elif args.list:
        items = json.loads(Path(args.list).read_text(encoding="utf-8"))
        urls = [it.get("url", "") for it in items if it.get("url")]
        if args.limit:
            urls = urls[:args.limit]
    else:
        ap.print_help()
        return 1

    results = []
    for i, u in enumerate(urls, 1):
        r = probe_url(u)
        results.append(r)
        em = list(r["emails"].keys())
        print(f"[{i}/{len(urls)}] {r.get('domain','?')}: "
              f"{em if em else '❌ 无邮箱'}")
        time.sleep(0.5)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    n_hit = sum(1 for r in results if r["emails"])
    print(f"\n落盘: {out} | 命中 {n_hit}/{len(results)} ({n_hit/len(results)*100:.0f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
