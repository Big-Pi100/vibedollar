#!/usr/bin/env python3
"""CSS 令牌化迁移 (P1) —— 把散乱的字号/间距/圆角/行高/颜色收敛到量表与令牌。

设计原则 (为什么这样安全):
  · 颜色: 只把**等于 midnight 令牌值**的硬编码色换成 var(--c-*) —— 在 midnight 下渲染
    完全一致 (零视觉变化), 换来的是换主题不再漏改。var(..., #fallback) 里的兜底色不动。
  · 字号/间距/圆角/行高: 吸附到量表 (≤2px 位移), 目标是消灭半像素与"56 种 padding"。
  · 幂等: 再跑一次不变。

用法:
  python scripts/tokenize_css.py --report            # 只报告映射与统计
  python scripts/tokenize_css.py --apply            # 写回文件
"""
from __future__ import annotations

import argparse
import pathlib
import re
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
TARGETS = [ROOT / "site" / "css" / "page-app.css"]
MANIFEST_OUT = ROOT / "scripts" / "token-scale.json"

# ── 量表 ──────────────────────────────────────────────────────────────────
FS_SCALE = [10, 11, 12, 13, 14, 15, 16, 18, 20, 22]           # 字号 (整数, 无半像素)
SPACE_SCALE = [2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 24, 32, 40, 48, 64]  # 2px 节奏, 4px 为主
RADIUS_SCALE = [4, 6, 8, 10, 14, 20]                           # 圆角 (999 = pill 保持)
LH_SCALE = [1.15, 1.3, 1.5, 1.6]                               # 行高
# 令牌名 —— 数字即像素值, 自解释
FS_TOKEN = {v: f"--fs-{v}" for v in FS_SCALE}
SPACE_TOKEN = {v: f"--space-{v}" for v in SPACE_SCALE}
RADIUS_TOKEN = {4: "--r-xs", 6: "--r-sm", 8: "--r-card", 10: "--r-md", 14: "--r-lg", 20: "--r-xl"}
LH_TOKEN = {1.15: "--leading-tight", 1.3: "--leading-head", 1.5: "--leading-body", 1.6: "--leading-ui"}

# ── 颜色 (midnight 令牌值 → var) ──────────────────────────────────────────
COLOR_MAP = {
    "#0d1117": "--c-bg", "#010409": "--c-bg-deep", "#161b22": "--c-surface",
    "#1c2128": "--c-surface-2", "#21262d": "--c-surface-3",
    "#30363d": "--c-border", "#3d444d": "--c-border-strong", "#656d76": "--c-border-control",
    "#e6edf3": "--c-text", "#ffffff": "--c-text-strong", "#fff": "--c-text-strong",
    "#8b949e": "--c-muted", "#7d8590": "--c-faint",
    "#58a6ff": "--c-accent", "#79c0ff": "--c-accent-2",
    "#3fb950": "--c-ok", "#d29922": "--c-warn", "#f85149": "--c-err",
    "rgba(63,185,80,.14)": "--c-ok-soft", "rgba(63,185,80,0.14)": "--c-ok-soft",
    "rgba(210,153,34,.14)": "--c-warn-soft", "rgba(210,153,34,0.14)": "--c-warn-soft",
    "rgba(248,81,73,.13)": "--c-err-soft", "rgba(248,81,73,0.13)": "--c-err-soft",
}

FS_PROPS = ("font-size",)
LH_PROPS = ("line-height",)
RADIUS_PROPS = ("border-radius",)
SPACE_PROPS = ("padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
               "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
               "gap", "row-gap", "column-gap")
COLOR_PROPS = ("color", "background", "background-color", "border-color", "border",
               "border-top", "border-bottom", "border-left", "border-right",
               "outline-color", "fill", "stroke", "box-shadow", "caret-color")

DECL = re.compile(r"([-a-zA-Z]+)\s*:\s*([^;{}]+)(;)")
VARSPAN = re.compile(r"var\([^)]*\)")


def snap(value: float, scale: list[float]) -> float:
    return min(scale, key=lambda s: (abs(s - value), s))


def map_px_list(text: str, scale: list, tokens: dict | None = None) -> tuple[str, list[str]]:
    """把一段值里的 px 数字吸附到量表并换成令牌。1px 及以下**保持原样** (发丝线/描边不能变 0)。"""
    changes = []

    def repl(m):
        raw = m.group(1)
        v = float(raw)
        if v <= 1:
            return f"{raw}px"                      # 保住 1px 发丝线
        s = snap(v, scale)
        if abs(s - v) > 1e-9:
            changes.append(f"{raw}→{s:g}")
        if tokens and int(s) in tokens and float(int(s)) == s:
            return f"var({tokens[int(s)]})"
        return f"{s:g}px"

    new = re.sub(r"(-?\d+(?:\.\d+)?)px", repl, text)
    return new, changes


def process(css: str, stats: dict) -> str:
    def handle(m: re.Match) -> str:
        prop, val, semi = m.group(1), m.group(2), m.group(3)
        orig = val
        # 颜色: 先屏蔽 var(...) 内 (含兜底色), 只替换裸色值
        if prop in COLOR_PROPS:
            spans = []
            def mask(mm):
                spans.append(mm.group(0))
                return f"\x00{len(spans)-1}\x00"
            masked = VARSPAN.sub(mask, val)
            for hexv, tok in COLOR_MAP.items():
                pat = re.compile(re.escape(hexv) + r"\b", re.I)
                masked, n = pat.subn(f"var({tok})", masked)
                if n:
                    stats["color"][f"{hexv}→{tok}"] += n
            for i, s in enumerate(spans):
                masked = masked.replace(f"\x00{i}\x00", s)
            val = masked
        elif prop in FS_PROPS:
            def fs(m2):
                v = float(m2.group(1))
                s = int(snap(v, FS_SCALE))
                stats["font-size"][f"{m2.group(1)}→{s}"] += 1
                return f"var({FS_TOKEN[s]})"
            val = re.sub(r"(\d+(?:\.\d+)?)px", fs, val)
        elif prop in LH_PROPS and re.fullmatch(r"[\d.]+", val.strip()):
            v = float(val.strip())
            if v < 1.1:                      # line-height:1 常是图标/徽标的刻意紧排 —— 不动
                return f"{prop}:{val}{semi}"
            s = snap(v, LH_SCALE)
            if abs(s - v) > 1e-9:
                stats["line-height"][f"{v:g}→{s:g}"] += 1
            val = f"var({LH_TOKEN[s]})" if s in LH_TOKEN else f"{s:g}"
        elif prop in RADIUS_PROPS:
            def rd(m2):
                v = float(m2.group(1))
                if v >= 100:                 # pill
                    return f"{m2.group(1)}px"
                s = int(snap(v, RADIUS_SCALE))
                if abs(s - v) > 1e-9:
                    stats["radius"][f"{m2.group(1)}→{s}"] += 1
                return f"var({RADIUS_TOKEN[s]})"
            val = re.sub(r"(\d+(?:\.\d+)?)px", rd, val)
        elif prop in SPACE_PROPS:
            val, ch = map_px_list(val, SPACE_SCALE, SPACE_TOKEN)
            for c in ch:
                stats["space"][c] += 1
        if val != orig:
            stats["changed_decls"] += 1
        return f"{prop}:{val}{semi}"

    return DECL.sub(handle, css)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()

    CATS = ("color", "font-size", "space", "radius", "line-height")
    grand: dict[str, Counter] = {k: Counter() for k in CATS}
    grand["changed_decls"] = 0
    for path in TARGETS:
        css = path.read_text(encoding="utf-8")
        before = css
        stats: dict = {k: Counter() for k in CATS}
        stats["changed_decls"] = 0
        out = process(css, stats)
        for k in CATS:
            grand[k].update(stats[k])
        grand["changed_decls"] += stats["changed_decls"]
        print(f"=== {path.name} ===")
        print(f"  改动声明数: {stats['changed_decls']}")
        for k in CATS:
            if stats[k]:
                top = ", ".join(f"{a}({b})" for a, b in stats[k].most_common(8))
                print(f"  {k:12} {len(stats[k])} 种映射: {top}")
        if args.apply and out != before:
            path.write_text(out, encoding="utf-8")
            print("  -> 已写回")
    print("\n=== 合计 ===")
    for k in CATS:
        print(f"  {k:12} {len(grand[k])} 种映射, {sum(grand[k].values())} 处")
    print(f"  changed_decls {grand['changed_decls']}")
    if args.apply:
        import json
        MANIFEST_OUT.write_text(json.dumps({
            "font_size_scale": FS_SCALE, "space_scale": SPACE_SCALE,
            "radius_scale": RADIUS_SCALE, "line_height_scale": LH_SCALE,
            "note": "P1 令牌化量表 (2026-09-12); 生成脚本 scripts/tokenize_css.py",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  -> 量表写入 {MANIFEST_OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
