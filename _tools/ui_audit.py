#!/usr/bin/env python3
"""app 视觉/交互现状体检 (只读静态分析 CSS) —— 为 UI 重构提供可核对的数据。

看四件事:
  ① 设计令牌是否成体系 (颜色/字号/间距/圆角 各有多少个不同取值 —— 越散越"乱")
  ② 交互态覆盖 (:hover / :focus-visible / :disabled / loading / error / empty 各有多少规则)
  ③ 硬编码颜色 vs 令牌 (绕过变量直接写 hex/rgba 的地方)
  ④ 对比度 (用页面实际令牌算 WCAG 比值 —— 深色主题最容易在这里不达标)
"""
from __future__ import annotations

import pathlib
import re
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSS = sorted((ROOT / "site" / "css").glob("*.css"))
APP = [p for p in CSS if p.name in ("vibe.css", "page-app.css", "utilities.css")]


def read_all(paths):
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in paths)


text = read_all(APP)
print("=== 分析文件 ===")
for p in APP:
    print(f"  {p.name:24} {p.stat().st_size:>7} B")

# ① 令牌体系
tokens = re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", text)
print(f"\n=== ① 令牌 ===")
print(f"  变量定义总数: {len(tokens)} (去重名 {len(set(t[0] for t in tokens))})")
groups = Counter()
for name, _ in tokens:
    for key, pat in (("color", r"color|bg|fg|primary|accent|danger|ok|warn|border|ring"),
                     ("space", r"space|gap|pad|margin"),
                     ("radius", r"radius|round"),
                     ("font", r"font|text|leading|tracking"),
                     ("shadow", r"shadow|elev"),
                     ("duration", r"duration|ease|transition")):
        if re.search(pat, name):
            groups[key] += 1
            break
    else:
        groups["其它"] += 1
for k, v in groups.most_common():
    print(f"    {k:10} {v}")

# 取值离散度
def values(prop_regex):
    return Counter(v.strip() for v in re.findall(prop_regex, text))

fs = values(r"font-size\s*:\s*([^;}]+)")
print(f"\n  字号取值 {len(fs)} 种: " + ", ".join(f"{k}({v})" for k, v in fs.most_common(14)))
lh = values(r"line-height\s*:\s*([^;}]+)")
print(f"  行高取值 {len(lh)} 种: " + ", ".join(f"{k}({v})" for k, v in lh.most_common(8)))
rad = values(r"border-radius\s*:\s*([^;}]+)")
print(f"  圆角取值 {len(rad)} 种: " + ", ".join(f"{k}({v})" for k, v in rad.most_common(8)))
pad = values(r"padding\s*:\s*([^;}]+)")
print(f"  padding 取值 {len(pad)} 种 (前 10): " + ", ".join(f"{k}({v})" for k, v in pad.most_common(10)))
mar = values(r"margin(?:-top|-bottom|-left|-right)?\s*:\s*([^;}]+)")
print(f"  margin 取值 {len(mar)} 种 (前 10): " + ", ".join(f"{k}({v})" for k, v in mar.most_common(10)))

# ② 交互态
print("\n=== ② 交互态覆盖 (规则数) ===")
for label, pat in (("hover", r":hover\b"), ("focus-visible", r":focus-visible\b"),
                   ("focus (含旧写法)", r":focus\b"), ("active", r":active\b"),
                   ("disabled / [disabled]", r":disabled|\[disabled\]"),
                   ("loading / skeleton", r"\.loading|\.skeleton|aria-busy"),
                   ("error / .err", r"\.err\b|aria-invalid"),
                   ("empty 空态", r"\.empty\b"),
                   ("prefers-reduced-motion", r"prefers-reduced-motion"),
                   ("transition", r"transition\s*:")):
    print(f"  {label:24} {len(re.findall(pat, text))}")

# ③ 硬编码颜色
hexes = Counter(re.findall(r"#[0-9a-fA-F]{3,8}\b", text))
rgbas = re.findall(r"rgba?\([^)]*\)", text)
print(f"\n=== ③ 硬编码颜色 ===")
print(f"  hex 出现 {sum(hexes.values())} 次, 不同值 {len(hexes)} 个")
print("    最高频: " + ", ".join(f"{k}({v})" for k, v in hexes.most_common(8)))
print(f"  rgba() 出现 {len(rgbas)} 次, 不同值 {len(set(rgbas))} 个")

# ④ 对比度
def hex2rgb(h: str):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 8:
        h = h[:6]
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def lum(rgb):
    def f(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(a, b):
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)


var_map = {}
for name, val in tokens:
    m = re.fullmatch(r"\s*(#[0-9a-fA-F]{3,8})\s*", val or "")
    if m:
        var_map[name] = m.group(1)

print("\n=== ④ 关键字面对比度 (WCAG: 正文 ≥4.5, 大字/UI ≥3) ===")
pairs = [
    ("body 正文 / 背景", "--fg", "--bg"),
    ("muted 次要文字 / 背景", "--muted", "--bg"),
    ("正文 / 卡片", "--fg", "--panel"),
    ("muted / 卡片", "--muted", "--panel"),
    ("accent 强调 / 背景", "--accent", "--bg"),
    ("ok / 背景", "--ok", "--bg"),
    ("warn / 背景", "--warn", "--bg"),
    ("danger / 背景", "--danger", "--bg"),
]
for label, a, b in pairs:
    if a in var_map and b in var_map:
        r = ratio(hex2rgb(var_map[a]), hex2rgb(var_map[b]))
        flag = "✅" if r >= 4.5 else ("⚠️ 仅大字/UI 可用" if r >= 3 else "❌ 不达标")
        print(f"  {label:24} {var_map[a]:>9} on {var_map[b]:>9}  = {r:>5}  {flag}")
    else:
        print(f"  {label:24} (未在 app CSS 中找到 {a} 或 {b})")
