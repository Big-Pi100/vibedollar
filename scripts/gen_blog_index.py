"""生成 blog 目录页 — 扫描 site/blog/*/index.html 自动列文章 (2026-08-27)。

替代手写列表 (hookle/b2b 漏页教训); 部署链修复后随 site 变更触发: 扫描目录 → 提取日期/标题/描述
→ 按日期倒序生成卡片 → 保留 head/style/header/footer。

用法: python gen_blog_index.py [--site-dir /opt/vibedollar/site] [--dry]
"""
import argparse
import html
import re
from datetime import datetime
from pathlib import Path

MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June",
     "July", "August", "September", "October", "November", "December"])}


def _parse_date(s: str) -> tuple[int, int, int]:
    """解析 'August 27, 2026' → (2026, 8, 27); 失败 → (0,0,0)。"""
    m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})", s)
    if m:
        mon, day, yr = MONTHS.get(m.group(1), 0), int(m.group(2)), int(m.group(3))
        return (yr, mon, day)
    return (0, 0, 0)


def _parse_article(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="ignore")
    title = ""
    m = re.search(r"<h1>(.*?)</h1>", text, re.S)
    if m:
        title = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    if not title:
        m = re.search(r"<title>(.*?)</title>", text, re.S)
        title = html.unescape(m.group(1)).strip() if m else path.parent.name
    desc = ""
    m = re.search(r'<meta name="description" content="([^"]*)"', text)
    if m:
        desc = html.unescape(m.group(1))
    date = (0, 0, 0)
    m = re.search(r"<p style=\"color:var\(--muted\);font-size:14px\">([^<]+)</p>", text)
    if m:
        date = _parse_date(m.group(1))
    if date == (0, 0, 0):  # fallback: 文件 mtime
        ts = datetime.fromtimestamp(path.stat().st_mtime)
        date = (ts.year, ts.month, ts.day)
    return {"slug": path.parent.name, "title": title, "desc": desc, "date": date}


def gen(site_dir: str, dry: bool = False) -> int:
    sd = Path(site_dir)
    blog = sd / "blog"
    articles = []
    for d in sorted(blog.iterdir()):
        if d.name == "index.html" or not d.is_dir():
            continue
        idx = d / "index.html"
        if idx.exists():
            articles.append(_parse_article(idx))
    articles.sort(key=lambda a: a["date"], reverse=True)

    cards = []
    for a in articles:
        date_str = datetime(*a["date"]).strftime("%B %d, %Y") if a["date"] != (0, 0, 0) else ""
        desc = a["desc"]
        cards.append(
            '  <div class="card">\n'
            f'    <p style="color:var(--muted);font-size:14px">{date_str}</p>\n'
            f'    <h2><a href="/blog/{a["slug"]}/">{a["title"]}</a></h2>\n'
            f'    <p>{desc}</p>\n'
            "    <hr style=\"border:none;border-top:1px solid var(--border);margin:18px 0\">\n"
            "  </div>")

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blog — vibedollar</title>
<meta name="description" content="Guides on finding your first customers on Reddit, tool comparisons, and demand signals from real product categories.">
<link rel="canonical" href="https://vibedollar.net/blog/">
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"Blog","name":"vibedollar Blog","url":"https://vibedollar.net/blog/","publisher":{{"@type":"Organization","name":"vibedollar","url":"https://vibedollar.net"}}}}</script>
<style>
  :root {{ --brand:#7c3aed; --ink:#1a1a2e; --bg:#faf9ff; --card:#fff; --border:#e6e4f0; --muted:#6b6a80; }}
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ background:var(--bg); color:var(--ink); font:16px/1.65 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }}
  a {{ color:var(--brand); }}
  .container {{ max-width:760px; margin:0 auto; padding:40px 20px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:24px; margin-bottom:16px; }}
  h1 {{ font-size:28px; margin-bottom:20px; }}
  h2 {{ font-size:19px; margin-bottom:6px; }}
  p {{ margin:6px 0; color:var(--muted); }}
  .nav {{ display:flex; gap:18px; padding:20px; justify-content:center; }}
  .foot {{ text-align:center; padding:30px 20px; color:var(--muted); font-size:14px; }}
  header.site {{ background:#1a1a2e; color:#fff; padding:14px 0; }}
  header.site .container {{ display:flex; align-items:center; justify-content:space-between; max-width:960px; margin:0 auto; padding:0 20px; }}
  header.site .brand {{ color:#fff; font-weight:700; font-size:18px; text-decoration:none; }}
  header.site nav a {{ color:#c4b5fd; margin-left:16px; text-decoration:none; font-size:14px; }}
  @media (max-width:640px){{ header.site .container{{flex-wrap:wrap;gap:8px;}} header.site nav a{{margin-left:10px;font-size:13px;}} }}
</style>
</head>
<body>
<header class="site">
  <div class="container">
    <a class="brand" href="/">vibedollar<span>.</span></a>
    <nav>
      <a href="/">Home</a>
      <a href="/pricing.html">Pricing</a>
      <a href="/about.html">About</a>
      <a href="/blog/">Blog</a>
      <a href="/account.html">Account</a>
    </nav>
  </div>
</header>
<div class="container">
  <h1>vibedollar Blog</h1>
  <p style="margin-bottom:20px">Guides, comparisons, and real demand signals — how indie founders find their first customers on Reddit.</p>

{chr(10).join(cards)}
</div>

<div class="foot">
  <a href="/">vibedollar</a> · <a href="/pricing.html">Pricing</a> · <a href="/about.html">About</a> · <a href="/blog/">Blog</a><br>
  Find the customers who are already looking for you.
</div>
</body>
</html>
"""
    if dry:
        print(f"[dry] {len(articles)} 篇文章:")
        for a in articles:
            print(f"  {a['date']} {a['slug']}: {a['title'][:60]}")
        return len(articles)
    (sd / "blog" / "index.html").write_text(page, encoding="utf-8")
    print(f"blog/index.html 生成: {len(articles)} 篇文章")
    return len(articles)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-dir", default="/opt/vibedollar/site")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    gen(a.site_dir, a.dry)
