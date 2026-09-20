#!/usr/bin/env python3
"""阶段进度 + 下一步 (owner 2026-09-2x: "回执里驱动下一步的字段, 要包含现阶段的完成程度").

owner 原话: "领取-判定-交回, 领取了多少, 要评分, 评分交回后还有多少可以领……
这个循环走完待领为零了才进行下一步"。

问题: 回执此前只给**散装数字** (pending_count / quota_used / items[]), agent 得自己
拼"我在哪一步、这一步走完没有、下一步调谁"; 文档那边也只能写成"工具字典"——
于是实测出现: 判完 relevant 不知道要接着写草稿、手上还有待评分就继续领新货。

模型 (两阶段状态机, 纯函数, 零 DB 零 LLM):
  stage=intake   领取 → 判定 → 交回   (内循环: 只要还有待评分就先交回; 交回清零后
                                       若还能领 (claimable_now>0) 就再领一批)
  stage=outreach 触达: 写草稿 (draft_prompt → draft= 回传) → 发出 → 标记结果
  进入下一个阶段的**唯一条件**: 本阶段 stage_done=true
  —— intake 的 stage_done = 待评分 0 且 可领 0 (owner 的"待领为零")

每个 builder 都返回同构的 dict (字段名固定, 客户端可无脑渲染):
  stage / stage_index / stage_total / stage_label / stage_done
  round{claimed_now,scored_now,delivered_now}   本轮做了多少
  todo{to_score,to_score_web,claimable_now,limits{...}}  还差多少 (完成程度)
  summary                                       一句话人读 "完成程度"
  next{do,why,args,gate}                        下一步调谁 (机器可执行)
"""
from __future__ import annotations

STAGE_INTAKE = "intake"
STAGE_OUTREACH = "outreach"
STAGE_ORDER = (STAGE_INTAKE, STAGE_OUTREACH)
STAGE_LABELS = {
    STAGE_INTAKE: "领取 → 判定 → 交回",
    STAGE_OUTREACH: "触达: 写草稿 → 发出 → 标记结果",
}
STAGE_DONE_RULE = ("本阶段走完 (stage_done=true = 待评分 0 且可领 0) 才进入下一阶段; "
                   "只要还能领, 就还在领取-判定-交回的内循环里")


def _i(v) -> int:
    try:
        return max(0, int(v or 0))
    except Exception:  # noqa: BLE001
        return 0


def _limits(limits: dict | None) -> dict:
    lim = dict(limits or {})
    out = {"pool_available": _i(lim.get("pool_available")),
           "daily_left": _i(lim.get("daily_left")),
           "quota_left": _i(lim.get("quota_left")),
           "gate_left": _i(lim.get("gate_left"))}
    if lim.get("gate_limit") is not None:
        out["gate_limit"] = _i(lim.get("gate_limit"))
    if lim.get("wallet") is not None:
        out["wallet"] = round(float(lim.get("wallet") or 0.0), 6)
    if lim.get("currency"):
        out["currency"] = str(lim.get("currency"))
    return out


def claimable_now(*, pool_available: int, daily_left: int, quota_left: int,
                  gate_left: int, affordable_over: int = 0) -> int:
    """现在**真能领多少** —— 与 vibe_leads 的可领逻辑同源 (取四者最小)。

    与 billing.plan_claim 一致: 可领 = min(池里可立即领的 (new) / 今日剩余 /
    月额度剩余 + 钱包买得起的超额, / 闸门剩余)。任何一项为 0 都领不动, 不是"没货"
    一种原因 —— 所以调用方必须把四项分列 (limits), 别只回一个数。
    """
    cap = _i(quota_left) + _i(affordable_over)
    return max(0, min(_i(pool_available), _i(daily_left), cap, _i(gate_left)))


def _base_next(*, do: str, why: str, gate: str = "", **args) -> dict:
    return {"do": do, "why": why, "args": {k: v for k, v in args.items() if v not in (None, "")},
            "gate": gate or STAGE_DONE_RULE}


def intake_progress(*, claimed_now: int = 0, to_score: int = 0, to_score_web: int = 0,
                    scored_now: int = 0, delivered_now: int = 0,
                    claimable_now: int = 0, limits: dict | None = None,
                    drafts_missing: int = 0, drafts_written: int = 0,
                    unmarked_n: int = 0, next_delivered_id: int = 0,
                    delivered_total: int = 0, to_score_by_sub: dict | None = None) -> dict:
    """intake 阶段进度。claimable_now 建议用本模块的 claimable_now() 算 (同源)。"""
    claimed_now, to_score = _i(claimed_now), _i(to_score)
    to_score_web, scored_now = _i(to_score_web), _i(scored_now)
    delivered_now, claim = _i(delivered_now), _i(claimable_now)
    drafts_missing, unmarked_n = _i(drafts_missing), _i(unmarked_n)
    done = (to_score == 0 and claim == 0)
    lim = _limits(limits)
    # 2026-09-2x (实测发现): to_score 是**账号口径** (闸门只按 api_key 数), 而
    #   vibe_leads(subscription_id, peek=True) 的待评分清单是**逐订阅**的 ——
    #   于是"欠 1 条但在本订阅里看不到"会永远清不了零, 阶段永远进不去。
    #   这里把账号口径摊到订阅上, 并让 next.args 直接给出该去哪些订阅领/评。
    _bysub = {int(k): _i(v) for k, v in (to_score_by_sub or {}).items() if _i(v) > 0}
    _subs_hint = [s for s in sorted(_bysub, key=lambda s: -_bysub[s])[:10]] or None

    if to_score > 0:
        nxt = _base_next(
            do="vibe_submit_score",
            why=("手上有 %d 条已领取**未判定** —— 先交回这批判定 (评分免费, "
                 "一次调用最多 100 条 = 1 个 pipeline token); 判定清零后闸门才解开, "
                 "才能领下一批" % to_score),
            n_items=to_score, note="verdict=relevant 才进交付列表",
            to_score_by_sub=dict(_bysub) or None, subscription_ids=_subs_hint)
    elif claim > 0:
        nxt = _base_next(
            do="vibe_leads",
            why=("待评分为 0 且现在还能领 %d 条 (池 %d / 今日剩 %d / 月额度剩 %d / 闸门剩 %d)"
                 " —— 内循环继续: 再领一批, 然后判定、交回" %
                 (claim, lim.get("pool_available", 0), lim.get("daily_left", 0),
                  lim.get("quota_left", 0), lim.get("gate_left", 0))),
            limit=claim, peek_first=True)
    elif drafts_missing > 0 or unmarked_n > 0:
        _why = ("intake 阶段走完 (待评分 0 / 可领 0) → 进入触达阶段: "
                "%d 条交付还没草稿, %d 条发出去还没标结果" % (drafts_missing, unmarked_n))
        nxt = (_base_next(do="vibe_outreach_advice", why=_why,
                          delivered_id=next_delivered_id, include_body=True)
               if drafts_missing > 0 else
               _base_next(do="vibe_mark_leads", why=_why,
                          outcome="(valid|invalid|contacted)"))
    else:
        nxt = _base_next(
            do="vibe_sub_health",
            why=("intake 走完且触达无欠账 (无待评分/无可领/无待写草稿/无待标结果) —— "
                 "本轮闭环结束, 下一轮从供给健康/目标检查重新开始"),
            gate="本阶段已走完")

    summary = ("本阶段(%s) 本轮: 领 %d / 判 %d / 交付 %d; 还差: 待评分 %d, 可领 %d%s"
               % (STAGE_LABELS[STAGE_INTAKE], claimed_now, scored_now, delivered_now,
                  to_score, claim,
                  ("; 下一阶段欠: 待写草稿 %d, 待标结果 %d" % (drafts_missing, unmarked_n))
                  if (drafts_missing or unmarked_n) else ""))
    return {"stage": STAGE_INTAKE,
            "stage_index": STAGE_ORDER.index(STAGE_INTAKE) + 1,
            "stage_total": len(STAGE_ORDER),
            "stage_label": STAGE_LABELS[STAGE_INTAKE],
            "stage_done": bool(done),
            "round": {"claimed_now": claimed_now, "scored_now": scored_now,
                      "delivered_now": delivered_now},
            "todo": {"to_score": to_score, "to_score_web": to_score_web,
                     "to_score_by_sub": _bysub,
                     "claimable_now": claim, "delivered_total": _i(delivered_total),
                     "limits": lim},
            "summary": summary,
            "next": nxt}


def outreach_progress(*, delivered_total: int = 0, drafts_missing: int = 0,
                      drafts_written: int = 0, unmarked_n: int = 0,
                      next_delivered_id: int = 0, draft_saved_now: bool = False,
                      claimable_now: int = 0, to_score: int = 0,
                      limits: dict | None = None) -> dict:
    """outreach 阶段进度 (vibe_outreach_advice 的响应挂在 progress)。"""
    delivered_total, drafts_missing = _i(delivered_total), _i(drafts_missing)
    drafts_written, unmarked_n = _i(drafts_written), _i(unmarked_n)
    claim, to_score = _i(claimable_now), _i(to_score)
    lim = _limits(limits)
    done = (drafts_missing == 0 and unmarked_n == 0)

    if drafts_missing > 0:
        nxt = _base_next(
            do="vibe_outreach_advice",
            why=("还有 %d 条交付没草稿%s —— 逐条取任务书 (draft_prompt) → 你的 LLM 写 "
                 "≤18 词 → 同一工具 draft= 回传" %
                 (drafts_missing, " (本条已存)" if draft_saved_now else "")),
            delivered_id=next_delivered_id, include_body=True)
    elif unmarked_n > 0:
        nxt = _base_next(
            do="vibe_mark_leads",
            why=("%d 条交付已发出但**没标结果** —— 标完才能反哺词面质量" % unmarked_n),
            outcome="(valid|invalid|contacted)")
    elif to_score > 0 or claim > 0:
        nxt = _base_next(
            do="vibe_submit_score" if to_score > 0 else "vibe_leads",
            why=("触达欠账清零 → 回 intake 阶段: 待评分 %d, 可领 %d" % (to_score, claim)),
            n_items=(to_score or None), limit=(claim or None))
    else:
        nxt = _base_next(
            do="vibe_delivered",
            why="触达阶段也走完 (无待写草稿/无待标结果) —— 复盘已交付清单或等下一轮",
            gate="本阶段已走完")

    summary = ("本阶段(%s) 已交付 %d 条: 有草稿 %d / 还差草稿 %d; 已发未标结果 %d"
               % (STAGE_LABELS[STAGE_OUTREACH], delivered_total, drafts_written,
                  drafts_missing, unmarked_n))
    return {"stage": STAGE_OUTREACH,
            "stage_index": STAGE_ORDER.index(STAGE_OUTREACH) + 1,
            "stage_total": len(STAGE_ORDER),
            "stage_label": STAGE_LABELS[STAGE_OUTREACH],
            "stage_done": bool(done),
            "round": {"draft_saved_now": bool(draft_saved_now)},
            "todo": {"drafts_missing": drafts_missing, "drafts_written": drafts_written,
                     "unmarked_delivered": unmarked_n, "delivered_total": delivered_total,
                     "limits": lim},
            "summary": summary,
            "next": nxt}
