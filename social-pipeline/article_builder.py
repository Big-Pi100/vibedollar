# -*- coding: utf-8 -*-
"""vibedollar 单案例深解 — 知识库 YAML → article.json

用法:
  python article_builder.py --case snag        # 单篇
  python article_builder.py --all              # 全部
  python article_builder.py --list             # 列出可生成案例

只读 vibedollar 知识库（knowledge/cases/），写入本管线自己的
published/{slug}/article.json，不修改任何现有文件。
确定性模板生成，零 LLM 成本。
"""
import argparse
import html as html_mod
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent          # vibedollar 项目根
KB_DIR = ROOT / "knowledge" / "cases"
OUT_DIR = Path(__file__).resolve().parent / "published"  # social-pipeline/published
DOMAIN = "https://vibedollar.net"

# 品牌色（vibedollar 紫）
BRAND = "#7c3aed"


# ---------- 工具 ----------

def fmt_rev(v):
    """30000 -> $30K；850000 -> $850K"""
    if not v:
        return ""
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return ""
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1000:
        return f"${v // 1000}K"
    return f"${v}"


def fmt_money(s):
    """'$3.99' -> '$3.99'；None -> ''"""
    return str(s or "").strip()


def _skip_val(s):
    """'Not disclosed' / 'unknown' / 'n/a' 等视为空"""
    if not s:
        return True
    return str(s).strip().lower() in ("not disclosed", "n/a", "na", "unknown", "tbd", "none", "undisclosed")


def build_time_desc(d):
    """build.time_hours -> '5小时'；business.timeline -> '50天'（提取数字+单位）"""
    b = d.get("build") or {}
    th = b.get("time_hours")
    if th and not _skip_val(th):
        try:
            h = float(th)
            if h < 24:
                return f"{h:g}小时" if h == int(h) else f"{h:g}小时"
            return f"{h / 24:g}天"
        except (TypeError, ValueError):
            pass
    for src in ((d.get("business") or {}).get("timeline"), b.get("timeline")):
        tl = src
        if not tl or _skip_val(tl):
            continue
        m = re.search(r"(\d+)\s*(hours?|hrs?|days?|weeks?|months?)", str(tl), re.I)
        if m:
            n = int(m.group(1))
            unit = m.group(2).lower()
            if unit.startswith("hour") or unit.startswith("hr"):
                return f"{n}小时"
            if unit.startswith("day"):
                return f"{n}天"
            if unit.startswith("week"):
                return f"{n}周"
            if unit.startswith("month"):
                return f"{n}个月"
    return ""


def short_name(name):
    """'Snag - Zero Dollar Items' -> 'Snag'；'Accelevents' -> 'Accelevents'"""
    n = clean(name)
    for sep in (" - ", ": ", " | "):
        if sep in n:
            n = n.split(sep)[0]
    return n[:24]


def founder_pitch(d):
    """组装创始人反差钩子：'20岁大学生' / '前谷歌工程师'；信息缺失时只保留有值的部分"""
    f = d.get("founder") or {}
    name = clean(f.get("name") or "")
    if _skip_val(name) or "unknown" in name.lower():
        name = ""
    age = f.get("age")
    bg_raw = clean(f.get("background") or "")
    bg = bg_raw.lower()
    if _skip_val(bg_raw):
        bg = ""
    role = ""
    if bg:
        pats = [
            (r"student", "大学生"),
            (r"self-taught", "自学开发者"),
            (r"developer|engineer", "开发者"),
            (r"designer", "设计师"),
            (r"founder|entrepreneur|bootstrapper", "创业者"),
            (r"marketer", "营销人"),
            (r"consultant", "咨询顾问"),
            (r"google", "前谷歌员工"),
            (r"ex-", "前大厂员工"),
        ]
        for pat, label in pats:
            if re.search(pat, bg):
                role = label
                break
    parts = []
    if age and int(age) > 0:
        parts.append(f"{age}岁")
    if role:
        parts.append(role)
    elif name:
        parts.append(name.split()[0])
    return "".join(parts) or ""


def clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


# ---------- 标题 / 描述 ----------

def build_title(d):
    name = short_name(d.get("name") or d.get("id"))
    rev = fmt_rev((d.get("business") or {}).get("revenue_mrr"))
    fp = founder_pitch(d)
    bt = build_time_desc(d)
    if rev and bt and fp:
        return f"{fp}用{bt}做出{name}，月入{rev}"
    if rev and fp:
        return f"{fp}做出{name}：月入{rev}的独立开发案例"
    if rev:
        return f"{name}：月入{rev}，从0到1怎么做的？"
    return f"{name}：独立开发者案例深解"


def build_desc(d):
    name = clean(d.get("name") or d.get("id"))
    rev = fmt_rev((d.get("business") or {}).get("revenue_mrr"))
    tagline = clean(d.get("tagline") or "")
    desc = clean(d.get("description") or "")
    bits = [name]
    if rev:
        bits.append(f"月入{rev}")
    core = (d.get("methodology") or {}).get("core_insight")
    s = f"「{name}」独立开发者案例深解"
    if rev:
        s = f"「{name}」月入{rev}，怎么做到的？"
    if tagline:
        s += f" {tagline[:60]}"
    elif desc:
        s += f" {desc[:60]}"
    if core:
        s += f" 核心洞察：{core[:50]}"
    return s[:150]


# ---------- SVG 图表 ----------

def build_pricing_svg(d):
    """定价对比柱状图（周/月/年），数据来自 pricing 字段"""
    p = (d.get("business") or {}).get("pricing")
    if not isinstance(p, dict):
        return ""
    items = []
    for key, label in (("weekly", "周付"), ("monthly", "月付"), ("yearly", "年付")):
        val = p.get(key)
        if not val:
            continue
        m = re.search(r"[\d.]+", str(val))
        if not m:
            continue
        items.append((label, float(m.group(0)), str(val)))
    if len(items) < 2:
        return ""
    maxv = max(x[1] for x in items)
    colors = ["#7c3aed", "#a78bfa", "#c4b5fd"]
    n = len(items)
    bw = 90
    gap = 60
    total_w = n * bw + (n - 1) * gap
    x0 = (680 - total_w) / 2
    base_y = 250
    scale = 150 / maxv if maxv > 0 else 1
    parts = [f'<rect width="680" height="320" fill="#faf9ff" rx="8"/>']
    parts.append(f'<text x="340" y="30" text-anchor="middle" font-size="15" font-weight="bold" fill="#1a1a2e">定价结构（{clean(d.get("name") or d.get("id"))}）</text>')
    for i, (label, num, raw) in enumerate(items):
        x = x0 + i * (bw + gap)
        h = max(8, num * scale)
        y = base_y - h
        c = colors[i % len(colors)]
        parts.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{bw}" height="{h:.0f}" fill="{c}" rx="4"/>')
        parts.append(f'<text x="{x + bw / 2:.0f}" y="{y - 6:.0f}" text-anchor="middle" font-size="13" font-weight="bold" fill="#1a1a2e">{raw}</text>')
        parts.append(f'<text x="{x + bw / 2:.0f}" y="{base_y + 18}" text-anchor="middle" font-size="11" fill="#6b6a80">{label}</text>')
    parts.append(f'<text x="340" y="300" text-anchor="middle" font-size="10" fill="#888099">数据来源：Starter Story 公开访谈 · 按定价档位示意</text>')
    return '<figure class="chart-wrap"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 320" width="680" height="320">' + "".join(parts) + "</svg></figure>"


# ---------- 正文 6 段 ----------

def build_body(d):
    d = d or {}
    name = clean(d.get("name") or d.get("id"))
    rev = fmt_rev((d.get("business") or {}).get("revenue_mrr"))
    fp = founder_pitch(d)
    bt = build_time_desc(d)
    f = d.get("founder") or {}
    b = d.get("build") or {}
    biz = d.get("business") or {}
    model = d.get("model") or {}
    acq = d.get("acquisition") or {}
    meth = d.get("methodology") or {}
    story = d.get("story") or {}
    paras = story.get("paragraphs") or []

    p = []

    # 1. 钩子
    hook_num = rev or f"月入{fmt_rev(biz.get('revenue_mrr'))}" if rev else ""
    hook = f"<h2>一、{name}：{hook_num}，从0到1怎么做到的？</h2>"
    if bt and fp:
        hook += f"<p>这是{name}的故事——{fp}，{bt}从零做出这款产品，如今<strong>月入{rev}</strong>。</p>" if rev else f"<p>这是{name}的故事——{fp}，{bt}从零做出这款产品。</p>"
    else:
        hook += f"<p>这是{name}的故事——一个真实、有收入数据的独立开发案例。</p>" + (f"<p><strong>月入{rev}</strong>，所有数字来自创始人公开访谈。</p>" if rev else "")
    hook += f"<p>{clean(d.get('description') or d.get('tagline') or '')}</p>" if clean(d.get("description") or d.get("tagline")) else ""
    p.append(hook)

    # 2. 创始人故事
    p.append("<h2>二、创始人是谁</h2>")
    fname = f.get("name") or ""
    fbg = clean(f.get("background") or "")
    fprev = clean(f.get("prev_experience") or "")
    fage = f.get("age")
    parts2 = []
    if fname:
        prefix = f"{fage}岁" if fage else ""
        parts2.append(f"<p>创始人<strong>{fname}</strong>{prefix}。</p>" if prefix else f"<p>创始人<strong>{fname}</strong>。</p>")
    if fbg:
        parts2.append(f"<p>背景：{fbg}。</p>")
    if fprev:
        parts2.append(f"<p>之前的经历：{fprev}。</p>")
    if paras:
        parts2.append(f"<p>{clean(paras[0])}</p>")
    if not parts2:
        parts2.append("<p>关于创始人的公开信息有限，以下以产品与数据为主。</p>")
    p.append("".join(parts2))

    # 3. 产品拆解
    p.append("<h2>三、产品是怎么做出来的</h2>")
    mtype = clean(model.get("type") or "")
    mtype_txt = f"模式：{mtype}。" if mtype else ""
    tools = b.get("tools") or []
    tools_txt = f"工具链：{'、'.join(str(t) for t in tools[:8])}。" if tools else ""
    ts = clean(b.get("tech_stack") or "")
    ts_txt = f"技术栈：{ts}。" if ts else ""
    team = b.get("team_size")
    team_txt = f"团队规模：{team} 人。" if team else ""
    mon = clean(model.get("monetization") or "")
    mon_txt = f"变现方式：{mon}。" if mon else ""
    parts3 = [f"<p>{mtype_txt}{team_txt}{tools_txt}{ts_txt}{mon_txt}</p>"]
    if paras and len(paras) > 1:
        parts3.append(f"<p>{clean(paras[1])}</p>")
    p.append("".join(parts3))

    # 4. 数据与增长（含 SVG）
    p.append("<h2>四、收入、定价与增长</h2>")
    svg = build_pricing_svg(d)
    timeline = clean(biz.get("timeline") or "")
    paying = biz.get("paying_users")
    total = biz.get("total_users")
    total_rev = biz.get("total_revenue")
    databits = []
    if timeline:
        databits.append(f"时间线：{timeline}")
    if paying:
        databits.append(f"付费用户：{paying}")
    if total:
        databits.append(f"总用户：{total}")
    if total_rev:
        databits.append(f"累计收入：{fmt_money(total_rev)}")
    if databits:
        p.append("<p>" + "；".join(databits) + "。</p>")
    if svg:
        p.append(svg)
    prim = acq.get("primary") or []
    sec = acq.get("secondary") or []
    loop = clean(acq.get("growth_loop") or "")
    cold = clean(acq.get("cold_start") or "")
    gparts = []
    if prim:
        gparts.append(f"主要渠道：{'、'.join(str(x) for x in prim)}")
    if sec:
        gparts.append(f"辅助渠道：{'、'.join(str(x) for x in sec)}")
    if cold:
        gparts.append(f"冷启动：{cold}")
    if loop:
        gparts.append(f"增长循环：{loop}")
    if gparts:
        p.append("<p>" + "；".join(gparts) + "。</p>")
    if paras and len(paras) > 2:
        p.append(f"<p>{clean(paras[2])}</p>")
    if not databits and not gparts and not svg:
        p.append("<p>该案例的公开财务数据有限，以下拆解以方法论为主。</p>")

    # 5. 方法论
    p.append("<h2>五、核心方法论</h2>")
    insight = clean(meth.get("core_insight") or "")
    quote = clean(meth.get("key_quote") or "")
    idea = clean(meth.get("idea_source") or "")
    dist = clean(meth.get("distribution") or "")
    risks = d.get("risks") or []
    mparts = []
    if insight:
        mparts.append(f"<p>核心洞察：<strong>{insight}</strong></p>")
    if idea:
        mparts.append(f"<p>点子来源：{idea}。</p>")
    if dist:
        mparts.append(f"<p>分发策略：{dist}。</p>")
    if quote:
        mparts.append(f"<blockquote>{quote}</blockquote>")
    if risks:
        rtxt = "；".join(str(r) for r in risks[:3])
        mparts.append(f"<p>风险提醒：{rtxt}。</p>")
    if not mparts:
        mparts.append("<p>公开方法论信息有限，请以原文访谈为准。</p>")
    p.append("".join(mparts))

    # 6. 行动指南
    p.append("<h2>六、我们能学到什么</h2>")
    bl = meth.get("build_pipeline") or []
    lessons = []
    if bl:
        lessons.append("<p>他们的搭建步骤（可参考）：</p><ol>" + "".join(f"<li>{clean(str(x))}</li>" for x in bl[:5]) + "</ol>")
    if insight:
        lessons.append(f"<p><strong>第一课：{insight}</strong></p>")
    if prim:
        lessons.append(f"<p><strong>第二课：先选一个渠道打透</strong>——{clean(str(prim[0]))} 是他们最有效的获客方式。</p>")
    if loop:
        lessons.append(f"<p><strong>第三课：找到增长循环</strong>——{loop}</p>")
    if not lessons:
        lessons.append("<p>该案例公开细节有限，建议直接阅读原文访谈获取完整方法。</p>")
    lessons.append("<p>数据来源：Starter Story 公开访谈。所有数字均为创始人自报，方向性参考。</p>")
    p.append("".join(lessons))

    return "".join(p)


# ---------- 组装 ----------

def build_article(d):
    name = clean(d.get("name") or d.get("id"))
    slug = d.get("id") or re.sub(r"[^a-z0-9-]", "-", name.lower())
    title = build_title(d)
    desc = build_desc(d)
    rev = fmt_rev((d.get("business") or {}).get("revenue_mrr"))
    cat = d.get("category") or ""
    tags = []
    if cat:
        tags.append(f"<span>{html_mod.escape(cat)}</span>")
    for t in ["独立开发", "案例深解", "Starter Story"]:
        tags.append(f"<span>{t}</span>")
    return {
        "slug": slug,
        "title": title,
        "description": desc,
        "keywords": f"{name},{cat},{'独立开发者'},{'月入' + rev if rev else '案例'}",
        "date": "2026-08-16",
        "tags_html": "".join(tags),
        "body_html": build_body(d),
        "content_css": "",
        "ld_article": {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": title,
            "description": desc,
            "datePublished": "2026-08-16",
            "author": {"@type": "Organization", "name": "vibedollar"},
            "publisher": {"@type": "Organization", "name": "vibedollar"},
        },
        "ld_breadcrumb": {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "vibedollar 首页", "item": f"{DOMAIN}/"},
                {"@type": "ListItem", "position": 2, "name": title, "item": f"{DOMAIN}/cases/{slug}/"},
            ],
        },
    }


def load_case(case_id):
    p = KB_DIR / f"{case_id}.yaml"
    if not p.exists():
        return None
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def save(article):
    d = OUT_DIR / article["slug"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "article.json").write_text(
        json.dumps(article, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return d / "article.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", help="案例 id（见 knowledge/cases/index.yaml）")
    ap.add_argument("--all", action="store_true", help="生成全部案例")
    ap.add_argument("--list", action="store_true", help="列出案例 id")
    args = ap.parse_args()

    if args.list:
        idx = KB_DIR / "index.yaml"
        ids = []
        if idx.exists():
            data = yaml.safe_load(idx.read_text(encoding="utf-8"))
            ids = [c.get("id") for c in (data or {}).get("cases", []) if c.get("id")]
        if not ids:
            ids = sorted(p.stem for p in KB_DIR.glob("*.yaml") if p.stem != "index")
        print("\n".join(ids))
        return

    if args.all:
        ids = sorted(p.stem for p in KB_DIR.glob("*.yaml") if p.stem != "index")
        ok, fail = 0, 0
        for cid in ids:
            try:
                d = load_case(cid)
                if not d:
                    fail += 1
                    continue
                save(build_article(d))
                ok += 1
            except Exception as e:  # noqa: BLE001
                print(f"  ✗ {cid}: {e}")
                fail += 1
        print(f"✅ 完成 {ok}，失败 {fail}（共 {len(ids)}）")
        return

    if args.case:
        d = load_case(args.case)
        if not d:
            print(f"未找到案例: {args.case}")
            sys.exit(1)
        out = save(build_article(d))
        print(f"✅ {args.case} → {out}")
        return

    ap.print_help()


if __name__ == "__main__":
    main()
