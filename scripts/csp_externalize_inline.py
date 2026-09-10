#!/usr/bin/env python3
"""把 site/ 下**可执行**的内联 <script> 抽成外部文件（CSP 去掉 script-src 'unsafe-inline'）。

背景: docs/security-headers-hsts-csp-20260911.md 里 CSP 的 `script-src` 被迫带
`'unsafe-inline'`（27 个内联块）→ CSP 不是 XSS 边界。本脚本把可执行块外置后,
策略可以收紧成 `script-src 'self'`。

不动的: `<script type="application/ld+json">` —— 数据块, 不执行, CSP 不管辖（保留内联）。

用法(仓库根):
    python scripts/csp_externalize_inline.py            # 干跑, 只打印计划
    python scripts/csp_externalize_inline.py --apply    # 落地改动
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
JS_DIR = SITE / "js"
VERSION = "20260911c"          # 与 HTML ?v= 缓存击穿配套

BLOCK = re.compile(r"<script(?![^>]*\ssrc=)([^>]*)>(.*?)</script>", re.I | re.S)
THEME_MARK = "vibe-theme"
I18N_MARK = "window.VibeLangTexts"

# 原内联事件属性 `onclick="switchTab('x')"`: 改成监听器, 追加到同名外置文件末尾
# (按钮本身已有 data-tab="x", 见 site/pricing.html)
TAB_BINDING = """
/* CSP 外置改造 (2026-09-11): 原内联 onclick="switchTab('x')" 由本监听器接管 */
document.querySelectorAll('.region-tab[data-tab]').forEach(function (b) {
  b.addEventListener('click', function () { switchTab(b.getAttribute('data-tab')); });
});
"""


def read_text(path: pathlib.Path) -> str:
    """按原样读取(不做换行翻译 — 保持 LF/CRLF 不变)。"""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write_text(path: pathlib.Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def html_files() -> list[pathlib.Path]:
    return sorted(
        list(SITE.glob("*.html"))
        + list(SITE.glob("blog/**/*.html"))
    )


def slug_for(path: pathlib.Path) -> str:
    rel = path.relative_to(SITE).as_posix()
    rel = re.sub(r"index\.template\.html$", "template", rel)
    rel = re.sub(r"index\.html$", "", rel)
    rel = re.sub(r"\.html$", "", rel)
    rel = rel.replace("/", "-").strip("-")
    return rel or "home"


I18N_ASSIGN = re.compile(r"^window\.VibeLangTexts\s*=\s*\{", re.S)


def classify(body: str) -> str:
    """块归类只影响外置文件名, 不影响正确性。"""
    if THEME_MARK in body and len(body) < 400:
        return "theme"
    code = re.sub(r"/\*.*?\*/", "", body, flags=re.S)      # 去块注释
    code = re.sub(r"^\s*//.*$", "", code, flags=re.M)      # 去行注释
    if I18N_ASSIGN.match(code.strip()):
        # 页面文案字典(其后常跟 renderSwitcher 的 DOMContentLoaded 绑定)
        return "i18n"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写文件(默认只干跑)")
    args = ap.parse_args()

    theme_bodies: dict[str, list[str]] = {}
    plan: list[tuple[pathlib.Path, str, str, int]] = []   # (html, js_name, body, n)
    file_map: dict[str, str] = {}

    for path in html_files():
        text = path.read_text(encoding="utf-8")
        slug = slug_for(path)
        n_other = 0
        for m in BLOCK.finditer(text):
            attrs, body = m.group(1), m.group(2)
            if "ld+json" in attrs.lower():
                continue
            kind = classify(body)
            if kind == "theme":
                theme_bodies.setdefault(hashlib.md5(body.strip().encode()).hexdigest(), []).append(
                    str(path.relative_to(SITE)))
                js_name = "theme-boot.js"
            elif kind == "i18n":
                js_name = f"i18n-{slug}.js"
            else:
                n_other += 1
                js_name = f"{slug}-inline{n_other}.js"
            if js_name in file_map and file_map[js_name] != body:
                print(f"[ERROR] 同名文件内容冲突: {js_name}")
                return 2
            file_map[js_name] = body
            plan.append((path, js_name, body, n_other))

    print(f"可执行内联块: {len(plan)}  目标文件: {len(file_map)}")
    if len(theme_bodies) > 1:
        print("[ERROR] theme 引导块内容不一致, 拒绝合并:")
        for h, files in theme_bodies.items():
            print("   ", h, files[:3])
        return 2
    same_theme = sum(len(v) for v in theme_bodies.values())
    print(f"其中 theme-boot.js 被 {same_theme} 个页面共用(内容完全一致)")

    per_page: dict[str, list[str]] = {}
    for path, js_name, _body, _n in plan:
        per_page.setdefault(str(path.relative_to(SITE)), []).append(js_name)
    for page, names in per_page.items():
        print(f"  {page:62s} -> {', '.join(names)}")

    if not args.apply:
        print("\n(干跑: 未写入。加 --apply 落地)")
        return 0

    JS_DIR.mkdir(parents=True, exist_ok=True)
    for js_name, body in sorted(file_map.items()):
        out = JS_DIR / js_name
        content = body.strip() + "\n"
        if "function switchTab(" in body:
            content = content + TAB_BINDING
        write_text(out, content)
        # 保真校验: 外置文件必须以原始块内容开头(switchTab 的绑定代码是唯一追加)
        if not read_text(out).startswith(body.strip()):
            print(f"[ERROR] 抽取后内容不一致: {js_name}")
            return 2
    print(f"\n写入 {len(file_map)} 个 JS 文件 -> {JS_DIR}")

    for path in html_files():
        text = read_text(path)
        slug = slug_for(path)
        # 1) 去掉内联事件属性 onclick="switchTab('x')"（按钮本身已有 data-tab="x"）
        text, n_ev = re.subn(r"""\s+onclick="switchTab\('[a-z]+'\)\"""", "", text)
        # 2) 可执行内联块 -> 外部文件
        n_other = 0
        spans: list[tuple[int, int, str]] = []
        for m in BLOCK.finditer(text):
            attrs, body = m.group(1), m.group(2)
            if "ld+json" in attrs.lower():
                continue
            kind = classify(body)
            if kind == "theme":
                js_name = "theme-boot.js"
            elif kind == "i18n":
                js_name = f"i18n-{slug}.js"
            else:
                n_other += 1
                js_name = f"{slug}-inline{n_other}.js"
            spans.append((m.start(), m.end(), f'<script src="/js/{js_name}?v={VERSION}"></script>'))
        for start, end, repl in reversed(spans):
            text = text[:start] + repl + text[end:]
        write_text(path, text)
        print(f"改写 {path.relative_to(SITE)} — 外置 {len(spans)} 块, 事件属性 {n_ev} 处")
    return 0


if __name__ == "__main__":
    sys.exit(main())
