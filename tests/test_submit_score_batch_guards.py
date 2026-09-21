#!/usr/bin/env python3
"""vibe_submit_score 批量路径的**守卫测试** (2026-09-2x, §11.8-5 owner 选 (b))。

覆盖 (每题: 动态 + 静态 + 逆测):
  ① 一次传 20 条 → 归一后 20 条全部可落库 (不丢条), errors 为空;
  ② 逆测: 非法 verdict / 不存在的 lead_id / 非对象条目 → 该条进 errors
     (**带 index + code**), **不影响**其余条目;
  ③ 超上限 → 结构化错误 (code/max_batch/got/suggested_calls/partial=False),
     且**整单拒绝** (校验发生在开库/写库之前 —— 静态断言顺序);
  ④ 桶计数: 一次调用 = **1 个 pipeline token** (不论条数) —— 动态滑窗复现
     10 过 / 11 拒, 并断言工具内部只在入口鉴权计一次。
  ⑤ 文档一致性: docs/core/03 §11 + mcp-service-guide + skill 与代码常量对齐。

跑法: python tests/test_submit_score_batch_guards.py
(本地无 fastmcp 时动态段自动 SKIP, 纯函数段与静态段仍然跑 —— 与
 test_g1_g8_guards.py / test_rate_limit_caller_semantics_guards.py 同风格)

真库端到端 (落库行数/口径) 走远程临时 PG 装置, 不在本文件里 (见报告 §线上实测)。
"""
from __future__ import annotations

import os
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
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


from vibedollar_v2.pipeline import score_batch as SB  # noqa: E402

MCP = "vibedollar_v2/mcp_server.py"
DOC = "docs/core/03-product-billing.md"
GUIDE = "docs/mcp-service-guide.md"
SKILL_EN = "publish/vibedollar-skill/SKILL.md"
SKILL_ZH = "publish/vibedollar-skill/SKILL.zh-CN.md"

try:
    import vibedollar_v2.mcp_server as M  # noqa: E402
    HAVE_M = True
    _IMPORT_ERR = ""
except Exception as _e:  # noqa: BLE001
    HAVE_M = False
    _IMPORT_ERR = repr(_e)


def _fn_src():
    """vibe_submit_score 的函数体源码 (从 docstring 结束到下一个 @mcp.tool)。"""
    s = src(MCP)
    body = s.split("def vibe_submit_score(")[1]
    return body.split("@mcp.tool()")[0]


# ── ① 一次 20 条: 归一不丢条 ─────────────────────────────────────────
def t_batch20():
    print("== 1. 一次传 20 条 → 全部可落库 (归一不丢条) ==")
    scores = [{"id": 1000 + i, "verdict": "relevant" if i % 2 else "irrelevant",
               "score": 90 - i, "reason": f"reason {i}"} for i in range(20)]
    ok, errs = SB.parse_scores(scores)
    ck(len(ok) == 20 and len(errs) == 0, "1.a 20 条全部归一成功, errors 为空",
       f"ok={len(ok)} errs={len(errs)}")
    ck(len(ok) + len(errs) == len(scores), "1.b 并集 == 输入条数 (不丢条)")
    ck([x["index"] for x in ok] == list(range(20)), "1.c index 保序 (0..19)")
    ck(sum(1 for x in ok if x["verdict"] == "relevant") == 10,
       "1.d verdict 归一正确 (10 relevant)")
    ck(ok[0]["id"] == 1000 and ok[19]["id"] == 1019, "1.e id 解析正确")
    # 逆测: 逐条调用才是问题 —— 20 条若逐条提交就是 20 次调用 (本工具一次到位)
    ck(SB.batch_receipt(20)["calls"] == 1,
       "1.f 逆测: 20 条仍算 1 次调用 (不是 20 次)")


# ── ② 逐条归因: 坏条目进 errors 且不影响其余 ─────────────────────────
def t_isolate():
    print("== 2. 逆测: 坏条目只坏自己 (errors 不吞 + 带 index/code) ==")
    scores = [
        {"id": 1, "verdict": "relevant"},
        {"id": 2, "verdict": "MAYBE"},            # 非法 verdict
        {"id": 999999, "verdict": "relevant"},    # 不存在的 lead_id (归一合法)
        {"verdict": "relevant"},                  # 缺 id
        "not-a-dict",                             # 非对象
        {"id": "abc", "verdict": "relevant"},     # id 非整数
        {"id": 0, "verdict": "irrelevant"},       # id <= 0
        {"id": 8, "verdict": "irrelevant"},
    ]
    ok, errs = SB.parse_scores(scores)
    ck(len(ok) == 3, "2.a 合法条目照常通过 (3 条)", f"ok={len(ok)}")
    ck([x["id"] for x in ok] == [1, 999999, 8], "2.b 合法 id 逐个保留 (含不存在的)")
    ck(len(errs) == 5, "2.c 非法条目全部进 errors (5 条)", f"errs={len(errs)}")
    ck(len(ok) + len(errs) == len(scores), "2.d 并集 == 输入 (一条不吞)")
    codes = {e["index"]: e["code"] for e in errs}
    ck(codes.get(1) == "bad_verdict", "2.e index=1 → bad_verdict", codes)
    ck(codes.get(3) == "bad_id", "2.f index=3 (缺 id) → bad_id", codes)
    ck(codes.get(4) == "bad_item", "2.g index=4 (非对象) → bad_item", codes)
    ck(codes.get(5) == "bad_id", "2.h index=5 (id 非整数) → bad_id", codes)
    ck(codes.get(6) == "bad_id", "2.i index=6 (id<=0) → bad_id", codes)
    ck(all("index" in e and "err" in e for e in errs),
       "2.j 每条 error 都有 index + err (说得清是哪条/为什么)")
    ck(all("id" in e for e in errs), "2.k 每条 error 都带 id 键 (定位线索)")
    ck([e for e in errs if e["code"] == "bad_verdict"][0]["id"] == 2,
       "2.k2 bad_verdict 错误回显了原始 id (=2)")
    # "不存在的 lead_id" 是**归一合法**的 —— 它在 DB 阶段才被拒 (not_yours),
    # 这一层不越权判断 (否则要连库)。断言这个分工没被写反。
    ck(2 not in [e["index"] for e in errs],
       "2.l 不存在的 lead_id 不在解析层被拒 (归 DB 层 not_yours)")


def t_reason_outcome():
    print("== 2b. 字段归一 (reason 截断 / outcome / score) ==")
    ok, errs = SB.parse_scores([{"id": 5, "verdict": " ReLeVaNt ",
                                 "score": "77", "reason": "x" * 900,
                                 "outcome": "VALID"}])
    ck(not errs and ok[0]["verdict"] == "relevant", "2b.a verdict 大小写/空白归一")
    ck(ok[0]["score"] == 77, "2b.b score 字符串 → int")
    ck(len(ok[0]["reason"]) == SB.REASON_MAX == 800, "2b.c reason 截到 800")
    ck(ok[0]["outcome"] == "valid", "2b.d outcome 归一 (供顺手标记)")
    ok2, _ = SB.parse_scores([{"id": 6, "verdict": "relevant", "score": "abc"}])
    ck(ok2[0]["score"] == 0, "2b.e 非数字 score 回落 0 (不炸整条)")


# ── ③ 上限: 结构化错误 + 整单拒绝 ────────────────────────────────────
def t_lead_id_alias():
    print("== 2c. lead_id 兼容别名 ==")
    ok, errs = SB.parse_scores([{"lead_id": 42, "verdict": "relevant"}])
    ck(not errs and bool(ok) and ok[0]["id"] == 42, "2c.a lead_id 作为 id 的别名被接受", errs)
    ok2, _ = SB.parse_scores([{"id": 7, "lead_id": 42, "verdict": "relevant"}])
    ck(bool(ok2) and ok2[0]["id"] == 7, "2c.b 同时给 id 与 lead_id → id 优先")
    ok3, e3 = SB.parse_scores([{"lead_id": "x", "verdict": "relevant"}])
    ck(not ok3 and e3[0]["code"] == "bad_id", "2c.c 逆测: lead_id 非整数仍是 bad_id")
    # 文档 (docs/core/03 §11.5-3 / mcp-service-guide 工具表) 必须写明这个别名
    ck("lead_id" in _fn_src(), "2c.d 工具 docstring 写明 lead_id 兼容别名")


def t_cap():
    print("== 3. 单次上限 → 结构化错误 (整单拒绝) ==")
    ck(SB.MAX_SCORES_PER_CALL_DEFAULT == 100, "3.a 默认上限 = 100")
    os.environ.pop("VIBE_MAX_SCORES_PER_CALL", None)
    ck(SB.max_scores_per_call() == 100, "3.b 无 env 时 = 100")
    os.environ["VIBE_MAX_SCORES_PER_CALL"] = "50"
    ck(SB.max_scores_per_call() == 50, "3.c env 可覆盖 (=50)")
    os.environ["VIBE_MAX_SCORES_PER_CALL"] = "0"
    ck(SB.max_scores_per_call() == 100, "3.d 逆测: 非法值 (0) 回落 100")
    os.environ["VIBE_MAX_SCORES_PER_CALL"] = "junk"
    ck(SB.max_scores_per_call() == 100, "3.e 逆测: 非数字回落 100")
    os.environ.pop("VIBE_MAX_SCORES_PER_CALL", None)

    err = SB.batch_too_large_error(237, 100)
    ck(err["ok"] is False, "3.f ok=False")
    ck(err["code"] == "batch_too_large", "3.g code=batch_too_large")
    ck(err["max_batch"] == 100 and err["got"] == 237, "3.h max_batch/got 回显")
    ck(err["suggested_calls"] == 3, "3.i 建议拆几次 (ceil(237/100)=3)")
    ck(err["partial"] is False, "3.j partial=False (一条都不写)")
    ck(err["bucket"] == "pipeline", "3.k bucket=pipeline")
    ck("token" in err["bucket_note"] and "1" in err["bucket_note"],
       "3.l bucket_note 明说'本次仍占 1 个 token'")
    ck("3" in err["hint"], "3.m hint 给出拆成几次")
    ck(SB.batch_too_large_error(100, 100)["suggested_calls"] == 1,
       "3.n 边界: 恰好等于上限不算超 (suggested=1)")


def t_cap_static():
    print("== 3b. 静态: 上限校验在开库/写库之前 (故无部分落库) ==")
    fn = _fn_src()
    ck("_sb.max_scores_per_call()" in fn, "3b.a 函数体用 single-source 上限")
    ck('return _sb.batch_too_large_error(' in fn, "3b.b 超限 return 结构化错误")
    i_cap = fn.index("_sb.max_scores_per_call()")
    i_ret = fn.index("_sb.batch_too_large_error(")
    i_db = fn.index("_init_db()")
    i_wr = fn.index("UPDATE api_keys SET last_active_at")
    ck(i_cap < i_ret < i_db, "3b.c 顺序: 取上限 → 判超限 → 才开库",
       f"{i_cap}/{i_ret}/{i_db}")
    ck(i_ret < i_db < i_wr, "3b.d 顺序: 拒绝发生在任何写库之前 (整单拒绝)")
    ck(fn.count("INTO delivered_log") == 1
       and fn.index("INTO delivered_log") > i_ret,
       "3b.e 唯一的 delivered_log 写点在拒绝之后 (不可能被拒绝调用写脏)")


# ── ④ 桶计数: 一次调用 = 1 token ─────────────────────────────────────
def t_bucket_static():
    print("== 4. 桶计数 (静态) ==")
    fn = _fn_src()
    ck("_require_auth_pipeline(headers)" in fn, "4.a 入口走 pipeline 桶")
    ck(fn.count("_require_auth_pipeline(") == 1, "4.b 只在入口鉴权一次 (不在循环里)")
    ck("_rate_limit(" not in fn, "4.c 逆测: 函数内不再手动计次 (逐条计次的旧写法)")
    ck(fn.count("for s in _ok_items") == 1, "4.d 整批一个循环 = 一次调用")
    ck('"bucket_tokens": 1' in src("vibedollar_v2/pipeline/score_batch.py"),
       "4.e 响应回执声明 bucket_tokens=1")


def t_bucket_dynamic():
    print("== 4b. 桶计数 (动态滑窗: free N 过 / N+1 拒, N = 服务端额度) ==")
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp/导入失败: " + _IMPORT_ERR)
        return
    import time as _t
    # 2026-09-2x: pipeline 桶与 write 同幅 ×3 (原 10/20/40) —— 断言值随口径更新,
    # 但下面的滑窗用例**从常量取 N**, 以后再调额度不用改这里。
    ck(M._RATE_LIMIT_PIPELINE == {"free": 30, "starter": 60, "pro": 120},
       "4b.a pipeline 桶 = 30/60/120 (2026-09-2x ×3)")
    _lim = M._RATE_LIMIT_PIPELINE["free"]
    k = "__guard_pipeline_%d" % _t.time_ns()
    # 预置档位缓存 → _tier_of 不查库 (离线可跑)
    M._RATE_TIER_CACHE[k] = ("free", _t.time())
    # 2026-09-21: 桶键加了 channel —— 键是 (api_key, kind, channel), 不是两元组
    M._RATE_HIST.pop((k, "pipeline", "agent"), None)
    okc, rejected = 0, None
    for i in range(_lim + 1):
        try:
            M._rate_limit(k, "pipeline")
            okc += 1
        except M.RateLimited as rl:
            rejected = rl.body
            break
    ck(okc == _lim, "4b.b %d 次放行 (=free pipeline 额度)" % _lim, okc)
    ck(rejected is not None and rejected["code"] == "rate_limited",
       "4b.c 第 %d 次抛结构化 RateLimited" % (_lim + 1))
    ck(rejected and rejected["used"] == _lim and rejected["limit"] == _lim
       and rejected["bucket"] == "pipeline",
       "4b.d 拒绝体 used=limit=%d/bucket=pipeline" % _lim, rejected)
    ck(rejected and rejected["retry_after_s"] >= 1,
       "4b.e 带 retry_after_s (客户端可退避)")
    # 关键口径: 计数单位是**调用**, 与"这次塞了几条"无关 —— 一次 batch(20 条)
    # 与一次 batch(1 条) 在桶里都是 1 个占位。
    ck(len(M._RATE_HIST[(k, "pipeline", "agent")]) == _lim,
       "4b.f 窗口内恰好 %d 个占位 (调用数, 不是条目数)" % _lim)
    M._RATE_HIST.pop((k, "pipeline", "agent"), None)
    M._RATE_TIER_CACHE.pop(k, None)


# ── ⑤ 文档一致性 ─────────────────────────────────────────────────────
def t_docs():
    print("== 5. 文档一致性 (代码常量 ↔ 文档 ↔ skill) ==")
    d = src(DOC)
    ck("一次调用 = 1" in d or "1 个 pipeline token" in d,
       "5.a docs/core/03 §11 写明'一次调用 = 1 token'")
    ck("领 20 条 + 一次评 20 条" in d and "2 次" in d,
       "5.b §11 UX 判定改为'领 20 条 + 一次评 20 条 = 2 次 pipeline 调用'")
    ck("逐条调用才会发生" in d,
       "5.c 旧'每批必被拒一次'已标注为'逐条调用才会发生'")
    ck("batch_too_large" in d, "5.d 文档写明超限结构化错误 code")
    ck("100" in d and "VIBE_MAX_SCORES_PER_CALL" in d, "5.e 文档写明上限与 env")
    g = src(GUIDE)
    ck("一次调用 = 1" in g or "一次调用=1" in g, "5.f mcp-service-guide 同步批量口径")
    for rel in (SKILL_EN, SKILL_ZH):
        sk = src(rel)
        ck("100" in sk and ("pipeline token" in sk or "pipeline 调用" in sk),
           f"5.g {rel} 写明'一次调用 = 1 token / 最多 100 条'")
    ck("15 · 30 · 60" in src(SKILL_EN) and "15 · 30 · 60" in src(SKILL_ZH),
       "5.l skill 写桶额度与代码一致 (write x3 = 15/30/60)")
    ck("一次调用 = 1 个 pipeline token" in _fn_src()
       or "一次调用 = 1 个 token" in _fn_src(),
       "5.h 工具 docstring 写明一次调用 = 1 token")
    ck("VIBE_MAX_SCORES_PER_CALL" in _fn_src(), "5.i docstring 写明 env 覆盖")
    ck("vibe_leads(subscription_id=SID, limit=20)" in _fn_src(),
       "5.j docstring 有可复制的最小示例 (领 N + 一次回传)")
    ck("batch_too_large" in _fn_src(), "5.k docstring 写明超限错误体")


def main():
    t_batch20()
    t_isolate()
    t_reason_outcome()
    t_lead_id_alias()
    t_cap()
    t_cap_static()
    t_bucket_static()
    t_bucket_dynamic()
    t_docs()
    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}:")
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
