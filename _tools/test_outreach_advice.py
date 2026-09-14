#!/usr/bin/env python3
"""触达建议 P2 — 单测 (纯函数) + 在线检查。

用法:
  python _tools/test_outreach_advice.py          # 纯函数 (无需 DB/网络)
  python _tools/test_outreach_advice.py --live   # 追加: 真实线索 → 完整建议

回归点:
  1. 6 个草稿模板**必须全部通过 L3 自检** (含"先帮到人"启发式) —— 否则等于给客户递违规草稿。
  2. 无数据**不得**判成"可以回" (unknowns → 谨慎回)。
  3. L2 一票否决 (已删/已锁/已归档/已被别家拿到/社区限制评论)。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vibedollar_v2.pipeline import outreach_advice as oa  # noqa: E402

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


def test_word_count():
    print("== word_count ==")
    ck(oa.word_count("") == 0, "空串 = 0")
    ck(oa.word_count("one two three") == 3, "英文按空白分词")
    ck(oa.word_count("你好 世界") == 4, "中文逐字计")
    ck(oa.word_count("We hit 同样的坑") == 2 + 4, "中英混排相加")


def test_l3():
    print("== L3 内容自检 ==")
    ck(oa.l3_check("What does your current setup look like? Happy to share.")["pass"],
       "问句 + 给价值 → 过")
    bad = oa.l3_check("Check out our product! http://x.com SIGN UP NOW DM ME")
    ck(not bad["pass"], f"推销+链接+喊话 → 不过 ({bad['failed']})")
    ck("no_link" in bad["failed"] and "no_pitch" in bad["failed"], "分别命中 no_link / no_pitch")
    ck("length" in oa.l3_check("word " * 30)["failed"], f"30 词 → 超长 ({oa.word_count('word ' * 30)})")
    ck("no_clickbait" in oa.l3_check("You won't believe this one trick")["failed"], "点击诱饵")
    ck("no_shouting" in oa.l3_check("THIS IS ALL CAPS TEXT HERE")["failed"], "全大写")
    ck("emoji" in oa.l3_check("nice work 🎉🎉🎉")["failed"], "emoji 超 1")
    ck(oa.l3_check("Good point. What made you go that way?")["pass"], "接住对方 + 追问 → 过")


def test_drafts():
    print("== 草稿模板 (2 形态 × 3 变体) ==")
    for form in ("post", "comment"):
        ds = oa.drafts_for(form)
        ck(len(ds) == oa.DRAFT_VARIANTS, f"{form}: {oa.DRAFT_VARIANTS} 个变体")
        ck(all(oa.word_count(d["text"]) <= oa.DRAFT_MAX_WORDS for d in ds),
           f"{form}: 全部 ≤{oa.DRAFT_MAX_WORDS} 词")
        ck(all(oa.l3_check(d["text"])["pass"] for d in ds), f"{form}: 全部通过 L3 (关键回归)")
        ck(all(d.get("why_code") for d in ds), f"{form}: 每个都带 why_code (为什么这样写)")
    ck(oa.drafts_for("nope") == oa.drafts_for("post"), "未知形态兜底为 post")
    ck(oa.draft_form_for({"comment_id": "abc"}) == "comment", "有 comment_id → 回评论")
    ck(oa.draft_form_for({"comment_id": ""}) == "post", "无 comment_id → 回帖")


def test_verdict_matrix():
    print("== 判定合成 (四层 → 一个结论) ==")
    clean_l1 = {"known": True, "comment_removal_rate": 0.01, "confidence": "ok",
                "restrict_commenting": False, "link_flair_enabled": False}
    clean_l2 = {"removed": False, "locked": False, "archived": False,
                "dup_delivered": False, "stale": False}
    l4ok = {"reddit_username": "someone", "reddit_karma": 500,
            "reddit_account_age_days": 900}
    l3ok = oa.l3_check(oa.drafts_for("post")[0]["text"])

    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok)
    ck(v["verdict"] == oa.V_OK, f"全清 → 可以回 (got {v['verdict']})")
    ck(not v["blockers"] and not v["unknowns"], "无 blocker/unknown")

    for key, label in (("removed", "帖子已删"), ("locked", "已锁定"), ("archived", "已归档")):
        l2 = dict(clean_l2)
        l2[key] = True
        v = oa.build_verdict(clean_l1, l2, l3ok, l4ok)
        ck(v["verdict"] == oa.V_NO and v["blockers"], f"{label} → 别回 (一票否决)")
    l2 = dict(clean_l2)
    l2["dup_delivered"] = True
    ck(oa.build_verdict(clean_l1, l2, l3ok, l4ok)["verdict"] == oa.V_NO, "已被别家拿到 → 别回")

    l1c = dict(clean_l1)
    l1c["restrict_commenting"] = True
    ck(oa.build_verdict(l1c, clean_l2, l3ok, l4ok)["verdict"] == oa.V_NO, "社区限制评论 → 别回")

    l1h = dict(clean_l1)
    l1h["comment_removal_rate"] = 0.5
    v = oa.build_verdict(l1h, clean_l2, l3ok, l4ok)
    ck(v["verdict"] == oa.V_CARE and any(r["code"] == "c_rate_hard" for r in v["reasons"]),
       "移除率 50% → 谨慎回 + c_rate_hard (不否决)")

    v = oa.build_verdict(None, clean_l2, l3ok, l4ok)
    ck(v["verdict"] == oa.V_CARE and v["unknowns"], "**无 sub 数据 → 谨慎回 + unknowns** (不编造)")

    l2s = dict(clean_l2)
    l2s["stale"] = True
    l2s["checked_at"] = "2026-09-13 10:00:00"
    v = oa.build_verdict(clean_l1, l2s, l3ok, l4ok)
    ck(v["verdict"] == oa.V_CARE and any(u["code"] == "l2_stale" for u in v["unknowns"]),
       "L2 查过但过期 → 谨慎回 + l2_stale(带 at)")

    l2n = dict(clean_l2)
    l2n["stale"] = True
    l2n["checked_at"] = None
    v = oa.build_verdict(clean_l1, l2n, l3ok, l4ok)
    ck(any(u["code"] == "l2_unchecked" for u in v["unknowns"]),
       "L2 从没查过 → l2_unchecked (不渲染成 'checked at ,' 残句)")

    v = oa.build_verdict(clean_l1, clean_l2, l3ok, {})
    ck(v["verdict"] == oa.V_CARE and any(u["code"] == "l4_missing" for u in v["unknowns"]),
       "账号未填 → 谨慎回 + l4_missing")

    v = oa.build_verdict(clean_l1, clean_l2, l3ok,
                         {"reddit_username": "x", "reddit_karma": 3})
    ck(v["verdict"] == oa.V_CARE and any(r["code"] == "karma_low" for r in v["reasons"]),
       "karma 3 → 谨慎回 + karma_low")

    v = oa.build_verdict(clean_l1, clean_l2, {"pass": False, "failed": ["no_pitch"]}, l4ok)
    ck(v["verdict"] == oa.V_CARE and any(r["code"] == "l3_failed" for r in v["reasons"]),
       "草稿不过检 → 谨慎回 + l3_failed")

    # 服务端只回 code + 参数 (R14): 断言文案里没有中文散文
    import json as _json
    blob = _json.dumps(oa.build_verdict(None, clean_l2, l3ok, None), ensure_ascii=False)
    ck(not any('\u4e00' <= ch <= '\u9fff' for ch in blob),
       "判定结果里**不含中文散文** (只回 code+参数 —— 否则英文界面中英混杂)")


def test_codes_and_variants():
    print("== 草稿变体 + code <-> i18n 契约 ==")
    texts = 0
    for form in ("post", "comment"):
        ds = oa.drafts_for(form)
        ck(len(ds) == oa.DRAFT_VARIANTS, f"{form}: {oa.DRAFT_VARIANTS} 个变体")
        ck(all(oa.word_count(d["text"]) <= oa.DRAFT_MAX_WORDS for d in ds),
           f"{form}: 全部 ≤{oa.DRAFT_MAX_WORDS} 词")
        ck(all(oa.l3_check(d["text"])["pass"] for d in ds), f"{form}: 全部过 L3")
        ck(all(d.get("why_code") for d in ds), f"{form}: 每个都带 why_code")
        texts += len(ds)
    uniq = {d["text"] for f in ("post", "comment") for d in oa.drafts_for(f)}
    ck(len(uniq) == texts, f"{texts} 句**互不相同** (owner: 别每张卡同一句)")

    starts = [oa.draft_start_index(i, oa.DRAFT_VARIANTS) for i in range(3450, 3458)]
    ck(len(set(starts)) >= 3, f"相邻线索默认草稿不同 → 轮转生效 (starts={starts})")

    import pathlib
    import re
    p = pathlib.Path(__file__).resolve().parent.parent / "site" / "js" / "app-texts.js"
    src = p.read_text(encoding="utf-8")
    miss = []
    total = 0
    for _grp, codes in oa.CODES.items():
        for code in codes:
            total += 1
            pat = (r"'out\.r\." + re.escape(code)
                   + r"':\s*\{\s*zh:\s*\"[^\"]+\",\s*en:\s*\"[^\"]+\"\s*\}")
            if not re.search(pat, src):
                miss.append(code)
    ck(not miss, f"{total} 个 code 在 app-texts.js 里都有 zh+en (缺: {miss})")

    # why_code 同样只回 code (R14): 草稿对象里不得有中文散文
    import json as _json2
    blob2 = _json2.dumps(oa.drafts_for("post") + oa.drafts_for("comment"), ensure_ascii=False)
    ck(not any('\u4e00' <= ch <= '\u9fff' for ch in blob2),
       "草稿对象里**不含中文散文** (why 已改成 why_code)")
    miss2 = [c for c in oa.DRAFT_WHY_CODES
             if not re.search(r"'out\.d\." + re.escape(c)
                              + r"':\s*\{\s*zh:\s*\"[^\"]+\",\s*en:\s*\"[^\"]+\"\s*\}", src)]
    ck(not miss2, f"{len(oa.DRAFT_WHY_CODES)} 个 why_code 在 app-texts.js 里都有 zh+en (缺: {miss2})")


def test_draft_prompt_and_check():
    print("== 给 agent 的写作任务书 (few-shot 12 句) + 成稿复核 ==")
    lead = {"subreddit": "SaaS", "title": "Looking for a tool", "body": "we tried three",
            "kw": "saas", "comment_id": ""}
    p = oa.draft_prompt(lead, {"known": True, "comment_removal_rate": 0.19,
                               "link_flair_enabled": True}, "careful",
                        [{"code": "c_rate_care", "rate": 19}])
    ck("≤18" in p, "任务书含字数硬约束")
    ck("不推销" in p and "不点击诱饵" in p and "先帮到人" in p, "任务书含全部关键约束")
    ck("Looking for a tool" in p, "任务书带线索标题 (贴题的原料)")
    ck("19%" in p, "任务书带该社区评论移除率")
    ck("c_rate_care" in p, "任务书带判定理由 code")
    ck(all(d["text"] in p for f in ("post", "comment") for d in oa.drafts_for(f)),
       "**12 句范例全部载入** (owner: 作为案例放进 prompt)")
    ck(p.count("# ") >= 2, "范例按形态分组 (帖下评论 / 评论下回复)")


def live():
    print("== LIVE: 真实线索完整建议 ==")
    c = oa._conn()
    try:
        r = c.execute("SELECT d.id, d.api_key FROM delivered_log d "
                      "JOIN api_keys k ON k.api_key=d.api_key "
                      "WHERE k.account_kind IN ('test','internal') ORDER BY d.id DESC LIMIT 1"
                      ).fetchone()
    finally:
        c.close()
    if not r:
        print("   [SKIP] 没找到测试账号的交付线索")
        return
    did, key = r[0], r[1]
    res = oa.advise(key, did)
    ck(res.get("ok") is True, f"advise(delivered_id={did}) 成功")
    ck(isinstance(res.get("draft_prompt"), str) and len(res["draft_prompt"]) > 400,
       f"返回 draft_prompt 任务书 ({len(res.get('draft_prompt') or '')} 字符)")
    ck(res.get("draft_check") is None, "不传 draft → draft_check 为 None")
    # 成稿复核: 坏草稿必须被抓, 好草稿必须过
    bad = oa.advise(key, did, draft="Check out our product at https://x.com — DM me now!")
    ck(bool((bad.get("draft_check") or {}).get("failed")),
       f"坏草稿被抓: {(bad.get('draft_check') or {}).get('failed')}")
    good_text = "What does your current setup look like? Happy to share what worked for us."
    good = oa.advise(key, did, draft=good_text)
    ck((good.get("draft_check") or {}).get("pass") is True, "好草稿通过复核")
    ck(res.get("verdict") in (oa.V_OK, oa.V_CARE, oa.V_NO),
       f"verdict = {res.get('verdict')} ({res.get('verdict_zh')})")
    ck(isinstance(res.get("drafts"), list) and len(res["drafts"]) == oa.DRAFT_VARIANTS,
       "返回 3 个草稿")
    ck(all(oa.l3_check(d["text"])["pass"] for d in res.get("drafts") or []), "返回的草稿全过 L3")
    ck("layers" in res and "evidence_level" in res, "四层明细 + 证据分层都在")
    print(f"   结论={res.get('verdict_zh')}  形态={res.get('draft_form_zh')}")
    print(f"   blockers={res.get('blockers')}")
    print(f"   reasons={res.get('reasons')}")
    print(f"   unknowns={res.get('unknowns')}")
    print(f"   草稿[0]={res['drafts'][0]['text']}")
    bad = oa.advise(key, 999999999)
    ck(bad.get("ok") is False, "不存在的 id → ok=False (不抛)")
    ck(oa.advise("__no_such_key__", did).get("ok") is False,
       "别人的 key 读不到这条 → ok=False (归属校验)")


def main():
    for t in (test_word_count, test_l3, test_drafts, test_verdict_matrix,
              test_codes_and_variants, test_draft_prompt_and_check):
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
