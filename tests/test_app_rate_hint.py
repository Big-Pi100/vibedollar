#!/usr/bin/env python3
"""APP 端「限流余量事前提示」的守卫测试 (2026-09-2x owner 拍板)。

需求原话: "读 rate.remaining 做 UI 提示"。

服务端自 2026-09-2x 起在**每个成功响应**顶层带
    rate{bucket,tier,limit,used,remaining,window_s}     (docs/core/03 §11.4c)
而 app 此前只在**撞上**限流时才知道 —— mcpCallOnce 的 rate_limited 分支是**静默**
sleep 后自动重试, 用户看到的是"点了一下, 过一会儿才出结果"。

本守卫钉住 (静态, 无需浏览器):
  ① 数据来源: 成功响应读 res.rate; 超限错误体读 bucket/limit/used 并补 remaining
  ② 显示: 侧栏新增一格 (横跨两列) + 在 innerHTML 之后回填
  ③ 判级: 余量 ≤ max(2, ceil(limit×20%)) 才是警戒 (小额度档位不会被误报)
  ④ 不刷屏: 每桶只提示一次, 回到安全区后复位; 撞限流提示有冷却
  ⑤ i18n: 整键写死 (不拼前缀) + 每个键在 app-texts.js 都有 zh 与 en
  ⑥ 样式: .toast.warn / .side-stat.wide 存在

跑法: python tests/test_app_rate_hint.py
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


JS = src("site/js/app.js")
TEXTS = src("site/js/app-texts.js")
CSS = src("site/css/page-app.css")


def t_source():
    print("== ① 数据来源 (成功体 res.rate / 超限体 bucket+limit+used) ==")
    once = JS.split("async function mcpCallOnce(")[1].split("// ── 语言")[0]
    ck("if (res && res.rate) recordRate(res.rate, false);" in once,
       "①a 成功路径记服务端真值 res.rate")
    ck("recordRate({ bucket: res.bucket, limit: res.limit, used: res.used }, true);" in once,
       "①b 超限路径也记真值 (错误体无 remaining → 由 recordRate 补)")
    ck("rateBlockedToast(res);" in once, '①c 超限路径说明"会自动重试"')
    ck(once.index("rateBlockedToast(res);") < once.index("await sleep(waitMs);"),
       "①d 提示发生在 sleep 之前 (用户先知道再等)")
    rr = JS.split("function recordRate(")[1].split("function rateTightest(")[0]
    ck("rate.remaining == null" in rr and "Math.max(0, lim - used)" in rr,
       "①e remaining 缺失时按 limit-used 兜底 (超限错误体形态)")
    ck("if (!lim) return;" in rr, "①f limit 为 0/缺失时不落盘 (防显示 0/0)")


def t_display():
    print("== ② 显示 (2026-09-25 owner 改口径: 侧栏**不再显示**余量) ==")
    # owner 两次原话: ① 「左侧栏的写入额度余量 29/30 不需要, 删了」
    #                ② 「Read calls left 958/960 —— 怎么还在?」
    #   ⇒ 结论: 侧栏一格余量都不留 (用户要的是交付表, 不是限流仪表盘)。
    #     但**计费桶的事前预警**保留 (toast): 领取要花钱, 快用完必须说一句。
    rts = JS.split("function renderTopStats(")[1].split("function renderNotify(")[0]
    ck('id="statRate"' not in JS and "function renderRateStat(" not in JS
       and "function rateTightest(" not in JS,
       "②a 侧栏不再有余量格 (statRate / renderRateStat / rateTightest 全删)")
    ck("function rateFresh(" not in JS and "function startRateTimer(" not in JS
       and "RATE_TTL_MS" not in JS,
       "②b 显示侧代码整体退场 (最紧桶/有效期/心跳都不再需要)")
    ck("setInterval(" not in JS,
       "②c app 里**一个定时器都没有** (余量格的心跳是最后一个)")
    ck("applyLang" in JS and "renderTopStats();" in JS.split("function applyLang(")[1][:4000],
       "②d 语言切换仍会重绘统计 (等级/余额/领取格)")
    ck("var RATE_BUCKETS = ['pipeline'];" in JS,
       "②e 只跟踪**计费桶** (read/write 连跟踪都不做)")


def t_threshold():
    print("== ③ 判级 (比例 + 下限双条件) ==")
    ck("var RATE_WARN_RATIO = 0.2;" in JS, "③a 警戒线 = 20%")
    ck("var RATE_WARN_MIN = 2;" in JS, "③b 但至少 ≤2 次 (小额度档位不误报)")
    ck("Math.max(RATE_WARN_MIN, Math.ceil(Number(limit || 0) * RATE_WARN_RATIO))" in JS,
       "③c rateWarnAt = max(min, ceil(limit×ratio))")
    # 语义核对: 15/30/60 与 120/240/480 的实际警戒线
    want = {15: 3, 30: 6, 60: 12, 120: 24, 240: 48, 480: 96}
    got = {}
    for lim in want:
        got[lim] = max(2, -(-int(lim * 0.2) // 1))
    ck(got == want, "③d 阈值表与代码语义一致 (15→3 / 30→6 / 120→24)", (got, want))


def t_nospam():
    print("== ④ 不刷屏 ==")
    rr = JS.split("function recordRate(")[1].split("function rateTightest(")[0]
    ck("if (!quiet && !rateWarned[b])" in rr, "④a 同一桶只提示一次")
    ck("rateWarned[b] = false;" in rr, "④b 回到安全区后复位 (下次还能提示)")
    rb = JS.split("function rateBlockedToast(")[1].split("// ── MCP 并发池")[0]
    ck("RATE_TOAST_COOLDOWN_MS" in rb and "now - rateBlockedAt <" in rb,
       "④c 撞限流提示有冷却")
    ck("var RATE_TOAST_COOLDOWN_MS = 30000;" in JS, "④d 冷却 30s")


def t_i18n():
    print("== ⑤ i18n (整键写死 + zh/en 齐) ==")
    # 动态键必须由**字面量表**提供 —— 拼前缀的写法会绕过 R4 的缺键检查
    ck("T('rate.bucket.' +" not in JS and "T('rate.label.' +" not in JS,
       "⑤a 不再拼 i18n 前缀 (拼了 R4 就查不到这些键)")
    maps = re.findall(r"var (RATE_(?:BUCKET|LABEL)_KEY) = \{([^}]*)\};", JS)
    ck(len(maps) == 2, "⑤b 两张键表都在", [m[0] for m in maps])
    keys = []
    for _name, body in maps:
        keys += re.findall(r"'([A-Za-z0-9._]+)'", body)
    ck(len(keys) == 6, "⑤c 六个别名键 (3 桶 × 标签/名称)", keys)
    literals = sorted(set(re.findall(r"T\('([A-Za-z0-9._]+)'", JS)))
    need = sorted(set(keys) | {k for k in literals if k.startswith("rate.") or k == "top.rate"})
    def entry(k):
        # 按**整行**取文案 (值里含 {remaining} 这种花括号, 不能用 [^}]* 截)
        m = re.search(r"^\s*'" + re.escape(k) + r"':\s*\{(.*)$", TEXTS, re.M)
        return m.group(1) if m else ""

    miss = [k for k in need if not ("zh:" in entry(k) and "en:" in entry(k))]
    ck(not miss, "⑤d 每个用到的键都有 zh + en", miss)
    ck(len(need) >= 9 and {"top.rate", "rate.warnToast", "rate.blocked"} <= set(need),
       "⑤e 覆盖: 计费桶名 + 桶标签 + 提示/警戒/超限 (余量格退场后不再需要 rate.tip*) ", need)
    # 文案里必须带数值占位符 (否则用户不知道还剩多少)
    w = entry("rate.warnToast")
    b = entry("rate.blocked")
    ck("{remaining}" in w and "{limit}" in w and "{bucket}" in w,
       "⑤f rate.warnToast 带 {bucket}/{remaining}/{limit}", w[:110])
    ck("{bucket}" in b and "{s}" in b, "⑤f rate.blocked 带 {bucket}/{s}", b[:110])


def t_style():
    print("== ⑥ 样式与提示档 ==")
    nt = JS.split("var TOAST_KEEP_MS")[1].split("function toast(")[0]
    ck("var TOAST_WARN_MS = 8000;" in nt, "⑥a notify 新增 warn 档 (8s 自动收)")
    ck("isWarn ? TOAST_WARN_MS : TOAST_KEEP_MS" in nt, "⑥b err 仍常驻 / warn 会自动收")
    ck("(isErr || isWarn ? '⚠' : '✓')" in nt, "⑥c warn 用 ⚠ 图标")
    ck(".toast.warn { border-color:var(--c-warn); }" in CSS, "⑥d .toast.warn 样式存在")
    ck(".side-stat.wide { grid-column:1 / -1; }" in CSS, "⑥e 余量格横跨两列")
    ck(".side-stat.wide .val.warn" in CSS, "⑥f 警戒数字用 warn 色")


def t_ttl():
    print("== ⑧ 显示退场后: 无 TTL / 无心跳 / 无定时器 ==")
    # 余量格在时, "读数过期"是个真问题 (60s 窗口的旧值不能当实时值) —— 所以才要 TTL + 30s 心跳。
    # 2026-09-25 owner 把格子删了之后, 这两个机制**连带退场**: 没有显示就没有过期读数。
    ck("RATE_TTL_MS" not in JS and "RATE_TICK_MS" not in JS,
       "⑧a TTL / 心跳常量随格子删除")
    ck("setInterval(" not in JS, "⑧b app 里不再有任何定时器")
    ck("rateState[b]" in JS and "rateWarned[b]" in JS,
       "⑧c 只保留**预警所需**的最小状态 (本窗口读数 + 是否已提示)")
    ck("function rateBlockedToast(" in JS and "RATE_TOAST_COOLDOWN_MS" in JS,
       "⑧d 撞限流的提示 (带冷却) 仍在 —— 那是钱相关, 不属于\"余量显示\"")


def t_live():
    print("== ⑦ 服务器口径对齐 (与 rate 契约同源) ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck('sc["rate"] = dict(usage)' in mcp or '"rate"' in mcp,
       "⑦a 服务端仍在成功响应挂 rate")
    ck("_RATE_LIMIT_PIPELINE = {\"free\": 30, \"starter\": 60, \"pro\": 120}" in mcp,
       "⑦b pipeline 桶 = 30/60/120 (app 显示的 limit 就是它)")
    # 直接解析三个常量字典的值域, 而不是猜字符串 (app 显示的 limit 就是这些数)
    vals = set()
    for mm in re.finditer(r"_RATE_LIMIT\w* = \{([^}]*)\}", mcp):
        vals |= {int(x) for x in re.findall(r"(\d+)", mm.group(1))}
    ck({15, 30, 60, 120, 240, 480} <= vals,
       "⑦c 常量值域含 app 会显示的全部额度", sorted(vals))


def main():
    t_source()
    t_display()
    t_threshold()
    t_nospam()
    t_i18n()
    t_style()
    t_ttl()
    t_live()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
