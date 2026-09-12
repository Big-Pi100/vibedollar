#!/usr/bin/env python3
"""app UI 约定检查 (2026-09-12) —— 把"纠正过又犯"的那几条变成可执行断言。

背景: owner 三次指出同一类问题(判定按钮用红绿 / 卡片动作布局不统一 / 长文本不截断),
每次都靠人眼看出来。这里把三条硬规则固化成检查, 改坏了直接失败。

规则:
  R1 判定/状态类按钮**不得**用 ok/warn/danger 语义类 (红绿只留给真正的破坏性动作
     与结果徽标)。判定按钮 = 中性 .act (+ .on 表示选中)。
  R2 三种卡片 (待评分/相关线索/回收) 的动作必须放在同一个 .card-acts 行里。
  R3 卡片内长文本必须有截断 (clamp): 产品名/标题/正文预览。

用法: python scripts/check_ui_conventions.py     # 失败退出码 1
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_JS = ROOT / "site" / "js" / "app.js"
APP_CSS = ROOT / "site" / "css" / "page-app.css"

# R1: 允许用语义色的**破坏性/结果**动作 (白名单) —— 判定类动作不得出现在这里
DESTRUCTIVE_OK = ("kwmgr-del", "sf-del", "wb-cancel", "oc-invalid", "sub.cancel")
JUDGE_MARKERS = ("data-pend-judge", "oc-valid", "oc-contact", "act-recover")


def main() -> int:
    js = APP_JS.read_text(encoding="utf-8")
    css = APP_CSS.read_text(encoding="utf-8")
    fails: list[str] = []

    # R1: 判定/状态按钮不得带 ok/warn/danger
    # 注意: 渲染模板把 class 用字符串拼接写开 ('<button class="act' + (...) + '" data-...'),
    # 所以不能只匹配单个 class="..." 字面量 —— 要取 marker 前后的**语句窗口**,
    # 把窗口内所有 class=" 片段合起来判断 (2026-09-12: 第一版正则是假通过, 已修)。
    for marker in JUDGE_MARKERS:
        for m in re.finditer(re.escape(marker), js):
            win = js[max(0, m.start() - 300): m.end() + 60]
            frags = re.findall(r'class="([^"]*)', win)
            if not frags:
                continue
            joined = " ".join(frags)
            if re.search(r"\b(ok|warn|danger)\b", joined) and not any(d in win for d in DESTRUCTIVE_OK):
                line = js[: m.start()].count("\n") + 1
                fails.append(f"R1 判定/状态按钮用了语义色: line {line} class=\"{joined.strip()}\"")

    # R2: 三种卡片都有 .card-acts
    for fn, label in (("pendRowHtml", "待评分卡片"), ("renderRelatedPane", "相关线索卡片"),
                      ("renderRecyclePane", "回收卡片")):
        i = js.find("function " + fn)
        if i < 0:
            fails.append(f"R2 找不到 {fn}")
            continue
        body = js[i:i + 6000]
        if "card-acts" not in body:
            fails.append(f"R2 {label} 未使用统一动作行 .card-acts")

    # R3: 截断规则存在
    for pat, label in ((r"\.health-card \.hc-prod \.p\s*\{[^}]*line-clamp", "健康页产品名"),
                       (r"\.pend-title,\s*\.lead \.lt\s*\{[^}]*line-clamp", "卡片标题"),
                       (r"\.pend-body,\s*\.lead-body\s*\{[^}]*line-clamp", "正文预览")):
        if not re.search(pat, css, re.S):
            fails.append(f"R3 {label} 缺少 line-clamp 截断规则")

    # R4 (2026-09-12): 用到的 i18n 键必须都有定义 —— 否则界面直接显示原始 key
    #   2026-09-12 补: 原正则只认小写 ([a-z0-9.]) —— 键名含大写时**整个键逃过检查**
    #   (如 lead.noBody), 等于给这类 bug 开了后门; 现在按真实字符集匹配。
    texts = (ROOT / "site" / "js" / "app-texts.js").read_text(encoding="utf-8")
    keys = sorted({m.group(1) for m in re.finditer(r"T\('([A-Za-z0-9._]+)'", js)})
    miss = [k for k in keys if not re.search(r"'" + re.escape(k) + r"'\s*:", texts)]
    if miss:
        fails.append(f"R4 i18n 缺键 {len(miss)} 个: {', '.join(miss[:8])}")

    # R5 (2026-09-12): 列表 tab 的加载态必须给骨架屏 (不是一行"加载中"文字)
    for fn, label in (("renderRelatedPane", "相关线索"), ("renderRecyclePane", "回收")):
        i = js.find("function " + fn)
        body = js[i:i + 4000] if i >= 0 else ""
        if "skRows(" not in body:
            fails.append(f"R5 {label} 加载态未使用骨架屏 (skRows)")

    # R6 (2026-09-12 P2 收尾): 小控件只有一套尺寸 —— .btn.sm 与 .act 必须都是 30px,
    # 且筛选条上的按钮不得退回自成一格的胶囊 (21px)。
    for pat, label in ((r"\.act\s*\{[^}]*height:30px", ".act 30px"),
                       (r"\.btn\.sm\s*\{[^}]*height:30px", ".btn.sm 30px"),
                       (r"\.flt-btn\s*\{[^}]*height:30px", ".flt-btn 30px")):
        if not re.search(pat, css, re.S):
            fails.append(f"R6 小控件尺寸未统一: {label} 缺失")
    # R7: 每个分节/面板头部都要有「标题 + 一句说明」(sub)
    for key in ("kwmgr.kwSub", "kwmgr.subSub", "kwmgr.sfSub"):
        if key not in texts:
            fails.append(f"R7 分节说明缺 i18n 键: {key}")

    # R8/R9 (2026-09-12 晚): owner 反馈「下拉菜单中英文混杂」—— 写死
    # "tail (长尾需求)" 这类"英文 token + 中文注解"既不随语言切换, 也和别处不一致。
    #   R8: 每个 <option> 必须有 data-i18n
    #   R9: 每个非空 placeholder 必须 data-i18n-ph, 或文案已在 app-texts (zh/en 任一),
    #       或属技术占位白名单 (如 key 示例 vibe_…) —— 漏一个就是一处混杂。
    html = (ROOT / "site" / "app.html").read_text(encoding="utf-8")
    for m in re.finditer(r"<option\b([^>]*)>", html):
        if "data-i18n" not in m.group(1):
            fails.append("R8 <option> 缺 data-i18n (不随语言切换): line "
                         f"{html[:m.start()].count(chr(10)) + 1}")
    PH_OK = ("vibe_…",)
    for m in re.finditer(r'placeholder="([^"]*)"', html):
        val = m.group(1).strip()
        if not val or val in PH_OK:
            continue
        tag = html[html.rfind("<", 0, m.start()):m.start() + len(m.group(0))]
        if "data-i18n-ph" in tag:
            continue
        if val not in texts:
            fails.append("R9 placeholder 未 i18n 且文案不在 app-texts: line "
                         f"{html[:m.start()].count(chr(10)) + 1} \"{val[:40]}\"")

    # R10 (2026-09-12 晚): 含**中文**的可见文案必须能随语言切换 ——
    #   宿主标签有 data-i18n, 或该元素 id 在 app.js 的 applyLang 映射表里
    #   (旧机制: `app.js` 的 map 数组 [id, key], 仍然会切换)。
    #   否则就是写死的文案: 英文界面里会留中文 → owner 反馈的"中英混杂"。
    #   注释先剥掉 (注释里的中文不该算文案)。
    bare = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    map_ids = set(re.findall(r"\['([A-Za-z0-9_-]+)',\s*'[A-Za-z0-9._]+'\]", js))
    cjk = re.compile(r"[\u4e00-\u9fff]")
    for m in re.finditer(r">([^<>]*)<", bare):
        txt = m.group(1).strip()
        if not txt or not cjk.search(txt):
            continue
        i = bare.rfind("<", 0, m.start())
        tag = bare[i:m.start() + 1]
        if tag.startswith("</"):
            continue                      # 闭合标签后的文本归父级, 不在此判
        if "data-i18n" in tag:
            continue
        idm = re.search(r'id="([^"]+)"', tag)
        if idm and idm.group(1) in map_ids:
            continue                      # 旧机制: applyLang 的 id→key 映射
        fails.append("R10 写死的中文文案 (不随语言切换): line "
                     f"{bare[:m.start()].count(chr(10)) + 1} \"{txt[:40]}\"")

    if fails:
        print("UI 约定检查失败:")
        for f in fails:
            print("  FAIL: " + f)
        return 1
    print("UI 约定检查通过 (R1 判定按钮无红绿 / R2 三卡片统一动作行 / R3 长文本截断"
          " / R4 i18n 无缺键 / R5 列表加载有骨架屏 / R6 小控件单一尺寸 / R7 分节有说明"
          " / R8 option 可切换 / R9 placeholder 可切换 / R10 无写死文案)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
