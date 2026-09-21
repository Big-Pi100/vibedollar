#!/usr/bin/env python3
"""限流两件 owner 拍板项的**守卫测试** (2026-09-2x)。

覆盖:
  ① 超限语义按调用方分流 —— web(app) 保持非错误 (body 原样), agent/脚本
     置 MCP 结果层 isError=true; 逆测: 不许把 web 也置成 error。
  ② write 与 pipeline 桶额度**各一律 ×3** (write 15/30/60, pipeline 30/60/120), read 不动;
     守卫断言**代码常量 ↔ 文档表**一致。

跑法: python tests/test_rate_limit_caller_semantics_guards.py
(本地无 fastmcp 时自动跳过动态段, 静态段仍然跑 —— 与 test_g1_g8_guards 同风格)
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
sys.path.insert(0, str(ROOT))

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label + ((" -- " + detail) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


MCP = "vibedollar_v2/mcp_server.py"
DOC = "docs/core/03-product-billing.md"
APPJS = "site/js/app.js"
MCPJS = "site/js/mcp-client.js"


# ── 动态: mcp_server (需要 fastmcp; 缺了就跳过) ────────────────────────
try:
    import vibedollar_v2.mcp_server as M  # noqa: E402
    HAVE_M = True
except Exception as _e:  # noqa: BLE001
    HAVE_M = False
    _IMPORT_ERR = repr(_e)


def t_semantics_dynamic():
    """① 按调用方分语义 —— 动态。"""
    print("== ① 超限语义按调用方分流 (动态) ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp/导入失败: " + _IMPORT_ERR)
        return
    body = {"ok": True, "code": "unjudged_limit",
            "data": {"pending": [{"id": 1}], "source_status": "locked"}}

    import json as _json
    # call_tool 的返回类型必须是 ToolResult (FastMCP 要 .to_mcp_result()) —— web 也只是
    # is_error=False, body 在同一份 JSON content 里。
    web = M._limit_result(body, is_web=True)
    ck(type(web).__name__ == "ToolResult", "①web 也是 ToolResult (FastMCP 契约)")
    ck(web.is_error is False, "①逆测: web 路径 is_error=False (绝不置错)")
    ck(web.structured_content == body,
       "①web 带 structured_content (线上实测: 缺它会被 outputSchema 校验拒)")
    ck(M._limit_result(body, is_web=False).structured_content is None,
       "①agent(is_error) 不带 structured_content (跳过校验, 与既有行为一致)")
    wp = _json.loads(web.content[0].text)
    ck(wp == body and wp.get("ok") is True and wp["data"]["pending"],
       "①web body ok:true + 清单可见")

    # agent: ToolResult(isError=true), body 原样可解析
    ag = M._limit_result(body, is_web=False)
    ck(type(ag).__name__ == "ToolResult", "①agent 转成 ToolResult")
    ck(ag.is_error is True, "①agent 置 isError=true")
    parsed = _json.loads(ag.content[0].text)
    ck(parsed == body, "①agent content 与 web body **逐字段一致** (清单不丢)")
    ck(parsed.get("code") == "unjudged_limit", "①agent 可解析 code")

    # rate_limited 同规则
    rl = M.RateLimited({"ok": False, "code": "rate_limited", "bucket": "write",
                        "retry_after_s": 42, "limit": 15})
    a2 = M._rate_limited_result(rl)
    ck(a2.is_error is True, "①rate_limited agent isError=true")
    w2 = M._rate_limited_result(rl, is_web=True)
    ck(w2.is_error is False, "①逆测: rate_limited web 不置错 (结构化 body 能到 app)")
    ck(_json.loads(w2.content[0].text) == rl.body, "①rate_limited web body 原样保留")
    p2 = _json.loads(a2.content[0].text)
    ck(p2["code"] == "rate_limited" and p2["retry_after_s"] == 42 and p2["bucket"] == "write",
       "①agent rate_limited body 含 code/retry_after_s/bucket")

    # CallerFailure 经异常链 (FastMCP 会包一层) 仍可识别
    inner = M.CallerFailure(body)
    wrapped = RuntimeError("Error calling tool 'vibe_leads': x")
    wrapped.__cause__ = inner
    ck(M._caller_failure_of(wrapped) is inner, "①CallerFailure 能穿透包装异常")
    ck(M._caller_failure_of(ValueError("nope")) is None, "①逆测: 无关异常不被误判")


def t_is_web_dynamic():
    """① 调用方判定 —— 防伪 (别处 source 不能冒充 web)。"""
    print("== ① 调用方判定 / 防伪 ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp")
        return
    ck(M._caller_is_web("vibe_leads", {"source": "web"}) is True, "①web: vibe_leads+source=web")
    ck(M._caller_is_web("vibe_leads", {"source": " WEB "}) is True, "①web: 大小写/空白归一")
    ck(M._caller_is_web("vibe_leads", {}) is False, "①agent: 无 source")
    ck(M._caller_is_web("vibe_leads", {"source": "agent"}) is False, "①agent: source=agent")
    # 逆测: 别的工具的 source 参数与"调用方身份"无关, 传 web 也不许放行
    ck(M._caller_is_web("vibe_keyword_add_batch", {"source": "web"}) is False,
       "①逆测: vibe_keyword_add_batch 的 source=web 不算 app")
    ck(M._caller_is_web("vibe_keyword_add", {"source": "web"}) is False,
       "①逆测: vibe_keyword_add 的 source=web 不算 app")
    ck("vibe_leads" in M._WEB_CALLER_TOOLS, "①白名单含 vibe_leads")


def t_static_semantics():
    """① 静态: 转换点唯一 + 两条路径都在源码里。"""
    print("== ① 静态 (源码不变量) ==")
    s = src(MCP)
    ck("def _limit_result(" in s and "def _caller_is_web(" in s and "class CallerFailure" in s,
       "①三个新符号存在")
    ct = s.split("async def call_tool(")[1].split("mcp = _VibedollarMCP(")[0]
    ck("_caller_is_web(name, arguments)" in ct, "①call_tool 里判调用方")
    ck("_rate_limited_result(_rl, is_web=_web)" in ct, "①rate_limited 按调用方分流")
    ck("_caller_failure_of(_e)" in ct and "_limit_result(_cf.body, is_web=_web)" in ct,
       "①CallerFailure 分支按调用方 _web 决定 (不硬编码置错)")
    ck("_web = _caller_is_web(name, arguments)" in ct, "①call_tool 只算一次调用方")
    gate = s.split("if sent_rows:")[1].split("# 取候选")[0]
    ck('if src != "web":' in gate and "raise CallerFailure(_gate_body)" in gate,
       "①unjudged_limit: 非 web 才 raise")
    ck(gate.rstrip().endswith("return _gate_body"), "①web 路径原样 return body")
    ck("_gate_body" in gate and 'return {"ok": True' not in gate,
       "①web 返回的就是同一个 _gate_body (ok:true + 清单)")
    # mcp-client 会在 isError 时 throw —— 这是"web 不能置错"的根因, 必须仍成立
    cjs = src(MCPJS)
    ck("throw new McpToolError(name" in cjs and "if (result.isError)" in cjs,
       "①根因仍在: mcp-client.js 对 isError 会 throw (故 web 必须不置错)")


def t_write_x3():
    """② write 桶 ×3 —— 动态滑窗: free 15 过 / 16 拒 / 第 6 次不再撞。"""
    print("== ② write 桶 ×3 (动态滑窗) ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp")
        return
    ck(M._RATE_LIMIT == {"free": 15, "starter": 30, "pro": 60}, "②write 常量 = 15/30/60")
    ck(M._RATE_LIMIT_PIPELINE == {"free": 30, "starter": 60, "pro": 120}, "②pipeline 也 ×3 = 30/60/120")
    ck(M._RATE_LIMIT_READ == {"free": 120, "starter": 240, "pro": 480}, "②read 未动 = 120/240/480")

    orig_tier = M._tier_of
    try:
        M._RATE_HIST.clear()
        M._tier_of = lambda k: "free"
        k = "testkey_write_x3"
        # 旧故障场景: 逐词加 6 次 —— 新额度下不再失败
        for i in range(6):
            M._rate_limit(k, "write")
        ck(True, "②原故障场景: free 逐词 6 次全过")
        for i in range(6, 15):
            M._rate_limit(k, "write")
        used_ok = len(M._RATE_HIST[(k, "write", "agent")])
        ck(used_ok == 15, "②free write 连发 15 次全过", str(used_ok))
        try:
            M._rate_limit(k, "write")
            ck(False, "②第 16 次应被拒")
        except M.RateLimited as e:
            b = e.body
            ck(b["limit"] == 15 and b["used"] == 15 and b["bucket"] == "write",
               "②第 16 次被拒: limit=15 used=15 bucket=write", str(b))
            ck(b["code"] == "rate_limited" and b["ok"] is False, "②错误体 code/ok 正确")
            ck(1 <= b["retry_after_s"] <= 60, "②retry_after_s 在 [1,60]", str(b.get("retry_after_s")))
            ck(b["window_s"] == 60, "②window_s=60")
        # 逆测: 三桶独立 —— write 撞了 read/pipeline 不受影响
        M._rate_limit(k, "read")
        M._rate_limit(k, "pipeline")
        ck((k, "read", "agent") in M._RATE_HIST and (k, "pipeline", "agent") in M._RATE_HIST,
           "②逆测: write 撞限不影响 read/pipeline (独立计数)")
        # starter / pro
        M._RATE_HIST.clear()
        M._tier_of = lambda kk: "starter"
        for i in range(30):
            M._rate_limit(k, "write")
        try:
            M._rate_limit(k, "write")
            ck(False, "②starter 第 31 次应被拒")
        except M.RateLimited as e:
            ck(e.body["limit"] == 30, "②starter write = 30/60s", str(e.body.get("limit")))
        M._RATE_HIST.clear()
        M._tier_of = lambda kk: "pro"
        for i in range(60):
            M._rate_limit(k, "write")
        try:
            M._rate_limit(k, "write")
            ck(False, "②pro 第 61 次应被拒")
        except M.RateLimited as e:
            ck(e.body["limit"] == 60, "②pro write = 60/60s", str(e.body.get("limit")))
        # 未知档位回落 free (仍是 15)
        M._RATE_HIST.clear()
        M._tier_of = lambda kk: "weird"
        for i in range(15):
            M._rate_limit(k, "write")
        try:
            M._rate_limit(k, "write")
            ck(False, "②未知档位第 16 次应被拒")
        except M.RateLimited as e:
            ck(e.body["limit"] == 15, "②未知档位回落 free=15")
    finally:
        M._tier_of = orig_tier
        M._RATE_HIST.clear()


def t_pipeline_x3():
    """② pipeline 桶也 ×3 (2026-09-2x owner 拍板) —— 动态滑窗: free 30 过 / 31 拒。"""
    print("== ② pipeline 桶 ×3 (动态滑窗) ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp")
        return
    ck(M._RATE_LIMIT_PIPELINE == {"free": 30, "starter": 60, "pro": 120},
       "②pipeline 常量 = 30/60/120")
    orig_tier = M._tier_of
    try:
        M._RATE_HIST.clear()
        M._tier_of = lambda k: "free"
        k = "testkey_pipeline_x3"
        # 旧故障场景: free 档"领 20 条 + 逐条评 20 条"= 21 次调用 —— 新额度下不再被拒
        for i in range(21):
            M._rate_limit(k, "pipeline")
        ck(True, "②旧故障场景: free 档 21 次 pipeline 调用全过")
        for i in range(21, 30):
            M._rate_limit(k, "pipeline")
        ck(len(M._RATE_HIST[(k, "pipeline", "agent")]) == 30, "②free pipeline 连发 30 次全过")
        try:
            M._rate_limit(k, "pipeline")
            ck(False, "②第 31 次应被拒")
        except M.RateLimited as e:
            b = e.body
            ck(b["limit"] == 30 and b["used"] == 30 and b["bucket"] == "pipeline",
               "②第 31 次被拒: limit=30 used=30 bucket=pipeline", str(b))
            ck(1 <= b["retry_after_s"] <= 60, "②retry_after_s 在 [1,60]", str(b.get("retry_after_s")))
        # 逆测: 三桶独立 —— pipeline 撞了 write/read 不受影响
        M._rate_limit(k, "write")
        M._rate_limit(k, "read")
        ck((k, "write", "agent") in M._RATE_HIST and (k, "read", "agent") in M._RATE_HIST,
           "②逆测: pipeline 撞限不影响 write/read (独立计数)")
        # starter / pro
        M._RATE_HIST.clear()
        M._tier_of = lambda kk: "starter"
        for i in range(60):
            M._rate_limit(k, "pipeline")
        try:
            M._rate_limit(k, "pipeline")
            ck(False, "②starter 第 61 次应被拒")
        except M.RateLimited as e:
            ck(e.body["limit"] == 60, "②starter pipeline = 60/60s", str(e.body.get("limit")))
        M._RATE_HIST.clear()
        M._tier_of = lambda kk: "pro"
        for i in range(120):
            M._rate_limit(k, "pipeline")
        try:
            M._rate_limit(k, "pipeline")
            ck(False, "②pro 第 121 次应被拒")
        except M.RateLimited as e:
            ck(e.body["limit"] == 120, "②pro pipeline = 120/60s", str(e.body.get("limit")))
    finally:
        M._tier_of = orig_tier
        M._RATE_HIST.clear()


def t_doc_consistency():
    """② 代码常量 ↔ 文档表 (改一边不改另一边必红)。"""
    print("== ② 常量 ↔ 文档表 ==")
    doc = src(DOC)
    rx = re.compile(
        r"^\|\s*\*\*(free|starter|pro)\*\*\s*\|\s*\*{0,2}(\d+)\*{0,2}\s*/\s*60s\s*"
        r"\|\s*\*{0,2}(\d+)\*{0,2}\s*/\s*60s\s*\|\s*\*{0,2}(\d+)\*{0,2}\s*/\s*60s\s*\|", re.M)
    got = {}
    for m in rx.finditer(doc):
        got[m.group(1)] = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
    ck(len(got) == 3, "②文档 §11.2 三档额度表可解析", str(got))
    want = {"free": (15, 30, 120), "starter": (30, 60, 240), "pro": (60, 120, 480)}
    ck(got == want, "②文档表 == 代码常量 (write/pipeline/read)", str(got))
    if HAVE_M:
        ck(got == {t: (M._RATE_LIMIT[t], M._RATE_LIMIT_PIPELINE[t], M._RATE_LIMIT_READ[t])
                   for t in want}, "②文档表 == mcp_server._RATE_LIMIT* (断言常量↔文档)")
    # 逆测: 旧值 5 不该再作为"当前 free write 额度"出现
    ck(not re.search(r"free 档 write 桶 = \*\*5 req/60s\*\*", doc),
       "②逆测: 文档不再宣称 free write = 5")
    ck("**15 req/60s**" in doc, "②文档 G1 段已写 15 req/60s")


def t_app_retry():
    """③ 顺带: app 按 body 退避重试 (web 不再抛异常后的兜底)。"""
    print("== 顺带: app 按 retry_after_s 退避 ==")
    a = src(APPJS)
    m = a.split("async function mcpCallOnce(")[1].split("// ── 语言")[0]
    ck("res.code === 'rate_limited'" in m and "retry_after_s" in m,
       "③mcpCallOnce 按 body code/retry_after_s 重试")
    ck("retry < 1" in m, "③重试有次数上限 (只重试一次)")
    ck("sleep(" in m and "mcpCallOnce(name, args, retry + 1)" in m, "③按退避 sleep 后原样重试")


if __name__ == "__main__":
    for fn in (t_semantics_dynamic, t_is_web_dynamic, t_static_semantics,
               t_write_x3, t_pipeline_x3, t_doc_consistency, t_app_retry):
        fn()
    print()
    if FAILS:
        print("=== %d 条失败 ===" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        sys.exit(1)
    print("=== 全部通过 ===")
