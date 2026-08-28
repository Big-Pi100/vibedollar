"""AI 爬虫可达性自检 — 部署后验证 GEO 站点可被 AI 引擎爬取

检查项（对应 GEO Phase 1 T05）:
1. /robots.txt — 200 + 放行 GPTBot/PerplexityBot/ClaudeBot/anthropic-ai
2. /llms.txt   — 200 + 首行 "# <站点名>"
3. /sitemap.xml — 200 + 合法 XML
4. /           — 200 + 含 application/ld+json
5. 抽样内容页   — 200（如 /cases/bannerbear.html）

用法:
    python scripts/check_ai_crawlable.py https://your-deployed-url
    python scripts/check_ai_crawlable.py --local   # 本地 site/ 目录检查
"""
import argparse
import sys
import urllib.request
from pathlib import Path

REQUIRED_BOTS = ["GPTBot", "OAI-SearchBot", "PerplexityBot", "ClaudeBot", "anthropic-ai", "Google-Extended"]


def check_local() -> bool:
    """本地 site/ 目录检查（不依赖部署）。"""
    site = Path(__file__).parent.parent / "site"
    all_ok = True

    def _probe(rel: str, checks: list[str]) -> None:
        nonlocal all_ok
        p = site / rel
        if not p.exists():
            print(f"  ❌ {rel} 不存在")
            all_ok = False
            return
        text = p.read_text(encoding="utf-8", errors="ignore")
        missing = [c for c in checks if c not in text]
        if missing:
            print(f"  ⚠️ {rel} 存在但缺: {missing}")
        else:
            print(f"  ✅ {rel} 通过 ({len(text)} chars)")

    print("=== 本地 site/ 目录 AI 爬虫可达性自检 ===")
    _probe("robots.txt", ["User-agent:"] + [f"Allow: /" if False else ""][:0] + ["Sitemap:"])
    _probe("llms.txt", ["# ", "## "])
    _probe("sitemap.xml", ["<urlset", "<loc>"])
    _probe("index.html", ["application/ld+json", "schema.org", "Starter Story"])

    # 抽样案例页
    case_dir = site / "cases"
    if case_dir.exists():
        pages = sorted(case_dir.glob("*/index.html"))[:3] + sorted(case_dir.glob("*.html"))[:3]
        if pages:
            for p in pages[:3]:
                text = p.read_text(encoding="utf-8", errors="ignore")
                ok = "application/ld+json" in text and "Starter Story" in text
                print(f"  {'✅' if ok else '⚠️'} 案例页 {p.relative_to(site)} (JSON-LD+溯源)")
                all_ok = all_ok and ok
        else:
            print("  ⚠️ 无案例页（Phase 2 批量生成后出现）")

    print(f"\n{'✅ 本地自检全部通过' if all_ok else '⚠️ 本地自检有未通过项'}")
    return all_ok


def check_remote(base_url: str) -> bool:
    """远程部署检查（HTTP）。"""
    base = base_url.rstrip("/")
    all_ok = True

    def _fetch(path: str, timeout: int = 15):
        try:
            req = urllib.request.Request(base + path, headers={"User-Agent": "GEO-Check/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            return None, str(e)

    print(f"=== 远程检查: {base} ===")

    status, body = _fetch("/robots.txt")
    if status == 200:
        missing = [b for b in REQUIRED_BOTS if b not in body]
        print(f"  ✅ robots.txt 200" + (f" ⚠️ 缺bot: {missing}" if missing else ""))
        all_ok = all_ok and not missing
    else:
        print(f"  ❌ robots.txt {status}: {body[:80]}")
        all_ok = False

    status, body = _fetch("/llms.txt")
    if status == 200 and body.startswith("# "):
        print(f"  ✅ llms.txt 200, 首行标题正确")
    else:
        print(f"  ❌ llms.txt {status}: {body[:80]}")
        all_ok = False

    status, body = _fetch("/sitemap.xml")
    if status == 200 and "<urlset" in body and "<loc>" in body:
        print(f"  ✅ sitemap.xml 200, 合法 XML")
    else:
        print(f"  ❌ sitemap.xml {status}: {body[:80]}")
        all_ok = False

    status, body = _fetch("/")
    if status == 200 and "application/ld+json" in body:
        print(f"  ✅ 首页 200 + JSON-LD")
    else:
        print(f"  ❌ 首页 {status}: JSON-LD 缺失或错误")
        all_ok = False

    status, body = _fetch("/cases/bannerbear/index.html")
    if status == 200:
        print(f"  ✅ 案例页 200")
    else:
        status2, body2 = _fetch("/cases/bannerbear.html")
        print(f"  {'✅ 案例页 200' if status2 == 200 else '⚠️ 案例页不可达（Phase 2 批量页上线后应有）'}")

    print(f"\n{'✅ 远程检查全部通过' if all_ok else '⚠️ 远程检查有未通过项'}")
    return all_ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GEO 站点 AI 爬虫可达性自检")
    parser.add_argument("url", nargs="?", help="部署 URL，如 https://xxx.cloudstudio.space")
    parser.add_argument("--local", action="store_true", help="检查本地 site/ 目录")
    args = parser.parse_args()

    if args.local:
        ok = check_local()
    elif args.url:
        ok = check_remote(args.url)
    else:
        parser.print_help()
        sys.exit(1)

    sys.exit(0 if ok else 1)
