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
    d = sp.intake_progress(to_score=0, claimable_now=0, drafts_missing=0, unmarked_n=3)
    ck(d["next"]["do"] == "vibe_mark_leads", "②h 草稿齐了但没标结果 -> vibe_mark_leads",
       d["next"]["do"])
    e = sp.intake_progress(to_score=0, claimable_now=0)
    ck(e["next"]["do"] == "vibe_sub_health" and e["stage_done"] is True,
       "②i 全清零 -> 本轮闭环结束 (回供给/目标检查)", e["next"]["do"])


def t_shape():
    print("== ③ 字段契约 (客户端可无脑渲染) ==")
    p = sp.intake_progress(claimed_now=1, to_score=2, claimable_now=3, limits=LIM)
    for k in ("stage", "stage_index", "stage_total", "stage_label", "stage_done",
              "round", "todo", "summary", "next"):
        ck(k in p, "③a 字段 " + k)
    ck(set(p["next"]) == {"do", "why", "args", "gate"}, "③b next 四键固定",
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
    ck("_prog = _intake_progress_fields(conn, key, scored_now=passed + rejected,"
       in SERVER, "④f 评分回执给出本轮交回条数 (scored_now = passed + rejected)")
    ck("_out.update(_prog)" in SERVER, "④g 评分回执真的挂上 progress")
    ck('"to_score_by_sub": by_sub' in SERVER and "GROUP BY 1,2" in SERVER,
       "④k 逐订阅摊开待评分 (一次 GROUP BY 同时给 agent/web 与 by_sub)")
    # 实测踩过: by_sub 算出来了却没传进 builder -> 回执里 to_score_by_sub 恒为 {}
    ck('to_score_by_sub=lim.get("to_score_by_sub")' in SERVER,
       "④l by_sub 真的传进 intake builder (不是只算不用)")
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


def main():
    t_claimable()
    t_intake_next()
    t_shape()
    t_server_wiring()
    t_docs()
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
