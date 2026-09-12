#!/usr/bin/env python3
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

print("候选「控件边界色」对比度 (需 >=3.0):")
for c in ("#3d444d", "#484f58", "#555d68", "#656d76", "#6e7681", "#8b949e", "#949daa"):
    print(f"  {c}  on bg #0d1117 = {ratio(c,'#0d1117'):>5}   on surface #161b22 = {ratio(c,'#161b22'):>5}")

print("\n候选「faint 次要小字」对比度 (需 >=4.5):")
for c in ("#6e7681", "#7d8590", "#8b949e"):
    print(f"  {c}  on bg #0d1117 = {ratio(c,'#0d1117'):>5}   on surface #161b22 = {ratio(c,'#161b22'):>5}")
