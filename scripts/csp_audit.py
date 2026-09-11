#!/usr/bin/env python3
"""CSP 前置审计 — 上线/调整 Content-Security-Policy 之前先跑这个。

回答三个问题(决定 script-src / style-src / connect-src 要放多宽):
  1. 页面有没有外部静态资源(src/href 指向外域) -> 决定 default-src 能否收紧成 'self'
  2. 有没有 <form>                                    -> 决定 form-action 'self' 是否零风险
  3. 有多少内联 <script> / 内联事件 / <style> / style= -> 决定是否必须保留 'unsafe-inline'

用法:
    python scripts/csp_audit.py [site_dir]     # 默认 <repo>/site

背景与结论见 docs/security-headers-hsts-csp-20260911.md。
"""
from __future__ import annotations

import collections
import pathlib
import re
import sys

ATTRS = re.compile(r'(?:src|href|action)\s*=\s*"([^"]+)"', re.I)


def main() -> int:
    default_site = pathlib.Path(__file__).resolve().parent.parent / "site"
    base = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else default_site
    if not base.is_dir():
        print(f"[ERROR] site dir not found: {base}")
        return 2

    files = sorted(list(base.glob("*.html")) + list(base.glob("blog/**/*.html")))
    hosts: collections.Counter[str] = collections.Counter()
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        for url in ATTRS.findall(text):
            if url.startswith(("http://", "https://", "//")):
                hosts[url.split("/")[2] if "//" in url else url] += 1

    print(f"site dir: {base}")
    print(f"html files scanned: {len(files)}")
    print("\n[1] external hosts referenced by src/href/action:")
    for host, count in hosts.most_common():
        print(f"    {host}: {count}   (注意: rel=canonical 与 <a> 不算资源, 不受 CSP 管辖)")
    if not hosts:
        print("    (none) -> default-src 'self' 安全")

    print("\n[2] <form> tags:")
    forms = 0
    for p in sorted(base.glob("*.html")):
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"<form[^>]*>", text, re.I):
            forms += 1
            print(f"    {p.name}: {m.group(0)[:120]}")
    if not forms:
        print("    (none) -> form-action 'self' 零风险")

    print("\n[3] inline <script>: 可执行 vs ld+json 数据块(数据块不执行, CSP 不管辖):")
    exec_total = 0
    data_total = 0
    for p in sorted(list(base.glob("*.html")) + list(base.glob("blog/**/*.html"))):
        text = p.read_text(encoding="utf-8", errors="replace")
        blocks = re.findall(r"<script(?![^>]*\ssrc=)([^>]*)>", text, re.I)
        ex = sum(1 for a in blocks if "ld+json" not in a.lower())
        da = len(blocks) - ex
        exec_total += ex
        data_total += da
        if ex or da:
            print(f"    {p.relative_to(base)}: 可执行 {ex}, 数据块 {da}")
    print(f"    可执行内联块合计: {exec_total}"
          + ("  [OK]" if exec_total == 0 else "  [FAIL] 必须为 0 才能让 script-src 不带 'unsafe-inline'"))
    print(f"    ld+json 数据块合计: {data_total}")

    print("\n[4] inline event handlers (onclick 等 — script-src 不带 'unsafe-inline' 时必须为 0):")
    ev_total = 0
    for p in sorted(list(base.glob("*.html")) + list(base.glob("blog/**/*.html"))):
        text = p.read_text(encoding="utf-8", errors="replace")
        n = len(re.findall(r"\son(?:click|change|submit|load|input|error|focus|blur)\s*=", text, re.I))
        if n:
            ev_total += n
            print(f"    {p.relative_to(base)}: {n}")
    print(f"    合计: {ev_total}" + ("  [OK]" if ev_total == 0 else "  [FAIL]"))

    print("\n[5] 内联样式 (<style> 块 / style= 属性 — style-src 不带 'unsafe-inline' 时必须为 0):")
    blocks = attrs = 0
    for p in sorted(list(base.glob("*.html")) + list(base.glob("blog/**/*.html"))):
        text = p.read_text(encoding="utf-8", errors="replace")
        b = len(re.findall(r"<style[^>]*>", text, re.I))
        a = len(re.findall(r"""\sstyle\s*=\s*(?:"|')""", text, re.I))
        blocks += b
        attrs += a
        if a or b:
            print(f"    {p.relative_to(base)}: <style> {b}, style= {a}")
    # JS 模板串里注入的 style 属性同样受 CSP 管辖
    js_attrs = 0
    for p in sorted((base / "js").glob("*.js")):
        text = p.read_text(encoding="utf-8", errors="replace")
        n = len(re.findall(r"""\sstyle\s*=\s*(?:"|')""", text, re.I))
        if n:
            js_attrs += n
            print(f"    js/{p.name}: 模板串 style= {n}")
    print(f"    <style> 块 {blocks}, HTML style= {attrs}, JS 模板串 style= {js_attrs}"
          + ("  [OK]" if blocks + attrs + js_attrs == 0 else "  [FAIL]"))

    print("\n提示: app.html 自 2026-09-11 起不再由浏览器直连第三方 LLM (评分引擎配置区已移除),"
          "\n      因此 connect-src 只需放行自家 MCP (https://mcp.vibedollar.net) 与同源;"
          "\n      若将来重新引入用户自定义 endpoint, 记得同步放行对应 scheme/host。")
    # 退出码: 任一类内联形态 > 0 → 非 0 (供 CI 当不变式检查; 与输出语言无关)
    problems = []
    if exec_total:
        problems.append(f"可执行内联 <script> {exec_total} 个 (用 scripts/csp_externalize_inline.py 外置)")
    if ev_total:
        problems.append(f"内联事件属性 {ev_total} 处 (改成 addEventListener)")
    if blocks + attrs + js_attrs:
        problems.append(f"内联样式 {blocks + attrs + js_attrs} 处 (用 scripts/csp_externalize_styles.py 外置)")
    if problems:
        print("\n[FAIL] " + "; ".join(problems))
        return 1
    print("\n[OK] 无可执行内联 <script> / 无内联事件 / 无内联样式 — script-src 与 style-src 都可收紧为 'self'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
