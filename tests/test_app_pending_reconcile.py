#!/usr/bin/env python3
"""待评分清单「以服务端为准」的对账守卫 (2026-09-2x owner 实测 sub 400)。

owner 报的两件事其实是**同一个缺陷**:
  ① "待评分显示 5 条, 但实际的卡片却远大于 5 条";
  ② "如果 agent 覆盖评分, 那么不应该有任何待评分"。
根因: app 的本地待评分清单 (sessionStorage) **只增不减** —— 它只被"我在这个标签页提交了
判定"这一个动作删过, agent 在别处判完 (lead_pool.status: sent → rejected/delivered) 的条目
它一无所知。而徽标/标题用的是服务端真值 (curStats.sent) → 于是"徽标 5、卡片上百"。
而且打开订阅时有一道 sent>0 的闸 —— agent 把最后几条判完 (sent→0) 之后, 那条**最该
清理的路径永远不触发**, 卡片就永久留在页面上。

修法 (全部在 app 侧, 服务端一行没改):
  A. 打开订阅时**无条件**对一次账 (peek 是只读零计费);
  B. 服务端清单 = "还在待判定"的唯一真源 → 本地做**双向对账** (补进来 + 删掉);
     只有服务端**给全**时才删 (peek 有 web_pending_cap 截断), 且给刚领取的条目一个宽限窗防竞态;
  C. 删掉的条目连同勾选/标记一起清, 并**明确告诉人删了多少** (不然会以为货丢了)。

跑法: python tests/test_app_pending_reconcile.py
"""
from __future__ import annotations

import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


JS = src("site/js/app.js")
TEXTS = src("site/js/app-texts.js")
MCP = src("vibedollar_v2/mcp_server.py")
OLD_GATE = "if (state.curStats && (state.curStats.sent || 0) > 0) pendFetchServer(sid);"
OLD_EARLY = "if (!pend.length) return 0;"


def t_trigger():
    print("== ① 触发: 打开订阅就必须对账 (不能等 sent>0) ==")
    ck(OLD_GATE not in JS, "①a 旧闸门 [sent>0 才 peek] 已移除")
    ck("    pendFetchServer(sid);" in JS, "①b 打开订阅无条件 peek 一次")


def t_reconcile():
    print("== ② 双向对账 (服务端清单 = 唯一真源) ==")
    f = JS.split("function pendFetchServer(")[1].split("function pendRemove(")[0]
    ck(OLD_EARLY not in f,
       "②a 逆测: 空清单不再提前 return (那正是'全判完就永远不清理'的成因)")
    ck("var complete = pend.length >= total;" in f, "②b 只有服务端给全了才敢删 (cap 截断保护)")
    ck("var dropped = complete ? pendPruneToServer(sid, ids) : 0;" in f,
       "②c 给全 -> 删本地多余条目")
    ck("var added = pend.length ? pendMerge(sid, pend, false) : 0;" in f, "②d 缺的补进来 (原有行为)")
    ck("if (!isFinite(total)) total = pend.length;" in f, "②e 老服务端无 pending_count 时兜底")
    ck("return added - dropped;" in f, "②f 返回值体现净变化")
    ck("if (state.curStats) state.curStats.sent = total;" in f and "updateWbTabCounts();" in f,
       "②g 徽标用本次 peek 的实时值校正 (防\"徽章 5 / 列表 0\")")


def t_prune():
    print("== ③ 删除逻辑 (含竞态保护与勾选清理) ==")
    p = JS.split("function pendPruneToServer(")[1].split("function pendFetchServer(")[0]
    ck("if (ids[l.id]) { alive[l.id] = true; return true; }" in p,
       "③a 服务端清单里有的保留")
    ck("PEND_PRUNE_GRACE_MS" in p and "now - l.claimedAt < PEND_PRUNE_GRACE_MS" in p,
       "③b 刚领取的条目给宽限窗 (peek 响应可能先于本地领取落地)")
    ck("var PEND_PRUNE_GRACE_MS = 60000;" in JS, "③c 宽限窗 60s")
    ck("var marks = ent.marks || {};" in p and "delete marks[k]" in p,
       "③d 删掉的条目清掉'拟判定'标记")
    ck("var sel = pendSelMap(sid);" in p and "delete sel[k]" in p,
       "③e 删掉的条目清掉勾选 (否则'已选 N'与卡片对不上)")
    ck("if (!dropped) return 0;" in p and "pendPersist();" in p,
       "③f 无变化不动 store; 有变化落盘")


def t_message():
    print("== ④ 告诉人删了多少 (不静默) ==")
    f = JS.split("function pendFetchServer(")[1].split("function pendRemove(")[0]
    ck("pendMsg(T('pend.pruned', { n: dropped }), false)" in f,
       "④a 删除时明确提示条目数与原因")
    ck(f.index("pend.pruned") < f.index("pend.lockedMsg"),
       "④b 优先说[移除了已判定的]而不是[交还给你 N 条]")
    m = re.search(r"^\s*'pend\.pruned':\s*\{(.*)$", TEXTS, re.M)
    body = m.group(1) if m else ""
    ck("zh:" in body and "en:" in body and "{n}" in body, "④c pend.pruned 有 zh/en 且带 {n}", body[:120])


def t_server_contract():
    print("== ⑤ 服务端两条腿同口径 (计数与清单必须同一个谓词) ==")
    pc = MCP.split("def pending_counts(")[1].split("@mcp.tool()")[0]
    ck("status='sent'" in pc and "NONDELIVERABLE_FILTER" in pc,
       "⑤a pending_counts 谓词 = status=sent + 可交付")
    peek = MCP.split("if peek:")[1].split("# 2026-09-10 计费定稿")[0]
    ck("status='sent'" in peek and "NONDELIVERABLE_FILTER" in peek,
       "⑤b peek 清单同一谓词 (所以 清单条数 与 pending_count 可比)")
    ck('"pending_returned": len(_pend)' in peek and '"pending_count": _pcr["pending_count"]' in peek,
       "⑤c 响应同时给 pending_returned 与 pending_count (客户端才能判'给全了没')")


def t_refresh_window():
    print("== ⑥ 自动刷新窗口 (owner: 让人马上知道 agent 已判) ==")
    ck("var POLL_PEND_MS = 20000;" in JS, "⑥a 轮询间隔 20s")
    ck("function startPendTimer()" in JS and "function stopPendTimer()" in JS, "⑥b start/stop 成对")
    tick = JS.split("function startPendTimer()")[1].split("function stopPendTimer()")[0]
    ck("if (document.hidden) return;" in tick, "⑥c 后台标签不轮询 (省读桶)")
    ck("wbTab !== 'pending'" in tick and "!state.curSub" in tick,
       "⑥d 只在待评分 tab 且有订阅时轮询")
    ck("pendFetchServer(state.curSub.id, true)" in tick, "⑥e 轮询走 silent (不覆盖面板内提示)")
    st = JS.split("function setWbTab(")[1].split("function rerenderWbPane(")[0]
    ck("if (on === 'pending') startPendTimer(); else stopPendTimer();" in st,
       "⑥f 切 tab 时开/关 (离开待评分就停)")
    ck("document.addEventListener('visibilitychange'" in JS, "⑥g 切回页面立即对账")
    vis = JS.split("visibilitychange")[1][:400]
    ck("document.hidden" in vis and "pendFetchServer(state.curSub.id, true)" in vis,
       "⑥h visible 才拉, 且只在待评分 tab")
    f = JS.split("function pendFetchServer(")[1].split("function pendRemove(")[0]
    ck("if (silent) notify(T('pend.pruned', { n: dropped }), 'warn');" in f,
       "⑥i **静默轮询删条目也要告诉人** (toast) —— 卡片凭空消失最难理解")
    ck("if (dropped) {" in f and "else if (!silent && added)" in f,
       "⑥j 删除路径不再被 silent 吞掉 (added 提示仍受 silent 控制)")


def main():
    t_trigger()
    t_reconcile()
    t_prune()
    t_message()
    t_server_contract()
    t_refresh_window()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for x in FAILS:
            print("  - " + x)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
