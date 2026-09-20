#!/usr/bin/env python3
"""触达建议「标签化」渲染的守卫 (2026-09-2x owner 反馈)。

owner 原话: "这个内容是没经过 agent 的对吧？我没看到草稿，另外如果只是这样模板化的建议的话，
应该以标签的方式呈现重要信息，没必要这么大段话。"

两个事实 + 一个改动:
  ① 判定/规则确实是**服务端纯规则**(零 LLM) —— 不是 agent 产物;
  ② "没看到草稿"是**设计**(G4 2026-09-19): 通用模板与线索无关(两条不相干线逐字相同),
     服务端**不再回通用模板**(drafts=[] + draft_source=none), 草稿必须由 agent 用
     draft_prompt 写了再回传; 但界面此前**不说这件事** → 用户以为坏了;
  ③ 长句要点改成**标签**(短标签 + 完整句进 title), 重要信息一眼可见。

跑法: python tests/test_app_advice_chips.py
"""
from __future__ import annotations

import importlib.util
import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


JS = src("site/js/app.js")
TEXTS = src("site/js/app-texts.js")
CSS = src("site/css/page-app.css")


def t_chips():
    print("== ① 长句 → 标签 ==")
    ck("function outShort(o)" in JS, "①a outShort (短标签) 存在")
    ck("function outChip(text, kind, title)" in JS, "①b outChip 渲染器存在")
    body = JS.split("function outAdviceHtml(")[1].split("function outDraftOf(")[0]
    ck("out-chips" in body and "chips.join" in body, "①c 建议块用标签行渲染")
    ck("title=\"" in JS or "title=" in JS, "①d 标签带 title (完整句可悬停读到)")
    # 逆测: 旧的长句铺法必须消失
    ck("'<div class=\"mi\">· ' + esc(outLine(w))" not in JS,
       "①e 逆测: 不再把 reasons/unknowns 逐行铺成长句")
    ck("'<div class=\"pend-why\">⚠ ' + esc(outLine(b))" not in JS,
       "①f 逆测: blockers 也不再铺长句")
    ck(".out-chip" in CSS and ".out-chip.blk" in CSS and ".out-chip.unk" in CSS,
       "①g 标签样式 (含 blocker/未知 两种配色)")


def t_codes_covered():
    print("== ② 服务端可能返回的每个 code 都有短标签 ==")
    spec = importlib.util.spec_from_file_location(
        "oa_probe", ROOT / "vibedollar_v2/pipeline/outreach_advice.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    codes = list(m.CODES["blockers"]) + list(m.CODES["reasons"]) + list(m.CODES["unknowns"])
    miss = [c for c in codes if ("'out.short.%s'" % c) not in TEXTS]
    ck(not miss, "②a 全部 %d 个 code 都有 out.short.* 短标签" % len(codes), miss)
    ck(len(codes) >= 20, "②b code 数量合理 (>=20)", len(codes))
    ck("function outShort(o)" in JS and "return (s === key) ? outLine(o) : s;" in JS,
       "②c 未登记的 code **回退整句** (不显示未替换的 key)")


def t_no_draft():
    print("== ③ 无草稿必须说出来 (G4 起服务端不回通用模板) ==")
    ck("'out.noDraftShort'" in JS and "'out.noDraft'" in JS,
       "③a 卡片上有[暂无草稿]标签 + 长解释")
    ck("out.noDraft" in TEXTS and "draft_prompt" in TEXTS,
       "③b 文案说清[为什么空 + 让 agent 用 draft_prompt 写]")
    ck("DRAFT_BUCKETS" not in JS, "③c 逆测: 前端不再自己拼通用模板当草稿")


def t_rule_chips():
    print("== ④ 规则行也是标签 (出处/快照/链接各自一枚) ==")
    fn = JS.split("function outRulesHtml(")[1].split("function outAdviceHtml(")[0]
    ck("outRuleLinkChip(r)" in fn, "④a 规则链接做成标签")
    ck("out.rule.shortUnknown" in fn, "④b [未知] 用短标签 (长解释进 title)")
    ck("out.rule.srcTip" in fn, "④c 出处标签带悬停说明 (快照可能过时)")
    ck("out.rule.unknown" in TEXTS and "不等于没有限制" in TEXTS,
       "④d 诚实文案仍在 (归档缺失 ≠ 无限制), 只是不再铺在卡面上")


def t_autoload():
    print("== ⑤ 建议自动出现 (owner: 为什么要手动点击) ==")
    ck("var OUT_Q = []" in JS and "OUT_MAX_INFLIGHT" in JS,
       "⑤a 取建议改成**队列** (带在途上限)")
    ck("function outQueueAdvice(" in JS and "function outPumpAdvice(" in JS
       and "function outScheduleRender(" in JS, "⑤b 队列 / 泵 / 去抖重渲染 三件套在位")
    ck("var OUT_PRELOAD" not in JS and "i < OUT_PRELOAD" not in JS,
       "⑤c 逆测: 只预取前 N 条的 OUT_PRELOAD 已删除 (注释里的历史说明可留)")
    body = JS.split("var rows = pane.querySelectorAll('.lead[data-id]');")[1] \
             .split("function renderRelatedPane")[0]
    ck("for (i = 0; i < rows.length; i++)" in body and "outQueueAdvice(lid)" in body,
       "⑤d 渲染出来的**每一行**都排队 (不再只前 3 条)")
    ck("OUT_MAX_INFLIGHT = 4" in JS, "⑤e 并发上限 4 (读桶宽松, 但不一次打满)")
    ck("if (OUT_RENDER_T) return;" in JS and "OUT_RENDER_T = setTimeout(" in JS,
       "⑤f 重渲染去抖 250ms (N 张卡不重画 N 次)")
    ck("data-out-advice" in body or "data-out-advice" in JS,
       "⑤g 手点[看建议]保留为兜底, 不是常态入口")


def t_next_step():
    print("== ⑥ 服务端把下一步交回 agent (打分 → 写草稿) ==")
    srv = src("vibedollar_v2/mcp_server.py")
    ck('_out["outreach_next_step"] = {' in srv, "⑥a vibe_submit_score 回执带 outreach_next_step")
    seg = srv.split('_out["outreach_next_step"] = {')[1].split("return _out")[0]
    ck('"delivered_ids": _dids' in seg, "⑥b 直接给出 delivered_ids (agent 不必再查列表)")
    ck("vibe_outreach_advice" in seg and "draft=<" in seg,
       "⑥c 说清下一步: advice 取任务书 → draft= 回传")
    ck('_dids = [x["delivered_id"] for x in items if x.get("delivered_id")]' in srv,
       "⑥d 只对本次真交付的行给 id (irrelevant/重复不计)")
    for doc in ("publish/vibedollar-skill/SKILL.md",
                "publish/vibedollar-skill/SKILL.zh-CN.md"):
        d = src(doc)
        ck("outreach_next_step.delivered_ids" in d and "vibe_outreach_advice" in d
           and "draft=" in d, "⑥e %s 标准循环写明链路" % doc.split("/")[-1])


def t_agent_draft_visible():
    print("== ⑦ agent 写的草稿优先显示 ==")
    # 2026-09-2x (owner: "Tailored to this lead … 这句话多余"): 不再显示出处说明
    ck("out.draftOwn" not in TEXTS and "out.draftOwn" not in JS,
       "⑦a 逆测: 卡片不再显示[为你这条线索定制/agent 写的]这类出处说明")
    # 2026-09-2x (owner: "复制草稿按钮并不能成功复制到剪贴板"): 点击处理器调用 outFind(id),
    #   而这个函数**从未定义** -> ReferenceError -> 复制/换一条静默失效 (toast 都不出)。
    ck("function outFind(" in JS and "outFind(id)" in JS,
       "⑦d outFind 有定义且被点击处理器调用 (原 bug: 调了没定义 -> 静默失效)")
    ck("if (!s.trim()) { bad(); return; }" in JS,
       "⑦e 空草稿不报[已复制] (避免假成功)")
    ck("navigator.clipboard.writeText(s).then(ok, legacy)" in JS
       and "document.execCommand('copy')" in JS,
       "⑦f clipboard 失败回退 execCommand (不是直接报错)")
    ck("out.skipShort" in TEXTS and "out.skipShort" in JS,
       "⑦b 判定[不该回]的条目有明确标签 (不是[暂无草稿])")
    ck("l.draft_skip" in JS and "_b0 ? outLine(_b0) : T('out.skipTip')" in JS,
       "⑦c 该标签悬停给**具体原因** (如 karma 差多少), 不是一句泛泛说明")
    # 2026-09-2x (owner: "我的意思是要写, 但是没有"): 账号门槛型 dont_reply 仍要写草稿 ——
    #   草稿照常渲染, 另加"门槛未达, 草稿先备好"提示 (不吞草稿)。
    ck("draft_hold" in JS and "out.draftHoldAcct" in JS and "'out.draftHoldAcct'" in TEXTS,
       "⑦d 账号门槛型 dont_reply: 草稿照常显示 + [门槛未达] 提示 (不吞草稿)")
    ck("draft_allowed" in src("vibedollar_v2/mcp_server.py")
       and "level" in src("vibedollar_v2/mcp_server.py"),
       "⑦e 服务端区分 content/account 两级否决 (content 才不发任务书)")
    ck("draft_source" in src("vibedollar_v2/mcp_server.py")
       or "draft_source" in src("vibedollar_v2/pipeline/outreach_advice.py"),
       "⑦c 服务端回传 draft_source (agent/web/none)")


def main():
    t_chips()
    t_codes_covered()
    t_no_draft()
    t_rule_chips()
    t_autoload()
    t_next_step()
    t_agent_draft_visible()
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
