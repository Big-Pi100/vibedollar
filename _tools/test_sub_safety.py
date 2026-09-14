#!/usr/bin/env python3
"""触达助手 P1 — sub_safety 单测 (纯函数 + 在线检查)。

用法:
  python _tools/test_sub_safety.py            # 纯函数单测 (无需 DB / 网络)
  python _tools/test_sub_safety.py --live     # 追加: schema 落库 / 抽样 / 视图 (需 DB + 网络)

覆盖的**回归点** (都曾真实踩过):
  1. `_strip_kind` 不可用 `lstrip("t13_")` — 字符集语义会把以 1/3 开头的 base36 id 剥坏
     (仓库同类 bug: subname.norm_sub 的 lstrip("r/"))。
  2. 错相: L1 抽样与评论锚点刷新**绝不同轮** (20 的倍数 vs 30 的倍数+15)。
  3. 主口径是**评论**移除率, 且 `[deleted]`(作者自删) 不计入 sub 严格度。
  4. AutoMod 只在**帖子**侧可识别(removed_by_category), 且单独计。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline import sub_safety as ss  # noqa: E402
from vibedollar_v2.pipeline.sub_pull import comment_refresh_due  # noqa: E402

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


def test_strip_kind():
    print("== _strip_kind (前缀剥离不可用字符集语义) ==")
    ck(ss._strip_kind("t1_1abc") == "1abc", "t1_1abc → 1abc (不能被 lstrip 剥成 abc)")
    ck(ss._strip_kind("t3_1kx9z") == "1kx9z", "t3_1kx9z → 1kx9z")
    ck(ss._strip_kind("1abc") == "1abc", "裸 id 1abc 原样 (不得剥首字符)")
    ck(ss._strip_kind("3xyz") == "3xyz", "裸 id 3xyz 原样")
    ck(ss._strip_kind("t1_") == "", "t1_ → 空")
    ck(ss._strip_kind(None) == "", "None → 空")


def test_classify_comments():
    print("== classify_comments (主口径: 被移除; 自删单列) ==")
    rows = [
        {"body": "正常评论", "created_utc": 1700000000},                 # 09:53 UTC
        {"body": "[removed]", "created_utc": 1700000600},                # 被移除
        {"body": "x", "removal_reason": "spam", "created_utc": 1700000600},  # 有原因=被移除
        {"body": "[deleted]", "created_utc": 1700000600},                # 作者自删
        {"body": "", "created_utc": 0},
    ]
    r = ss.classify_comments(rows)
    ck(r["n"] == 5, f"n=5 (got {r['n']})")
    ck(r["removed"] == 2, f"removed=2 只数**被移除**, [deleted] 不算 (got {r['removed']})")
    ck(r["deleted"] == 1, f"deleted=1 单列 (got {r['deleted']})")
    ck(sum(r["hours"].values()) == 4, f"hours 只统计有时间的 4 条 (got {sum(r['hours'].values())})")


def test_classify_posts():
    print("== classify_posts (automod 单列 / flair 白拿) ==")
    rows = [
        {"removed_by_category": "automod_filtered", "selftext": "[removed]", "title": "t1"},
        {"removed_by_category": "deleted", "selftext": "x", "title": "t2"},
        {"removed_by": "mod", "selftext": "y", "title": "t3"},
        {"selftext": "[deleted]", "title": "t4"},
        {"selftext": "ok", "title": "t5", "link_flair_text": "Discussion"},
        {"selftext": "ok", "title": "[ Removed by reddit ]"},
    ]
    r = ss.classify_posts(rows)
    ck(r["n"] == 6, f"n=6 (got {r['n']})")
    ck(r["removed"] == 4, f"removed=4 (automod/deleted/mod/标题[ Removed) (got {r['removed']})")
    ck(r["automod"] == 1, f"automod=1 **单独计** (got {r['automod']})")
    ck(r["deleted"] == 1, f"deleted=1 只认 selftext/title == [deleted] (got {r['deleted']})")
    ck(r["flair_n"] == 1, f"flair_n=1 (got {r['flair_n']})")


def test_top_hours():
    print("== top_hours ==")
    ck(ss.top_hours({}) == [], "空 → []")
    ck(ss.top_hours({9: 5, 14: 9, 20: 9, 3: 1}) == [14, 20, 9],
       "按条数降序, 同数按小时升序取前 3")
    ck(len(ss.top_hours({1: 1, 2: 1, 3: 1, 4: 1}, k=2)) == 2, "k 生效")


def test_phase_offset():
    print("== 错相: L1 抽样与评论锚点刷新绝不同轮 ==")
    both = [t for t in range(1, 601) if ss.safety_due(t) and comment_refresh_due(t)]
    ck(both == [], f"1..600 无同轮 (撞轮={both[:5]})")
    ck(ss.safety_due(15) and ss.safety_due(45), "15/45 抽")
    ck(not ss.safety_due(30) and not ss.safety_due(0), "30/0 不抽")
    ck(comment_refresh_due(20) and not ss.safety_due(20), "20 只刷评论")
    ck(len([t for t in range(1, 1441) if ss.safety_due(t)]) == 48,
       "1440 轮/天 → 48 次抽样/天 (≈41 @tick70s)")


def test_labels():
    print("== confidence / strictness 阈值 ==")
    ck(ss.confidence_of(100) == "ok" and ss.confidence_of(30) == "ok", "n>=30 → ok")
    ck(ss.confidence_of(29) == "low" and ss.confidence_of(None) == "low", "n<30/None → low")
    ck(ss.strictness_of(None) == "unknown", "None → unknown")
    ck(ss.strictness_of(0.005) == "safe", "0.5% → safe")
    ck(ss.strictness_of(0.03) == "moderate", "3% → moderate")
    ck(ss.strictness_of(0.99) == "strict", "99% → strict")


def test_docstring_warning():
    print("== 工具文案不得把抽样率说成保证 ==")
    import inspect
    src = inspect.getsource(ss.safety_view)
    ck("不是安全保证" in src, "safety_view 的 note 含'不是安全保证'")
    ck("评论移除率 = 回帖主参考" in src, "note 标明主口径")


def test_gates_and_meta():
    print("== gates / meta_due (残留补齐部分) ==")
    ck(ss._gates({}) == [], "无政策字段 → 无门槛")
    g = ss._gates({"sr_restrict_commenting": True, "sr_restrict_posting": False,
                   "sr_link_flair_enabled": True})
    ck(len(g) == 2 and "限制评论" in g[0] and "flair" in g[1],
       f"限制评论 + 需选 flair 两条门槛 (got {g})")
    ck(ss.meta_due(None) is True, "从没取过 → due")
    import datetime
    ck(ss.meta_due(datetime.datetime.now()) is False, "刚取过 → 不 due")
    ck(ss.meta_due(datetime.datetime.now() - datetime.timedelta(days=31)) is True,
       "31 天前 → due (TTL 30 天)")
    ck(ss.SUB_META_TTL == 30 * 86400, "SUB_META_TTL = 30 天")


def test_plumbing_static():
    print("== 残留写入方是否接上 (源码断言; 运行时由 verify_p1_live 的 live 探针验证) ==")
    import inspect

    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    ck("link_flair_text" in inspect.getsource(ArcticShiftProvider._post_to_dict),
       "_post_to_dict 带出 link_flair_text → flair")
    ck("parent_id" in inspect.getsource(
        ArcticShiftProvider.fetch_subreddit_comments_roll),
       "评论滚动映射带出 parent_id")
    ck("flair" in inspect.getsource(post_store.upsert_posts),
       "upsert_posts 写 flair")
    ck("parent_id" in inspect.getsource(post_store.upsert_comments),
       "upsert_comments 写 parent_id (+ 老行只补空值)")


def test_l2_primitives():
    print("== L2 即时查原语 ==")
    import inspect
    ck("immediate" in inspect.getsource(ss.check_leads_now), "check_leads_now 标 mode=immediate")
    ck("leads" in inspect.signature(ss.refresh_leads).parameters,
       "refresh_leads 支持显式 leads (复用同一写回路径)")
    ck(int(ss.THREAD_CHECK_TTL) == 86400, "L2 TTL = 1 天")
    ck(int(ss.THREAD_CHECK_BATCH) == 100, "L2 批量 = 100/请求")


def live():
    print("== LIVE: schema ==")
    ok = ss.ensure_schema()
    ck(ok, "ensure_schema 成功")
    for t in ("sub_safety", "user_sub_ban"):
        c = ss._conn()
        try:
            row = c.execute("SELECT 1 FROM information_schema.tables "
                            "WHERE table_schema='public' AND table_name=?", (t,)).fetchone()
        finally:
            c.close()
        ck(bool(row), f"表 {t} 存在")
    for table, col in [("lead_pool", "thread_removed"), ("lead_pool", "thread_checked_at"),
                       ("api_keys", "reddit_username"),
                       ("delivered_log", "outreach_comment_id"),
                       ("comment_store", "parent_id"), ("post_store", "flair"),
                       ("sub_safety", "sr_restrict_commenting"),
                       ("sub_safety", "sr_link_flair_enabled"),
                       ("sub_safety", "sr_submit_text")]:
        c = ss._conn()
        try:
            row = c.execute("SELECT 1 FROM information_schema.columns "
                            "WHERE table_name=? AND column_name=?", (table, col)).fetchone()
        finally:
            c.close()
        ck(bool(row), f"列 {table}.{col} 存在")

    print("== LIVE: 社区政策元数据 (1 请求) ==")
    m = ss.sample_sub_meta("SaaS")
    if m is None:
        print("   [SKIP] 元数据取回 None (429/未匹配)")
    else:
        ss.upsert_meta("SaaS", m)
        v = ss.safety_view("SaaS")
        ck(v.get("rules_fetched_at") is not None, "rules_fetched_at 已落库")
        ck(isinstance(v.get("gates"), list), f"gates={v.get('gates')}")
        ck(v.get("rules_url", "").endswith("/about/rules/"), f"rules_url={v.get('rules_url')}")

    print("== LIVE: flair / parent_id 端到端探针 (写入→核验→删除, 不留残渣) ==")
    from vibedollar_v2.pipeline import post_store as ps
    c = ss._conn()
    try:
        ps.upsert_posts([{
            "post_id": "zzprobe1", "subreddit": "r/__probe__", "title": "probe",
            "body": "probe body", "author": "u/probe",
            "url": "https://www.reddit.com/r/__probe__/comments/zzprobe1/x/",
            "score": 1, "comments_count": 0, "created_utc": 1700000000,
            "flair": "ProbeFlair"}])
        ps.upsert_comments([{
            "comment_id": "zzprobe2", "text": "probe comment",
            "link_id": "t3_zzprobe1", "subreddit": "__probe__",
            "author": "u/probe",
            "permalink": "https://www.reddit.com/r/__probe__/comments/zzprobe1/x/zzprobe2/",
            "score": 0, "created_utc": 1700000000, "parent_id": "t3_zzprobe1"}])
        r1 = c.execute("SELECT flair FROM post_store WHERE post_id='zzprobe1'").fetchone()
        r2 = c.execute("SELECT parent_id FROM comment_store WHERE comment_id='zzprobe2'").fetchone()
        ck(r1 and (r1[0] == "ProbeFlair"), f"post_store.flair 落库 = {r1[0] if r1 else None}")
        ck(r2 and (r2[0] == "t3_zzprobe1"), f"comment_store.parent_id 落库 = {r2[0] if r2 else None}")
    finally:
        try:
            c.execute("DELETE FROM post_store WHERE post_id='zzprobe1'")
            c.execute("DELETE FROM comment_store WHERE comment_id='zzprobe2'")
            c.commit()
            left = c.execute("SELECT (SELECT count(*) FROM post_store WHERE post_id='zzprobe1') "
                             "+ (SELECT count(*) FROM comment_store WHERE comment_id='zzprobe2')"
                             ).fetchone()
            ck(int(left[0]) == 0, f"探针残渣 = {left[0]} (须为 0)")
        finally:
            c.close()

    print("== LIVE: due / view ==")
    d = ss.due_subs(3)
    ck(isinstance(d, list), f"due_subs 返回 list (n={len(d)})")
    if d:
        print(f"   首批到期: {[(x['sub'], x['tier'], x.get('rates_due'), x.get('meta_due')) for x in d]}")
    v = ss.safety_view("__not_a_real_sub__")
    ck(v.get("known") is False, "未抽过的 sub → known=False (不编造)")

    print("== LIVE: 抽样一个真实 sub (2 请求) ==")
    sub = (d[0]["sub"] if d else "SaaS")
    st = ss.sample_sub(sub)
    if st is None:
        print(f"   [SKIP] {sub} 抽样返回 None (429/空样本) — 非断言失败")
    else:
        ck(st["c_sample_n"] > 0, f"{sub}: 评论样本 {st['c_sample_n']} 条")
        ck(st["c_removal_rate"] is not None, f"评论移除率={st['c_removal_rate']}")
        ck(isinstance(st["top_hours"], list), f"时段={st['top_hours']}")
        print(f"   帖样本={st['p_sample_n']} 删帖率={st['p_removal_rate']} "
              f"automod={st['automod_rate']} flair={st['flair_rate']}")


def main():
    tests = [test_strip_kind, test_classify_comments, test_classify_posts, test_top_hours,
             test_phase_offset, test_labels, test_docstring_warning,
             test_gates_and_meta, test_plumbing_static, test_l2_primitives]
    for t in tests:
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
