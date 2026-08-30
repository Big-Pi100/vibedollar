# -*- coding: utf-8 -*-
"""竞品对比页生成器 — 从 data/competitor-tools.json 渲染统一页 (2026-08-31 用户定调)。

对比页数据源化: 表格事实 (Tool/What/Price/Best for) 存 JSON — 页面从数据源
生成 — HTML 不再硬编码事实 — 新竞品 = JSON 加一行 → 重跑本脚本即改页。

用法:
  python gen_competitor_page.py [--data data/competitor-tools.json]
                                 [--template site/blog/reddit-customer-discovery-tools/index.template.html]
                                 [--out site/blog/reddit-customer-discovery-tools/index.html]
"""
import argparse
import html
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)


def _row_html(t: dict) -> str:
    name = html.escape(str(t.get("name") or ""))
    what = html.escape(str(t.get("what") or ""))
    price = html.escape(str(t.get("price") or ""))
    best = html.escape(str(t.get("best_for") or ""))
    strong = "<strong>" if name.lower() == "vibedollar" else ""
    strong_e = "</strong>" if strong else ""
    return (f'      <tr><td>{strong}{name}{strong_e}</td><td>{what}</td>'
            f'<td>{price}</td><td>{best}</td></tr>')


def gen(data_path: str, template_path: str, out_path: str) -> int:
    with open(data_path, encoding="utf-8") as f:
        doc = json.load(f)
    tools = doc.get("tools", [])
    if not tools:
        sys.exit("ERROR: competitor-tools.json 无 tools — 不生成 (不降级)")
    with open(template_path, encoding="utf-8") as f:
        template = f.read()
    rows = "\n".join(_row_html(t) for t in tools)
    marker = "<!-- TOOLS_TABLE -->"
    if marker not in template:
        sys.exit("ERROR: 模板缺少 TOOLS_TABLE 占位符 — 不生成 (不降级)")
    page = template.replace(marker, rows)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(page)
    # 校验: 表格行数 = 工具数
    n_rows = page.count("<tr><td>")
    if n_rows != len(tools):
        sys.exit(f"ERROR: 生成校验失败 — 表格行 {n_rows} != 工具数 {len(tools)} (不降级)")
    return len(tools)


def main() -> None:
    ap = argparse.ArgumentParser(description="竞品对比页生成器 (数据源化)")
    ap.add_argument("--data", default=os.path.join(ROOT, "data", "competitor-tools.json"))
    ap.add_argument("--template", default=os.path.join(
        ROOT, "site", "blog", "reddit-customer-discovery-tools", "index.template.html"))
    ap.add_argument("--out", default=os.path.join(
        ROOT, "site", "blog", "reddit-customer-discovery-tools", "index.html"))
    args = ap.parse_args()
    n = gen(args.data, args.template, args.out)
    print(f"✓ 对比页生成: {n} 工具 → {args.out}")


if __name__ == "__main__":
    main()
