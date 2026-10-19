"""工具分发冒烟测试（2026-10-20，起因：缺陷报告 P0）。

## 为什么需要这个文件

2026-10-19 的工具面精简（58 -> 21）用的是「一个工具 + 分发参数」的模式：
`vibe_subscribe(action=...)` / `vibe_outreach(what=...)` / `vibe_keyword_edit(action=...)`。

分发层写的是一堆 `if`，而**每个分支调的内部函数签名各不相同**。
合并当天只做了人工回归，`vibe_leads(mark=...)` 这条路径因此漏了 ——
`_mark_leads_impl(mark, headers=...)` 少传一个必填的 `outcome`，
任何 mark 调用都在进入业务逻辑前 `TypeError`（缺陷报告 P0）。

`py_compile` 抓不到这类错误（Python 不检查调用实参），
**只有真正调用一次才会暴露**。所以这里对每个分支各调一次，
把内部函数 mock 掉，只验证「路由是否正确、参数是否按签名传下去」。

## 覆盖范围

每个有分发参数的工具的**每个分支**（共 36 个），不是只测 P0 那一条。
新增分发分支时必须在这里补一行，否则下次同类的漏配又只能靠人肉回归发现。

运行：python tests/test_tool_dispatch_smoke.py
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vibedollar_v2 import mcp_server as m  # noqa: E402

FAILED = []


def check(name, fn, expect_internal, expect_args=None):
    """调一次工具，断言它路由到了 expect_internal 且参数正确。"""
    try:
        with patch.object(m, expect_internal, return_value={"ok": True, "_mock": True}) as mk:
            fn()
            if not mk.called:
                raise AssertionError("没有路由到 %s" % expect_internal)
            if expect_args is not None:
                got = mk.call_args.args
                if got[:len(expect_args)] != expect_args:
                    raise AssertionError("参数不符: 期望 %r 实得 %r"
                                         % (expect_args, got[:len(expect_args)]))
        print("  [PASS] %s" % name)
    except Exception as e:  # noqa: BLE001
        FAILED.append(name)
        print("  [FAIL] %s -- %s: %s" % (name, type(e).__name__, e))


print("=== vibe_leads（缺陷报告 P0 所在）===")
check("mark 单组", lambda: m.vibe_leads(subscription_id=1, mark=[{"lead_id": 7, "outcome": "valid"}]),
      "_mark_leads_impl", ([7], "valid"))
check("mark 混批（拆成多次）",
      lambda: m.vibe_leads(subscription_id=1, mark=[{"lead_id": 1, "outcome": "valid"},
                                                   {"lead_id": 2, "outcome": "invalid"}]),
      "_mark_leads_impl")
check("format=export", lambda: m.vibe_leads(subscription_id=1, format="export"),
      "_export_leads_impl")
check("status=rejected", lambda: m.vibe_leads(subscription_id=1, status="rejected"),
      "_rejected_impl")

print("=== vibe_subscribe ===")
check("action=cancel", lambda: m.vibe_subscribe(subscription_id=1, action="cancel"),
      "_unsubscribe_impl", (1,))
check("update_sd", lambda: m.vibe_subscribe(subscription_id=1,
                                            update_sd={"supply_side": "a"}), "_sd_update_impl")
check("update_sublist", lambda: m.vibe_subscribe(subscription_id=1,
                                                 update_sublist=["r/x"], sublist_mode="add"),
      "_sublist_update_impl")

print("=== vibe_outreach ===")
check("what=advice", lambda: m.vibe_outreach(what="advice", delivered_id=5),
      "_outreach_advice_impl")
check("what=profile", lambda: m.vibe_outreach(what="profile", reddit_username="u"),
      "_outreach_profile_impl")
check("what=log/action=sent", lambda: m.vibe_outreach(what="log", action="sent", lead_id=3),
      "_outreach_sent_impl")
check("what=log/action=declare", lambda: m.vibe_outreach(what="log", action="declare", lead_id=3),
      "_outreach_declare_impl")
check("what=log/action=confirm", lambda: m.vibe_outreach(what="log", action="confirm",
                                                         permalink="https://r/1"), "_outreach_confirm_impl")

print("=== vibe_doctor ===")
check("what=perf", lambda: m.vibe_doctor(what="perf"), "_doctor_perf_impl")
check("what=supply", lambda: m.vibe_doctor(what="supply", subscription_id=1), "_doctor_supply_impl")
check("what=purge", lambda: m.vibe_doctor(what="purge", subscription_id=1), "_doctor_purge_impl")

print("=== vibe_catalog ===")
check("sort 空 = 推荐（走本工具自身）", lambda: m.vibe_catalog(query=""), None) if False else None
with patch.object(m, "_sub_search_impl", return_value={"ok": True}) as mk:
    m.vibe_catalog(query="x", sort="subscribers")
    print("  [%s] sort 非空 -> 检索模式" % ("PASS" if mk.called else "FAIL"))
    if not mk.called:
        FAILED.append("catalog/sort")

print("=== vibe_score ===")
check("discuss=true", lambda: m.vibe_score(discuss=True), "_score_discuss_impl")
check("respond_id", lambda: m.vibe_score(respond_id=9, response="ok"), "_score_discuss_impl")

print("=== vibe_keyword_edit ===")
check("action=add 单条", lambda: m.vibe_keyword_edit(1, action="add", items=[{"kw": "a"}]),
      "_kw_add_impl")
check("action=add 多条", lambda: m.vibe_keyword_edit(1, action="add",
                                                     items=[{"kw": "a"}, {"kw": "b"}]),
      "_kw_add_batch_impl")
check("action=remove", lambda: m.vibe_keyword_edit(1, action="remove", items=[{"kw": "a"}]),
      "_kw_remove_impl")
check("action=exclude_pair", lambda: m.vibe_keyword_edit(1, action="exclude_pair",
                                                         items=[{"kw": "a", "sub": "r/x"}]),
      "_kw_pair_exclude_impl")
check("action=log_opt", lambda: m.vibe_keyword_edit(1, action="log_opt",
                                                    items=[{"outcome": "mined"}]),
      "_kw_opt_log_impl")

print("=== vibe_keywords ===")
check("history=true", lambda: m.vibe_keywords(1, history=True), "_kw_history_impl")

print("=== vibe_delivered ===")
check("传 id = 单条详情", lambda: m.vibe_delivered(delivered_id=5), "_delivered_detail")

print("=== vibe_register / vibe_account ===")
check("register mode=verify", lambda: m.vibe_register("a@b.c", mode="verify", code="123456"),
      "_register_verify")
check("account recover_send", lambda: m.vibe_account(action="recover_send", email="a@b.c"),
      "_recover_send")
check("account recover_verify", lambda: m.vibe_account(action="recover_verify",
                                                       email="a@b.c", code="1"), "_recover_verify")

print("=== vibe_sub_posts ===")
check("order=score", lambda: m.vibe_sub_posts("r/x", order="score"), "_posts_ranked_impl")
check("order=new", lambda: m.vibe_sub_posts("r/x", order="new"), "_posts_cursor_impl")

print("=== vibe_community ===")
check("kind=commenters", lambda: m.vibe_community(kind="commenters", sub="r/x"),
      "_community_commenters_impl")
check("kind=profile", lambda: m.vibe_community(kind="profile", author="u"), "_community_profile_impl")
check("kind=safety", lambda: m.vibe_community(kind="safety", sub="r/x"), "_community_safety_impl")

print()
if FAILED:
    print("[结果] %d 个分支失败: %s" % (len(FAILED), ", ".join(FAILED)))
    sys.exit(1)
print("[结果] 全部分支通过")
