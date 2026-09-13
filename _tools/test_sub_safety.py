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
                       ("comment_store", "parent_id"), ("post_store", "flair")]:
        c = ss._conn()
        try:
            row = c.execute("SELECT 1 FROM information_schema.columns "
                            "WHERE table_name=? AND column_name=?", (table, col)).fetchone()
        finally:
            c.close()
        ck(bool(row), f"列 {table}.{col} 存在")

    print("== LIVE: due / view ==")
    d = ss.due_subs(3)
    ck(isinstance(d, list), f"due_subs 返回 list (n={len(d)})")
    if d:
        print(f"   首批到期: {[(x['sub'], x['tier']) for x in d]}")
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
             test_phase_offset, test_labels, test_docstring_warning]
    for t in tests:
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
