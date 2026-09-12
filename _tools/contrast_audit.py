#!/usr/bin/env python3
"""按**当前实际生效**的主题（app.html: data-theme="midnight"）算 WCAG 对比度。"""
def h2r(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
def lum(c):
    def f(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = c
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def ratio(a, b):
    la, lb = lum(h2r(a)), lum(h2r(b))
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)

MIDNIGHT = {
    "bg": "#0d1117", "bg-deep": "#010409", "surface": "#161b22",
    "surface-2": "#1c2128", "border": "#30363d", "border-control": "#656d76",
    "text": "#e6edf3", "text-strong": "#ffffff", "muted": "#8b949e", "faint": "#7d8590",
    "accent": "#58a6ff", "ok": "#3fb950", "warn": "#d29922", "err": "#f85149",
}
print("=== midnight (当前生效) 对比度 ===")
pairs = [("正文 text / bg", "text", "bg"), ("正文 text / surface", "text", "surface"),
         ("muted / bg", "muted", "bg"), ("muted / surface", "muted", "surface"),
         ("faint / bg", "faint", "bg"), ("accent / bg", "accent", "bg"),
         ("ok / bg", "ok", "bg"), ("warn / bg", "warn", "bg"), ("err / bg", "err", "bg"),
         ("border 装饰分隔线 / bg (豁免)", "border", "bg"),
         ("border 装饰分隔线 / surface (豁免)", "border", "surface"),
         ("控件边界 border-control / bg (需 ≥3)", "border-control", "bg"),
         ("控件边界 border-control / surface (需 ≥3)", "border-control", "surface")]
for label, a, b in pairs:
    r = ratio(MIDNIGHT[a], MIDNIGHT[b])
    need = 3.0 if "UI" in label else 4.5
    flag = "OK" if r >= need else ("WARN(仅大字/UI)" if r >= 3 else "FAIL")
    print(f"  {label:26} {MIDNIGHT[a]:>9} on {MIDNIGHT[b]:>9} = {r:>5}  (需 ≥{need}) {flag}")

# 另三套主题的正文/次要文字
THEMES = {
    "aurora (靛蓝)": {"bg": "#0b0e17", "surface": "#12172a", "text": "#e7e9f5", "muted": "#9aa3c7", "accent": "#818cf8"},
    "brand-violet (设计稿写的)": {"bg": "#0f1117", "surface": "#151827", "text": "#e8e8f0", "muted": "#9a9ab0", "accent": "#7c6cf0"},
    "paper (浅色)": {"bg": "#f7f7fb", "surface": "#ffffff", "text": "#1c1c28", "muted": "#5b5b70", "accent": "#5b4fd6"},
}
print("\n=== 其它三套主题（供对照）===")
for name, t in THEMES.items():
    print(f"  {name:26} text/bg={ratio(t['text'], t['bg'])}  muted/bg={ratio(t['muted'], t['bg'])}"
          f"  accent/bg={ratio(t['accent'], t['bg'])}  text/surface={ratio(t['text'], t['surface'])}")
