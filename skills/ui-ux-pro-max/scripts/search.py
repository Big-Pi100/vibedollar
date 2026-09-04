#!/usr/bin/env python3
"""ui-ux-pro-max 配套查询器 (仓库缺 scripts/search.py — 2026-09-04 自写).

按关键字检索 data/*.csv 设计数据库。用法:
  python search.py "<keyword...>"                  # 全库粗查
  python search.py "saas dark" --domain colors     # 指定域
  python search.py "minimal dark" --domain styles
  python search.py "playful" --domain typography
  python search.py "ai search tool" --design-system  # 组合输出风格/配色/字体

域 → csv: colors/style→styles/typography→typography/products→products/
chart→charts/landing→landing/ux(规则在 SKILL.md, 无csv)/icons→icons/
app-interface/stack-html-tailwind/design.
"""
import argparse
import csv
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(_HERE), "data")  # scripts/ 上一级 /data

_DOMAINS = {
    "colors": "colors.csv", "styles": "styles.csv", "typography": "typography.csv",
    "products": "products.csv", "charts": "charts.csv", "landing": "landing.csv",
    "icons": "icons.csv", "app-interface": "app-interface.csv",
    "stack": "stack-html-tailwind.csv", "design": "design.csv",
}
# 输出列白名单 (太长列截断)
_MAXW = {k: v for k, v in {
    "colors.csv": {"Product Type": 26, "Primary": 9, "Secondary": 9, "Accent": 9,
                   "Background": 9, "Foreground": 9, "Notes": 60},
    "styles.csv": {"Style": 24, "Description": 90},
    "typography.csv": {"Heading": 22, "Body": 22, "Pairing": 30},
    "products.csv": {"Product Type": 24, "Style": 24, "Colors": 34,
                     "Typography": 34, "Reasoning": 60},
    "design.csv": {},  # 整行模糊, 全列太杂 → 输出首列+匹配行数
}.items()}


def _rows(fname: str) -> list[dict]:
    with open(os.path.join(DATA, fname), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _match(row: dict, kws: list[str]) -> bool:
    blob = " ".join(str(v or "") for v in row.values()).lower()
    return all(k in blob for k in kws)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("keywords", nargs="+")
    ap.add_argument("--domain", choices=list(_DOMAINS) + ["all"], default="all")
    ap.add_argument("--design-system", action="store_true")
    ap.add_argument("--max", type=int, default=5)
    args = ap.parse_args()
    kws = [k.lower() for k in args.keywords if len(k) >= 2]

    if args.design_system:
        print("== Design System (auto compose) ==")
        for dom, fn in (("styles", "styles.csv"), ("colors", "colors.csv"),
                        ("typography", "typography.csv")):
            print(f"\n--- {dom} ---")
            _dump(fn, kws, 3)
        return
    if args.domain == "all":
        for dom, fn in _DOMAINS.items():
            hits = [r for r in _rows(fn) if _match(r, kws)]
            if hits:
                print(f"[{dom}] {len(hits)} 命中")
        return
    _dump(_DOMAINS[args.domain], kws, args.max)


def _dump(fn: str, kws: list[str], limit: int):
    rows = [r for r in _rows(fn) if _match(r, kws)]
    if not rows:
        print(f"  (0 命中 in {fn})")
        return
    print(f"  {len(rows)} 命中 (显示前 {limit})")
    wl = _MAXW.get(fn, {})
    for r in rows[:limit]:
        if not wl:
            first = next(iter(r.values()), "")
            print(f"  · {str(first)[:100]}")
            continue
        parts = []
        for col, w in wl.items():
            if col in r:
                parts.append(f"{str(r[col] or '')[:w]:<{w}}")
        print("  " + " | ".join(parts))


if __name__ == "__main__":
    main()
