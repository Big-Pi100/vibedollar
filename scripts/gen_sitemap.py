"""R30 (2026-08-26 冷启动 W1): 自动生成 sitemap.xml — 扫描固定页 +
blog 文章目录 — 修 hookle 漏网 (手动维护教训) — 发布流程调用。

用法: python gen_sitemap.py [--site-dir /opt/vibedollar/site] [--dry]
"""
import argparse
import os
import time
from pathlib import Path

BASE = "https://vibedollar.net"
STATIC = ["", "pricing.html", "account.html", "terms.html", "privacy.html",
          "upgrade-success.html", "about.html", "blog/"]

def gen(site_dir: str, dry: bool = False) -> int:
    sd = Path(site_dir)
    locs = []
    for p in STATIC:
        locs.append(f"{BASE}/{p}")
    # blog 文章目录 (index.html 存在 → 文章页)
    blog = sd / "blog"
    if blog.is_dir():
        for d in sorted(blog.iterdir()):
            if d.is_dir() and (d / "index.html").exists():
                locs.append(f"{BASE}/blog/{d.name}/")
    today = time.strftime("%Y-%m-%d")
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc in locs:
        xml.append(f"  <url><loc>{loc}</loc><lastmod>{today}</lastmod>"
                   f"<changefreq>weekly</changefreq><priority>0.7</priority></url>")
    xml.append("</urlset>")
    out = "\n".join(xml) + "\n"
    if dry:
        print(f"[dry] {len(locs)} urls:")
        for l in locs:
            print("  ", l)
        return len(locs)
    (sd / "sitemap.xml").write_text(out, encoding="utf-8")
    print(f"sitemap.xml 生成: {len(locs)} urls")
    return len(locs)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", default="/opt/vibedollar/site")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    gen(a.site_dir, a.dry)
