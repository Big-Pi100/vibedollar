#!/usr/bin/env python3
"""blog 目录页同步器（补齐模式）— 只补缺失的文章卡片，绝不动已有卡片。

为什么改成"补齐"（2026-09-11）:
  旧实现每次都**整页重写**成一份自带内联样式、纯英文、无站点 chrome 的旧版页面。
  而线上 `site/blog/index.html` 早已是站点 chrome + 外置 i18n 脚本的成品页，且卡片里的
  日期/分类有人工设定（与文章页并不完全一致）。旧实现一旦在 CI 或营销发布链里跑起来，
  就会把成品页退化成旧版（实测 5738B → 4703B）。

现在的行为:
  1. 读现有 `site/blog/index.html`，解析卡片区里已列出的 slug
  2. 扫描 `site/blog/<slug>/index.html`（跳过 index.html 自身），解析 标题/描述/日期/分类
  3. 已有 slug 的卡片**一个字符都不动**；缺失的按日期倒序插到正确位置
  4. 没有缺失 → **不写文件**（幂等：可安全放进 CI 与营销发布链）
  5. 页面结构不认（找不到卡片容器）→ 报错退出，不写

日期/分类来源(优先顺序):
  文章页里的 `<p class="post-meta">August 27, 2026 · <a href="/blog/">Blog</a> ·
  <span class="tag">demand data</span>` → 日期 + 分类；没有则退回文件 mtime / 分类留空。

用法:
    python scripts/gen_blog_index.py [--site-dir DIR] [--dry]
    --dry   只打印会补哪些，不写文件
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from datetime import datetime
from pathlib import Path

MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June",
     "July", "August", "September", "October", "November", "December"])}

CARD_RE = re.compile(
    r'<a class="blog-item" href="/blog/([^/"]+)/">.*?</a>', re.S)
CARD_BLOCK_RE = re.compile(
    r'(<main class="stage">\s*<div[^>]*>)(.*?)(\s*</div>\s*</main>)', re.S)
POST_META_RE = re.compile(
    r'<p class="post-meta"[^>]*>\s*([A-Z][a-z]+ \d{1,2}, \d{4})'
    r'(?:\s*·\s*.*?<span class="tag">([^<]*)</span>)?', re.S)


def _parse_date(s: str) -> tuple[int, int, int]:
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})", s or "")
    if not m:
        return (0, 0, 0)
    return (int(m.group(3)), MONTHS.get(m.group(1), 0), int(m.group(2)))


def _date_str(d: tuple[int, int, int]) -> str:
    return datetime(*d).strftime("%B %d, %Y") if d != (0, 0, 0) else ""


def _strip_tags(s: str) -> str:
    # 保留实体（&rsquo; 等）—— 与页面既有卡片一致，渲染正确
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def _parse_article(idx: Path) -> dict:
    text = idx.read_text(encoding="utf-8", errors="ignore")
    title = ""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
    if m:
        title = _strip_tags(m.group(1))
    if not title:
        m = re.search(r"<title>(.*?)</title>", text, re.S)
        title = _strip_tags(m.group(1)) if m else idx.parent.name
    desc = ""
    m = re.search(r'<meta name="description" content="([^"]*)"', text)
    if m:
        desc = html.unescape(m.group(1)).strip()
    date = (0, 0, 0)
    category = ""
    m = POST_META_RE.search(text)
    if m:
        date = _parse_date(m.group(1))
        category = (m.group(2) or "").strip()
    if date == (0, 0, 0):
        ts = datetime.fromtimestamp(idx.stat().st_mtime)
        date = (ts.year, ts.month, ts.day)
    return {"slug": idx.parent.name, "title": title, "desc": desc,
            "date": date, "category": category}


def _card_html(a: dict, indent: str = "      ") -> str:
    meta = _date_str(a["date"])
    if a.get("category"):
        meta = f"{meta} · {a['category']}" if meta else a["category"]
    return (
        f'{indent}<a class="blog-item" href="/blog/{a["slug"]}/">\n'
        f'{indent}  <div class="tile">\n'
        f'{indent}    <p class="post-meta t-mono">{meta}</p>\n'
        f'{indent}    <h3>{a["title"]}</h3>\n'
        f'{indent}    <p>{a["desc"]}</p>\n'
        f'{indent}  </div>\n'
        f'{indent}</a>')


def sync(site_dir: Path, dry: bool = False) -> int:
    index = site_dir / "blog" / "index.html"
    if not index.exists():
        print(f"[ERROR] 找不到目录页: {index}（补齐模式不改写缺失的页面，请在仓库里恢复它）")
        return 2
    raw = index.read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"      # 保持原文件行尾，避免整页 diff
    page = raw.decode("utf-8").replace("\r\n", "\n")
    m = CARD_BLOCK_RE.search(page)
    if not m:
        print("[ERROR] 认不出卡片容器（<main class=\"stage\"><div …>…</div></main>）— "
              "页面结构变了，为避免写坏页面，本次不写入")
        return 2
    head, cards_region, tail = m.group(1), m.group(2), m.group(3)

    existing = re.findall(CARD_RE, cards_region)
    existing_set = set(existing)
    # 已有卡片: 原样保留（含缩进）; 日期取自卡片自己的 post-meta（解析不到排最后）
    entries: list[tuple[tuple[int, int, int], str]] = []
    indent = "      "
    for block in re.finditer(r'<a class="blog-item" href="/blog/([^/"]+)/">.*?</a>', cards_region, re.S):
        pre = cards_region[:block.start()]
        indent = re.search(r"[ \t]*$", pre).group(0) or indent
        dm = re.search(r'<p class="post-meta[^>]*>\s*([A-Z][a-z]+ \d{1,2}, \d{4})', block.group(0))
        entries.append((_parse_date(dm.group(1)) if dm else (0, 0, 0),
                        indent + block.group(0).strip("\n")))

    blog = site_dir / "blog"
    new_articles = []
    for d in sorted(blog.iterdir()):
        if not d.is_dir():
            continue
        idx = d / "index.html"
        if not idx.exists() or d.name in existing_set:
            continue
        new_articles.append(_parse_article(idx))

    print(f"目录页: {index}")
    print(f"已有卡片 {len(existing)} 个; 候选文章 {len(list(blog.glob('*/index.html')))} 篇; "
          f"缺失 {len(new_articles)} 篇")
    for a in new_articles:
        print(f"  + {_date_str(a['date']) or '(无日期)'} · {a.get('category') or '(无分类)'} — {a['slug']}")
    if not new_articles:
        print("无缺失 → 不写文件（幂等）")
        return 0
    if dry:
        print("[dry] 未写入")
        return len(new_articles)

    for a in new_articles:
        entries.append((a["date"], _card_html(a, indent)))
    # 稳定排序: 日期倒序；同日期保持"已有在前、新增在后"
    entries.sort(key=lambda e: (e[0][0], e[0][1], e[0][2]), reverse=True)
    rebuilt = head + "\n\n" + "\n\n".join(e[1] for e in entries) + "\n\n" + tail.lstrip("\n")
    updated = page[:m.start()] + rebuilt + page[m.end():]

    # 落盘前自检: 结构关键点必须还在, 且卡片数 = 原有 + 新增
    for probe in ("</main>", "</html>", 'class="site-hdr"', '/js/i18n-blog.js'):
        if probe not in updated:
            print(f"[ERROR] 自检失败: 结果里缺少 {probe} — 不写入")
            return 2
    if len(re.findall(CARD_RE, updated)) != len(existing) + len(new_articles):
        print("[ERROR] 自检失败: 卡片数与预期不符 — 不写入")
        return 2

    out = updated if nl == "\n" else updated.replace("\n", "\r\n")
    with open(index, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    print(f"已补齐 {len(new_articles)} 篇 → {index}")
    return len(new_articles)

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", default=str(Path(__file__).resolve().parent.parent / "site"))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    return sync(Path(a.site_dir), a.dry)


if __name__ == "__main__":
    sys.exit(main())
