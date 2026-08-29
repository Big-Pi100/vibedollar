#!/usr/bin/env python3
"""FailoryProvider — failory.com 创始人访谈 (叙事补全, 设计 §3.3 P1)。

/ interviews 页 → /interview/{slug} 访谈列表 → 详情页提取 founder 叙事
→ 匹配 knowledge/cases (按 founder.name) → 补 founder.background (空才补)。
Indie Hackers (设计 §3.3): JS 渲染 (21KB 外壳无数据 — 2026-08-29 实测)
— 需 headless — 暂缓 (P2 标注)。

用法:
  python -m case_sources.failory_provider            # 抓取 + 匹配补全
  python -m case_sources.failory_provider --dry-run  # 只抓列表预览
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CASES = ROOT / "knowledge" / "cases"
INTERVIEWS = "https://www.failory.com/interviews"
OUT = ROOT / "data" / "source_lists" / "failory_interviews.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
IH_NOTE = ("Indie Hackers (设计 §3.3) 2026-08-29 实测 JS 渲染 (页面外壳 21KB "
           "无产品数据) — 需 headless 抓取 — 暂缓 P2")


def _fetch(url: str) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            if r.status >= 400:
                return None
            return r.read(300_000).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return None


def list_interviews() -> list[str]:
    html = _fetch(INTERVIEWS) or ""
    return sorted(set(re.findall(r'href="/interview/([a-z0-9-]+)"', html)))


def fetch_story(slug: str) -> dict:
    html = _fetch(f"https://www.failory.com/interview/{slug}") or ""
    # founder 名 (标题前的名字/正文首词) + 叙事摘要
    title = re.search(r'<h1[^>]*>([^<]{2,80})</h1>', html)
    paras = re.findall(r"<p[^>]*>(.*?)</p>", html, re.S)
    text = " ".join(re.sub(r"<[^>]+>", "", p) for p in paras)
    text = re.sub(r"\s+", " ", text).strip()
    name = (slug.replace("-", " ").title()
            if not title else re.sub(r"<[^>]+>", "", title.group(1)))
    return {"slug": slug, "title": name, "narrative": text[:3000],
            "url": f"https://www.failory.com/interview/{slug}",
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def match_and_backfill(story: dict, dry_run: bool = False) -> str:
    """按标题词匹配案例 founder.name → 补 background (空才补)。

    匹配防护 (2026-08-29 修复 — anymark 误补教训):
      ① 停用词过滤 (in/and/the/of 等 — 否则 'in' 重叠误匹配)
      ② 至少 2 个实质词重叠才匹配
      ③ founder.name 占位 (Not disclosed/Unknown) 不参与匹配
    """
    import yaml
    STOP = {"a", "an", "and", "the", "of", "in", "on", "at", "to", "for",
            "with", "by", "is", "are", "was", "not", "or", "as", "it"}
    words = {w for w in re.findall(r"[a-z]+", story["slug"])
             if w not in STOP}
    if len(words) < 2:
        return "skip (slug 词不足)"
    for f in CASES.glob("*.yaml"):
        case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        fnd = case.get("founder") or {}
        fname = str(fnd.get("name") or "").strip()
        low = fname.lower()
        if "not disclosed" in low or "unknown" in low or not fname:
            continue  # 占位名不匹配
        fwords = {w for w in re.findall(r"[a-z]+", low) if w not in STOP}
        overlap = words & fwords
        if len(overlap) >= 2:
            if str(fnd.get("background") or "").strip():
                return f"match {f.stem} (background 已有 — 跳过)"
            if dry_run:
                return f"match {f.stem} (dry-run — 将补)"
            fnd["background"] = story["narrative"][:1500]
            f.write_text(yaml.safe_dump(case, allow_unicode=True,
                                        sort_keys=False), encoding="utf-8")
            return f"✅ {f.stem}: background 已补 ({story['slug']})"
    return f"no match ({story['slug']})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    slugs = list_interviews()
    print(f"访谈列表: {len(slugs)} 个")
    print(f"注: {IH_NOTE}")
    if args.limit:
        slugs = slugs[:args.limit]
    results = []
    n_fill = 0
    for i, s in enumerate(slugs, 1):
        story = fetch_story(s)
        if args.dry_run:
            results.append(story)
            print(f"[{i}/{len(slugs)}] {s}: {story['narrative'][:50]}...")
            continue
        r = match_and_backfill(story, dry_run=False)
        if "已补" in r or "将补" in r:
            n_fill += 1
        print(f"[{i}/{len(slugs)}] {s}: {r}")
        time.sleep(0.5)
    if args.dry_run:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(f"预览落盘: {OUT}")
    else:
        print(f"\n完成: 访谈 {len(slugs)} | background 补全 {n_fill}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
