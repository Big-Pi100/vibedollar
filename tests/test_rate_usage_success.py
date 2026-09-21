#!/usr/bin/env python3
"""**成功响应带本桶用量**（顶层 rate 对象）的守卫测试 —— 2026-09-2x owner 拍板。

owner 同轮的三条决定（本文件守第 ②③ 条，第 ① 条 = pipeline 桶 ×3 由
tests/test_rate_limit_caller_semantics_guards.py / test_doc_contract_guards.py 守）:
  ① pipeline 桶也 ×3 (free 30 / starter 60 / pro 120)；
  ② **成功响应带本桶 used**（本文件）；
  ③ rate_limited 的 web body **仍 ok:false**（owner 明确"不改"）—— 逆测在 ①i。

覆盖:
  ① 静态: 传值通道 (_RATE_SINK / set-before-call / finally reset) 与"只挂成功响应"。
  ② 动态: 真起一个 _VibedollarMCP + 一个 dict 返回的工具, 走**完整 FastMCP 链路** ——
     断言 used 递增、content 文本 == structured_content、限流路径不重复挂、形态不符原样返回。
     (这条是"传值方式"的实证: FastMCP 可能把工具丢进线程池/Task, context 是拷贝 —— 只有
      "set 之前就塞好的共享 dict + 原地 update" 才跨得过去。)

跑法: python tests/test_rate_usage_success.py
(本地无 fastmcp 时 ② 自动 SKIP, ① 静态段仍然跑)
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


MCP = "vibedollar_v2/mcp_server.py"
GUIDE = "docs/mcp-service-guide.md"
CORE = "docs/core/03-product-billing.md"
SKILL_B_EN = "publish/vibedollar-skill/references/billing.md"
SKILL_B_ZH = "publish/vibedollar-skill/references/billing.zh-CN.md"

try:
    import vibedollar_v2.mcp_server as M  # noqa: E402
    HAVE_M = True
    _IMPORT_ERR = ""
except Exception as _e:  # noqa: BLE001
    HAVE_M = False
    _IMPORT_ERR = repr(_e)


def t_static():
    print("== ① 静态不变量 (传值通道 + 只挂成功) ==")
    m = src(MCP)
    ck("_RATE_SINK: ContextVar" in m, "①a _RATE_SINK 是 ContextVar")
    ck("_RATE_SINK.set(_sink)" in m, "①b 有 set-before-call")
    ct = m.split("async def call_tool(")[1].split("mcp = _VibedollarMCP(")[0]
    ck("_sink: dict = {}" in ct and "_RATE_SINK.set(_sink)" in ct,
       "①c call_tool 先建**共享可变** sink 再调用")
    ck(ct.index("_RATE_SINK.set(_sink)") < ct.index("super().call_tool"),
       "①d set 发生在 super().call_tool **之前** (跨线程/Task 才可见)")
    ck("_RATE_SINK.reset(_tok)" in ct, "①e finally 里 reset (不泄漏到下一次调用)")
    ck('if _sink and not getattr(res, "is_error", False):' in ct
       and "_attach_rate_usage(res, _sink)" in ct,
       "①f 只对成功响应挂 (is_error 跳过)")
    rl = m.split("def _rate_limit(")[1].split("def _require_auth(")[0]
    for frag in ('"bucket": kind', '"tier": tier', '"limit": limit',
                 '"used": len(h)', '"remaining"', '"window_s"'):
        ck(frag in rl, "①g _rate_limit 原地写入 " + frag)
    at = m.split("def _attach_rate_usage(")[1].split("class _VibedollarMCP")[0]
    ck('merged["rate"] = dict(usage)' in at and "blk.text = text" in at,
       "①h 文本与 structured_content **同写** (两份数据一致)")
    ck("len(content) != 1" in at and '!= "text"' in at,
       "①i 形态不符 (非 dict / 多块 / 非 text) 原样返回, 宁可不挂")
    ck('separators=(",", ":")' in at and "ensure_ascii=False" in at,
       "①i2 重序列化风格 == FastMCP (紧凑 + 非 ASCII 原样) —— 防线上格式漂移")
    body = m.split("raise RateLimited({")[1].split("})")[0]
    ck('"ok": False' in body, "①j 决定③: rate_limited body 仍 ok:false (owner: 不改)")


def t_docs():
    print("== ① 文档面 (可判伪的对外口径) ==")
    g = src(GUIDE)
    ck("成功响应也带本桶用量" in g, "①k 指南写明成功响应带 rate")
    ck("rate" in g and "remaining" in g and "window_s" in g,
       "①l 指南给出 rate 字段名")
    c = src(CORE)
    ck("### 11.4c" in c and "成功响应也带本桶用量" in c, "①m core/03 §11.4c 专节")
    ck("_RATE_SINK" in c, "①n core/03 写明传值通道 _RATE_SINK")
    ck("test_rate_usage_success.py" in c, "①o core/03 指向本守卫")
    ck("读 `rate.remaining` 做 UI 提示" in c and "tests/test_app_rate_hint.py" in c,
       '①p core/03 §11.8-4 已登记"客户端提示已做" + 守卫名')
    for rel in (SKILL_B_EN, SKILL_B_ZH):
        s = src(rel)
        ck("rate" in s and "remaining" in s, "①q %s 写明 rate 契约" % rel)


def t_dynamic():
    print("== ② 全链路 (fastmcp): 成功挂 rate / 限流不重复挂 ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp/导入失败: " + _IMPORT_ERR)
        return
    import asyncio
    orig_tier = M._tier_of
    try:
        M._tier_of = lambda k: "free"
        M._RATE_HIST.clear()
        key = "guard_rate_success_%d" % time.time_ns()
        srv = M._VibedollarMCP("guard-rate-usage")

        @srv.tool()
        async def guard_probe() -> dict:
            M._rate_limit(key, "pipeline")
            return {"ok": True, "data": {"hello": 1}}

        @srv.tool()
        async def guard_probe_cn() -> dict:
            M._rate_limit(key, "pipeline")
            # 中文 + 非 ASCII: 证明我们**没有**改 FastMCP 的序列化风格
            return {"ok": True, "note": "中文提示 · emoji \U0001F680"}

        lim = M._RATE_LIMIT_PIPELINE["free"]
        r1 = asyncio.run(srv.call_tool("guard_probe", {}))
        ck(getattr(r1, "is_error", None) is False, "②a 成功响应 is_error=False")
        sc = getattr(r1, "structured_content", None)
        ck(isinstance(sc, dict), "②b 成功响应带 structured_content", type(sc).__name__)
        sc = sc or {}
        rate = sc.get("rate") or {}
        ck(rate.get("bucket") == "pipeline" and rate.get("tier") == "free"
           and rate.get("limit") == lim and rate.get("used") == 1
           and rate.get("remaining") == lim - 1 and rate.get("window_s") == 60,
           "②c rate = 本桶 bucket/tier/limit/used(=1)/remaining/window_s", rate)
        ck(sc.get("ok") is True and sc.get("data") == {"hello": 1},
           "②d 业务字段一个字没动")
        ck(json.loads(r1.content[0].text) == sc,
           "②e content 文本 == structured_content (两份一致)")
        r2 = asyncio.run(srv.call_tool("guard_probe", {}))
        ck((r2.structured_content.get("rate") or {}).get("used") == 2,
           "②f 第二次 used=2 (**含本次**)", r2.structured_content.get("rate"))
        # 把窗口填满 → 下一次必被拒
        dq = M._RATE_HIST[(key, "pipeline", "agent")]  # 2026-09-21: 桶键加了 channel
        now = time.time()
        while len(dq) < lim:
            dq.append(now)
        r3 = asyncio.run(srv.call_tool("guard_probe", {}))
        ck(getattr(r3, "is_error", None) is True, "②g 超限 → isError=true (agent 语义)")
        b3 = json.loads(r3.content[0].text)
        ck(b3.get("code") == "rate_limited" and "rate" not in b3,
           "②h 错误体自带 limit/used/retry_after_s, **不重复挂** rate", sorted(b3))
        ck(b3.get("used") == lim and b3.get("limit") == lim and b3.get("window_s") == 60,
           "②i 错误体字段与成功体同义 (used/limit/window_s)", b3)
        ck(1 <= b3.get("retry_after_s", 0) <= 60, "②j retry_after_s 在 [1,60]", b3.get("retry_after_s"))
        # 序列化风格必须**逐字节保持** FastMCP 原样 (紧凑 + ensure_ascii=False) ——
        # 否则这次改动会把全部 37 个工具的线上响应格式悄悄改掉 (纯无谓漂移)。
        M._RATE_HIST.clear()
        rc = asyncio.run(srv.call_tool("guard_probe_cn", {}))
        tc = rc.content[0].text
        ck(tc == json.dumps(rc.structured_content, ensure_ascii=False, separators=(",", ":")),
           "②k content 仍是紧凑风格 (separators=(',',':'))", tc[:80])
        ck("中文提示" in tc and "\\u4e2d" not in tc,
           "②l 非 ASCII 仍是原样 UTF-8 (ensure_ascii=False 未被改)", tc[:80])
        ck('"rate":{' in tc and tc.rstrip().endswith("}") and tc.count('"rate"') == 1,
           "②m rate 是顶层新增键 (只加一个, 形状正确)", tc[-120:])
    finally:
        M._tier_of = orig_tier
        M._RATE_HIST.clear()


def main():
    t_static()
    t_docs()
    t_dynamic()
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
