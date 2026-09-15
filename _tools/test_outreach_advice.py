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

def _repo_root():
    """定位仓库根 —— 本测试既能在本地 _tools/ 跑, 也能从业务机 /tmp 跑
    (业务机约定: 临时脚本放 /tmp, 不往 /opt/vibedollar/_tools 里塞东西)。
    判据: 同时有 vibedollar_v2/pipeline/outreach_advice.py 和 site/js/app-texts.js。"""
    import pathlib
    cands = []
    here = pathlib.Path(__file__).resolve()
    cands += [here.parent] + list(here.parents)
    cands.append(pathlib.Path.cwd())
    for p in cands:
        try:
            if ((p / "vibedollar_v2" / "pipeline" / "outreach_advice.py").is_file()
                    and (p / "site" / "js" / "app-texts.js").is_file()):
                return p
        except OSError:
            continue
    return here.parent.parent


REPO = _repo_root()
sys.path.insert(0, str(REPO))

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
    p = REPO / "site" / "js" / "app-texts.js"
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
    # 2026-09-14: 正文入任务书 (原实现只给标题 → 草稿只能泛泛而谈)
    ck("正文/评论摘录" in p and "we tried three" in p,
       "任务书带线索正文 (缺陷修复: 原来 record_lead_state 不 SELECT body)")
    ck("正文/评论摘录" not in oa.draft_prompt(
        {"subreddit": "SaaS", "title": "t", "body": ""}, None, "careful"),
       "无正文 → 不输出摘录行 (不硬编具体处境)")
    _long = oa.draft_prompt({"subreddit": "SaaS", "title": "t", "body": "x" * 9000},
                            None, "careful")
    _pre = "- 正文/评论摘录: "
    _line = [ln for ln in _long.splitlines() if ln.startswith(_pre)]
    ck(len(_line) == 1 and (len(_line[0]) - len(_pre)) == oa.DRAFT_BODY_EXCERPT,
       f"任务书摘录截断 = DRAFT_BODY_EXCERPT ({oa.DRAFT_BODY_EXCERPT}, 实 "
       f"{len(_line[0]) - len(_pre) if _line else 'none'})")


def test_rules_view():
    print("== 该社区归档规则 rules_view (形状取自线上真实返回) ==")
    # r/fashionreps 线上实测形状 (2026-09-14 归档): 顶层 raw/source/rules_url/fetched_at/structured
    fr = {"schema_version": 1, "source": "rules_api",
          "fetched_at": "2026-09-14 20:49:17", 
          "rules_url": "https://www.reddit.com/r/fashionreps/about/rules/",
          "raw": [{"priority": 0, "short_name": "No Advertisement unless Approved"}],
          "structured": {
              "bans": [
                  {"code": "no_selfpromo", "policy": "banned", "applies_to": "both",
                   "enforcement": "ban",
                   "evidence": "All advertisement or self-promotion MUST be approved by moderators or you will be banned."},
                  {"code": "no_low_effort", "policy": "unknown", "evidence": "no low effort"},
              ],
              "gates": {"min_account_age_days": 30, "min_karma": None,
                        "min_comment_karma": None, "min_link_karma": None,
                        "selfpromo_ratio_pct": None, "negative_karma_moderated": None},
              "scope": None}}
    rv = oa.rules_view(fr)
    ck(rv["available"] is True, "raw 非空 → available=True")
    ck(rv["source"] == "rules_api", f"出处 = rules_api (实 {rv['source']})")
    ck(rv["url"].endswith("/about/rules/"), "带规则页链接 (快照必须可回溯)")
    ck(rv["gates"].get("gate_account_age") == 30,
       f"门槛按 **code** 作键: gate_account_age=30 (实 {rv['gates']})")
    ck([b["code"] for b in rv["bans"]] == ["no_selfpromo"],
       "第一批只留 no_selfpromo —— no_low_effort 不进判定也不进卡片 (决策 #6)")
    ck(rv["selfpromo_policy"] == "banned", "自我推广三态 = banned (决策 #2)")
    ck(any(e["code"] == "no_selfpromo" and e["enforcement"] == "ban"
           for e in rv["enforcement_notes"]), "enforcement 上卡片 (决策 #5)")
    ck(rv["bans"][0]["evidence"].startswith("All advertisement"),
       "带规则**原文片段** (决策 #4)")

    # 负数门槛值: 归档说"有门槛"但没给数值 ("stated" —— 实测 40+ 个 sub 是这样)
    st = {"raw": [{"priority": 0}], "structured": {"bans": [],
          "gates": {"min_account_age_days": "stated", "min_karma": "10"}}}
    rv2 = oa.rules_view(st)
    ck(rv2["gates_stated"] == ["gate_account_age"],
       f"'stated' 不当数值也不丢弃 → gates_stated (实 {rv2['gates_stated']})")
    ck(rv2["gates"].get("gate_karma") == 10, "数字字符串 '10' 能归一成 10")
    ck(oa._as_int("stated") is None and oa._as_int("30") == 30
       and oa._as_int(None) is None and oa._as_int(True) is None,
       "_as_int: 只认干净十进制 (避免 stated 被当成 0 或真值)")

    # 阴性缓存 (归档明确无规则) —— **未知, 不是"没有限制"**
    neg = {"raw": [], "source": "rules_api", "missing": True,
           "rules_url": "https://www.reddit.com/r/CorporateTV/about/rules/",
           "fetched_at": "2026-09-15 11:30:04",
           "structured": {"bans": [], "gates": {"min_karma": None,
                           "min_account_age_days": None}}}
    rv3 = oa.rules_view(neg)
    ck(rv3["available"] is False and rv3["missing"] is True,
       "missing:true → available=False (卡片必须显示「未知」)")
    ck(rv3["url"], "无规则也要给规则页链接 (让用户自己去看)")
    rv4 = oa.rules_view(None, "")
    ck(rv4["available"] is False and rv4["source"] == "none", "读不到 → source=none")
    rv5 = oa.rules_view(None, "some description text")
    ck(rv5["available"] is False and rv5["source"] == "submit_text",
       "归档没抓到但说明区有文本 → 出处 = submit_text (仍然 available=False)")


def test_rules_verdict():
    print("== 归档规则 → 判定 (决策 #1 唯一硬 blocker / 决策 #2 三态) ==")
    clean_l1 = {"known": True, "comment_removal_rate": 0.01, "confidence": "ok",
                "restrict_commenting": False, "link_flair_enabled": False}
    clean_l2 = {"removed": False, "locked": False, "archived": False,
                "dup_delivered": False, "stale": False}
    l3ok = oa.l3_check(oa.drafts_for("post")[0]["text"])
    l4ok = {"reddit_username": "someone", "reddit_karma": 500,
            "reddit_account_age_days": 900}

    # 验收 §三.1 黄金样例: r/fashionreps 门槛 30 天, L4 账号只有 5 天 → **blocker**
    fr = {"available": True, "source": "rules_api", "gates": {"gate_account_age": 30},
          "selfpromo_policy": "unknown"}
    v = oa.build_verdict(clean_l1, clean_l2, l3ok,
                         {"reddit_username": "u", "reddit_karma": 50,
                          "reddit_account_age_days": 5}, fr)
    ck(v["verdict"] == oa.V_NO
       and any(b["code"] == "acct_age_block" for b in v["blockers"]),
       f"账号 5 天 < 门槛 30 天 → 别回 + acct_age_block (实 {v['verdict']}/{v['blockers']})")
    _b = [b for b in v["blockers"] if b["code"] == "acct_age_block"][0]
    ck(_b.get("need") == 30 and _b.get("have") == 5,
       "blocker 带 {need}/{have} 两个参数 (界面要渲染「要 30 你有 5」)")

    # 达标 → 不否决
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok, fr)
    ck(v["verdict"] != oa.V_NO and not v["blockers"], "账号 900 天 ≥ 30 → 不否决")

    # 验收 §三.1 后半: L4 **未填** → unknowns (不猜)
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, {}, fr)
    ck(v["verdict"] == oa.V_CARE
       and any(u["code"] == "gate_unverifiable" for u in v["unknowns"]),
       "门槛存在但账号信息未填 → gate_unverifiable (不猜、也不说可以回)")

    # karma 门槛
    kr = {"available": True, "gates": {"gate_karma": 100}}
    v = oa.build_verdict(clean_l1, clean_l2, l3ok,
                         {"reddit_username": "u", "reddit_karma": 20,
                          "reddit_account_age_days": 900}, kr)
    ck(v["verdict"] == oa.V_NO
       and any(b["code"] == "karma_block" for b in v["blockers"]),
       "karma 20 < 门槛 100 → karma_block")

    # "stated": 归档说"有门槛"但没给数值 → 不许当 blocker, 也不许当"过了"
    sd = {"available": True, "gates": {}, "gates_stated": ["gate_account_age"]}
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok, sd)
    ck(not v["blockers"]
       and any(u["code"] == "gate_unverifiable" for u in v["unknowns"]),
       "门槛只有 'stated' → 不产 blocker, 转 gate_unverifiable")

    # 决策 #2 + 验收 §三.2: no_selfpromo
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok,
                         {"available": True, "selfpromo_policy": "banned"})
    ck(v["verdict"] == oa.V_CARE
       and any(r["code"] == "rule_no_selfpromo" for r in v["reasons"]),
       "policy=banned → 谨慎回 + rule_no_selfpromo (降级是提示, 不是否决)")
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok,
                         {"available": True, "selfpromo_policy": "conditional"})
    ck(v["verdict"] == oa.V_OK
       and any(r["code"] == "rule_selfpromo_conditional" for r in v["reasons"]),
       f"policy=conditional → **不降级**(中性) (实 {v['verdict']})")
    ck(not v["blockers"], "conditional **不产生 blocker** (决策 #2 / 验收 §三.2)")

    # r/SaaS 实测: 同一 sub 同时有 banned + conditional 两条 (applies_to 不同 → 没被合并)
    saas = {"available": True, "selfpromo_policy": "conditional"}
    v = oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok, saas)
    ck(v["verdict"] == oa.V_OK, "r/SaaS 型(混装) → 不得降级为别回/谨慎回")

    # 规则段缺失 / 空 → 判定与既有行为一致 (向后兼容: 第 5 参数可省)
    ck(oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok)["verdict"] == oa.V_OK,
       "不传 rules 时行为不变 (可省参数, 既有调用不受影响)")
    ck(oa.build_verdict(clean_l1, clean_l2, l3ok, l4ok, None)["verdict"] == oa.V_OK,
       "rules=None 安全")


def test_rules_i18n_and_prompt():
    print("== 规则段的界面契约 (决策 #4/#5/#7) ==")
    import pathlib
    import re as _re
    p = REPO / "site" / "js" / "app-texts.js"
    src = p.read_text(encoding="utf-8")

    # 验收 §三.3: available=false → 「未知」, **禁止**「无限制」
    m = _re.search(r"'out\.rule\.unknown':\s*\{\s*zh:\s*\"([^\"]*)\"", src)
    _zh = m.group(1) if m else ""
    ck("未知" in _zh, f"无数据时卡片文案含「未知」 (实 {_zh[:24]!r})")
    ck(bool(_zh) and "无限制" not in _zh,
       "**绝不**出现「无限制」(归档缺失 ≠ 该社区没有限制) —— 验收 §三.3")

    # 出处标签三种 (决策 #5): 规则归档 / 说明区 / 无数据 —— 且不暴露技术来源 (决策 #7)
    for _k in ("srcApi", "srcSubmit", "srcNone"):
        ck(bool(_re.search(r"'out\.rule\." + _k + r"':\s*\{\s*zh:\s*\"[^\"]+\",\s*en:\s*\"[^\"]+\"", src)),
           f"出处标签 out.rule.{_k} 有 zh+en")
    _blob = src[src.index("'out.rule.srcApi'"):src.index("'out.rule.srcApi'") + 1500]
    ck("LLM" not in _blob and "正则" not in _blob and "regex" not in _blob.lower(),
       "出处标签**不暴露** LLM/正则等技术来源 (决策 #7)")

    # 任务书: 有归档 → 要点 + 原文片段 + 快照标注 + 规则页链接
    lead = {"subreddit": "fashionreps", "title": "t", "body": "b", "kw": "k"}
    rv = oa.rules_view({"raw": [{"priority": 0}], "source": "rules_api",
                        "fetched_at": "2026-09-14 20:49:17",
                        "rules_url": "https://www.reddit.com/r/fashionreps/about/rules/",
                        "structured": {"bans": [{"code": "no_selfpromo", "policy": "banned",
                                                 "enforcement": "ban",
                                                 "evidence": "No advertisement unless approved."}],
                                       "gates": {"min_account_age_days": 30}}})
    pr = oa.draft_prompt(lead, None, "careful", [], rv)
    ck("归档快照" in pr, "任务书标注「归档快照」(规则会变: r/SaaS 归档 7 条 vs 当前 11 条)")
    ck("https://www.reddit.com/r/fashionreps/about/rules/" in pr, "任务书带规则页链接")
    ck("No advertisement unless approved." in pr, "任务书带规则**原文片段** (决策 #4)")
    ck("30" in pr and "账号年龄" in pr, "任务书带该社区门槛数值")

    # 任务书: 无归档 → 明说「未知」, 不许写成"没有限制"
    pr2 = oa.draft_prompt(lead, None, "careful", [],
                          oa.rules_view(None, ""))
    ck("未知" in pr2, "无规则归档 → 任务书明说「未知」")
    ck("没有限制" not in pr2, "无规则归档 → **不写**「没有限制」(验收 §三.3 同口径)")

    # 归档里没命中这 4 类 → 也不能读成"没限制"
    pr3 = oa.draft_prompt(lead, None, "careful", [],
                          oa.rules_view({"raw": [{"priority": 0}],
                                         "structured": {"bans": [], "gates": {}}}))
    ck("没命中" in pr3, "4 类都没命中 → 明说「这只是没命中, 不等于没有限制」")


def test_l3_service_offers():
    print("== L3 第 8 条: 不得承诺代为审阅/制作/赠送 (决策 #3) ==")
    for _t, _lbl in (("i'll review it", "I'll review it"),
                     ("happy to build this for you", "happy to build this for you"),
                     ("DM me and I'll test it", "DM me and I'll test it")):
        ck("no_service_offers" in oa.l3_check(_t)["failed"],
           f"抓到服务要约: {_lbl}")
    ck(oa.l3_check("Happy to share what finally worked for us.")["pass"],
       "**happy to share 不算服务要约** (否则 12 句模板会被自己误杀)")
    ck(any(r.startswith("**不承诺代为审阅") for r in oa.DRAFT_RULES),
       "草稿硬约束同步加了第 8 条 (决策 #3: 任务书与自检同一套)")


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
    # 2026-09-14: 回执必须带线索正文 (全文 ≤40000, 同 vibe_leads) + 来源
    ck(isinstance(res.get("body"), str), "回执含 body 字段")
    ck(len(res.get("body") or "") <= oa.DRAFT_BODY_CAP,
       f"body 不超上限 {oa.DRAFT_BODY_CAP} (实 {len(res.get('body') or '')})")
    ck(res.get("body_source") in ("snapshot", "lead_pool", "post_store", "comment_store",
                                  "empty"),
       f"body_source 可追溯 = {res.get('body_source')!r}")
    if (res.get("body") or "").strip():
        ck("正文/评论摘录" in (res.get("draft_prompt") or ""),
           f"有正文 → 任务书含摘录 (body {len(res['body'])} 字符, 来源 {res.get('body_source')})")
    else:
        ck("正文/评论摘录" not in (res.get("draft_prompt") or ""),
           "无正文 → 任务书不含摘录行")
    # include_body=False (2026-09-14 owner): app 端口径 —— 不查不回传正文, 省首屏流量
    nb = oa.advise(key, did, include_body=False)
    ck(nb.get("body") == "" and nb.get("body_source") == "omitted",
       f"include_body=False → body 空 + body_source=omitted (实 {nb.get('body_source')!r})")
    ck("正文/评论摘录" not in (nb.get("draft_prompt") or ""),
       "include_body=False → 任务书不带摘录 (流量真的省下来了)")
    ck(bool(nb.get("drafts")) and nb.get("verdict") == res.get("verdict"),
       "include_body=False 不影响判定与草稿 (只是不带正文)")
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
    # ── 验收 §三.1~#3: **黄金样例**用线上真数据 (不是构造) ──
    ck(isinstance(res.get("rules"), dict) and "available" in res["rules"],
       f"回执带 rules 段 (available={ (res.get('rules') or {}).get('available') })")
    _fr = oa.read_sub_rules("fashionreps")
    ck(_fr.get("available") is True and _fr["gates"].get("gate_account_age") == 30,
       f"黄金样例 r/fashionreps: 归档门槛 30 天 (实 gates={_fr.get('gates')})")
    _clean_l1 = {"known": True, "comment_removal_rate": 0.01, "confidence": "ok",
                 "restrict_commenting": False, "link_flair_enabled": False}
    _clean_l2 = {"removed": False, "locked": False, "archived": False,
                 "dup_delivered": False, "stale": False}
    _l3ok = oa.l3_check(oa.drafts_for("post")[0]["text"])
    _v = oa.build_verdict(_clean_l1, _clean_l2, _l3ok,
                          {"reddit_username": "u", "reddit_karma": 100,
                           "reddit_account_age_days": 5}, _fr)
    ck(_v["verdict"] == oa.V_NO
       and any(b["code"] == "acct_age_block" for b in _v["blockers"]),
       f"验收 §三.1: r/fashionreps + 账号 5 天 → 别回 ({_v['verdict']}/{_v['blockers']})")
    _sa = oa.read_sub_rules("SaaS")
    ck(_sa.get("selfpromo_policy") == "conditional",
       f"验收 §三.2: r/SaaS 归档=有条件允许推广 (实 {_sa.get('selfpromo_policy')})")
    _v2 = oa.build_verdict(_clean_l1, _clean_l2, _l3ok,
                           {"reddit_username": "u", "reddit_karma": 100,
                            "reddit_account_age_days": 999}, _sa)
    ck(_v2["verdict"] == oa.V_OK and not _v2["blockers"],
       f"验收 §三.2: r/SaaS **不得**被降级 (实 {_v2['verdict']})")
    # 验收 §三.3: 归档"无规则"的 sub → available=False + 规则页链接 (界面显示「未知」)
    c2 = oa._conn()
    try:
        _negrow = c2.execute("SELECT display_name FROM sub_catalog "
                             "WHERE rules_json->>'missing'='true' LIMIT 1").fetchone()
    finally:
        c2.close()
    if _negrow:
        _neg = oa.read_sub_rules(tuple(_negrow)[0])
        ck(_neg.get("available") is False and bool(_neg.get("url")),
           f"验收 §三.3: r/{tuple(_negrow)[0]} 归档无规则 → available=False + 规则页链接 "
           f"(界面按「未知」渲染, 绝不显示「无限制」)")
    # 验收 §三.4: 服务要约草稿必须被 L3 第 8 条抓出 (真路径: advise 的 draft 参数)
    _so = oa.advise(key, did, draft="Happy to review your setup if you want.")
    ck("no_service_offers" in ((_so.get("draft_check") or {}).get("failed") or []),
       f"验收 §三.4: 服务要约草稿被 L3 抓出 "
       f"({(_so.get('draft_check') or {}).get('failed')})")
    bad = oa.advise(key, 999999999)
    ck(bad.get("ok") is False, "不存在的 id → ok=False (不抛)")
    ck(oa.advise("__no_such_key__", did).get("ok") is False,
       "别人的 key 读不到这条 → ok=False (归属校验)")


def main():
    for t in (test_word_count, test_l3, test_drafts, test_verdict_matrix,
              test_codes_and_variants, test_draft_prompt_and_check,
              test_rules_view, test_rules_verdict, test_rules_i18n_and_prompt,
              test_l3_service_offers):
        t()
    if "--live" in sys.argv:
        live()
    print(f"\n{'=' * 46}\n  通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
