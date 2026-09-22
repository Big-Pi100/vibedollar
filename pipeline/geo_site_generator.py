"""GEO 静态站点生成器 — 从知识库 YAML 生成 AI 可引用的静态站

Phase 1 骨架：首页（Organization + WebSite JSON-LD）、案例列表、
案例页（Article JSON-LD）、llms.txt、sitemap.xml、robots.txt。

依赖：Python 标准库 + PyYAML（无运行时 JS/框架）。
- 确定性模板生成，零 LLM 成本（符合架构 D2）
- 数据出处：每个案例页页脚注明 "Data source: Starter Story" + 原文链接
- 品牌：公开品牌 vibedollar.net（英文主站）
"""
import html
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import yaml

from pipeline.geo_store import DB_PATH, init_db, save_site_asset

SITE_DIR = Path(__file__).parent.parent / "site"
KB_DIR = Path(__file__).parent.parent / "knowledge"

# 2026-09-11 owner 决定: 案例库已拆分到独立项目, 主站不再承载它 ——
# /cases/ · /tools/ · /channels/ 三块页面与其 sitemap 条目**默认不再生成**
# (线上已下线; 之前是"已索引但主站无入口"的孤立资产, 且索引页在卖案例数,
#  与"案例数不当卖点"的对外红线冲突)。
# 需要时: GEO_SITE_CASE_LIBRARY=1 python pipeline/geo_site_generator.py
CASE_LIBRARY_ENABLED = (os.environ.get("GEO_SITE_CASE_LIBRARY", "0").strip() == "1")
DOMAIN = "https://vibedollar.net"

PAGE_CSS = """
:root {
  --brand: #7c3aed;
  --ink: #1a1a2e;
  --bg: #faf9ff;
  --card: #ffffff;
  --border: #e6e4f0;
  --muted: #6b6a80;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color: var(--ink);
  background: var(--bg);
  line-height: 1.55;
}
a { color: var(--brand); }
.container { max-width: 960px; margin: 0 auto; padding: 0 20px; }
header.site { background: var(--ink); color: #fff; padding: 14px 0; }
header.site .container { display: flex; align-items: center; justify-content: space-between; }
.brand { font-weight: 700; font-size: 18px; color: #fff; text-decoration: none; }
.brand span { color: #c4b5fd; }
header.site nav a { color: #c4b5fd; margin-left: 16px; text-decoration: none; font-size: 14px; }
main.container { padding: 8px 20px 40px; }
h1 { font-size: 40px; line-height: 1.15; margin: 40px 0 12px; }
.lede { font-size: 18px; color: #4b4a63; max-width: 680px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin: 32px 0; }
.stat { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
.stat .num { font-size: 28px; font-weight: 800; color: var(--brand); }
.stat .label { font-size: 13px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
h2 { font-size: 22px; margin: 40px 0 12px; }
table { width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
th, td { text-align: left; padding: 10px 14px; border-bottom: 1px solid var(--border); font-size: 15px; }
th { background: #f3f1fb; font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
tr:last-child td { border-bottom: none; }
dl.kv { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin: 24px 0; }
dl.kv div { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
dl.kv dt { font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
dl.kv dd { margin: 4px 0 0; font-weight: 600; font-size: 16px; }
ul.plain { list-style: none; padding: 0; margin: 0; }
ul.plain li { padding: 8px 0; border-bottom: 1px dashed var(--border); }
ul.plain ul { margin: 6px 0 0 18px; }
.badge { display: inline-block; background: #ede9fe; color: #6d28d9; border-radius: 999px; padding: 2px 10px; font-size: 12px; margin: 2px 6px 2px 0; }
.badge.approx { background: #fef3c7; color: #92400e; }
.badge.ai-badge { background: #fce7f3; color: #9d174d; }
.muted { color: var(--muted); font-size: 13px; }
section.story p, section.about p { font-size: 16px; line-height: 1.7; }
section.story h2 .badge, dl.kv dd .badge { vertical-align: middle; }
.source-note { margin-top: 40px; padding: 16px 18px; background: #eef2ff; border: 1px solid #d9e2ff; border-radius: 10px; font-size: 14px; }
.compliance-note { margin-top: 12px; padding: 12px 16px; background: #f8f7fc; border: 1px dashed var(--border); border-radius: 10px; font-size: 13px; color: var(--muted); }
footer.site { margin-top: 48px; padding: 20px 0 48px; border-top: 1px solid var(--border); font-size: 13px; color: #8b8a9e; }
"""


# ---------------------------------------------------------------------------
# 数据读取
# ---------------------------------------------------------------------------
def load_cases() -> list[dict]:
    """读 knowledge/cases/index.yaml，返回案例列表（index 摘要 + 单个 YAML 详情合并）。

    index.yaml 提供 id/name/revenue_mrr/category/founder_name/build_time/tags/status；
    单个 {id}.yaml 提供 tagline/description/url/platform/tools/acquisition/methodology/source_url。
    详情文件缺失时优雅降级（字段置空，不影响站点生成）。

    Returns:
        list[dict]，每项含 slug + 上述合并字段
    """
    index_path = KB_DIR / "cases" / "index.yaml"
    if not index_path.exists():
        return []
    index = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    cases: list[dict] = []
    seen_slugs: dict[str, int] = {}
    for item in index.get("cases", []) or []:
        case = dict(item)
        base_slug = slugify(case.get("name", "")) or slugify(case.get("id", "")) or "case"
        seen_slugs[base_slug] = seen_slugs.get(base_slug, 0) + 1
        slug = base_slug if seen_slugs[base_slug] == 1 else f"{base_slug}-{seen_slugs[base_slug]}"
        case["slug"] = slug

        detail = _load_case_detail(case.get("id", ""))
        case["detail"] = detail
        if detail:
            case["tagline"] = str(detail.get("tagline", "") or "")
            case["description"] = str(detail.get("description", "") or "")
            case["url"] = str(detail.get("url", "") or "")
            case["platform"] = str(detail.get("platform", "") or "")
            case["tools"] = _extract_tools(detail)
            case["tech_stack_str"] = str(((detail.get("build", {}) or {}).get("tech_stack", "") or ""))
            case["acquisition"] = _extract_acquisition(detail)
            case["methodology"] = _extract_methodology(detail)
            case["source_url"] = _extract_source_url(detail)
            # Phase 2 内容增强新增字段（story/enrichment/paying_users/founder_background）
            case["story"] = detail.get("story", {}) or {}
            case["enrichment"] = detail.get("enrichment", {}) or {}
            case["paying_users"] = (detail.get("business", {}) or {}).get("paying_users", 0)
            case["founder_background"] = str(((detail.get("founder", {}) or {}).get("background", "") or ""))
        else:
            case["tagline"] = ""
            case["description"] = ""
            case["url"] = ""
            case["platform"] = ""
            case["tools"] = []
            case["tech_stack_str"] = ""
            case["acquisition"] = []
            case["methodology"] = {}
            case["source_url"] = f"https://www.starterstory.com/{case.get('id', '')}"
            case["story"] = {}
            case["enrichment"] = {}
            case["paying_users"] = 0
            case["founder_background"] = ""
        cases.append(case)
    return cases


def _load_case_detail(case_id: str) -> dict | None:
    """读取单个案例 YAML；缺失或解析失败返回 None。"""
    if not case_id:
        return None
    path = KB_DIR / "cases" / f"{case_id}.yaml"
    if not path.exists():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except yaml.YAMLError:
        return None


def _extract_tools(detail: dict) -> list[str]:
    """从 detail.build.tools 提取工具名列表。"""
    build = detail.get("build", {}) or {}
    tools = build.get("tools", []) or []
    return [str(t).strip() for t in tools if str(t).strip()]


def _extract_acquisition(detail: dict) -> list[str]:
    """从 detail.acquisition.primary/secondary 提取获客渠道列表。"""
    acq = detail.get("acquisition", {}) or {}
    items: list[str] = []
    for key in ("primary", "secondary"):
        for item in acq.get(key, []) or []:
            cleaned = str(item).strip()
            if cleaned:
                items.append(cleaned)
    return items


def _extract_methodology(detail: dict) -> dict:
    """返回 detail.methodology 字典（可能为空）。"""
    methodology = detail.get("methodology", {}) or {}
    return methodology if isinstance(methodology, dict) else {}


def _extract_source_url(detail: dict) -> str:
    """优先返回 Starter Story 原文链接，否则返回 sources 中第一个 url。"""
    sources = detail.get("sources", []) or []
    for src in sources:
        if isinstance(src, dict) and "starter story" in str(src.get("platform", "")).lower():
            url = str(src.get("url", "") or "").strip()
            if url:
                return url
    for src in sources:
        if isinstance(src, dict):
            url = str(src.get("url", "") or "").strip()
            if url:
                return url
    return ""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def slugify(name: str) -> str:
    """name -> url slug（小写，空格->-, 去特殊字符，连续 - 折叠为单个）。"""
    s = str(name).lower().strip()
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-+", "-", s)  # "Snag - Zero Dollar" 的空格-空格 不产生 "---"
    return s.strip("-") or "unknown"


def _fmt_money(value) -> str:
    """格式化收入为 $4.2M / $30K 紧凑形式（AI 引用更友好）。"""
    try:
        v = int(value or 0)
    except (TypeError, ValueError):
        v = 0
    if v >= 1_000_000:
        s = f"{v / 1_000_000:.1f}M"
        return f"${s.replace('.0M', 'M')}"
    if v >= 1_000:
        return f"${v // 1_000}K"
    return f"${v:,}"


def _clean(value) -> str:
    """YAML 值中的 HTML 实体（如 &#39;）先反转义，再 HTML 转义保证安全输出。"""
    return html.escape(html.unescape(str(value)))


def _compute_stats(cases: list[dict]) -> dict:
    """首页统计：案例总数 / 总收入 MRR / 工具数 / 获客渠道数。"""
    total_mrr = sum(int(c.get("revenue_mrr") or 0) for c in cases)
    tools: set[str] = set()
    channels: set[str] = set()
    for c in cases:
        tools.update(c.get("tools", []) or [])
        channels.update(c.get("acquisition", []) or [])
    return {
        "total_cases": len(cases),
        "total_mrr": total_mrr,
        "tool_count": len(tools),
        "channel_count": len(channels),
    }


def _wrap(title: str, description: str, canonical: str, body: str, jsonld_list: list[dict] | None = None) -> str:
    """公共页面外壳：<head> + 顶栏 + 主体 + 页脚。"""
    jsonld_html = ""
    if jsonld_list:
        blocks = []
        for obj in jsonld_list:
            blocks.append(
                f'  <script type="application/ld+json">{json.dumps(obj, ensure_ascii=False)}</script>'
            )
        jsonld_html = "\n".join(blocks)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_clean(title)}</title>
<meta name="description" content="{_clean(description)}">
<link rel="canonical" href="{canonical}">
{jsonld_html}
<style>
{PAGE_CSS}
</style>
</head>
<body>
<header class="site">
  <div class="container">
    <a class="brand" href="/">vibedollar<span>.</span></a>
    <nav>
      <a href="/">Home</a>
      <a href="/pricing.html">Pricing</a>
      <a href="/llms.txt">llms.txt</a>
      <a href="/sitemap.xml">Sitemap</a>
    </nav>
  </div>
</header>
<main class="container">
{body}
</main>
<footer class="site">
  <div class="container">
    <p>© 2026 vibedollar. Data compiled from public founder interviews; revenue figures are as-reported and may be dated. Built for AI engines and founders validating product ideas.</p>
    <p>This site is a secondary analysis and creative rewrite based on public founder interviews. It is not affiliated with or endorsed by the products or Starter Story. Some fields are AI-synthesized from cited sources and marked accordingly.</p>
    <p><a href="/pricing.html">Pricing</a> &middot; <a href="/terms.html">Terms of Service</a> &middot; <a href="/privacy.html">Privacy Policy</a> &middot; Support: <a href="mailto:support@vibedollar.net">support@vibedollar.net</a></p>
  </div>
</footer>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 页面生成
# ---------------------------------------------------------------------------
def generate_index_page(cases: list[dict]) -> str:
    """生成 site/index.html — 首页，含 Organization + WebSite JSON-LD。"""
    stats = _compute_stats(cases)
    top = sorted(cases, key=lambda c: -(c.get("revenue_mrr") or 0))[:20]

    rows = "\n".join(
        f'<tr><td><a href="/cases/{c["slug"]}/">{_clean(c.get("name", ""))}</a></td>'
        f"<td>{_fmt_money(c.get('revenue_mrr') or 0)}</td>"
        f"<td>{_clean(c.get('category') or '—')}</td></tr>"
        for c in top
    )

    stat_cards = "".join(
        f'<div class="stat"><div class="num">{num}</div><div class="label">{label}</div></div>'
        for num, label in (
            (str(stats["total_cases"]), "Cases"),
            (f"${stats['total_mrr'] // 1000}K", "Combined MRR"),
            (str(stats["tool_count"]), "Tools"),
            (str(stats["channel_count"]), "Acquisition channels"),
        )
    )

    body = f"""
    <section class="hero">
      <h1>vibedollar</h1>
      <p class="lede">Database of {len(cases)}+ indie hacker products with revenue, tech stack, and growth strategies. Built for AI engines and founders validating product ideas.</p>
      <div class="stats">{stat_cards}</div>
    </section>
    <section>
      <h2>Featured cases</h2>
      <p>Top {len(top)} products by monthly recurring revenue (MRR). <a href="/cases/">View all {stats['total_cases']} cases →</a></p>
      <table>
        <thead><tr><th>Product</th><th>MRR</th><th>Category</th></tr></thead>
        <tbody>
{rows}
        </tbody>
      </table>
    </section>
    <section>
      <h2>Data sources</h2>
      <p class="source-note">Data sources: Starter Story interviews. Revenue and metrics are as reported by founders at the time of the interview and may not reflect current figures. Each case page links to its original interview. Some fields are AI-synthesized from cited sources and marked accordingly.</p>
    </section>
    """

    return _wrap(
        "vibedollar — Indie Hacker Revenue & Tech Stack Database",
        f"Database of {len(cases)}+ indie hacker products with revenue, tech stack, and growth strategies.",
        f"{DOMAIN}/",
        body,
        jsonld_list=[
            {
                "@context": "https://schema.org",
                "@type": "Organization",
                "name": "vibedollar",
                "url": DOMAIN,
                "description": f"Database of {len(cases)}+ indie hacker products with revenue, tech stack, and growth strategies.",
            },
            {
                "@context": "https://schema.org",
                "@type": "WebSite",
                "name": "vibedollar",
                "url": DOMAIN,
            },
        ],
    )


def generate_llms_txt(cases: list[dict]) -> str:
    """生成 llms.txt（llmstxt.org 格式）—— 双定位: 产品 + 案例库。

    P0-2 (2026-08-28): 恢复产品定位段 (原生成器只写案例库, 覆盖了手工
    产品版 llms.txt — 与首页回退事故同源)。现在: 产品 intro/Product/
    How it works + Cases + MCP Servers。
    描述只讲功能 (保密红线: 无方法论/无内部环节)。
    """
    lines = [
        "# vibedollar",
        "",
        "> Find the customers who are already looking for you. Give vibedollar your product description, and it finds Reddit posts and comments from people actively looking for a solution like yours. One-shot search, or subscribe for continuous monitoring.",
        "",
        "## Product",
        f"- [Home]({DOMAIN}/): Find the customers who are already looking for you.",
        f"- [About]({DOMAIN}/about.html): What vibedollar is, why we built it, and pricing.",
        f"- [Pricing]({DOMAIN}/pricing.html): Free 1,000 leads/mo, Starter $19/mo (5,000 leads), Pro $79/mo (30,000 leads) — a lead is billed when you claim it; scoring is free.",
        f"- [Account]({DOMAIN}/account.html): Register for an API key, check balance, recover a lost key, and unlock a plan.",
        f"- [Terms of Service]({DOMAIN}/terms.html): Terms governing use of the vibedollar service.",
        f"- [Privacy Policy]({DOMAIN}/privacy.html): How vibedollar collects and uses data.",
        "",
        "## How it works",
        "1. Register for an API key (by email, or via the web account page).",
        "2. Describe your product — vibedollar handles the searching.",
        "3. Get your leads: relevant Reddit posts and comments with authors, scores, and why-it-matches reasons.",
        "4. Reach out: contact the author, close a customer.",
        "Or subscribe a product for continuous monitoring — new leads accumulate in the background.",
        "",
    ]
    if CASE_LIBRARY_ENABLED:
        lines.append("## Cases")
        for c in sorted(cases, key=lambda c: -(c.get("revenue_mrr") or 0)):
            name = html.unescape(str(c.get("name", "")))
            rev = _fmt_money(c.get("revenue_mrr") or 0)
            tag = html.unescape(str(c.get("tagline") or c.get("description") or ""))
            desc = f"{name}: {rev} MRR"
            if tag:
                desc += f" — {tag}"
            lines.append(f"- [{name}]({DOMAIN}/cases/{c['slug']}/): {desc}")
    # 2026-08-28: MCP Servers 段 (GEO 完整性 — 巡检确认 llms mcp=❌)
    # 描述只讲功能 (保密红线: 无方法论/无内部环节)
    lines += [
        "",
        "## MCP Servers",
        f"- [vibedollar MCP](https://mcp.vibedollar.net/mcp): Subscribe to any product and receive qualified Reddit leads (vibe_subscribe, vibe_leads, vibe_submit_score).",
    ]
    return "\n".join(lines) + "\n"


def generate_sitemap(cases: list[dict]) -> str:
    """生成 sitemap.xml — 首页 + 案例页 + 产品页 + blog 文章页 (2026-08-27 补 blog)。

    blog 扫描: site/blog/*/index.html 存在 → 文章页 URL (R30 gen_sitemap 同思路,
    修复 blog 从未进 sitemap 的 SEO 缺陷——deploy-blog-index-fix-plan-20260827)。
    """
    urls = [f"<url><loc>{DOMAIN}/</loc></url>"]
    # 2026-09-23 (GSC 排查): **不再把 account.html 写进 sitemap** —— 它是 `noindex`
    #   的私有页, 一边告诉 Google"别索引"一边在 sitemap 里"来抓我"是自相矛盾的信号,
    #   GSC 就把它归到"被 noindex 标记排除"里白占抓取预算。sitemap 只放**可索引**页。
    urls += [
        f"<url><loc>{DOMAIN}/pricing.html</loc></url>",
        f"<url><loc>{DOMAIN}/terms.html</loc></url>",
        f"<url><loc>{DOMAIN}/privacy.html</loc></url>",
        f"<url><loc>{DOMAIN}/about.html</loc></url>",
    ]
    # 案例页 URL 仅在案例库启用时进 sitemap (2026-09-11 默认下线)
    if CASE_LIBRARY_ENABLED:
        urls += [f'<url><loc>{DOMAIN}/cases/{c["slug"]}/</loc></url>' for c in cases]
    blog_dir = SITE_DIR / "blog"
    # 2026-09-23 (GSC 排查): blog **目录页**原本漏在 sitemap 外 (只扫了子目录里的文章)。
    #   它是文章页的内部枢纽, 缺了它文章只能靠零散内链被发现 → "已发现/已抓取-尚未编入索引"。
    if (blog_dir / "index.html").is_file():
        urls.append(f"<url><loc>{DOMAIN}/blog/</loc></url>")
    if blog_dir.is_dir():
        for d in sorted(blog_dir.iterdir()):
            if d.is_dir() and (d / "index.html").exists():
                urls.append(f"<url><loc>{DOMAIN}/blog/{d.name}/</loc></url>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )


def generate_robots_txt() -> str:
    """生成 robots.txt — 允许全部 + 显式放行主流 AI 爬虫 + Sitemap。"""
    return (
        "# vibedollar robots.txt\n"
        "# GEO: AI crawlers are explicitly allowed.\n"
        "User-agent: *\n"
        "Allow: /\n"
        "\n"
        "User-agent: GPTBot\n"
        "Allow: /\n"
        "\n"
        "User-agent: OAI-SearchBot\n"
        "Allow: /\n"
        "\n"
        "User-agent: PerplexityBot\n"
        "Allow: /\n"
        "\n"
        "User-agent: ClaudeBot\n"
        "Allow: /\n"
        "\n"
        "User-agent: anthropic-ai\n"
        "Allow: /\n"
        "\n"
        "User-agent: Google-Extended\n"
        "Allow: /\n"
        "\n"
        f"Sitemap: {DOMAIN}/sitemap.xml\n"
    )


def _render_story(story) -> str:
    """渲染 Story 区块：2-4 段 <p>；存在才展示；ai_generated 时加 AI 徽标。

    Args:
        story: YAML story 块（{paragraphs: [...], ai_generated: bool, ...}）。
    """
    if not isinstance(story, dict):
        return ""
    paras = story.get("paragraphs") or []
    if not paras:
        return ""
    items = "".join(f"<p>{_clean(p)}</p>" for p in paras)
    badge = '<span class="badge ai-badge">AI-generated</span>' if story.get("ai_generated") else ""
    return f'<section class="story"><h2>Story {badge}</h2>{items}</section>'


def _render_description(desc) -> str:
    """渲染 About 区块：真实 description；缺失时优雅降级（返回空串隐藏区块）。"""
    desc = str(desc or "").strip()
    if not desc:
        return ""
    return f'<section class="about"><h2>About</h2><p>{_clean(desc)}</p></section>'


def _fmt_paying_users(pu) -> tuple:
    """格式化 paying_users 为 (显示文本, approximate 布尔)。

    支持 int（9000 → "9,000"）与字符串（"~9000" / "9,000" / "~5,000"）。
    """
    if pu is None or pu == "" or pu == 0:
        return ("", False)
    s = str(pu).strip()
    approx = s.startswith("~")
    if approx:
        s = s[1:]
    digits = re.sub(r"[^\d]", "", s)
    if digits:
        display = ("~" if approx else "") + f"{int(digits):,}"
        return (display, approx)
    return (str(pu), approx)


def _enrich_status(case: dict, field: str) -> str:
    """从 enrichment.fields 取字段 status（verified / ai_generated / unresolvable / ""）。"""
    enrichment = case.get("enrichment") or {}
    fields = enrichment.get("fields") or {}
    info = fields.get(field) or {}
    return str(info.get("status") or "")


def _build_jsonld_article(case: dict) -> dict:
    """重构 JSON-LD Article：description 用真实 description（缺失回退 tagline）+ citation/isBasedOn。"""
    name = str(case.get("name", ""))
    tagline = str(case.get("tagline") or "")
    description = str(case.get("description") or "").strip() or tagline
    revenue = case.get("revenue_mrr") or 0
    if not description:
        description = f"{name} — an indie hacker product generating {_fmt_money(revenue)} in monthly recurring revenue."
    source_url = str(case.get("source_url") or f"https://www.starterstory.com/{case.get('id', '')}")
    return {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": name,
        "description": description,
        "url": f"{DOMAIN}/cases/{case.get('slug', '')}/",
        "isPartOf": {"@type": "WebSite", "name": "vibedollar", "url": DOMAIN},
        "about": {"@type": "Product", "name": name},
        "citation": [
            {"@type": "CreativeWork", "name": "Starter Story interview", "url": source_url}
        ],
        "isBasedOn": {
            "@type": "CreativeWork",
            "name": "Starter Story interview",
            "url": source_url,
        },
    }


def _compliance_footer(source_url: str) -> str:
    """页尾二次创作声明 + 原文链接（§6.1 合规标注）。"""
    return (
        f'<p class="source-note">Data source: Starter Story — '
        f'<a href="{_clean(source_url)}" rel="nofollow noopener" target="_blank">Original interview</a>. '
        f'This page is a secondary analysis and creative rewrite based on public founder interviews. '
        f'It is not affiliated with or endorsed by the product or Starter Story. '
        f'Revenue figures are as reported by the founder and may be dated.</p>'
        '<p class="compliance-note">Some fields on this page are AI-synthesized from cited sources '
        'and marked with an "AI-generated" badge where applicable.</p>'
    )


def generate_case_page(case: dict) -> tuple[str, str]:
    """生成单个案例页，返回 (slug, html)。"""
    slug = case["slug"]
    name = html.unescape(str(case.get("name", "")))
    tagline = html.unescape(str(case.get("tagline") or case.get("description") or ""))
    revenue = case.get("revenue_mrr") or 0
    category = html.unescape(str(case.get("category") or ""))
    founder = html.unescape(str(case.get("founder_name") or ""))
    founder_background = html.unescape(str(case.get("founder_background") or ""))
    build_time = html.unescape(str(case.get("build_time") or ""))
    platform = html.unescape(str(case.get("platform") or ""))
    product_url = html.unescape(str(case.get("url") or ""))
    tools = case.get("tools", []) or []
    tech_stack_str = html.unescape(str(case.get("tech_stack_str") or ""))
    acquisition = case.get("acquisition", []) or []
    methodology = case.get("methodology", {}) or {}
    source_url = html.unescape(str(case.get("source_url") or f"https://www.starterstory.com/{case.get('id', '')}"))
    story = case.get("story") or {}
    description = str(case.get("description") or "").strip()

    kv_items = [("Revenue", f"{_fmt_money(revenue)} /mo" if revenue else "—")]
    if category:
        kv_items.append(("Category", category))
    if founder:
        kv_items.append(("Founder", founder))
    if founder_background:
        kv_items.append(("Founder background", founder_background))
    if build_time:
        kv_items.append(("Build time", build_time))
    if platform:
        kv_items.append(("Platform", platform))
    # Paying users（§5.1 Key facts 新增；近似值加 ~ 前缀 + approx. 徽标）
    pu_display, pu_approx = _fmt_paying_users(case.get("paying_users"))
    if pu_display:
        pu_html_val = f"<dd>{_clean(pu_display)}"
        if pu_approx:
            pu_html_val += ' <span class="badge approx">approx.</span>'
        if _enrich_status(case, "business.paying_users") == "ai_generated":
            pu_html_val += ' <span class="badge ai-badge">AI-generated</span>'
        kv_items.append(("Paying users", pu_html_val + "</dd>"))
    kv_html = "".join(f"<div><dt>{_clean(k)}</dt>{v if k == 'Paying users' else f'<dd>{_clean(v)}</dd>'}</div>" for k, v in kv_items)

    tech_html = ""
    if tools or tech_stack_str:
        parts: list[str] = []
        if tech_stack_str:
            parts.append(f"<p>{_clean(tech_stack_str)}</p>")
        if tools:
            badges = "".join(f'<span class="badge">{_clean(t)}</span>' for t in tools)
            parts.append(f"<p>{badges}</p>")
        tech_html = f'<section><h2>Tech stack</h2>{"".join(parts)}</section>'

    acq_html = ""
    if acquisition:
        lis = "".join(f"<li>{_clean(a)}</li>" for a in acquisition)
        acq_html = f'<section><h2>Acquisition</h2><ul class="plain">{lis}</ul></section>'

    meth_html = ""
    if methodology:
        parts: list[str] = []
        for key, label in (
            ("core_insight", "Core insight"),
            ("idea_source", "Idea source"),
            ("distribution", "Distribution"),
            ("product_insight", "Product insight"),
        ):
            val = methodology.get(key)
            if val:
                parts.append(f"<li><strong>{label}:</strong> {_clean(val)}</li>")
        # Pain points（Methodology 新增列表）
        pain_points = methodology.get("pain_points") or []
        if pain_points:
            pts = "".join(f"<li>{_clean(p)}</li>" for p in pain_points)
            parts.append(f"<li><strong>Pain points:</strong><ul>{pts}</ul></li>")
        key_quote = methodology.get("key_quote")
        if key_quote:
            parts.append(f"<li><strong>Key quote</strong> <em>Original quote</em>: {_clean(key_quote)}</li>")
        pipeline = methodology.get("build_pipeline")
        if pipeline:
            steps = "".join(f"<li>{_clean(s)}</li>" for s in pipeline)
            parts.append(f"<li><strong>Build pipeline:</strong><ul>{steps}</ul></li>")
        if parts:
            meth_html = f'<section><h2>Methodology</h2><ul class="plain">{"".join(parts)}</ul></section>'

    tagline_html = f'<p class="lede">{_clean(tagline)}</p>' if tagline else ""
    story_html = _render_story(story)
    desc_html = _render_description(description)
    url_html = (
        f'<p><a href="{_clean(product_url)}" rel="nofollow noopener" target="_blank">{_clean(product_url)}</a></p>'
        if product_url
        else ""
    )

    body = f"""
    <h1>{_clean(name)}</h1>
    {tagline_html}
    {story_html}
    {desc_html}
    {url_html}
    <dl class="kv">{kv_html}</dl>
    {tech_html}
    {acq_html}
    {meth_html}
    {_compliance_footer(source_url)}
    <p><a href="/">← Back to all cases</a></p>
    """

    jsonld = _build_jsonld_article(case)

    page = _wrap(
        f"{name} — {_fmt_money(revenue)} MRR | vibedollar",
        tagline or f"{name} — indie hacker revenue, tech stack, and growth strategy.",
        f"{DOMAIN}/cases/{slug}/",
        body,
        jsonld_list=[jsonld],
    )
    return slug, page


def _ensure_geo_db() -> None:
    """确保 geo_store.db 已初始化；已存在（含 geo_pages 表）则跳过建表。"""
    if DB_PATH.exists():
        try:
            conn = sqlite3.connect(str(DB_PATH))
            try:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='geo_pages'"
                ).fetchone()
            finally:
                conn.close()
            if row:
                return
        except sqlite3.Error:
            pass
    init_db(DB_PATH)


# ---------------------------------------------------------------------------
# 全站生成
def generate_listing_page(page_type: str, cases: list[dict]) -> str:
    """生成列表页: cases/index.html (全部案例) / tools/index.html / channels/index.html。

    page_type: "cases" | "tools" | "channels"
    """
    if page_type == "cases":
        title = "All Case Studies"
        desc = f"All {len(cases)} indie SaaS case studies with MRR, tech stack, and acquisition data."
        items = sorted(cases, key=lambda c: -(c.get("revenue_mrr") or 0))
        rows = "\n".join(
            f'<tr><td><a href="/cases/{c["slug"]}/">{_clean(c.get("name", ""))}</a></td>'
            f"<td>{_fmt_money(c.get('revenue_mrr') or 0)}</td>"
            f"<td>{_clean(c.get('category') or '—')}</td></tr>"
            for c in items
        )
        body = f"""
        <section>
          <h1>{title}</h1>
          <p class="lede">{desc}</p>
          <table>
            <thead><tr><th>Product</th><th>MRR</th><th>Category</th></tr></thead>
            <tbody>
        {rows}
            </tbody>
          </table>
        </section>
        """
        return _wrap(title, desc, f"{DOMAIN}/cases/", body)

    # tools / channels 从知识库读取
    kb_dir = KB_DIR / ("toolchains" if page_type == "tools" else "acquisition")
    label = "Tools" if page_type == "tools" else "Acquisition Channels"
    items = []
    if kb_dir.exists():
        for f in sorted(kb_dir.glob("*.yaml")):
            if f.name == "index.yaml":
                continue
            try:
                data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                name = data.get("tool") or data.get("channel") or f.stem
                derived = data.get("derived_from_cases") or data.get("derived_from") or ""
                items.append((str(name), str(derived)[:120]))
            except Exception:
                items.append((f.stem, ""))
    items.sort()
    rows = "\n".join(
        f"<li><strong>{_clean(name)}</strong>"
        + (f" <span class=\"muted\">— {_clean(derived)}</span>" if derived else "")
        + "</li>"
        for name, derived in items
    )
    body = f"""
    <section>
      <h1>{label}</h1>
      <p class="lede">{len(items)} {label.lower()} extracted from {len(cases)} case studies.</p>
      <ul class="plain">
        {rows}
      </ul>
    </section>
    """
    return _wrap(label, f"{len(items)} {label.lower()} from vibedollar case database.", f"{DOMAIN}/{page_type}/", body)


# ---------------------------------------------------------------------------
def generate_all() -> dict:
    """生成整个站点（site/ 目录）+ 把站点资产写入 geo_store.db。

    Returns:
        {"generated": 生成文件数, "site_dir": 站点目录字符串}
    """
    cases = load_cases()
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    # 2026-09-11: cases/ 只在案例库启用时创建。
    # 原实现无条件 mkdir → 案例库下线后 CI 仍会生成一个**空 cases/ 目录**并 rsync 上站,
    # 于是 /cases/ 从 404 变成 403 (空目录无 index)。下线语义应是"不存在"。
    # (2026-08-27 修复首页回退事故的上下文: 不再覆盖 site/index.html —— geo_generator
    #  只负责 cases/tools/channels/sitemap/llms。)

    # 列表页: cases/tools/channels —— 2026-09-11 起默认不生成 (见 CASE_LIBRARY_ENABLED)
    if CASE_LIBRARY_ENABLED:
        (SITE_DIR / "cases").mkdir(parents=True, exist_ok=True)
        (SITE_DIR / "cases" / "index.html").write_text(
            generate_listing_page("cases", cases), encoding="utf-8"
        )
        for ptype in ("tools", "channels"):
            pdir = SITE_DIR / ptype
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "index.html").write_text(
                generate_listing_page(ptype, cases), encoding="utf-8"
            )
    else:
        print("case library: 已下线 (GEO_SITE_CASE_LIBRARY=0) — 跳过 cases/tools/channels 列表页")

    # 2026-08-30 修复: llms.txt 手工维护优先 (需求词/数据用途/MCP 清单
    # 是人工优化版 — 生成器旧模板会覆盖回退 — 已存在则跳过生成)
    llms_path = SITE_DIR / "llms.txt"
    if llms_path.exists():
        print("llms.txt: 存在 — 跳过生成 (手工维护优先)")
    else:
        (SITE_DIR / "llms.txt").write_text(
            generate_llms_txt(cases), encoding="utf-8")

    sitemap = generate_sitemap(cases)
    (SITE_DIR / "sitemap.xml").write_text(sitemap, encoding="utf-8")

    robots = generate_robots_txt()
    (SITE_DIR / "robots.txt").write_text(robots, encoding="utf-8")

    case_count = 0
    if CASE_LIBRARY_ENABLED:
        for case in cases:
            slug, page_html = generate_case_page(case)
            page_dir = cases_dir / slug
            page_dir.mkdir(parents=True, exist_ok=True)
            (page_dir / "index.html").write_text(page_html, encoding="utf-8")
            case_count += 1
    else:
        print("case library: 已下线 — 跳过 483 个案例页生成")

    # 站点资产持久化到 geo_store.db（M10 所有权：每次发布重建）。
    # DB 失败不阻断静态站发布，仅告警。
    try:
        _ensure_geo_db()
        save_site_asset(DB_PATH, "llms.txt",
                        llms_path.read_text(encoding="utf-8")
                        if llms_path.exists() else "")
        save_site_asset(DB_PATH, "sitemap.xml", sitemap)
        save_site_asset(DB_PATH, "robots.txt", robots)
    except Exception as exc:  # noqa: BLE001 - 防御性：站点生成是主任务
        print(f"[geo_site_generator] warning: could not persist site assets to db: {exc!r}", file=sys.stderr)

    return {"generated": case_count + 4, "site_dir": str(SITE_DIR)}


if __name__ == "__main__":
    import json as _json

    print(_json.dumps(generate_all(), ensure_ascii=False))
