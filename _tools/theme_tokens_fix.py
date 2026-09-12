#!/usr/bin/env python3
"""为四套主题算出合规的 --c-faint（文本 ≥4.5）与 --c-border-control（UI ≥3:1）。"""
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

THEMES = {
    "midnight":      {"bg": "#0d1117", "surface": "#161b22", "faint": "#6e7681", "border": "#30363d"},
    "aurora":        {"bg": "#0b0e17", "surface": "#12172a", "faint": "#7c84a8", "border": "#2a3150"},
    "brand-violet":  {"bg": "#0f1117", "surface": "#151827", "faint": "#6f6e82", "border": "#23263a"},
    "paper":         {"bg": "#f7f7fb", "surface": "#ffffff", "faint": "#8688a0", "border": "#e2e2ec"},
}
# 候选: 深色主题往亮走, 浅色主题往暗走
FAINT_CANDS = ["#7d8590", "#828b96", "#8b949e", "#949daa", "#9aa3b2", "#a8b0bd",
               "#6b6d84", "#60627a", "#55576e", "#4a4c62"]
BORDER_CANDS = ["#656d76", "#6b7280", "#747c88", "#7d8590",
                "#4a5080", "#565e8c", "#616a99", "#6b74a0",
                "#5b5f7d", "#666b8a", "#71769a", "#7c82a8",
                "#b9b9c9", "#a8a8bd", "#9a9ab0", "#8b8ba3"]

for name, t in THEMES.items():
    bg, sf = t["bg"], t["surface"]
    light = name == "paper"
    print(f"=== {name} (bg {bg} / surface {sf}) ===")
    print(f"  现状 faint {t['faint']}: bg {ratio(t['faint'], bg)} / surface {ratio(t['faint'], sf)}  (需 ≥4.5)")
    best = None
    for c in FAINT_CANDS:
        r1, r2 = ratio(c, bg), ratio(c, sf)
        if r1 >= 4.5 and r2 >= 4.5:
            best = (c, r1, r2); break
    print(f"  建议 faint → {best[0]}  (bg {best[1]} / surface {best[2]})" if best else "  ⚠️ 候选里没有达标的 faint")
    print(f"  现状 border {t['border']}: bg {ratio(t['border'], bg)} / surface {ratio(t['border'], sf)}  (UI 需 ≥3)")
    bestb = None
    for c in BORDER_CANDS:
        r1, r2 = ratio(c, bg), ratio(c, sf)
        if r1 >= 3 and r2 >= 3:
            bestb = (c, r1, r2); break
    print(f"  建议 border-control → {bestb[0]}  (bg {bestb[1]} / surface {bestb[2]})" if bestb else "  ⚠️ 候选里没有达标的 border")
