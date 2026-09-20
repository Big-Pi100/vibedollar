#!/usr/bin/env python3
"""G1-G8 + 数据质量三处的**守卫测试** (2026-09-19)。

每题至少两条: 静态 (源码/契约不变量) + 动态 (真调函数) + 逆测 (旧行为不再出现)。
需要 fastmcp 的 MCP 侧断言走源码层 (本地无 fastmcp), 纯函数直接跑。
跑法:  python tests/test_g1_g8_guards.py
"""
from __future__ import annotations

import pathlib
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
PM = "vibedollar_v2/pipeline/product_match.py"
OA = "vibedollar_v2/pipeline/outreach_advice.py"
MRG = "scripts/merge_sub_rules.py"

from vibedollar_v2.pipeline import outreach_advice as oa  # noqa: E402
from vibedollar_v2.pipeline import product_match as pm  # noqa: E402


def t_g1():
    print("== G1 限流结构化 + batch 下一步 ==")
    s = src(MCP)
    ck("class RateLimited" in s, "G1a RateLimited 异常类存在")
    ck("retry_after_s" in s and "bucket" in s.split("class RateLimited")[1][:2000],
       "G1a 限流错误体带 retry_after_s")
    ck("_rate_limited_result" in s and "ToolResult(" in s, "G1a 限流转结构化 ToolResult")
    rl = s.split("\ndef _rate_limit(")[1].split("\ndef _require_auth(")[0]
    ck("raise RateLimited(" in rl, "G1a _rate_limit 抛 RateLimited")
    ck("raise ValueError(" not in rl, "G1a 逆测: _rate_limit 里没有裸 ValueError")
    ck("except RateLimited:" in rl, "G1a RateLimited 不会被宽 except 吞掉")
    steps = pm.TOOL_STEPS
    ck("vibe_keyword_add_batch" in steps[pm.CONFIG_MISSING_KEYWORDS],
       "G1b next_steps 推 batch 工具")
    ck("vibe_keyword_add (" not in steps[pm.CONFIG_MISSING_KEYWORDS],
       "G1b 逆测: 不再推逐词 vibe_keyword_add(")


def v_avail_note():
    rj = {"missing": True, "raw": [], "structured": {
        "bans": [{"code": "no_selfpromo", "policy": "unknown", "evidence": "x"}],
        "topic_bans": [], "process": [], "content_form": [], "gates": {},
        "scope": None}}
    return oa.rules_view(rj)["available_note"]


def _rules(gates=None, bans=None, stated=None):
    return {"available": True, "gates": gates or {}, "gates_stated": stated or [],
            "bans": bans or [], "selfpromo_policy": None, "gate_evidence": {},
            "enforcement_notes": [], "scope": None,
            "gates_unavailable": oa.GATES_UNAVAILABLE}


def t_g2g3():
    print("== G2/G3 publish_verdict ==")
    strict = _rules(gates={"gate_karma": 10})
    ck(oa.publish_verdict({"reddit_username": "u", "reddit_karma": 500,
                          "reddit_account_age_days": 900}, strict)["verdict"] == "go",
       "G2 有门槛 + 达标 -> go")
    low = oa.publish_verdict({"reddit_username": "u", "reddit_karma": 3,
                              "reddit_account_age_days": 900}, strict)
    ck(low["verdict"] == "no" and low["blocks"][0]["code"] == "karma_block",
       "G2 有门槛 + 不达标 -> no + karma_block")
    loose = _rules()
    pri = oa.publish_verdict({"reddit_username": "u", "reddit_karma": 1,
                              "reddit_account_age_days": 0}, loose)
    # 2026-09-2x (owner 实测: 同账号在多个社区发评论并未被删) —— 平台级先验**只是建议**,
    #   不再单独把结论压成 hold (那等于用没有证据的先验挡掉真实触达)。
    ck(pri["verdict"] == "go", "G3 宽松 sub + 新号低 karma -> go (先验仅建议)")
    ck(pri["prior"]["heuristic"] is True and pri["prior"]["applied"] is True
       and pri["prior"].get("advisory") is True,
       "G3 平台级先验标了 heuristic + advisory")
    ck(pri["prior"]["label"].startswith("启发式"), "G3 先验写明不是归档规则")
    ck(pri["basis"] == "platform_prior_advisory", "G3 basis=platform_prior_advisory")
    ck(any((r or {}).get("code") == "platform_prior_advisory" for r in pri["reasons"]),
       "G3 先验以 advisory 形式留在 reasons 里 (可渲染成提示, 不是 gate)")
    ck(oa.publish_verdict({"reddit_username": "u", "reddit_karma": 900,
                          "reddit_account_age_days": 900}, loose)["verdict"] == "go",
       "G3 宽松 sub + 成熟号 -> go")
    ck(oa.publish_verdict({}, loose)["verdict"] == "hold", "G3 账号没填 -> hold")
    ck(pri["verdict"] != "no" and not pri["blocks"],
       "G3 逆测: 启发式先验绝不单独否决成 no")
    st = _rules(stated=["gate_karma"])
    ck(oa.publish_verdict({"reddit_username": "u", "reddit_karma": 9,
                          "reddit_account_age_days": 900}, st)["verdict"] == "hold",
       "G3 归档只写有门槛没数值 -> hold (不猜)")
    s = src(OA)
    ck("_add_publish_brief" in s and "该不该发 / 发在哪" in s,
       "G3 draft_prompt 有该不该发段")
    # 2026-09-19 回归 (实测线上 TypeError): prior["why"] / available_note 曾用逗号
    #   括号拼接 → 变成 **tuple** → "%s" % tuple 直接 TypeError (只有先验命中时才炸)。
    ck(isinstance(pri["prior"]["why"], str), "G3 回归: prior.why 是 str 不是 tuple")
    ck(isinstance(v_avail_note(), str), "DQ2 回归: available_note 是 str 不是 tuple")
    ck("_oa.advise(" in src(MCP) and "publish_verdict" in src(OA),
       "G2 publish_verdict 随 advise 进 MCP 响应")


def t_g4():
    print("== G4 草稿分桶 / 宁可留空 ==")
    ck(oa.drafts_for_lead("post", "no_such_sub_xyz") == [],
       "G4 无桶 -> 回空 (不给通用模板)")
    ck(len(oa.drafts_for("post")) == oa.DRAFT_VARIANTS, "G4 范例池仍在 (供 few-shot)")
    adv = src(OA).split("def advise(")[1]
    ck("drafts = drafts_for_lead(" in adv, "G4 advise 用 drafts_for_lead")
    ck("drafts = drafts_for(form)" not in adv, "G4 逆测: advise 不再用通用 drafts_for")
    ck("drafts_note" in adv, "G4 空 drafts 有解释")


def t_g5():
    print("== G5 score=null + 诚实 score_note ==")
    s = src(MCP)
    ck("def pre_score(" in s, "G5 pre_score 归一函数存在")
    ck("pre_score(score)" in s, "G5 候选 score 走归一 (0 -> None)")
    ck("prescored" in s, "G5 prescored 字段显式回答有无预评分")
    ck("无系统预评分" in s, "G5 无分时的诚实文案存在")
    ck("候选含系统预评分(参考), 请用 vibe_submit_score 回传你的评分" not in s,
       "G5 逆测: 旧的无条件文案已删")


def t_g6():
    print("== G6 peek 术语矛盾 ==")
    s = src(MCP)
    pk = s.split("if peek:")[1].split("# 2026-09-10 计费定稿")[0]
    ck("pool_stats" in pk, "G6 peek 用 pool_stats")
    _sq = chr(34) + "stats" + chr(34) + ":"
    ck(_sq not in pk, "G6 逆测: peek 不再回裸 stats")
    ck("可领取 %d 条" in pk and "已领取未判定 %d 条" in pk,
       "G6 message 同时给可领取/已领取未判定")
    ck('f"服务端有' not in s, "G6 逆测: 旧 peek 文案格式已删")


def t_g7():
    print("== G7 三套状态词表映射 ==")
    leg = pm.STATE_LEGEND
    ck(leg.get("schema") == "vibedollar.state_legend/1", "G7 legend schema 版本化")
    for v in ("setup", "source_status", "gap_reason", "commitment_gap_reason"):
        ck(bool(leg["vocabularies"][v]["values"]), "G7 legend 覆盖 " + v)
    ck("永远不会产出" in leg["vocabularies"]["setup"]["values"]["config_missing=true"],
       "G7 config_missing 语义写清 (不是正在搜索)")
    s = src(MCP)
    ck(s.count("state_legend") >= 6, "G7 三个入口都带 state_legend")
    ck("state_legend" in src("docs/core/03-product-billing.md"),
       "G7 文档引用同一份映射")


def t_g8():
    print("== G8 字段级修正 ==")
    s = src(MCP)
    o = src(OA)
    ck("draft_written" in o, "G8a draft_written 权威名")
    ck("draft_stored" in o, "G8a draft_stored 说明当前是否存有草稿")
    ck("draft_saved" in o and "deprecated" in o, "G8a draft_saved 保留一版兼容")
    ck("def clean_ts(" in s, "G8b clean_ts 归一存在")
    ck("last_observed" in s and "clean_ts(r[8])" in s, "G8b last_observed 走 clean_ts")
    kwf = s.split("\ndef vibe_keywords(")[1].split("\ndef _new_batch_id(")[0]
    ck("r[8] or" not in kwf, "G8b 逆测: vibe_keywords 里旧写法已删")
    ck("lead_id" in s and "delivered_id" in s and "id_note" in s,
       "G8c export 两个 id 显式 + 说明")
    ck("pending_count" in s and "def pending_counts(" in s,
       "G8d pending_count 统一取自 pending_counts")
    ck(s.count("pending_counts(conn") >= 2, "G8d 各分支复用同一计数")
    ck("def source_disposition(" in o, "G8e 判定来源函数存在")
    ck(chr(34) + "source_disposition" + chr(34) + ": _disp[" in o,
       "G8e source_disposition 走 _disp")
    ck("quota_note" in s, "G8f quota_note 解释两套额度")


def t_dq():
    print("== 数据质量三处 ==")
    ck(len(oa.GATES_UNAVAILABLE) == 3, "DQ1 三个不可得门槛登记")
    rv = oa.rules_view(None)
    ck(sorted(rv["gates_unavailable"]) == ["min_comment_karma", "min_link_karma",
                                            "negative_karma_moderated"],
       "DQ1 rules_view 暴露 gates_unavailable")
    ck("不可得" in rv["gates_unavailable_note"], "DQ1 文案写清不可得不是没有")
    ck("不可得的门槛" in src(OA), "DQ1 任务书里显式标出")
    ck(all(f not in oa.GATE_CODE_FIELD.values() for f in oa.GATES_UNAVAILABLE),
       "DQ1 逆测: 不可得字段不进数值门槛表")
    rj = {"missing": True, "raw": [], "structured": {
        "bans": [{"code": "no_selfpromo", "policy": "unknown", "evidence": "x"}],
        "topic_bans": [], "process": [], "content_form": [], "gates": {},
        "scope": None}}
    v = oa.rules_view(rj)
    ck(v["available"] is True and v["raw_available"] is False,
       "DQ2 raw 空但 structured 有内容 -> available=True")
    ck(v["source"] == "submit_text", "DQ2 source 标 submit_text")
    v2 = oa.rules_view({"missing": True, "raw": [], "structured": {}})
    ck(v2["available"] is False, "DQ2 逆测: 真空仍报不可用")
    ck("submit_text" in src(MRG) and "canon_flags" in src(MRG),
       "DQ2 merge 有 submit_text 兜底腿")
    fx = src("scripts/fix_sub_catalog_case.py")
    ck("def strip_r(" in fx and "def _pairs(" in fx, "DQ3 归一脚本存在")
    ck("display_name<>?" in fx, "DQ3 有目标名已存在的守卫")
    ck("regexp_replace" in fx, "DQ3 归一表达式与 post_store 同口径")


if __name__ == "__main__":
    for fn in (t_g1, t_g2g3, t_g4, t_g5, t_g6, t_g7, t_g8, t_dq):
        fn()
    print()
    if FAILS:
        print("=== %d 条失败 ===" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        sys.exit(1)
    print("=== 全部通过 ===")