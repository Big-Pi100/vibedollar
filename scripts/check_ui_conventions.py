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
        # 2026-09-22: 窗口从"固定 6000 字符"改成**括号配平取整个函数体** ——
        #   相关线索面板加了筛选/下拉/排序/分页后函数自然变长, 固定窗口把卡片模板
        #   挤出窗口 → 假红 (R2 误报"未使用统一动作行")。窗口是启发式, 配平才是判据;
        #   找不到配平就退回 6000 字符窗口 (老行为, 不放宽)。
        _d = 0
        _end = -1
        for _j in range(js.find("{", i), len(js)):
            if js[_j] == "{":
                _d += 1
            elif js[_j] == "}":
                _d -= 1
                if _d == 0:
                    _end = _j
                    break
        body = js[i:_end + 1] if _end > i else js[i:i + 6000]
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

    # R11–R13 (2026-09-12 晚, owner「做」= account 页本地化): account 页与 app 页同类
    # 问题 —— 面板区/钱包块/提示消息此前整块硬编码英文, 中文界面下混杂。现已全量 i18n,
    # 这三条防回退 (此前只靠人眼发现)。
    acc_html = (ROOT / "site" / "account.html").read_text(encoding="utf-8")
    acc_js = (ROOT / "site" / "js" / "account.js").read_text(encoding="utf-8")
    acc_dict = (ROOT / "site" / "js" / "i18n-account.js").read_text(encoding="utf-8")

    # R11: account.html 里"≥3 个词的英文文本节点"必须 data-i18n
    #      白名单 = 页面标题 / 品牌 / 演示内容 / 版权 / <code> 里的 API 名
    ACC_ALLOW = ("Account | vibedollar", "vibedollar", "r/indiehackers", "signal 82",
                 "&copy; 2026 vibedollar", "vibe_unsubscribe")
    acc_bare = re.sub(r"<!--.*?-->", "", acc_html, flags=re.S)
    for m in re.finditer(r">([^<>]*)<", acc_bare):
        txt = m.group(1).strip()
        if len(txt) < 8 or txt in ACC_ALLOW:
            continue
        if len([w for w in re.split(r"\s+", txt) if w]) < 3:
            continue
        tag = acc_bare[acc_bare.rfind("<", 0, m.start()):m.start() + 1]
        if tag.startswith("</") or "data-i18n" in tag:
            continue
        fails.append("R11 account.html 未 i18n 的英文文案: line "
                     f"{acc_bare[:m.start()].count(chr(10)) + 1} \"{txt[:40]}\"")

    # R12: account.html / account.js 用到的键必须在 i18n-account.js 里有 zh 与 en
    acc_used = set(re.findall(r'data-i18n(?:-ph)?="([A-Za-z0-9._]+)"', acc_html))
    acc_used |= set(re.findall(r"VibeLang\.t\('([A-Za-z0-9._]+)'", acc_js))
    for k in sorted(acc_used):
        m = re.search(r"'" + re.escape(k) + r"'\s*:\s*\{\s*zh:\s*'[^']*'\s*,\s*en:\s*'[^']*'",
                      acc_dict)
        if not m:
            fails.append(f"R12 account 字典缺键或缺 zh/en: {k}")

    # R13: 逻辑匹配串必须保留英文 (翻了会断分支逻辑 — 它们匹配服务端错误文本)。
    #      断言的是**用法**而不只是字符串: 首版只查 "'already registered'" 是否存在,
    #      反证时发现它出现 2 次(两个分支) → 只"翻译"其中一处仍能骗过检查。改为计数。
    for idiom, min_n in (("indexOf('already registered')", 2),
                         ("indexOf('already claimed')", 1)):
        n = acc_js.count(idiom)
        if n < min_n:
            fails.append(f"R13 逻辑匹配串缺失/被误翻: {idiom} 出现 {n} 次 (应 ≥{min_n})")

    # R14 (2026-09-12 晚, owner「中文都是中文，但英文界面混杂了中文」):
    #   服务端文案以中文为主 —— `_err()` 返回 {error:<中文>, hint:<英文>},
    #   **没有 error_en**。前端若写 `r.error || r.error_en`(中文优先 + 回退到不存在的
    #   字段), EN 界面的错误提示就全是中文 (app.js 曾有 17 处、account.js 15 处)。
    #   统一必须走 `VibeLang.srv(x, fallback)`(lang.js 定义: EN → error_en/message_en/
    #   hint, ZH → error/message)。这里断言两个客户端文件里不得再出现这些 pattern。
    for cf in (ROOT / "site" / "js" / "app.js", ROOT / "site" / "js" / "account.js"):
        csrc = cf.read_text(encoding="utf-8")
        # 只禁"服务端载荷优先"的写法。`err.message ||` / `e.message ||` 是 **JS Error**
        # 对象 (浏览器/网络层给的英文), 不属此列 —— 首版一并禁了会误报。
        for pat in ("error_en", ".error ||", "res.message ||", "data.message ||",
                    "d.message ||"):
            if pat in csrc:
                fails.append(f"R14 {cf.name} 出现「中文优先」取值 {pat!r} "
                             "— 应改走 VibeLang.srv")

    # R15 (2026-09-12, owner: 英文界面切到中文后钱包块仍英文):
    #   lang.js 的 apply() 只会 (a) 重应用 HTML 的 data-i18n (b) 调 window.onVibeLang。
    #   若某个客户端脚本**没有**定义 onVibeLang, 它用 T()/VibeLang.t() 渲染出来的内容
    #   就会**停在首次渲染时的语言**(切语言不重绘)。account.js 原先就是缺这个钩子。
    for cf in (ROOT / "site" / "js" / "app.js", ROOT / "site" / "js" / "account.js"):
        csrc = cf.read_text(encoding="utf-8")
        # 必须查**赋值**而不是字符串出现 —— 反证时发现注释里也写了
        # "window.onVibeLang" 字样, 用 in 判断会被自己的注释骗过 (同 R13 首版的坑)。
        if not re.search(r"window\.onVibeLang\s*=", csrc):
            fails.append(f"R15 {cf.name} 未定义 window.onVibeLang —— "
                         "JS 渲染的内容不会随语言切换重绘")

    if fails:
        print("UI 约定检查失败:")
        for f in fails:
            print("  FAIL: " + f)
        return 1
    print("UI 约定检查通过 (R1 判定按钮无红绿 / R2 三卡片统一动作行 / R3 长文本截断"
          " / R4 i18n 无缺键 / R5 列表加载有骨架屏 / R6 小控件单一尺寸 / R7 分节有说明"
          " / R8 option 可切换 / R9 placeholder 可切换 / R10 无写死文案"
          " / R11 account 页无写死文案 / R12 account 字典键齐 / R13 逻辑串保留"
          " / R14 服务端文案按语言取 / R15 有语言切换重绘钩子)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
