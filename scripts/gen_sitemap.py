"""生成 sitemap.xml — 委托 geo_generator.generate_sitemap (2026-08-27 单源统一)。

历史: R30 版独立拼 URL (固定页+blog), 与 geo_generator 双源维护。
2026-08-27 统一: gen_sitemap 委托 geo_generator (固定页 + cases + blog 全含),
单实现维护 — deploy-blog-index-fix-plan-20260827 点 1。

用法: python gen_sitemap.py [--site-dir /opt/vibedollar/site] [--dry]
"""
import argparse
from pathlib import Path

BASE = "https://vibedollar.net"


def gen(site_dir: str, dry: bool = False) -> int:
    import sys
    from pathlib import Path as _P

    _here = _P(__file__).resolve().parent.parent
    if str(_here) not in sys.path:
        sys.path.insert(0, str(_here))
    from pipeline.geo_site_generator import generate_sitemap, load_cases

    cases = load_cases()
    xml = generate_sitemap(cases)
    n = xml.count("<url>")
    if dry:
        print(f"[dry] {n} urls (委托 geo_generator, 单源: 固定页+cases+blog)")
        return n
    (Path(site_dir) / "sitemap.xml").write_text(xml, encoding="utf-8")
    print(f"sitemap.xml 生成: {n} urls (委托 geo_generator, 单源)")
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", default="/opt/vibedollar/site")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    gen(a.site_dir, a.dry)
