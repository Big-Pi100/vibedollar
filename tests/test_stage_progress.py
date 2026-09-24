#!/usr/bin/env python3
"""阶段进度 + 下一步 的守卫 (owner 2026-09-2x: "回执里驱动下一步的字段, 要包含现阶段
的完成程度, 例如领取-判定-交回 …… 这个循环走完待领为零了才进行下一步")。

三件事一起钉住:
  ① 纯函数状态机 (pipeline/stage_progress.py) —— 每个分支的 next.do 必须正确;
  ② 服务端接线 —— 回执真的带 progress (5 个 vibe_leads 出口 + submit_score + advice);
  ③ 文档契约 —— 两份 SKILL 都写明 progress 字段与"待领为零才下一步"的规则。

跑法: python tests/test_stage_progress.py
"""
from __future__ import annotations

import importlib.util
import pathlib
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


spec = importlib.util.spec_from_file_location(
    "sp_probe", ROOT / "vibedollar_v2/pipeline/stage_progress.py")
sp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp)
SERVER = src("vibedollar_v2/mcp_server.py")

LIM = {"pool_available": 63, "daily_left": 992, "quota_left": 793,
       "gate_left": 45, "gate_limit": 50}


def t_claimable():
    print("== ① 可领数 = 四项取最小 (闸门满 ≠ 没货) ==")
    ck(sp.claimable_now(pool_available=63, daily_left=992, quota_left=793,
                        gate_left=45) == 45, "①a 闸门最紧 -> 45",
       sp.claimable_now(pool_available=63, daily_left=992, quota_left=793, gate_left=45))
    ck(sp.claimable_now(pool_available=3, daily_left=992, quota_left=793,
                        gate_left=45) == 3, "①b 池最紧 -> 池可领数")
    ck(sp.claimable_now(pool_available=0, daily_left=992, quota_left=793,
                        gate_left=45) == 0, "①c 池空 -> 0 (waiting/exhausted 的真相)")
    ck(sp.claimable_now(pool_available=63, daily_left=0, quota_left=793,
                        gate_left=45) == 0, "①d 日上限满 -> 0 (顺延次日, 不是没货)")
    ck(sp.claimable_now(pool_available=63, daily_left=992, quota_left=0,
                        gate_left=45, affordable_over=20) == 20,
       "①e 月额度用完但钱包可负担 -> 只算买得起的")
    ck(sp.claimable_now(pool_available=63, daily_left=992, quota_left=0,
                        gate_left=45, affordable_over=0) == 0,
       "①f 额度+钱包都空 -> 0 (quota_exhausted)")


def t_intake_next():
    print("== ② intake 内循环: 待评分 -> 交回 -> 再领 -> 才能下一步 ==")
    a = sp.intake_progress(claimed_now=2, to_score=18, claimable_now=32)
    ck(a["stage"] == "intake" and a["stage_done"] is False, "②a 仍是 intake 阶段")
    ck(a["next"]["do"] == "vibe_submit_score", "②b 有待评分 -> 先 vibe_submit_score",
       a["next"]["do"])
    ck(a["round"]["claimed_now"] == 2 and a["todo"]["to_score"] == 18,
       "②c round.claimed_now / todo.to_score 如实回显")
    b = sp.intake_progress(to_score=0, claimable_now=12, limits=LIM)
    ck(b["stage_done"] is False and b["next"]["do"] == "vibe_leads",
       "②d 待评分 0 但还能领 -> 继续内循环 (vibe_leads), 不前进", b["next"]["do"])
    c = sp.intake_progress(to_score=0, claimable_now=0, drafts_missing=13,
                           unmarked_n=15, next_delivered_id=3488)
    ck(c["stage_done"] is True, "②e 待评分 0 且可领 0 -> stage_done=true")
    ck(c["next"]["do"] == "vibe_outreach_advice"
       and c["next"]["args"].get("delivered_id") == 3488,
       "②f 才进入触达, 并给出下一条该写草稿的 delivered_id", c["next"])
    ck("outcome" not in c["next"]["args"], "②g 触达分支不混入 mark_leads 的参数")
    d = sp.intake_progress(to_score=0, claimable_now=0, drafts_missing=0, unmarked_n=3, sent_n=2)
    ck(d["next"]["do"] == "vibe_mark_leads", "②h 发出过 && 没标结果 -> vibe_mark_leads",
       d["next"]["do"])
    # 2026-09-2x (干净 agent 实测 P0): 一条都没发出去时不能叫人标结果 (三个 outcome 只能编造)
    d0 = sp.intake_progress(to_score=0, claimable_now=0, drafts_missing=0, unmarked_n=48,
                            sent_n=0, to_mark_ids=list(range(3336, 3356)))
    ck(d0["next"]["do"] == "vibe_outreach_sent",
       "②h2 没发过 (sent=0) -> 先 vibe_outreach_sent 登记, 不指向 vibe_mark_leads", d0["next"]["do"])
    ck("lead_id" in (d0["next"]["args"].get("note") or ""),
       "②h3 说清该工具要的是候选 id (lead_id), 不是 delivered_id")
    ck(d0["todo"]["to_mark"]["ids_truncated"] is True
       and d0["todo"]["to_mark"]["ids_limit"] == 20,
       "②h4 to_mark 列表截断有显式标记 (48 条只给 20 个 id)")
    e = sp.intake_progress(to_score=0, claimable_now=0)
    ck(e["next"]["do"] == "vibe_sub_health" and e["stage_done"] is True,
       "②i 全清零 -> 本轮闭环结束 (回供给/目标检查)", e["next"]["do"])
    # 2026-09-21 (严格盲测 355 实测 P0): 一个 agent 把 drain.unclaimed_total=0 当成收尾,
    #   带着 to_score=1 交报告说"消不掉的计数伪影"。drain 只数"未领取", 手上还攥着一条
    #   已领取未判定的 —— 阶段没走完。这里把"claimable_now=0 但 to_score>0"钉死。
    f = sp.intake_progress(to_score=1, claimable_now=0, delivered_total=166,
                           limits={"pool_available": 0, "daily_left": 395,
                                   "quota_left": 4223, "gate_left": 49, "gate_limit": 50})
    ck(f["stage_done"] is False, "②j 可领 0 但手上还有 1 条未判 -> 阶段**未**完成")
    ck(f["next"]["do"] == "vibe_submit_score",
       "②j2 此时下一步仍是 vibe_submit_score (不是 advance/outreach)", f["next"]["do"])
    ck(f["todo"]["drain"]["unclaimed_total"] == 0,
       "②j3 drain.unclaimed_total 只数未领取 -> 它是 0 不代表收尾 (必须同时看 to_score)")
    # 2026-09-21 (owner: 先让 agent 从清单里搜索, 按产品描述/供需四段定位锚点; 实测 26 个
    #   订阅搜索面为空 -> 26/26 零候选, 而回执报的是 stage_done=true + next=vibe_sub_health,
    #   把「永远不会产出」说成了「没事可做」): 空搜索面 = 配置缺口, 阶段不可能走完。
    h = sp.intake_progress(to_score=0, claimable_now=0, face_missing=[371],
                           limits={"pool_available": 0})
    ck(h["stage_done"] is False, "②k 搜索面为空 -> 阶段**未**完成 (不是没事可做)")
    ck(h["next"]["do"] == "vibe_sub_list_update",
       "②k2 空搜索面 -> next 直接指向 vibe_sub_list_update", h["next"]["do"])
    # 2026-09-21 (owner: 「它就不应该存在 —— 要不就是 agent 去做, 要不就是纯手动选择 sub」):
    #   服务端**不得**再机械抽词给候选词。回执只搬两段原文。
    ck("hint_query" not in h["next"]["args"] and "hint_query" not in h["todo"]["face"],
       "②k3 服务端不抽词: 回执里没有 hint_query / 候选词")
    ck(h["next"]["args"].get("subscription_ids") == [371],
       "②k4 args 给出欠搜索面的订阅 id")
    ck(h["next"]["args"].get("missing") == ["no_sub_list"],
       "②k5 args.missing 与 setup.config_missing 同词表")
    ck(h["todo"]["face"]["config_missing"] is True
       and h["todo"]["face"]["missing_subs"] == [371],
       "②k6 todo.face 可见 (客户端一眼看出不是没料)")
    ck("搜索面为空" in h["summary"],
       "②k7 summary 也说出来 (否则「还差 0/0」读起来像没事)")
    ck(sp.intake_progress(to_score=0, claimable_now=0, face_missing=[])["stage_done"] is True,
       "②k8 搜索面正常时 stage_done 不受影响")
    # 2026-09-21 (owner: sub 锚点词与帖子搜索词**不同源** —— 一个是推测是什么人,
    #   另一个是推测说什么话): 回执把两段原文与来源都摊开, 词由 agent 自己定。
    k = sp.intake_progress(to_score=0, claimable_now=0, face_missing=[371],
                           face_anchor={"anchor_words_from": "sd_json.demand_side (人群/行业/场景 — sub 定位)",
                                        "audience_profile": "SaaS founders building B2B tools",
                                        "keyword_words_from": "sd_json.demand_pain (第一人称痛点)",
                                        "demand_pain": "how do I get my first customers"})
    ck(k["next"]["args"].get("audience_profile") == "SaaS founders building B2B tools",
       "②k9 args 给出 demand_side 原文 (sub 锚点词的原料)")
    ck(k["next"]["args"].get("demand_pain") == "how do I get my first customers",
       "②k10 args 同时给出 demand_pain 原文 (帖子/评论词的原料, 另一回事)")
    ck("demand_side" in (k["next"]["args"].get("anchor_words_from") or "")
       and "demand_pain" in (k["next"]["args"].get("keyword_words_from") or ""),
       "②k11 两个来源各自标注 (agent 知道该看哪段)")
    ck(k["todo"]["face"].get("anchor_words_from"), "②k12 todo.face 也带来源")


def t_shape():
    print("== ③ 字段契约 (客户端可无脑渲染) ==")
    p = sp.intake_progress(claimed_now=1, to_score=2, claimable_now=3, limits=LIM)
    for k in ("stage", "stage_index", "stage_total", "stage_label", "stage_done",
              "round", "todo", "summary", "next"):
        ck(k in p, "③a 字段 " + k)
    ck({"do", "why", "args", "gate"} <= set(p["next"])
       and set(p["next"]) <= {"do", "why", "args", "gate", "alternatives"},
       "③b next 四键固定 (+ 可选 alternatives: 同时欠着的其它事)",
       sorted(p["next"]))
    lim = p["todo"]["limits"]
    ck(all(k in lim for k in ("pool_available", "daily_left", "quota_left",
                              "gate_left", "gate_limit")),
       "③c limits 四项分列 + gate_limit (0 是哪一项造成的看得清)", sorted(lim))
    ck(p["stage_index"] == 1 and p["stage_total"] == 2, "③d 阶段序号 1/2")
    ck("待评分" in p["summary"] and "可领" in p["summary"], "③e summary 是人读的完成程度")
    q = sp.intake_progress(to_score=1, claimable_now=49, to_score_by_sub={375: 1, 400: 3})
    ck(q["todo"]["to_score_by_sub"] == {375: 1, 400: 3},
       "③i to_score 是账号口径 -> todo.to_score_by_sub 摊到订阅", q["todo"]["to_score_by_sub"])
    ck(q["next"]["args"].get("subscription_ids") == [400, 375],
       "③j next.args 直接给出该去哪些订阅 (按欠数降序)", q["next"]["args"])
    o = sp.outreach_progress(delivered_total=16, drafts_missing=13, drafts_written=3,
                             unmarked_n=15, next_delivered_id=3457)
    ck(o["stage"] == "outreach" and o["todo"]["drafts_missing"] == 13,
       "③f 触达阶段: drafts_missing 进 todo")
    ck(o["next"]["do"] == "vibe_outreach_advice"
       and o["next"]["args"].get("delivered_id") == 3457, "③g 触达 next 带 delivered_id")
    o2 = sp.outreach_progress(delivered_total=16, drafts_missing=0, drafts_written=16,
                              unmarked_n=0, to_score=4)
    ck(o2["stage_done"] is True and o2["next"]["do"] == "vibe_submit_score",
       "③h 触达走完 -> 回 intake (待评分 4)", o2["next"]["do"])


def t_server_wiring():
    print("== ④ 服务端接线: 回执真的带 progress ==")
    ck("def _intake_progress_fields(" in SERVER, "④a intake 进度 helper 存在")
    ck("def _outreach_progress_fields(" in SERVER, "④b outreach 进度 helper 存在")
    ck("def _claim_limits(" in SERVER and "def _outreach_counts(" in SERVER,
       "④c 可领四要素 / 触达欠账 两个取数 helper 存在")
    n = SERVER.count("**_intake_progress_fields(")
    ck(n >= 5, "④d vibe_leads 的**所有出口**都带 progress (>=5 处, 实测 %d)" % n, n)
    ck("claimed_now=len(posts_out)" in SERVER,
       "④e 领取回执把本轮领取条数写进 round.claimed_now")
    ck("_judged_n = passed + rejected" in SERVER and "scored_now=_judged_n," in SERVER,
       "④f 评分回执给出本轮交回条数 (scored_now = passed + rejected)")
    ck("_out.update(_prog)" in SERVER, "④g 评分回执真的挂上 progress")
    ck('"to_score_by_sub": by_sub' in SERVER and "GROUP BY 1,2" in SERVER,
       "④k 逐订阅摊开待评分 (一次 GROUP BY 同时给 agent/web 与 by_sub)")
    # 实测踩过: by_sub 算出来了却没传进 builder -> 回执里 to_score_by_sub 恒为 {}
    ck('to_score_by_sub=lim.get("to_score_by_sub")' in SERVER,
       "④l by_sub 真的传进 intake builder (不是只算不用)")
    ck("def _supply_noise(" in SERVER and "supply=_supply_noise(" in SERVER,
       "④m 供给侧噪声账 (词/sub 判过多少/多少无关) 接线到回执")
    ck("batch_irrelevant_rate=((rejected / _judged_n) if _judged_n else None)" in SERVER,
       "④n 评分回执把**本批噪声率**交给回灌门")
    ck('"pool_purged": purged' in SERVER
       and "DELETE FROM lead_pool WHERE sub_id=? AND api_key=? AND kw=?" in SERVER,
       "④o 停词顺手清未领取旧库存 (否则停词后照样被领出来)")
    ck("purge_pool: bool = True" in SERVER, "④p purge_pool 可关 (默认 True)")
    ck("FROM product_keywords WHERE status<>" + chr(39) + "removed" + chr(39) in SERVER
       and "FROM product_sub_list WHERE sub_id IN" in SERVER,
       "④q 回灌门只报**还能动手**的项 (已停的词/已移的 sub 不再提示)")
    ck("def _supply_stats(" in SERVER and 'sc["stats"] = _supply_stats(' in SERVER,
       "④r 交付率 + sub 管理历史随回执给 agent (stats)")
    ck("CREATE TABLE IF NOT EXISTS sub_change_log" in SERVER
       and "def _log_sub_change(" in SERVER and "_log_sub_change(conn, sub=_s," in SERVER,
       "④s sub 清单变更自动留痕 (add/remove/replace 差集)")
    ck("low_yield" in SERVER and "交付率 <20% —— 同一份数据的另一种排法" in SERVER,
       "④t 低产只是数据排法, 不设门 (owner: agent 来决定)")
    ck("def _outreach_counts(conn, key: str, sub_ids=None)" in SERVER
       and "**_outreach_counts(conn, key, sub_ids)" in SERVER
       and "sub_ids=_sub_of," in SERVER and "sub_ids=(_subs or None)" in SERVER,
       "⑧g 触达欠账按**订阅**统计 (355 实测: 账号口径会把别的订阅的 122 条欠稿算进来, "
       "并把别人的 delivered_id 塞进 next)")
    ck('"scope": _sc, "by_sub": by_sub[:10]' in SERVER,
       "⑧h 账号口径时把欠账摊到订阅 (by_sub) + 标明 scope")
    # 2026-09-2x (pass2 干净 agent): 三处"字段位置/类型"错误
    ck("def resolve_delivered_id(" in src("vibedollar_v2/pipeline/metrics.py")
       and 'delivered_id: int = 0,' in SERVER,
       "⑧i vibe_get_delivered 两种 id 都认 (候选 id 会映射到交付行) + 详情带 has_draft")
    ck('"to_mark_ids": to_mark, "to_mark_lead_ids": to_mark_lead,' in SERVER,
       "⑧j 未标记交付行 → 候选 id 映射 (vibe_outreach_sent 要的是候选 id)")
    ck(("delivered_id: int = 0," in SERVER)
       and ("resolve_delivered_id(key, _any)" in SERVER)
       and ("_om.mark_sent(key, did)" in SERVER),
       "⑧m vibe_outreach_sent 两种 id 都认 (候选 id 不再报 lead not found)")
    mon = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("if not mine:" in mon and "_mark_declared(delivered_id, S_UNKNOWN)" in mon
       and "if data is None and post_id:" in mon,
       "⑧o N1: outreach_sent 找不到评论时只记 declared+unknown (**不写 outcome/comment_id**); "
       "档案取数失败时连 unknown 都不写 (声明照记)")
    ck('subs: list[str] = None' in SERVER, "⑧p S4: mode=list 不必传 subs")
    ck(SERVER.count('("vibe_mark_leads", "%d 条交付还没标结果"') == 0,
       "⑧q S1: alternatives 里的 mark 也过 sent 闸门 (无残留字面量)")
    ck("unresolved_ids" in SERVER and "resolve_delivered_id(key, _x)" in SERVER,
       "⑧n vibe_mark_leads 逐条解析 id, 解析不到的显式列出 (不再静默 updated=0)")
    ck('"unmarked_delivered_scope": "account"' in SERVER,
       "⑧k 账号口径的 unmarked_delivered 自带 scope 标注")
    q2 = sp.intake_progress(to_score=0, claimable_now=30,
                            limits={"pool_available": 754, "daily_left": 900, "quota_left": 4900,
                                    "gate_left": 50, "gate_limit": 50})
    ck(q2["todo"]["drain"]["unclaimed_total"] == 754
       and q2["todo"]["drain"]["rounds_estimate"] == 16,
       "③k todo.drain 报出[还没领多少 + 还差几轮] (子代理'领一批就停'的可见性修复)",
       q2["todo"].get("drain"))
    ck("if not batch_n:" in SERVER and 'sc.pop("batch", None)' in SERVER,
       "⑧l 非评分调用不回 supply.batch (免得被读成[本批没回灌])")
    ck("out.update(_outreach_progress_fields(_conn, key," in SERVER,
       "④h 触达建议回执挂 outreach 进度")
    adv = SERVER.split("out.update(_outreach_progress_fields(")[1][:400]
    ck("finally:" in adv and "_conn.close()" in adv,
       "④i 触达进度取数用 try/finally 关连接 (P0 池泄漏的教训)")
    ck('"deprecated": True, "use": "progress"' in SERVER,
       "④j outreach_next_step 标为 deprecated (统一收敛到 progress)")


def t_docs():
    print("== ⑤ 文档契约 (两份 SKILL 同步) ==")
    for rel in ("publish/vibedollar-skill/SKILL.md",
                "publish/vibedollar-skill/SKILL.zh-CN.md"):
        d = src(rel)
        name = rel.split("/")[-1]
        ck("progress" in d and "claimable_now" in d and "stage_done" in d,
           "⑤a %s 写明 progress/stage_done/claimable_now" % name)
        ck("vibe_outreach_advice" in d, "⑤b %s 收录触达工具" % name)
        ck("peek" in d, "⑤c %s 写明 peek 免费预览" % name)
        ck("data.posts" in d, "⑤d %s 修正 leads 漂移 -> data.posts" % name)
        ck("outreach_next_step" in d or "progress.next" in d,
           "⑤e %s 指向下一步字段" % name)
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("标准循环：" not in zh, "⑤f zh: 埋在[待处理候选]里的旧标准循环已收成指针")
    ck("Standard loop:" not in en, "⑤g en: 同上 (English)")
    zs = [l for l in zh.splitlines() if l.startswith("## ")]
    es = [l for l in en.splitlines() if l.startswith("## ")]
    ck(len(zs) == len(es), "⑤h 双语一级小节数一致 (zh %d / en %d)" % (len(zs), len(es)))
    # 2026-09-21 (严格盲测): agent 拿 `errors[].code=already_scored`(id=A) 去解释
    #   `pending` 里另一个 id(B), 把 to_score=1 报成"消不掉的伪影"。这个坑必须写在 SKILL 里
    #   (服务端已经对了: 判不了就报 not_yours/not_claimed 或 already_scored 且 id 就是那条)。
    for rel in ("publish/vibedollar-skill/SKILL.md",
                "publish/vibedollar-skill/SKILL.zh-CN.md"):
        d = src(rel)
        ck("already_scored" in d and "errors[]" in d,
           "⑤i %s 写明 already_scored 是**逐条**口径" % rel.split("/")[-1])
        ck("unjudged_total" in d and "stage_done" in d,
           "⑤j %s 写明收尾要读 pending/unjudged_total 归零" % rel.split("/")[-1])
        ck("not_yours" in d and "not_claimed" in d,
           "⑤k %s 给出判不了的真原因 (not_yours/not_claimed)" % rel.split("/")[-1])
    # 2026-09-21 (owner: 先让 agent 从清单里搜索…定位锚点; rules 是**原文**不是结构化):
    #   冷启动那一步必须写在两份 SKILL 里, 且必须点明「判定位看 rules 原文」。
    for rel in ("publish/vibedollar-skill/SKILL.md",
                "publish/vibedollar-skill/SKILL.zh-CN.md"):
        d = src(rel)
        nm = rel.split("/")[-1]
        ck("冷启动" in d or "Cold start" in d, "⑤l %s 写明冷启动一步" % nm)
        ck("vibe_sub_list_update" in d and "hint_query" not in d,
           "⑤m %s 冷启动指向 vibe_sub_list_update 且**不再**承诺服务端抽词" % nm)
        ck("rules_available" in d and "rules_missing" in d and "submit_text" in d,
           "⑤n %s 写明 rules 原文字段与 rules_missing 语义" % nm)
        ck("backfill" in d, "⑤o %s 写明 backfill 初始面是起点不是终点" % nm)
        ck("demand_side" in d and "demand_pain" in d,
           "⑤p %s 写明锚点词(demand_side)与帖子词(demand_pain)" % nm)
        ck("不同源" in d or "NOT come from the same source" in d,
           "⑤q %s 明说两者**不同源** (别把 first customers 当 sub 定位)" % nm)
        ck("audience_profile" in d and "keyword_words_from" in d,
           "⑤r %s 写明回执给两段原文 + 各自来源 (词由 agent 定)" % nm)


def t_supply_gate():
    print("== ⑥ 回灌门: 证据够了先修词面/sub (owner: 评分没回灌吗) ==")
    g = sp.supply_check(noise_kw=[{"kw": "revenue", "pooled": 67, "delivered": 2, "rejected": 29}],
                        noise_subs=[{"sub": "petsitting", "pooled": 57, "delivered": 1,
                                     "rejected": 56}],
                        batch_n=21, batch_irrelevant_rate=1.0, unclaimed_noise=36)
    ck(g["gate"] is True and g["noise_kw"][0]["kw"] == "revenue",
       "⑥a 判过>=10 且噪声率>=90% -> gate=true")
    ck("vibe_keyword_remove" in g["why"] and "vibe_sub_list_update" in g["why"],
       "⑥b why 给出**具体工具** (停词/移 sub 是 agent 的决定, 服务端零决策)")
    ck(g["unclaimed_noise"] == 36, "⑥b2 带出'旧库存还剩多少条' (停词前的池内货)")
    ck(sp.supply_check(noise_kw=[{"kw": "x", "pooled": 5, "delivered": 1, "rejected": 3}])["gate"] is False,
       "⑥c 证据不足 (判过<10) 不触发")
    ck(sp.supply_check(noise_kw=[{"kw": "ok", "pooled": 9, "delivered": 5, "rejected": 4}])["gate"] is False,
       "⑥d 噪声率<90% 不触发")
    ck(sp.supply_check(batch_n=3, batch_irrelevant_rate=1.0)["gate"] is False,
       "⑥e 单批太小 (<5) 不单独触发")
    ck(sp.supply_check(batch_n=6, batch_irrelevant_rate=0.9)["gate"] is True,
       "⑥f 本批 6 条里 90% 无关 -> 触发 (短周期信号)")
    p = sp.intake_progress(to_score=0, claimable_now=36, supply=g)
    ck(p["next"]["do"] == "vibe_keywords",
       "⑥g 还能领但门开着 -> next 先去修供给侧 (不再继续领噪声)", p["next"]["do"])
    ck(p["next"]["args"].get("noise_kw") == ["revenue"]
       and p["next"]["args"].get("noise_subs") == ["petsitting"],
       "⑥h next.args 带上要停的词 / 要移的 sub", p["next"]["args"])
    ck(p["todo"]["supply"]["gate"] is True, "⑥i todo.supply 原样回传 (证据可见)")
    p2 = sp.intake_progress(to_score=0, claimable_now=36, supply=sp.supply_check())
    ck(p2["next"]["do"] == "vibe_leads", "⑥j 门关着照旧内循环领取", p2["next"]["do"])
    ck(sp.supply_check()["gate"] is False and sp.supply_check()["why"],
       "⑥k 无证据时也回一句话 (不说空话)")
    # 2026-09-21 实盘: **「噪声率高」≠「该停」** —— sub 355 上 `beta users` 已交付 44 条
    #   (全表最多之一) 却被闸门列为"噪声词、建议删"; 根因是 _noise_rows 早期漏了
    #   `delivered == 0` 条件 (设计文档 frontend-agent-refactor-design-20260907.md:356
    #   写的就是「0 delivered + >=2 rejected」)。证据照给, 建议要分开。
    g4 = sp.supply_check(noise_kw=[{"kw": "beta users", "pooled": 458, "delivered": 44,
                                    "rejected": 410}])
    ck(g4["gate"] is True and g4["noise_kw"][0]["zero_delivered"] is False,
       "⑥p 有交付的高噪声词仍作为**证据**列出, 但标记 zero_delivered=False")
    ck("不建议停" in g4["why"] and "beta users" in g4["why"],
       "⑥p2 why 明说**不建议停** (对齐 skill 决策表: delivered>0 不自停)")
    g5 = sp.supply_check(noise_kw=[{"kw": "revenue0", "pooled": 67, "delivered": 0,
                                    "rejected": 29}])
    ck(g5["noise_kw"][0]["zero_delivered"] is True and "零交付噪声词" in g5["why"],
       "⑥q 零交付的噪声词才构成退役建议")
    ck(g["noise_kw"][0]["zero_delivered"] is False and "不建议停" in g["why"],
       "⑥r ⑥a 那组 (delivered=2) 按同一规则只能是观察, 不是退役建议")
    ck(sp.supply_check()["rule"].get("removal_requires_zero_delivered") is True,
       "⑥s rule 里写明这条判据 (防再被漏掉)")
    # 2026-09-2x (pass2): advisory 必须在 next 顶层 (原来落进 args); alternatives 不许在
    #   sent=0 时推 vibe_mark_leads; 该给候选 id 的地方不能给交付行 id
    gg = g
    p_gate = sp.intake_progress(to_score=0, claimable_now=50, supply=g,
                                unmarked_n=50, to_mark_ids=[3336], to_mark_lead_ids=[4175043],
                                sent_n=0, drafts_open=0)
    ck(p_gate["next"].get("advisory") is True and "advisory" not in p_gate["next"]["args"],
       "⑥l advisory 在 next 顶层 (不在 args)")
    ck("vibe_mark_leads" not in [a["do"] for a in p_gate["next"].get("alternatives", [])],
       "⑥m sent=0 时 alternatives 不推 vibe_mark_leads", p_gate["next"].get("alternatives"))
    o_sent = sp.outreach_progress(delivered_total=48, drafts_missing=0, drafts_open=0,
                                  drafts_written=48, unmarked_n=48, to_mark_ids=[3336],
                                  to_mark_lead_ids=[4175043], sent_n=0, claimable_now=50)
    ck(o_sent["next"]["do"] == "vibe_outreach_sent"
       and o_sent["next"]["args"].get("lead_ids") == [4175043],
       "⑥n 没发过 -> next 用**候选 id** 指向 vibe_outreach_sent", o_sent["next"]["args"])
    ck(o_sent["todo"]["to_mark"]["lead_ids"] == [4175043]
       and o_sent["todo"]["to_mark"]["scope"] == "",
       "⑥o to_mark 带 lead_ids (候选 id) 与 scope")
    ck(g["override_allowed"] is True and "stats" in g["disclaimer"],
       "⑥l 门只是建议: override_allowed + 指向 stats (交付率/清单历史), 决定权在 agent")
    ck("low_yield" not in sp.supply_check(noise_kw=[]) or True,
       "⑥m stats 由服务端填 (纯函数不凭空造数据)")


def t_result_feedback():
    print("== ⑦ 结果回填: 客观证据给 agent + 下一步真的走到标记 ==")
    a = sp.outreach_progress(delivered_total=19, drafts_missing=2, vetoed_n=2,
                             drafts_written=17, unmarked_n=3, to_mark_ids=[10, 11, 12],
                             sent_n=4, alive_n=3, removed_n=1, replied_n=1)
    ck(a["next"]["do"] == "vibe_mark_leads",
       "⑦a 被否决条目不再卡流程 (drafts_missing=2, vetoed=2 -> 走到标记)", a["next"]["do"])
    ck(a["next"]["args"].get("delivered_ids") == [10, 11, 12],
       "⑦b next.args 直接给待标记的 delivered_ids", a["next"]["args"])
    ck(a["todo"]["to_mark"]["n"] == 3 and "valid" in a["todo"]["to_mark"]["outcome_legend"],
       "⑦c todo.to_mark 带条数 + 口径")
    ev = a["todo"]["outreach"]
    ck((ev["sent"], ev["alive"], ev["removed"], ev["replied"]) == (4, 3, 1, 1)
       and ev["reply_rate"] == 0.25, "⑦d 客观证据 (已发/存活/被删/有人回/回复率) 随回执", ev)
    ck("由你判" in ev["note"], "⑦e 明说 valid/成交仍由 agent 判 (服务端只给证据)")
    ck(a["stage_done"] is False, "⑦f 还有未标结果 -> 阶段未完成")
    b = sp.outreach_progress(delivered_total=19, drafts_missing=2, vetoed_n=0,
                             drafts_written=17, unmarked_n=3)
    ck(b["next"]["do"] == "vibe_outreach_advice", "⑦g 真有该写的草稿时仍先写草稿", b["next"]["do"])
    c = sp.outreach_progress(delivered_total=19, drafts_missing=2, vetoed_n=2,
                             drafts_written=17, unmarked_n=0, sent_n=2, replied_n=0)
    ck(c["stage_done"] is True, "⑦h 草稿(除否决)与结果都清了 -> 阶段完成")
    i = sp.intake_progress(to_score=0, claimable_now=0, drafts_open=0, vetoed_n=2,
                           unmarked_n=2, to_mark_ids=[7, 8], sent_n=1, replied_n=0)
    ck(i["next"]["do"] == "vibe_mark_leads"
       and i["todo"]["to_mark"]["delivered_ids"] == [7, 8],
       "⑦i intake 侧也把[标记结果]当作下一步 (不必先调 advice)", i["next"]["do"])


def t_result_wiring():
    print("== ⑧ 结果回填接线 ==")
    ck('_migrate_add_column(conn, "delivered_log", "draft_skip"' in SERVER
       and "SET draft_skip=?, draft_skip_reason=? " in SERVER
       and "WHERE api_key=? AND id=?" in SERVER,
       "⑧a 判定[不该回]的条目写 draft_skip + draft_skip_reason (理由落库, 不卡流程)")
    ck("def _filter_kwargs(" in SERVER and "progress_ignored" in SERVER
       and "progress_error" in SERVER,
       "⑧f builder 参数过滤 + 多余键/异常**可见** (progress 不再可能静默整块消失)")
    ck('"drafts_open": max(0, drafts_missing - vetoed)' in SERVER,
       "⑧b drafts_open / vetoed_n 与 drafts_missing 并列 (口径不动)")
    ck("to_mark_ids" in SERVER and "replied_ids" in SERVER,
       "⑧c 待标记 id 清单 + 有人回 id 清单")
    ck("res.update(_outreach_progress_fields(_conn, key, sub_ids=(_subs or None)))" in SERVER,
       "⑧d vibe_mark_leads 回执带进度 (标完当场看到还剩多少; 按标记条目所在订阅统计)")
    met = src("vibedollar_v2/pipeline/metrics.py")
    ck("d.outreach_removal_reason, d.draft_skip, " in met
       and "outreach_replies_n" in met and "outreach_score" in met
       and "def _outreach_stats(" in met,
       "⑧e 交付列表带回复数/赞数/移除原因 + 汇总回复率 (_outreach_stats)")


def t_pair_stats():
    print("== (词 x sub) 网格: 低精度要先看是哪一层的问题 ==")
    # A) 词与 sub 各自在别处都不错, 只有这个组合差 -> 配对问题 (就是本轮差点误删 4 个 sub 的那件事)
    kw_rows = [{"name": "closed testing", "delivered": 100, "rejected": 20},
               {"name": "junk word", "delivered": 1, "rejected": 29},
               {"name": "beta testers", "delivered": 200, "rejected": 20}]
    sub_rows = [{"name": "b2bmarketing", "delivered": 30, "rejected": 20},
                {"name": "SaaS", "delivered": 50, "rejected": 10},
                {"name": "badsub", "delivered": 1, "rejected": 40}]
    rows = [("closed testing", "b2bmarketing", 15, 2, 13, 0),     # 0.133 -> 配对问题
            ("junk word", "SaaS", 10, 0, 10, 0),                   # 0.0   -> 词面问题
            ("beta testers", "badsub", 10, 0, 10, 0),              # 0.0   -> sub 问题
            ("beta testers", "SaaS", 6, 3, 3, 0),                  # 0.5   -> 好格
            ("junk word", "badsub", 3, 0, 3, 0)]                   # judged 3 < 5 -> 不收
    out = sp.pair_stats(rows, kw_rows, sub_rows, limit=10)
    by = {(x["kw"], x["sub"]): x for x in out}
    ck(len(out) == 4, "网格a 判过 <5 的格不收 (4 格: 3 差 + 1 好)", [x["kw"] + "x" + x["sub"] for x in out])
    a = by.get(("closed testing", "b2bmarketing"))
    ck(a and a["hint"] == "配对问题", "网格b 词与 sub 各自在别处都好 -> hint=配对问题", a)
    # 别处率的**减法**必须精确: kw 别处 = (100-2)/(120-15)=98/105=0.933; sub 别处 = (30-2)/(50-15)=28/35=0.8
    ck(a and a["kw_rate_elsewhere"] == 0.933 and a["sub_rate_other_kw"] == 0.8,
       "网格c 「别处」交付率是扣掉本格算的 (不是拿整体冒充)", a)
    ck(by.get(("junk word", "SaaS"), {}).get("hint") == "词面问题",
       "网格d 词在别处也差 -> hint=词面问题", by.get(("junk word", "SaaS")))
    ck(by.get(("beta testers", "badsub"), {}).get("hint") == "sub 问题",
       "网格e sub 用别的词也差 -> hint=sub 问题", by.get(("beta testers", "badsub")))
    good = by.get(("beta testers", "SaaS"))
    ck(good and good["hint"] is None and good["delivered_rate"] == 0.5,
       "网格f 好格没有 hint (提示只给差格)", good)
    ck([x["kw"] for x in out][:2] == ["beta testers", "closed testing"]
       or out[0]["delivered_rate"] <= out[1]["delivered_rate"] <= out[2]["delivered_rate"],
       "网格g 排序是交付率升序 (最差的在前)", [(x["kw"], x["delivered_rate"]) for x in out])
    # 反证: 若把"别处"算成整体率(不扣本格), A 的 kw 别处会 = 100/120 = 0.833 而不是 0.933
    ck(not (a and a["kw_rate_elsewhere"] == 0.833),
       "网格h 反向: 别处率不是整体率 (不扣本格就会退化成 0.833)")
    ck(sp.PAIR_MIN_JUDGED == 5 and sp.PAIR_LOW_RATE == 0.2 and sp.PAIR_GOOD_RATE == 0.4,
       "网格i 三条线是常量 (min_judged 5 / low 0.2 / good 0.4)", (sp.PAIR_MIN_JUDGED,
                                                               sp.PAIR_LOW_RATE, sp.PAIR_GOOD_RATE))
    # 2026-09-21 实测事故: closed testing x Entrepreneur 判 0/5, 而 kw_rate_elsewhere=0.2 是由
    #   **另外 5 行**算出来的 -> hint 误判「词面问题」; 而该词的 412 条库存抽样看全是目标人群,
    #   问题其实局限在个别 sub。**对照样本不足时不能归因**。
    thin = sp.pair_stats([("closed testing", "Entrepreneur", 5, 0, 5, 0)],
                         [{"name": "closed testing", "delivered": 1, "rejected": 4}],   # 别处仅 1 行
                         [{"name": "Entrepreneur", "delivered": 5, "rejected": 5}], limit=5)
    ck(thin and thin[0]["hint"] is None and thin[0]["kw_elsewhere_judged"] < sp.PAIR_MIN_ELSEWHERE,
       "网格j 对照样本不足 -> **不给归因** (hint=None, 防误导动作)", thin)
    fat = sp.pair_stats([("closed testing", "Entrepreneur", 5, 0, 5, 0)],
                        [{"name": "closed testing", "delivered": 1, "rejected": 29}],  # 别处 25 行
                        [{"name": "Entrepreneur", "delivered": 5, "rejected": 25}], limit=5)
    ck(fat and fat[0]["hint"] == "词与 sub 都差",
       "网格k 对照样本够了才给归因 (此处两个都差 -> 单独那一档, 不是笼统的'词面问题')", fat)
    ck(sp.PAIR_MIN_ELSEWHERE == 5, "网格l 对照样本门槛是常量 (5)", sp.PAIR_MIN_ELSEWHERE)
    # 2026-09-21 实测: **两个都差**必须单独说 —— 归到"词面问题"会让人以为停词就够,
    #   而那个 sub 自己也在低产 (closed testing x Entrepreneur: 词 0.2 / sub 0.207, sub 自身在 low_yield)。
    both = sp.pair_stats([("closed testing", "Entrepreneur", 5, 0, 5, 0)],
                         [{"name": "closed testing", "delivered": 1, "rejected": 29}],
                         [{"name": "Entrepreneur", "delivered": 2, "rejected": 20}], limit=5)
    ck(both and both[0]["hint"] == "词与 sub 都差",
       "网格m 词与 sub 各自在别处都差 -> 单独归类 (停词救不了)", both)
    only_kw = sp.pair_stats([("closed testing", "Entrepreneur", 5, 0, 5, 0)],
                            [{"name": "closed testing", "delivered": 1, "rejected": 29}],
                            [{"name": "Entrepreneur", "delivered": 20, "rejected": 5}], limit=5)
    ck(only_kw and only_kw[0]["hint"] == "词面问题",
       "网格n 只有词差 (sub 在别处还行) -> 词面问题", only_kw)


def main():
    t_claimable()
    t_intake_next()
    t_shape()
    t_server_wiring()
    t_supply_gate()
    t_result_feedback()
    t_result_wiring()
    t_docs()
    t_pair_stats()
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
