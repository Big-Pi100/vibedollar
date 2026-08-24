"""采集器: whatlaunched/PH/Sidehunt → startup_pipeline (2026-08-24 P1)。

用法: python collect.py [--source whatlaunched|sidehunt] [--limit N]
页面解析 (无 API): requests + 简单正则 (HTML → 产品名/域名)。
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import upsert_startup

try:
    import requests
except ImportError:
    requests = None

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"


def _get(url, timeout=20):
    if requests is None:
        return None
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
        return r.text if r.status_code == 200 else None
    except Exception:
        return None


def collect_whatlaunched(limit=50):
    """whatlaunched.today 列表 + archive: 产品名 + 域名 (HTML 解析)。"""
    added = 0
    for page in ("https://whatlaunched.today/en", "https://whatlaunched.today/en/archive"):
        html = _get(page)
        if not html:
            continue
        # 实测结构 (2026-08-24): Visit website 链接直接含域名 (?ref=whatlaunched)
        # 产品名从域名推断 (详情页描述留 P1.5)
        doms = re.findall(
            r'href="(?:https?://)?(?:www\.)?([\w\-\.]+\.[a-z]{2,6})/?\?ref=whatlaunched',
            html)
        seen = set()
        for dom in doms:
            dom = dom.lower()
            if dom in seen or "." not in dom:
                continue
            seen.add(dom)
            name = dom.split(".")[0].replace("-", " ").title()
            upsert_startup(name[:60], dom, "whatlaunched",
                           "https://whatlaunched.today")
            added += 1
            if added >= limit:
                return added
    return added


def collect_sidehunt(limit=30):
    """Sidehunt launches: 产品名 + 源 slug (域名待补)。"""
    html = _get("https://sidehunt.io/launches")
    if not html:
        return 0
    added = 0
    cards = re.findall(
        r'launches/(project-[\w\-]+)"[^>]*>([^<]{2,60})<', html)
    for slug, name in cards:
        upsert_startup(name.strip()[:60], "", "sidehunt",
                       "https://sidehunt.io/launches/" + slug)
        added += 1
        if added >= limit:
            break
    return added


def seed_from_list(items, source):
    """手工清单种子: [(name, domain, founder)]。"""
    added = 0
    for name, dom, founder in items:
        upsert_startup(name, dom, source, "", founder)
        added += 1
    return added


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else "whatlaunched"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    n = 0
    if source == "whatlaunched":
        n = collect_whatlaunched(limit)
    elif source == "sidehunt":
        n = collect_sidehunt(limit)
    print(f"{source}: 采集 {n} 个")
