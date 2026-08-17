#!/usr/bin/env python
"""render_article_vibedollar.py — vibedollar 社交案例页渲染（skeleton-vibedollar.html）
用法:
  python scripts/render-article.py --slug ai-robot-dog           # 渲染一篇
  python scripts/render-article.py                                # 渲染全部
  python scripts/render-article.py --slug ai-robot-dog --dry-run  # 预览
"""
import os, sys, json, re

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKELETON = os.path.join(BASE, "social-pipeline", "skeleton-vibedollar.html")
PUB_DIR = os.path.join(BASE, "social-pipeline", "published")

def load_skeleton():
    with open(SKELETON, encoding="utf-8") as f:
        return f.read()

def render(slug, skeleton, dry_run=False):
    json_path = os.path.join(PUB_DIR, slug, "article.json")
    if not os.path.isfile(json_path):
        return f"— {slug} (无 article.json)"

    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    html = skeleton
    replacements = {
        "{{TITLE}}": data.get("title", slug),
        "{{DESCRIPTION}}": data.get("description", ""),
        "{{KEYWORDS}}": data.get("keywords", ""),
        "{{SLUG}}": slug,
        "{{JSONLD_ARTICLE}}": json.dumps(data.get("ld_article", {}), ensure_ascii=False),
        "{{JSONLD_BREADCRUMB}}": json.dumps(data.get("ld_breadcrumb", {}), ensure_ascii=False),
        "{{CONTENT_BODY}}": data.get("body_html", ""),
        "{{CONTENT_CSS}}": data.get("content_css", ""),
        "{{DATE}}": data.get("date", ""),
        "{{TAGS_HTML}}": data.get("tags_html", ""),
    }

    for key, val in replacements.items():
        html = html.replace(key, val)

    if not data.get("ld_article"):
        html = re.sub(r'<script type="application/ld\+json">\s*\{\}\s*</script>\s*', '', html)
    if not data.get("ld_breadcrumb"):
        html = re.sub(r'<script type="application/ld\+json">\s*\{\}\s*</script>\s*', '', html)

    if dry_run:
        print(f"📄 {slug}: {len(html)} bytes, 标题: {data.get('title', '')[:40]}")
        return None

    out_path = os.path.join(PUB_DIR, slug, "index.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return f"✅ {slug} 渲染完成 ({len(html)} bytes)"

def main():
    # 解析 --slug 和 --dry-run
    slugs = []
    dry_run = False
    for arg in sys.argv[1:]:
        if arg == "--dry-run":
            dry_run = True
        elif arg.startswith("--slug="):
            slugs.append(arg.split("=", 1)[1])
        elif arg == "--slug" or arg == "-s":
            continue  # 下个参数是 slug
        else:
            slugs.append(arg)

    skeleton = load_skeleton()

    if slugs:
        results = [render(s, skeleton, dry_run) for s in slugs]
    else:
        all_slugs = sorted(d for d in os.listdir(PUB_DIR)
                          if os.path.isdir(os.path.join(PUB_DIR, d))
                          and d not in ("drafts", "images"))
        results = [render(s, skeleton, dry_run) for s in all_slugs]

    for r in results:
        if r:
            print(r)

if __name__ == "__main__":
    main()
