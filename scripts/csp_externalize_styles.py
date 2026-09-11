#!/usr/bin/env python3
"""把 site/ 的内联样式抽成外部 CSS + 工具类（用于 style-src 收紧成 'self'）。

处理三类内联样式:
  1. HTML `<style>` 块        → site/css/page-<slug>.css
  2. HTML `style="..."` 属性  → 工具类 .u-*（合并进同标签已有 class）
  3. JS 模板串里的 style 属性 → 同上（innerHTML 注入的 style 同样受 CSP 管辖）

工具类统一写进 site/css/utilities.css（所有用到工具类的页面都 link 它），且**不带**
`!important`：站内 JS 大量用 CSSOM 切换 `.style.display/opacity/color/width/borderColor/
boxShadow`，一旦工具类带 `!important` 就会压过这些赋值 —— 实测会让 app 工作台的认证面板、
定价页的 CNY 选项卡点不开。utilities.css 在 </head> 末尾加载，同特异度下后者胜出，
等价于原内联样式；CSSOM 赋值优先级更高，交互行为保持不变。改完用 CDP 计算样式快照
逐元素对比 + 交互测试验证。

用法:
    python scripts/csp_externalize_styles.py            # 干跑
    python scripts/csp_externalize_styles.py --apply    # 落地
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
CSS_DIR = SITE / "css"
VERSION = "20260911d"

STYLE_BLOCK = re.compile(r"[ \t]*<style[^>]*>(.*?)</style>[ \t]*\r?\n?", re.I | re.S)
STYLE_ATTR = re.compile(r"""\sstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
CLASS_ATTR = re.compile(r"""class\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)


def read_text(p: pathlib.Path) -> str:
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()


def write_text(p: pathlib.Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def slug_for(path: pathlib.Path) -> str:
    rel = path.relative_to(SITE).as_posix()
    rel = re.sub(r"index\.template\.html$", "template", rel)
    rel = re.sub(r"index\.html$", "", rel)
    rel = re.sub(r"\.html$", "", rel)
    return rel.replace("/", "-").strip("-") or "home"


def norm_decl(decl: str) -> str:
    return ";".join(p.strip() for p in decl.split(";") if p.strip())


def _value_slug(v: str) -> str:
    v = re.sub(r"var\(\s*--([A-Za-z0-9_-]+)\s*\)", r"\1", v.strip())
    v = v.replace("#", "").replace("%", "pct").replace(".", "_")
    return re.sub(r"[^A-Za-z0-9_-]+", "-", v).strip("-") or "x"


def class_name(decl: str) -> str:
    parts = [p.strip() for p in decl.split(";") if p.strip()]
    if len(parts) == 1 and ":" in parts[0]:
        prop, val = parts[0].split(":", 1)
        return f"u-{prop.strip()}-{_value_slug(val)}"
    first = parts[0].split(":", 1)[0].strip() if parts and ":" in parts[0] else "multi"
    return f"u-{first}-{hashlib.md5(norm_decl(decl).encode()).hexdigest()[:6]}"


# JS 会用 CSSOM（el.style.X = …）改的属性：这些**不能**带 !important，
# 否则 JS 的显示/高亮切换会被压住（实测：定价页 CNY 选项卡、app 认证侧栏点不开）。
EXCLUDE_IMPORTANT = {"display"}


def apply_importance(decl: str) -> str:
    """给非 CSSOM-可变属性补 !important（复刻内联样式"压过更具体选择器"的优先级）。"""
    parts = []
    for p in decl.split(";"):
        p = p.strip()
        if not p or ":" not in p:
            continue
        prop = p.split(":", 1)[0].strip().lower()
        if prop in EXCLUDE_IMPORTANT or p.lower().endswith("!important"):
            parts.append(p)
        else:
            parts.append(p + "!important")
    return ";".join(parts)


def rewrite_utils_file() -> int:
    """--rewrite-utils: 按上面的重要度策略改写已有的 utilities.css（幂等）。"""
    p = CSS_DIR / "utilities.css"
    if not p.exists():
        print(f"[ERROR] 找不到 {p}")
        return 2
    text = read_text(p)
    n = 0

    def repl(m):
        nonlocal n
        n += 1
        return f".{m.group(1)}{{{apply_importance(m.group(2))}}}"

    new = re.sub(r"\.([A-Za-z0-9_-]+)\{([^}]*)\}", repl, text)
    write_text(p, new)
    print(f"utilities.css 已按策略改写：{n} 条规则")
    return 0


class Converter:
    def __init__(self) -> None:
        self.rules: dict[str, str] = {}

    def cls(self, decl: str) -> str:
        d = norm_decl(decl)
        if not d:
            return ""
        if d not in self.rules:
            self.rules[d] = class_name(d)
        return self.rules[d]

    def rewrite_attrs(self, text: str) -> tuple[str, int, int]:
        """把 text 里的 style 属性换成/并入 class。返回 (新文本, 替换数, 跳过数)。"""
        matches = list(STYLE_ATTR.finditer(text))
        n_done = n_skip = 0
        for m in reversed(matches):
            decl = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
            if not decl:
                text = text[:m.start()] + text[m.end():]
                continue
            cls = self.cls(decl)
            lt = text.rfind("<", 0, m.start())
            if lt == -1 or ">" in text[lt:m.start()]:
                text = text[:m.start()] + f' class="{cls}"' + text[m.end():]
                n_done += 1
                continue
            tag = text[lt:m.start()]
            cm = None
            for cm in CLASS_ATTR.finditer(tag):
                pass
            if cm:
                old = cm.group(1) if cm.group(1) is not None else cm.group(2)
                q = '"' if cm.group(1) is not None else "'"
                new_attr = f"class={q}{old} {cls}{q}"
                text = (text[:lt + cm.start()] + new_attr
                        + text[lt + cm.end():m.start()] + text[m.end():])
                n_done += 1
            else:
                text = text[:m.start()] + f' class="{cls}"' + text[m.end():]
                n_done += 1
        return text, n_done, n_skip


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rewrite-utils", action="store_true", help="只按重要度策略改写已有 utilities.css")
    args = ap.parse_args()
    if args.rewrite_utils:
        return rewrite_utils_file()

    html_files = sorted(list(SITE.glob("*.html")) + list(SITE.glob("blog/**/*.html")))
    js_files = sorted(SITE.glob("js/*.js"))
    conv = Converter()

    page_css: dict[str, str] = {}          # css 文件名 -> 内容（<style> 块原文）
    needs_utils: dict[pathlib.Path, bool] = {}
    stats = {"blocks": 0, "empty_blocks": 0, "html_attrs": 0, "js_attrs": 0}

    for p in html_files:
        text = read_text(p)
        slug = slug_for(p)
        bodies = [b.strip() for b in STYLE_BLOCK.findall(text) if b.strip()]
        stats["blocks"] += len(bodies)
        stats["empty_blocks"] += len(STYLE_BLOCK.findall(text)) - len(bodies)
        if bodies:
            page_css[f"page-{slug}.css"] = "\n\n".join(bodies) + "\n"
        n = sum(1 for a, b in STYLE_ATTR.findall(text) if (a or b).strip())
        stats["html_attrs"] += n
        for a, b in STYLE_ATTR.findall(text):
            if (a or b).strip():
                conv.cls((a or b).strip())
        needs_utils[p] = bool(n)

    for p in js_files:
        text = read_text(p)
        for m in STYLE_ATTR.finditer(text):
            decl = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
            if not decl:
                continue
            lt = text.rfind("<", 0, m.start())
            if lt == -1 or ">" in text[lt:m.start()]:
                print(f"  [跳过] {p.name}:{text[:m.start()].count(chr(10)) + 1} 不在标签内: {decl[:60]}")
                continue
            conv.cls(decl)
            stats["js_attrs"] += 1

    print(f"HTML <style> 块: {stats['blocks']} 个（空块 {stats['empty_blocks']} 个直接删）")
    print(f"HTML style 属性: {stats['html_attrs']} 处    JS 模板串 style 属性: {stats['js_attrs']} 处")
    print(f"工具类: {len(conv.rules)} 个   页面 CSS: {len(page_css)} 个")
    for name, body in sorted(page_css.items()):
        print(f"    {name}: {len(body)}B")
    if not args.apply:
        print("\n(干跑：未写入。加 --apply 落地)")
        return 0

    # HTML
    for p in html_files:
        text = read_text(p)
        text = STYLE_BLOCK.sub("", text)
        text, n, _ = conv.rewrite_attrs(text)
        slug = slug_for(p)
        links = []
        if f"page-{slug}.css" in page_css:
            links.append(f'<link rel="stylesheet" href="/css/page-{slug}.css?v={VERSION}">')
        if n:
            links.append(f'<link rel="stylesheet" href="/css/utilities.css?v={VERSION}">')
            needs_utils[p] = True
        if links:
            text = text.replace("</head>", "\n".join(links) + "\n</head>", 1)
        write_text(p, text)
        print(f"  HTML {p.relative_to(SITE)}: style 属性 {n} 处外置")

    # JS
    for p in js_files:
        text = read_text(p)
        if not STYLE_ATTR.search(text):
            continue
        new, n, _ = conv.rewrite_attrs(text)
        if n:
            write_text(p, new)
            print(f"  JS   {p.relative_to(SITE)}: {n} 处")

    # CSS
    for name, body in page_css.items():
        write_text(CSS_DIR / name, body)
    utils = ["/* 内联 style 属性 → 工具类（2026-09-11 CSP 收紧为 style-src 'self'）",
             "   为什么**不带** !important：站内 JS 大量用 CSSOM 切换状态",
             "   （.style.display/opacity/color/width/borderColor/boxShadow），而 !important 会",
             "   压过 CSSOM 赋值 → 面板/选项卡点不开。本文件在 </head> 末尾加载，",
             "   同特异度下后者胜出，等价于原内联样式；CSSOM 赋值优先级更高，行为不变。",
             "   本文件由 scripts/csp_externalize_styles.py 生成，勿手改。 */",
             ""]
    for decl, cls in sorted(conv.rules.items(), key=lambda kv: kv[1]):
        utils.append(f"/* {decl} */")
        utils.append(f".{cls}{{{apply_importance(decl)}}}")
    write_text(CSS_DIR / "utilities.css", "\n".join(utils) + "\n")
    print(f"\n写入 {len(page_css)} 个页面 CSS + utilities.css（{len(conv.rules)} 条工具类）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
