#!/usr/bin/env python3
"""app「词表 / Sub」读链契约守卫 (2026-09-19) —— 静态字段名 + 动态读一遍 + ★逆测。

背景 (owner 报障: "APP 的「词表 / Sub」无法正确显示测试账号的数据"):
  这条读链有 **4 个工具 / 2 种响应形状**:
    vibe_keywords          → {ok, data:{keywords:[…], count}}
    vibe_sub_list_update   → {ok, subs:[…], count, …}            (顶层, 无 data!)
    vibe_subs              → {ok, data:{subs:[…], count}}
    vibe_kw_history        → {ok, data:{items:[…], count}}
  app 端 (site/js/app.js) 按**字段名字符串**取值, 服务端按**字典字面量**建响应 ——
  任何一边改名/改层级, 另一方只是静默取到 undefined, 页面照常渲染成空表, 不会报错
  (实测就是这样潜伏的)。所以这里把"app 期望的形状"和"服务端产出的形状"钉成一份
  可执行契约:

  静态: ① app 真的在调那个工具; ② app 的取值表达式 (如 r.data.keywords) 字面存在;
        ③ 每个字段 app 有消费点 (.field) 且服务端有产出点 ("field");
        ④ 数组层级一致 (data 包裹 vs 顶层)。
  动态: 按契约**构造**一份响应, 走一遍 app 的读取路径, 逐字段取值 ——
        缺字段/错层级/条目不是对象 → 失败。
  ★逆测: 故意改坏 (改名字 / 删字段 / 挪层级 / 改 app 取值) 必须被抓到;
        良性改动 (加字段 / 换顺序) 必须放过 —— 守卫不许空转, 也不许误伤。

用法:
    python scripts/check_app_read_contract.py             # 校验仓库 (失败退出码 1)
    python scripts/check_app_read_contract.py --selftest  # 只跑逆测
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_JS = ROOT / "site" / "js" / "app.js"
MCP_PY = ROOT / "vibedollar_v2" / "mcp_server.py"


# ── 契约表 (app 期望 ⇄ 服务端产出 的单一真源) ─────────────────────────
CONTRACTS = [
    {
        "name": "词表 (Keywords)",
        "tool": "vibe_keywords",
        "app_call": "call('vibe_keywords'",
        # app.js: renderKwList → var rows = (r.data && r.data.keywords) || [];
        "app_expr": "r.data.keywords",
        "path": ("data", "keywords"),
        "fields": ["kw", "kw_type", "status", "source", "query_count", "hit_count",
                   "n_pooled", "avg_score", "n_delivered", "n_invalid", "invalid_sample"],
    },
    {
        "name": "搜索面 sub 清单 (Sub face)",
        "tool": "vibe_sub_list_update",
        "app_call": "call('vibe_sub_list_update'",
        # app.js: loadSubFace → state.sfCache[sid] = {ok, data: r} / renderSubFace → ce.data.subs
        "app_expr": "ce.data.subs",
        "path": ("subs",),                       # 顶层: 无 data 包裹
        "fields": ["sub", "status", "pull_state", "pull_posts"],
    },
    {
        "name": "sub 命中统计",
        "tool": "vibe_subs",
        "app_call": "call('vibe_subs'",
        # app.js: renderSubFace → kc.subs.data.subs
        "app_expr": "kc.subs.data.subs",
        "path": ("data", "subs"),
        "fields": ["sub", "pooled", "new", "sent", "delivered", "rejected"],
    },
    {
        "name": "优化历史",
        "tool": "vibe_kw_history",
        "app_call": "call('vibe_kw_history'",
        # app.js: renderKwHistory → var items = (r.data && r.data.items) || [];
        "app_expr": "r.data.items",
        "path": ("data", "items"),
        "fields": ["ts", "kind", "kw", "action", "source", "note", "batch_id",
                   "outcome", "reason"],
    },
]

STR_FIELDS = ("kw", "sub", "status", "source", "kw_type", "ts", "kind", "action",
              "note", "batch_id", "outcome", "reason", "pull_state", "invalid_sample")


def tool_body(py_text: str, tool: str) -> str:
    """取 mcp_server.py 里某个工具函数的函数体 (到下一个顶层 def/装饰器为止)。"""
    m = re.search(r"^def " + re.escape(tool) + r"\(", py_text, re.M)
    if not m:
        return ""
    rest = py_text[m.start():]
    nxt = re.search(r"^(?:def |@mcp\.tool)", rest[1:], re.M)
    return rest if not nxt else rest[: nxt.start() + 1]


def _is_produced(body: str, key: str) -> bool:
    """字段是否**作为字典键**产出 —— 只认 '"key":' 或 item["key"] = 两种写法。

    注意不能用 '"key"' in body: 同一个函数体里字段名还可能出现在 SQL/元组/注释里
    (实测: 把 "delivered": 0 改名成 "deliv": 0 后, ("new","sent","delivered") 这个
    元组仍让裸子串命中 → 逆测漏判)。所以必须锁到"键"的写法上。
    """
    return bool(re.search(r'"%s"\s*:' % re.escape(key), body)
                or re.search(r'\["%s"\]' % re.escape(key), body))


def check_static(js: str, py: str) -> list:
    """静态契约: 返回违规列表 (空 = 通过)。"""
    bad = []
    for c in CONTRACTS:
        body = tool_body(py, c["tool"])
        if not body:
            bad.append("%s: 服务端找不到工具 %s" % (c["name"], c["tool"]))
            continue
        if c["app_call"] not in js:
            bad.append("%s: app.js 未调用 %s" % (c["name"], c["tool"]))
        if c["app_expr"] not in js:
            bad.append("%s: app.js 缺少取值表达式 %r (字段名/层级改了?)"
                       % (c["name"], c["app_expr"]))
        # 数组层级: path 首段是 data → 服务端必须 data 包裹; 否则不得有 data 包裹
        wrapped = c["path"][0] == "data"
        has_data = '"data":' in body
        if wrapped and not has_data:
            bad.append("%s: 服务端响应缺 data 包裹 (app 按 %s 取值)"
                       % (c["name"], ".".join(c["path"])))
        if not wrapped and has_data:
            bad.append("%s: 服务端响应多了 data 包裹 (app 按顶层 %s 取值)"
                       % (c["name"], ".".join(c["path"])))
        for key in c["path"]:
            if not _is_produced(body, key):
                bad.append("%s: 服务端响应缺键 %r" % (c["name"], key))
        # 逐字段: 两边都必须出现 (app 消费 .field / 服务端产出 "field")
        for f in c["fields"]:
            if not re.search(r"\.%s\b" % re.escape(f), js):
                bad.append("%s: app.js 未消费字段 .%s" % (c["name"], f))
            if not _is_produced(body, f):
                bad.append("%s: 服务端 %s 不产出字段 %r"
                           % (c["name"], c["tool"], f))
    return bad


def sample_response(c: dict) -> dict:
    """按契约构造一份"服务端会这么返回"的响应 (动态读取路径的输入)。"""
    def item():
        return {f: ("x" if f in STR_FIELDS else 1) for f in c["fields"]}
    arr = [item()]
    if len(c["path"]) == 1:
        return {"ok": True, c["path"][0]: arr, "count": len(arr)}
    return {"ok": True, c["path"][0]: {c["path"][1]: arr, "count": len(arr)}}


def check_dynamic(c: dict, resp) -> list:
    """按 app 的取值路径走一遍构造数据 —— 缺字段/错层级/条目非对象 → 违规。"""
    bad = []
    if not isinstance(resp, dict) or not resp.get("ok"):
        return ["%s: 响应不是 {ok:true} 形状" % c["name"]]
    cur = resp
    for key in c["path"]:
        if not isinstance(cur, dict) or key not in cur:
            return ["%s: 构造数据里取不到 %s (层级/字段名不符)"
                    % (c["name"], ".".join(c["path"]))]
        cur = cur[key]
    if not isinstance(cur, list):
        return ["%s: %s 不是数组" % (c["name"], ".".join(c["path"]))]
    for i, it in enumerate(cur):
        if not isinstance(it, dict):
            bad.append("%s: 条目[%d] 不是对象" % (c["name"], i))
            continue
        for f in c["fields"]:
            if f not in it:
                bad.append("%s: 条目[%d] 缺字段 %r" % (c["name"], i, f))
    return bad


# ── 读取链"新鲜度/失败态"不变量 (2026-09-19 owner 报障的结构性防线) ────
# 现象: app 打开过一次就再也不重拉 (kwCache 无 TTL) → agent 侧加的词/sub 看不见;
#       mode=list 撞 free 档 write 桶 → Sub 表停在 "Loading…" 且没有任何失败提示。
# 这些都不是"字段名"问题, 而是**缓存与失败路径**问题, 所以单独钉一组。
FRESHNESS_MARKERS = [
    ("KW_CACHE_MS", "词表缓存新鲜期常量存在 (无 TTL = 永不刷新)"),
    ("Date.now() - (ce.at || 0) < KW_CACHE_MS", "缓存过期判定 (按 at 比 TTL)"),
    ("if (state.kwFetching[sid]) return;", "在途请求去重 (防重复拉)"),
    ("rerenderWbPane(true)", "点 tab = 用户手势 → 强制重拉"),
    ("loadSubFace(sid, force)", "搜索面同样支持强制重拉"),
    ("ce.ok ? SF_CACHE_MS : SF_ERR_CACHE_MS", "失败短缓存 (否则永远 Loading…)"),
    ("T('sf.loadFail')", "读失败有可见错误态 (不是永远加载中)"),
    ("st !== 'removed'", "已 removed 的词不再给删除按钮"),
]


def check_freshness(js: str) -> list:
    return ["app.js 缺少不变量: %s (标记 %r)" % (label, marker)
            for marker, label in FRESHNESS_MARKERS if marker not in js]


def run_repo() -> list:
    js = APP_JS.read_text(encoding="utf-8")
    py = MCP_PY.read_text(encoding="utf-8")
    bad = check_static(js, py)
    bad += check_freshness(js)
    for c in CONTRACTS:
        bad += check_dynamic(c, sample_response(c))
    return bad


# ── ★逆测 ────────────────────────────────────────────────────────────
def selftest() -> int:
    js = APP_JS.read_text(encoding="utf-8")
    py = MCP_PY.read_text(encoding="utf-8")
    state = {"ok": True}

    def expect(name: str, cond: bool) -> None:
        print("  %s %s" % ("PASS" if cond else "FAIL", name))
        state["ok"] = state["ok"] and bool(cond)

    print("== 反证 A: 良性改动必须放过 (守卫不许误伤) ==")
    expect("A1 原样仓库通过 (静态+动态)", not run_repo())
    extra = py.replace('"count": len(kws)}}', '"count": len(kws), "extra": 1}}')
    expect("A2 服务端多一个字段仍是绿的", extra != py and not check_static(js, extra))
    reordered = py.replace('"kw": r[0], "kw_type": r[1] or "tail", "status": r[2],',
                           '"status": r[2], "kw": r[0], "kw_type": r[1] or "tail",')
    expect("A3 服务端字段顺序变了仍是绿的",
           reordered != py and not check_static(js, reordered))

    print("== 反证 B: 服务端改坏必须被抓 ==")
    b1 = py.replace('"keywords": [', '"keyword": [')
    expect("B1 关键词数组改名 keywords→keyword",
           b1 != py and bool(check_static(js, b1)))
    b2 = re.sub(r'\s*"n_invalid": kw_stats[^\n]*\n', "\n", py, count=1)
    expect("B2 删掉字段 n_invalid", b2 != py and bool(check_static(js, b2)))
    b3 = py.replace('"subs": listed, "count": len(listed),',
                    '"data": {"subs": listed}, "count": len(listed),')
    expect("B3 sub 清单被塞进 data 包裹 (层级变了)",
           b3 != py and bool(check_static(js, b3)))
    b4 = py.replace('"delivered": 0, "rejected": 0})', '"deliv": 0, "rejected": 0})')
    expect("B4 命中统计字段改名 delivered→deliv",
           b4 != py and bool(check_static(js, b4)))

    print("== 反证 C: app 取值改坏必须被抓 ==")
    expect("C1 app 把 r.data.keywords 改成 r.data.keyword",
           bool(check_static(js.replace("r.data.keywords", "r.data.keyword"), py)))
    expect("C2 app 把 ce.data.subs 改成 ce.data.items",
           bool(check_static(js.replace("ce.data.subs", "ce.data.items"), py)))
    expect("C3 app 不再消费 .n_pooled",
           bool(check_static(js.replace("k.n_pooled", "k.npooled"), py)))

    print("== 反证 D: 动态构造数据缺字段/错形状必须被抓 ==")
    kw = CONTRACTS[0]
    d1 = sample_response(kw)
    del d1["data"]["keywords"][0]["n_invalid"]
    expect("D1 构造数据缺字段", bool(check_dynamic(kw, d1)))
    expect("D2 数组位置不是数组",
           bool(check_dynamic(kw, {"ok": True, "data": {"keywords": "not-a-list"}})))
    expect("D3 条目不是对象",
           bool(check_dynamic(kw, {"ok": True, "data": {"keywords": ["plain-string"]}})))
    expect("D4 sub 清单被挪进 data (app 取 subs)",
           bool(check_dynamic(CONTRACTS[1], {"ok": True, "data": {"items": []}})))
    expect("D5 data 包裹型响应缺 data",
           bool(check_dynamic(kw, {"ok": True, "subs": []})))

    print("== 反证 E: 动态读路径对真响应形状放行 ==")
    for c in CONTRACTS:
        expect("E 放行 %s 的构造响应" % c["name"], not check_dynamic(c, sample_response(c)))

    print("== 反证 F: 缓存/失败态不变量逐条反证 (去掉任一条必须红) ==")
    for marker, label in FRESHNESS_MARKERS:
        mutated = js.replace(marker, "/* removed by selftest */")
        expect("F ★去掉 %s → 红" % label,
               mutated != js and bool(check_freshness(mutated)))
    return 0 if state["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true", help="只跑逆测 (不碰仓库文件)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    bad = run_repo()
    print("app「词表 / Sub」读链契约: %d 条 (工具 %s)"
          % (len(CONTRACTS), ", ".join(c["tool"] for c in CONTRACTS)))
    if bad:
        print("\n[FAIL] 契约不一致 %d 处:" % len(bad))
        for b in bad:
            print("  - " + b)
        return 1
    print("[OK] app 期望的字段名/数组层级与服务端产出一致 (静态 + 动态构造数据)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
