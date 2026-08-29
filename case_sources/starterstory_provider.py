#!/usr/bin/env python3
"""StarterStoryProvider — Starter Story 六区块抓取 (热门轨案例故事, 设计 §3.3 P0)。

改版后 (2026-08-28 审计 §四): Starter Story = AI 汇编档案页 ("Researched
profile — AI research system compiled this page from N public sources")。
登录墙前可见六区块可提取:
  Overview → description (AI 汇编)
  Revenue → revenue_mrr (AI 三角估算 — "Triangulated from N sources")
  Monetization → model.monetization (标签级)
  Growth → acquisition.primary (分类标签)
  Founders → founder.name (仅名字)
  Tools → build.tools (常空 — 尽力抓)

幂等 (设计 §3.2/实施原则 4): 只补缺口字段, 已有非空值不覆盖;
enrichment.fields.*.status = 'ai_compiled' (新状态 — 区分 ai_generated)。

用法:
  python -m case_sources.starterstory_provider --slug accelevents   # 单篇
  python -m case_sources.starterstory_provider --all                # sitemap 全部
  python -m case_sources.starterstory_provider --slug-list file.txt # 指定清单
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

CASES_DIR = ROOT / "knowledge" / "cases"
SITEMAP = "https://www.starterstory.com/sitemap.xml"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

SECTIONS = ["Overview", "Revenue", "Monetization", "Growth", "Founders", "Tools"]


def _fetch(url: str, retries: int = 3) -> str:
    """HTTP GET (重试 3 次 — 简单 urllib)。"""
    import urllib.request
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept-Language": "en-US,en;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def _text(node) -> str:
    """节点纯文本 (压缩空白)。"""
    if node is None:
        return ""
    t = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
    return t


def parse_sections(html: str) -> dict:
    """提取六区块 (按标题定位 — 取区块容器内文本)。

    Returns:
        {"overview": str, "revenue": str, "revenue_note": str,
         "monetization": str, "growth": str, "founders": str, "tools": str}
    """
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {}
    # Overview: id="summary" 区块 — 取 h2 后第一个 p (description — 防混入其他区块)
    summ = soup.find(id="summary")
    if summ:
        p = summ.find_next("p")
        txt = _text(p) if p else ""
        if not txt or txt == "Overview":
            txt = ""
        out["overview"] = txt[:2000]
    # Revenue: ~$X/mo + Triangulated note
    m = re.search(r"~\s*\$([0-9][0-9,.]*[KM]?)/mo", html)
    if m:
        out["revenue"] = m.group(0).replace(" ", "")
    note = re.search(r"Triangulated from\s+([^<]{0,80})", html)
    if note:
        out["revenue_note"] = note.group(1).strip()
    # 官网 URL (2026-08-29 case-url-extraction-fix ①): h1 旁外链图标
    # 结构: <a aria-label="Open truebase.io" href="https://truebase.io"
    #        title="Visit truebase.io">
    # 提取优先级: title="Visit X" → aria-label="Open X" → 都无则空 (不猜)
    site = ""
    m3 = re.search(r'title="Visit\s+[^"]*"[^>]*href="(https?://[^"]+)"',
                   html, re.I)
    if not m3:
        m3 = re.search(r'aria-label="Open\s+[^"]*"[^>]*href="(https?://[^"]+)"',
                       html, re.I)
    if m3:
        u = m3.group(1).strip()
        if u and not u.endswith((".png", ".jpg", ".svg")):
            site = u
    out["website"] = site
    # 区块标题定位 (Monetization/Growth channels/Founders/Tools)
    for title, key in [(">Monetization<", "monetization"),
                       (">Growth channels<", "growth"),
                       (">Founders<", "founders"),
                       (">Tools<", "tools")]:
        idx = html.find(title)
        if idx < 0:
            continue
        seg = html[idx + len(title):idx + 3000]  # 从标题后开始 (跳过标题本身)
        # 取标题后的内容
        m2 = re.search(r">([A-Za-z][^<]{2,60})<", seg)
        if not m2:
            continue
        val = m2.group(1).strip()
        if key == "monetization":
            # 防取到下一区块标题 (Growth/Founders/Tools/Revenue/Overview)
            if val not in ("Growth", "Founders", "Tools", "Revenue",
                           "Overview", "Monetization"):
                out[key] = val[:120]
        elif key == "growth":
            # Growth: 收集渠道标签 (Word of mouth / Direct sales / +N more)
            chans = re.findall(r">([A-Z][a-zA-Z /-]{3,30})<", seg[:1500])
            out[key] = " / ".join(dict.fromkeys(chans))[:300]
        elif key == "founders":
            names = re.findall(r">([A-Z][a-zA-Z .'-]{2,40})<", seg[:1200])
            names = [n for n in names if n not in ("Founders", "Tools", "Growth")]
            out[key] = ", ".join(dict.fromkeys(names))[:200]
        elif key == "tools":
            out[key] = _clean_tools(val)
    return out


def _clean_tools(t: str) -> str:
    """Tools 清洗: 过滤占位/标题垃圾。"""
    if not t or t in ("Tools", "Searched") or "Searched" in t:
        return ""
    if t.lower() == "tech stack":
        return ""
    return t.strip()[:300]


def fetch_business(slug: str) -> dict:
    """抓取单个 slug 的六区块。"""
    url = f"https://www.starterstory.com/businesses/{slug}"
    html = _fetch(url)
    sec = parse_sections(html)
    return {"slug": slug, "url": url, "sections": sec,
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def apply_to_case(data: dict) -> dict:
    """把六区块写回 knowledge/cases/{slug}.yaml (幂等补缺 — ai_compiled)。

    只补空字段: description/revenue_mrr/monetization/acquisition.primary/
    founder.name/build.tools + enrichment.fields 记录来源。
    """
    import yaml
    slug = data["slug"]
    f = CASES_DIR / f"{slug}.yaml"
    if not f.exists():
        return {"slug": slug, "applied": False, "err": "case 不存在"}
    case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    sec = data.get("sections", {})
    changes: dict = {}
    # 官网 URL (2026-08-29 ①: Visit 链接提取 — 空才补, 不覆盖)
    if sec.get("website") and not str(case.get("url") or "").strip():
        case["url"] = sec["website"]
        changes["url"] = "ai_compiled"
    # Overview → description (空才补)
    if sec.get("overview") and not str(case.get("description") or "").strip():
        case["description"] = sec["overview"]
        changes["description"] = "ai_compiled"
    # Revenue → business.revenue_mrr (空才补 — 数字格式)
    if sec.get("revenue") and not (case.get("business") or {}).get("revenue_mrr"):
        biz = case.setdefault("business", {})
        biz["revenue_mrr"] = _parse_revenue(sec["revenue"])
        changes["revenue_mrr"] = "ai_compiled"
    # Monetization → model.monetization (空才补 — model 可能是 str/dict)
    if sec.get("monetization"):
        model = case.get("model")
        if not isinstance(model, dict):
            model = {}
        if not str(model.get("monetization") or "").strip():
            model["monetization"] = sec["monetization"]
            case["model"] = model
            changes["monetization"] = "ai_compiled"
    # Growth → acquisition.primary (空才补)
    if sec.get("growth"):
        acq = case.setdefault("acquisition", {})
        if not acq.get("primary"):
            acq["primary"] = sec["growth"]
            changes["acquisition.primary"] = "ai_compiled"
    # Founders → founder.name (空才补)
    if sec.get("founders"):
        fnd = case.setdefault("founder", {})
        if not str(fnd.get("name") or "").strip():
            fnd["name"] = sec["founders"]
            changes["founder.name"] = "ai_compiled"
    # Tools → build.tools (空才补)
    if sec.get("tools"):
        bld = case.setdefault("build", {})
        if not bld.get("tools"):
            bld["tools"] = sec["tools"]
            changes["build.tools"] = "ai_compiled"
    # enrichment 记录 (来源)
    if changes:
        enc = case.setdefault("enrichment", {})
        enc.setdefault("fields", {}).update({
            k: {"status": "ai_compiled", "source": "starter_story_ai",
                "fetched_at": data.get("fetched_at", "")}
            for k in changes})
        # 写回 (保持 yaml 格式)
        f.write_text(yaml.safe_dump(case, allow_unicode=True,
                                    sort_keys=False), encoding="utf-8")
    return {"slug": slug, "applied": bool(changes), "changes": changes}


def _parse_revenue(s: str) -> int | None:
    """'~$850K/mo' → 850000; '~$4.2M/mo' → 4200000; '$1200/mo' → 1200。"""
    m = re.match(r"~\$([0-9][0-9,.]*)([KM]?)/mo", s)
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"K": 1000, "M": 1000000}.get(m.group(2), 1)
    return int(num * mult)


def list_slugs() -> list[str]:
    """sitemap → slugs (gzip 解压 — Starter Story sitemap 是 gzip)。"""
    import gzip
    import urllib.request
    req = urllib.request.Request(SITEMAP, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    if raw[:2] == b"\x1f\x8b":  # gzip magic
        raw = gzip.decompress(raw)
    xml = raw.decode("utf-8", errors="replace")
    return sorted(set(re.findall(r"/businesses/([a-z0-9-]+)", xml)))


def main() -> int:
    ap = argparse.ArgumentParser(description="StarterStory 六区块抓取")
    ap.add_argument("--slug", default="", help="单篇 slug")
    ap.add_argument("--all", action="store_true", help="sitemap 全部")
    ap.add_argument("--slug-list", default="", help="清单文件 (每行一个 slug)")
    ap.add_argument("--limit", type=int, default=0, help="限量 (测试)")
    ap.add_argument("--dry-run", action="store_true",
                    help="只解析不写回 (预览)")
    args = ap.parse_args()

    if args.slug:
        slugs = [args.slug]
    elif args.slug_list:
        slugs = [l.strip() for l in Path(args.slug_list).read_text(
            encoding="utf-8").splitlines() if l.strip()]
    elif args.all:
        slugs = list_slugs()
        # 只跑知识库已有案例 (未匹配是新机会 — case_discoverer 职责)
        slugs = [s for s in slugs if (CASES_DIR / f"{s}.yaml").exists()]
        print(f"sitemap 匹配案例: {len(slugs)} slugs")
    else:
        ap.print_help()
        return 1
    if args.limit:
        slugs = slugs[:args.limit]

    ok = skip = 0
    for i, slug in enumerate(slugs, 1):
        try:
            data = fetch_business(slug)
            if args.dry_run:
                print(f"[{i}/{len(slugs)}] {slug}: "
                      + json.dumps(data["sections"], ensure_ascii=False)[:200])
            else:
                r = apply_to_case(data)
                if r.get("applied"):
                    ok += 1
                    print(f"[{i}/{len(slugs)}] {slug}: +{list(r['changes'].keys())}")
                else:
                    skip += 1
                    print(f"[{i}/{len(slugs)}] {slug}: 无缺口 (跳过)")
        except Exception as e:  # noqa: BLE001
            print(f"[{i}/{len(slugs)}] {slug}: ❌ {str(e)[:100]}")
        time.sleep(1)  # 限速 (礼貌抓取)
    print(f"\n完成: applied={ok} skip={skip} total={len(slugs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
