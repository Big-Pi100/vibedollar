#!/usr/bin/env python3
"""触达监控 P2b — 单测 (纯函数) + 在线检查。

用法: python _tools/test_outreach_monitor.py [--live]

回归点:
  1. 「被删」与「自己删」必须分开 (存活率指标要看得出是谁删的)。
  2. 匹配只认**该用户自己的线索**: 帖级按 link_id、评论级按 parent_id, 不相关的评论不能算命中。
  3. 没填用户名 → 绝不能猜 (skipped=no_username)。
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline import outreach_monitor as om  # noqa: E402

PASS = 0
FAIL = 0


def ck(cond, label):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


def test_classify():
    print("== classify_state (被删 vs 自删 vs 存活) ==")
    ck(om.classify_state({"body": "hello"}) == om.S_ALIVE, "正常评论 → alive")
    ck(om.classify_state({"body": "[removed]"}) == om.S_REMOVED, "[removed] → removed(被删)")
    ck(om.classify_state({"body": "[deleted]"}) == om.S_SELF, "[deleted] → self_deleted(自己删)")
    ck(om.classify_state({"body": "x", "removal_reason": "spam"}) == om.S_REMOVED,
       "body 有内容但 removal_reason 非空 → removed")
    ck(om.classify_state({"body": ""}) == om.S_UNKNOWN, "空 body → unknown (不编造)")
    ck(om.classify_state({}) == om.S_UNKNOWN, "缺字段 → unknown")


def test_match():
    print("== match_comments (只认自己的线索) ==")
    leads = [
        {"id": 11, "post_id": "aaa", "comment_id": "", "url": "u1"},     # 帖级
        {"id": 12, "post_id": "bbb", "comment_id": "ccc", "url": "u2"},  # 评论级
        {"id": 13, "post_id": "", "comment_id": "", "url": "u3"},        # 没 id → 不可匹配
    ]
    comments = [
        {"id": "m1", "link_id": "t3_aaa", "parent_id": "t3_aaa", "body": "hi",
         "created_utc": 1700000000, "score": 3},                        # 命中帖级 11
        {"id": "m2", "link_id": "t3_bbb", "parent_id": "t1_ccc", "body": "yo",
         "created_utc": 1700000100, "score": 1},                        # 命中评论级 12
        {"id": "m3", "link_id": "t3_zzz", "parent_id": "t3_zzz", "body": "x",
         "created_utc": 1700000200},                                    # 无关 → 不命中
        {"id": "m4", "link_id": "t3_bbb", "parent_id": "t3_bbb", "body": "n",
         "created_utc": 1700000300},                                    # 在同帖但非回复目标评论
    ]
    hits = om.match_comments(comments, leads)
    got = {h["comment_id"]: (h["lead_id"], h["form"]) for h in hits}
    ck(got.get("m1") == (11, "post"), f"帖级命中 (got {got.get('m1')})")
    ck(got.get("m2") == (12, "comment"), f"评论级命中 (parent_id 优先, got {got.get('m2')})")
    ck("m3" not in got, "无关评论不命中")
    ck(got.get("m4") == (12, "post"),
       f"同帖另起一条评论也算触达 (帖级匹配, got {got.get('m4')})")
    ck(len(hits) == 3, f"总命中 3 条 (got {len(hits)})")
    ck(om.match_comments([], leads) == [], "空评论 → 空结果")
    ck(om.match_comments(comments, []) == [], "空线索 → 空结果")


def test_recheck_rhythm():
    print("== recheck_due_after (T+1/3/7 天) ==")
    now = time.time()
    ck(om.recheck_due_after(None, now - 2 * 86400, 1) is True, "发布 2 天未查过 → 该查")
    ck(om.recheck_due_after(None, now - 3600, 1) is False, "刚发布 1 小时 → 不查 (等 T+24h)")
    ck(om.recheck_due_after(now, now - 2 * 86400, 1) is False, "刚查过 → 不重复查 (TTL 1 天)")
    ck(om.recheck_due_after(now - 2 * 86400, now - 2 * 86400, 1) is True, "距上次查 >1 天 → 该查")
    ck(om.recheck_due_after(None, 0, 1) is False, "没有发布时间 → 不查")


def test_strip():
    print("== 前缀剥离 (不可用字符集语义) ==")
    ck(om._strip_kind("t1_1abc") == "1abc", "t1_1abc → 1abc")
    ck(om._strip_kind("1abc") == "1abc", "裸 id 原样 (不得剥首字符)")
    ck(om._strip_kind("t3_x") == "x", "t3_x → x")


def live():
    print("== LIVE: 无用户名必须是 skipped, 绝不猜 ==")
    r = om.discover_user("__no_such_key__", None)
    ck(r.get("skipped") in ("no_username", "no_unregistered_leads"),
       f"无用户名/无线索 → skipped={r.get('skipped')} (不编造)")

    print("== LIVE: recheck_due 形状 ==")
    rr = om.recheck_due(limit=10)
    ck(isinstance(rr, dict) and "checked" in rr, f"recheck_due → {rr}")

    print("== LIVE: mark_sent 的账号校验 ==")
    ms = om.mark_sent("__no_such_key__", 999999999)
    ck(ms.get("ok") is False, f"不存在的线索/账号 → ok=False ({ms.get('error')})")

    print("== LIVE: 真实账号 + 真线索 (只读校验, 不乱写) ==")
    c = om._conn()
    try:
        row = c.execute("SELECT d.id, d.api_key FROM delivered_log d "
                        "JOIN api_keys k ON k.api_key=d.api_key "
                        "WHERE k.account_kind IN ('test','internal') "
                        "ORDER BY d.id DESC LIMIT 1").fetchone()
        dup = c.execute("SELECT count(*) FROM delivered_log "
                        "WHERE outreach_comment_id IS NOT NULL").fetchone()
    finally:
        c.close()
    if not row:
        print("   [SKIP] 没有测试账号的交付线索")
        return
    did, key = row[0], row[1]
    prof = (om.__dict__ and None) or None  # noqa: F841
    from vibedollar_v2.pipeline import outreach_advice as oa
    p = oa.account_profile(key)
    print(f"   线索 {did} / 用户名={p.get('reddit_username') or '(未填)'}")
    ck(isinstance(dup[0], int), f"当前已登记触达行数 = {dup[0]} (字段存在且可查)")


def main():
    for t in (test_classify, test_match, test_recheck_rhythm, test_strip):
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
