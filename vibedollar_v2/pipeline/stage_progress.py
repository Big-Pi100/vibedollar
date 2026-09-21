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


# ── 供给侧回灌门 (2026-09-2x owner: "评分结果没有回灌到词表/sub优化吗?") ──────────
# 判定确实回灌了 (scoring_feedback + lead_pool.status + 词级计数), 但**回灌 ≠ 自动动作**:
# 服务端零决策, 停词/移 sub 要 agent 调 vibe_keyword_remove / vibe_sub_list_update。
# 于是闭环的第三件事是: **让回执把这一步驱动出来** —— 噪声证据够了就别再领, 先修词面/清单,
# 否则下一批还是同一批噪声 (实测: r/Entrepreneur+revenue 已 retire, 但 36 条旧库存还在池里)。
NOISE_MIN_JUDGED = 10      # 判过多少条才算证据 (与决策表 qc>=3 同精神, 更严一点)
NOISE_RATE = 0.90          # 噪声率阈值 rejected/(delivered+rejected)
BATCH_MIN_N = 5            # 本批判定数达到多少才用"本批噪声率"说话
BATCH_RATE = 0.80          # 本批 irrelevant 占比阈值
TO_MARK_IDS_LIMIT = 20     # to_mark.delivered_ids 每次最多给多少个 (多余靠 ids_truncated 告知)


def _noise_rows(rows, key_field: str = "kw") -> list:
    """从计数行里挑出"判过 >=10 条且噪声率 >=90%"的项 (按入池量降序, 最多 5 条)。

    2026-09-21 实盘补丁: 每行加 `zero_delivered` —— **"噪声率高" ≠ "该停"**。
    设计文档一直是「**0 delivered + ≥2 rejected**」(frontend-agent-refactor-design-20260907.md:356),
    skill 决策表也写着「delivered>0 的词不停, flagging weak 只表示 watch」
    (publish/vibedollar-skill/scripts/kw_opt.md), 但这里早期只实现了"噪声率>=90%",
    把 `delivered` 丢掉了 —— 于是 sub 355 上 **`beta users`(已交付 44 条, 全表最多之一)
    被判成"噪声词、建议删"**。证据列表照旧全给 (它确实是证据), 但**只有零交付的项才构成退役建议**。"""
    out = []
    for r in (rows or []):
        d, rj = _i(r.get("delivered")), _i(r.get("rejected"))
        judged = d + rj
        if judged < NOISE_MIN_JUDGED:
            continue
        rate = (rj / judged) if judged else 0.0
        if rate < NOISE_RATE:
            continue
        out.append({key_field: r.get(key_field), "pooled": _i(r.get("pooled")),
                    "delivered": d, "rejected": rj, "noise_rate": round(rate, 3),
                    "zero_delivered": d == 0,
                    "unclaimed": _i(r.get("unclaimed"))})
    out.sort(key=lambda x: (-x["pooled"], str(x.get(key_field))))
    return out[:5]


def supply_check(*, noise_kw=None, noise_subs=None, batch_n: int = 0,
                 batch_irrelevant_rate=None, unclaimed_noise: int = 0) -> dict:
    """供给侧回灌门: 证据够了就 `gate=true`, 让 next 先去修词面/sub 再继续领。"""
    kws = _noise_rows(noise_kw, "kw")
    subs = _noise_rows(noise_subs, "sub")
    n = _i(batch_n)
    rate = None if batch_irrelevant_rate is None else round(float(batch_irrelevant_rate), 3)
    batch_hit = bool(n >= BATCH_MIN_N and rate is not None and rate >= BATCH_RATE)
    gate = bool(kws or subs or batch_hit)
    # 2026-09-21: 退役建议只给**零交付**的项; 有交付的只标注观察 (与 skill 决策表一致)。
    zero_kw = [x for x in kws if x["zero_delivered"]]
    watch_kw = [x for x in kws if not x["zero_delivered"]]
    zero_sb = [x for x in subs if x["zero_delivered"]]
    watch_sb = [x for x in subs if not x["zero_delivered"]]
    bits = []
    if zero_kw:
        bits.append("零交付噪声词 " + ", ".join("%s(%d/%d 无关)" % (x["kw"], x["rejected"],
                                          x["rejected"] + x["delivered"]) for x in zero_kw[:3]))
    if zero_sb:
        bits.append("零交付噪声 sub " + ", ".join("%s(%d/%d)" % (x["sub"], x["rejected"],
                                        x["rejected"] + x["delivered"]) for x in zero_sb[:3]))
    if watch_kw:
        bits.append("低产但**有交付**的词 " + ", ".join(
            "%s(%d/%d 无关, 已交付 %d, **不建议停**)" % (x["kw"], x["rejected"],
            x["rejected"] + x["delivered"], x["delivered"]) for x in watch_kw[:3]))
    if watch_sb:
        bits.append("低产但**有交付**的 sub " + ", ".join(
            "%s(%d/%d, 已交付 %d, **不建议移**)" % (x["sub"], x["rejected"],
            x["rejected"] + x["delivered"], x["delivered"]) for x in watch_sb[:3]))
    if batch_hit:
        bits.append("本批 %d 条里 %.0f%% 判无关" % (n, (rate or 0) * 100))
    why = ("；".join(bits) + " —— **这是你的活** (服务端只给数据与入口, 不是等人的批准): "
           "停词/移 sub **只针对零交付的项** —— "
           "vibe_keyword_remove(subscription_id, kw, force=true, note=理由) / "
           "vibe_sub_list_update(subscription_id, subs=[…], mode=\"remove\"); "
           "**有交付的项按 skill 决策表保留** (delivered>0 不自停, flagging weak 只等于观察): "
           "想留词但不要旧库存 → vibe_pool_purge(subscription_id, kw=…) (先 dry_run); "
           "做完 vibe_opt_log(outcome=..., reason=...) 记一笔, 再领下一批。"
           "**别问、也别继续把噪声领出来**"
           if gate else "供给侧暂无达标噪声 (需判过 >=%d 条且噪声率 >=%.0f%%)"
           % (NOISE_MIN_JUDGED, NOISE_RATE * 100))
    return {"gate": gate, "why": why, "noise_kw": kws, "noise_subs": subs,
            # 2026-09-2x (owner: "交付率、sub管理历史这些要给 agent 看, agent 来决定"):
            #   门只是**证据 + 建议**, 不是替 agent 决策 —— 可以照领, 也可以先修。
            "override_allowed": True,
            "disclaimer": ("门只是证据 + 建议 (服务端零决策): 交付率/清单历史见 "
                           "stats (subs/kw/sub_history/low_yield) —— 先修词面/清单还是"
                           "照常领取, 由你决定"),
            "batch": {"n": n, "irrelevant_rate": rate},
            "unclaimed_noise": _i(unclaimed_noise),
            "rule": {"min_judged": NOISE_MIN_JUDGED, "noise_rate": NOISE_RATE,
                     "removal_requires_zero_delivered": True,
                     "batch_min_n": BATCH_MIN_N, "batch_rate": BATCH_RATE}}

# ── (词 x sub) 网格 (2026-09-21) ─────────────────────────────────────────────
# 由来: 实测同一个词能在一个 sub 95%、在另一个 sub 0% (closed testing 全局 95% /
#   b2bmarketing 13%; feedback wanted 全局 65% / Entrepreneur 7%)。词表和清单各自都是
#   "平"的, 谁也表达不了"W 在 A 里是好词、在 B 里是垃圾" —— 于是低精度被误读成"这个 sub 不行",
#   差点把 4 个**人群没问题**的 sub 删掉。
#
# 本函数只做**确定性聚合 + 摆证据**, 服务端不设门、不自动排除 (那会是隐藏的语义机制,
#   违反 docs/core/01 §模型层分工原则)。排除必须由调用方声明。
PAIR_MIN_JUDGED = 5      # 少于这些判过的不给结论
PAIR_LOW_RATE = 0.20     # 配对算"差"的线
PAIR_GOOD_RATE = 0.40    # 词/sub 在**别处**算"还行"的线
# 2026-09-21 实测补: "别处"的对照**也要够样本**才配下结论。
#   事故: closed testing x Entrepreneur 判 0/5, 而 kw_rate_elsewhere=0.2 是由**另外 5 行**
#   (GrowthHacking 1/5) 算出来的 —— hint 因此判成"词面问题", 可实际这个词的 412 条未领库存
#   抽样看全是 Android 开发者招测试者(正是目标人群), 问题被局限在两个 sub 里。
#   对照样本不足时 hint 必须是 None(证据不足), 不能给一个会误导动作的归因。
PAIR_MIN_ELSEWHERE = 5


def _rate_of(d, rj):
    j = (d or 0) + (rj or 0)
    return (round(d / j, 3) if j else None)


def _minus(tot, part):
    """从合计里扣掉本格, 得到"在别处"的 (delivered, rejected)。"""
    return (max(0, int(tot[0]) - int(part[0])), max(0, int(tot[1]) - int(part[1])))


def pair_stats(pair_rows, kw_rows, sub_rows, *, limit: int = 10,
               min_judged: int = PAIR_MIN_JUDGED) -> list:
    """(词 x sub) 网格: 每个配对的交付率 + 「词在别处 / sub 用别的词」对照 + 提示。

    pair_rows: [(kw, sub, pooled, delivered, rejected, unclaimed), ...] (DB 行原样)
    kw_rows / sub_rows: _collect() 出来的词级 / sub 级行 (含 delivered/rejected/judged)

    每格返回: kw / sub / pooled / delivered / rejected / judged / delivered_rate / unclaimed
      + kw_rate_elsewhere / sub_rate_other_kw  (扣掉本格后的"别处"交付率 —— 定位问题在哪)
      + hint: 配对问题(词与 sub 各自在别处都好) / 词面问题 / sub 问题 / **词与 sub 都差** /
        None(样本不足或格不差) —— 判据全在这行自带的数据里(含 *_judged 对照样本量), 可复算
    排序: 交付率升序 (最差的在前), 只收 judged >= min_judged 的格。
    """
    kw_i = {str(x.get("name") or "").lower(): x for x in (kw_rows or [])}
    sub_i = {str(x.get("name") or "").lower(): x for x in (sub_rows or [])}
    out = []
    for r in (pair_rows or []):
        kw, sub = str(r[0] or ""), str(r[1] or "")
        pooled, d, rj, nw = int(r[2] or 0), int(r[3] or 0), int(r[4] or 0), int(r[5] or 0)
        judged = d + rj
        if judged < min_judged:
            continue
        rate = _rate_of(d, rj)
        kwx = kw_i.get(kw.lower())
        sbx = sub_i.get(sub.lower())
        _kwe = _minus((int(kwx.get("delivered") or 0), int(kwx.get("rejected") or 0)),
                      (d, rj)) if kwx else (0, 0)
        _sbe = _minus((int(sbx.get("delivered") or 0), int(sbx.get("rejected") or 0)),
                      (d, rj)) if sbx else (0, 0)
        kw_else, sub_else = _rate_of(*_kwe), _rate_of(*_sbe)
        hint = None
        if rate is not None and rate < PAIR_LOW_RATE:
            # ⚠️ 对照样本要够 (PAIR_MIN_ELSEWHERE), 否则不给归因 —— 见常量处的事故说明
            _kwenough = (_kwe[0] + _kwe[1]) >= PAIR_MIN_ELSEWHERE
            _sbenough = (_sbe[0] + _sbe[1]) >= PAIR_MIN_ELSEWHERE
            kwok = _kwenough and kw_else >= PAIR_GOOD_RATE
            subok = _sbenough and sub_else >= PAIR_GOOD_RATE
            # 2026-09-21 实测补: **两个都差**必须单独说 —— 否则会归到"词面问题", 让人以为
            #   停词就能解决, 而那个 sub 自己也在低产 (实测 closed testing x Entrepreneur:
            #   词的别处率 0.2, sub 的别处率 0.207 且该 sub 就在 low_yield.subs 里)。
            if kwok and subok:
                hint = "配对问题"
            elif _kwenough and not kwok and _sbenough and not subok:
                hint = "词与 sub 都差"
            elif _kwenough and not kwok:
                hint = "词面问题"
            elif _sbenough and not subok:
                hint = "sub 问题"
        out.append({"kw": kw, "sub": sub, "pooled": pooled, "delivered": d, "rejected": rj,
                    "judged": judged, "delivered_rate": rate, "unclaimed": nw,
                    "kw_rate_elsewhere": kw_else, "sub_rate_other_kw": sub_else,
                    # 对照样本量一并给出 —— hint 的依据要可审计
                    "kw_elsewhere_judged": _kwe[0] + _kwe[1],
                    "sub_other_kw_judged": _sbe[0] + _sbe[1],
                    "hint": hint})
    out.sort(key=lambda x: ((x["delivered_rate"] if x["delivered_rate"] is not None else 1.0),
                            -x["judged"], str(x["kw"])))
    return out[:limit]


def _evidence(sent_n, alive_n, removed_n, replied_n, replied_ids, reply_rate,
              last_checked_at, self_deleted_n=0) -> dict:
    """客观结果证据 (发出去之后的机械事实) —— 给 agent 判 valid 用的, 不是判定本身。"""
    sent = _i(sent_n)
    return {"sent": sent, "alive": _i(alive_n), "removed": _i(removed_n),
            "self_deleted": _i(self_deleted_n),
            "replied": _i(replied_n),
            "reply_rate": (round(float(reply_rate), 3) if reply_rate is not None
                           else (round(_i(replied_n) / sent, 3) if sent else None)),
            "replied_ids": list(replied_ids or []),
            "last_checked_at": last_checked_at,
            "note": ("由服务端监控腿自动复查 (T+24h/72h/7d): 存活/被删/有人回 —— "
                     "有人回 = 强有效信号, 但 valid/成交仍由你判")}


def _base_next(*, do: str, why: str, gate: str = "", advisory: bool = False, **args) -> dict:
    d = {"do": do, "why": why, "args": {k: v for k, v in args.items() if v not in (None, "")},
         "gate": gate or STAGE_DONE_RULE}
    # 2026-09-2x (干净 agent B5): advisory 文档写在 next 顶层, 实际落进了 args —— 修正为顶层
    if advisory:
        d["advisory"] = True
    return d


def _mark_alt(*, sent_n, unmarked_n, to_mark_ids=None, to_mark_lead_ids=None) -> tuple | None:
    """"还欠标记"的并列项 —— **sent=0 时不能推 vibe_mark_leads** (没发过没有结果可标)。"""
    if not unmarked_n:
        return None
    if _i(sent_n) == 0:
        return ("vibe_outreach_sent",
                "%d 条交付还没发出去 —— 发出后调它登记 (用 delivered_ids)" % unmarked_n)
    return ("vibe_mark_leads", "先标这 %d 条的结果" % unmarked_n)


def _alts(primary: str, drivers: list) -> list:
    """除 next 之外**还欠着的事** —— 一个订阅常常同时欠"草稿/标记/修词面"。

    2026-09-2x (355 实测): 供给门把 next 指到 vibe_keywords, 而同订阅还有 46 条交付
    没草稿 —— 只给一个 next 会让 agent 以为没有别的欠账。这里把其余驱动并列出来
    (只是**并列**, 优先级仍由 next.do 决定; 服务端不替你做取舍)。
    """
    out = []
    for item in (drivers or []):
        if not item:          # 条件驱动 (xxx if cond else None) 会留 None, 跳过
            continue
        d, why = item
        if not d or d == primary:
            continue
        out.append({"do": d, "why": why})
    return out[:3]


def intake_progress(*, claimed_now: int = 0, to_score: int = 0, to_score_web: int = 0,
                    scored_now: int = 0, delivered_now: int = 0,
                    claimable_now: int = 0, limits: dict | None = None,
                    drafts_missing: int = 0, drafts_written: int = 0,
                    unmarked_n: int = 0, next_delivered_id: int = 0,
                    delivered_total: int = 0, to_score_by_sub: dict | None = None,
                    supply: dict | None = None, drafts_open: int | None = None,
                    vetoed_n: int = 0, to_mark_ids=None, sent_n: int = 0,
                    alive_n: int = 0, removed_n: int = 0, replied_n: int = 0,
                    replied_ids=None, reply_rate=None,
                    last_checked_at=None, self_deleted_n: int = 0,
                    scope: str = "", by_sub=None, to_mark_lead_ids=None,
                    face_missing=None, face_anchor=None) -> dict:
    """intake 阶段进度。claimable_now 建议用本模块的 claimable_now() 算 (同源)。"""
    claimed_now, to_score = _i(claimed_now), _i(to_score)
    to_score_web, scored_now = _i(to_score_web), _i(scored_now)
    delivered_now, claim = _i(delivered_now), _i(claimable_now)
    drafts_missing, unmarked_n = _i(drafts_missing), _i(unmarked_n)
    vetoed_n = _i(vetoed_n)
    _open = _i(drafts_open) if drafts_open is not None else max(0, drafts_missing - vetoed_n)
    # 2026-09-21 (owner: 先让 agent 从清单里搜索…先定位 sub 锚点; 实测 26 个订阅搜索面
    #   为空 → 26/26 零候选, 但回执报的是 stage_done=true + next=vibe_sub_health ——
    #   "闭环结束" 把"永远不会产出"说成了"没事可做"): 搜索面为空 = 配置缺口,
    #   阶段不可能走完。把它钉进 done 与 next 的优先级。
    _face = [int(x) for x in (face_missing or []) if str(x).strip()]
    # owner 2026-09-21: **定位 sub 的锚点词**与**帖子/评论搜索词**不同源 ——
    #   sub 按行业/人群/兴趣/话题区分 (来自 sd_json.demand_side 目标人群画像);
    #   帖子词是作者会说的话 (来自 demand_pain 第一人称痛点)。回执把两段原文
    #   与各自来源都摊开, 由 agent 自己换词 (服务端零 LLM, 不替它决定措辞)。
    _fa = face_anchor if isinstance(face_anchor, dict) else {}
    done = (to_score == 0 and claim == 0 and not _face)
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
        _a = _alts(nxt["do"], [
            ("vibe_outreach_advice", "%d 条交付还没草稿" % _open) if _open else None,
            _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n,
                      to_mark_ids=to_mark_ids, to_mark_lead_ids=to_mark_lead_ids),
            ("vibe_keywords", "供给噪声: %s" % (supply.get("why") or "")) if (supply or {}).get("gate") else None])
        if _a:
            nxt["alternatives"] = _a
    elif _face:
        # 2026-09-21 (owner: 先让 agent 从清单里搜索, 按产品描述/供需分析定位锚点):
        #   冷启动的**根**分支 —— 语料只经 sub 清单进来 (product_match), 清单为空则
        #   管线每轮在闸门处直接返回, 词表再好也 0 候选。这不是「在跑但这一轮没料」。
        _fs = ", ".join(str(s) for s in _face[:5])
        nxt = _base_next(
            do="vibe_sub_list_update",
            why=("订阅 %s 的 **sub 搜索面是空的** —— 匹配只在该清单内的 sub 语料里跑,"
                 "空清单 = **永远不会产出候选** (不等于「在跑但这一轮没料」)。先定锚点 ——"
                 "⚠️ **sub 锚点词只能来自 demand_side(目标人群画像): 行业/人群/兴趣/话题**;"
                 " 不要把 demand_pain 的**说话内容** (如 first customers / 我拿不到客户)"
                 "当成 sub 定位词 —— 那是帖子/评论搜索词, 两者**不同源**。"
                 "⚠️ 锚点词**由你自己**从 audience_profile 里提 (服务端不抽词、不给候选词;"
                 " 也可以直接问客户要 sub)。用 vibe_sub_catalog(query=<人群/行业短词>) 给 A 面(真实交付过"
                 "的 sub)+B/C 面(名录词法候选), vibe_sub_search 全量目录检索; 每条都带该"
                 " sub 的 **rules 原文**(版主写的定位, 如 Stay on Topic / All posts should"
                 " be related to X —— 比简介更准) 与 public_description, 用它判「这个社区"
                 "的人是不是你的客户」; 挑完 vibe_sub_list_update(subscription_id, subs=[…],"
                 " mode=replace) 落清单。服务端零 LLM, 不代生成" % _fs),
            subscription_ids=[s for s in _face[:10]] or None,
            anchor_words_from=(_fa.get("anchor_words_from") or None),
            audience_profile=(_fa.get("audience_profile") or None),
            keyword_words_from=(_fa.get("keyword_words_from") or None),
            demand_pain=(_fa.get("demand_pain") or None),
            sd_missing_side=(_fa.get("sd_missing_side") or None),
            missing=["no_sub_list"],
            face_missing_subs=[s for s in _face[:10]] or None,
            gate="搜索面为空 —— 这是产出候选的前提 (setup.config_missing); 不是等人批准")
        _a = _alts(nxt["do"], [
            ("vibe_outreach_advice", "%d 条交付还没草稿" % _open) if _open else None,
            _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n,
                      to_mark_ids=to_mark_ids, to_mark_lead_ids=to_mark_lead_ids)])
        if _a:
            nxt["alternatives"] = _a
    elif claim > 0 and supply and supply.get("gate"):
        # 2026-09-2x: **回灌门** —— 还能领, 但证据说再领还是噪声: 先把词面/清单修了
        nxt = _base_next(
            do="vibe_keywords",
            why=("还能领 %d 条, 但先别领: %s" % (claim, supply.get("why") or "")),
            subscription_ids=_subs_hint,
            noise_kw=[x.get("kw") for x in (supply.get("noise_kw") or [])] or None,
            noise_subs=[x.get("sub") for x in (supply.get("noise_subs") or [])] or None,
            gate="先修供给侧 (回灌门), 再回内循环领取/判定",
            advisory=True)   # 顶层 next.advisory (干净 agent B5: 原落在 args 里)
        _a = _alts(nxt["do"], [
            ("vibe_outreach_advice", "%d 条交付还没草稿" % _open) if _open else None,
            _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n,
                      to_mark_ids=to_mark_ids, to_mark_lead_ids=to_mark_lead_ids),
            ("vibe_leads", "还能领 %d 条 (跳过供给门直接领)" % claim)])
        if _a:
            nxt["alternatives"] = _a
    elif claim > 0:
        nxt = _base_next(
            do="vibe_leads",
            why=("待评分为 0 且现在还能领 %d 条 (池 %d / 今日剩 %d / 月额度剩 %d / 闸门剩 %d)"
                 " —— 内循环继续: 再领一批, 然后判定、交回" %
                 (claim, lim.get("pool_available", 0), lim.get("daily_left", 0),
                  lim.get("quota_left", 0), lim.get("gate_left", 0))),
            limit=claim, peek_first=True)
        _a = _alts(nxt["do"], [
            ("vibe_outreach_advice", "%d 条交付还没草稿" % _open) if _open else None,
            _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n,
                      to_mark_ids=to_mark_ids, to_mark_lead_ids=to_mark_lead_ids)])
        if _a:
            nxt["alternatives"] = _a
    elif _open > 0 or unmarked_n > 0:
        _why = ("intake 阶段走完 (待评分 0 / 可领 0) → 进入触达阶段: "
                "%d 条交付还没草稿%s, %d 条发出去还没标结果"
                % (_open, (" (另有 %d 条按判定不该回, 不占流程)" % vetoed_n) if vetoed_n else "",
                   unmarked_n))
        if _open > 0:
            nxt = _base_next(do="vibe_outreach_advice", why=_why,
                             delivered_id=next_delivered_id, include_body=True)
            _a = _alts(nxt["do"], [
                _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n),
                ("vibe_leads", "回内循环领下一批 (还能领 %d)" % claim) if claim else None])
            if _a:
                nxt["alternatives"] = _a
        elif _i(sent_n) == 0:
            # 2026-09-2x (干净 agent 实测 P0): 一条都没发出去时 next 指向"标记结果",
            #   而 sent/alive/replied 全 0 —— 三个 outcome 只能编造。真正的缺口在客户侧。
            nxt = _base_next(
                do="vibe_outreach_sent",
                why=("%d 条交付草稿已就绪, 但一条都还没发出去 (outreach.sent=0) —— 标记结果"
                     "的前提是**真的发出过**: 发出后调 vibe_outreach_sent(lead_id) 登记 "
                     "(服务端会去找你的评论, 找到即自动标 contacted 并起 T+24h/72h/7d 复查);"
                     "也可以什么都不做, 监控腿每 6 小时按用户名自动发现" % unmarked_n),
                lead_ids=(to_mark_lead_ids or None),
                delivered_ids=(to_mark_ids or None),
                note="**两个 id 都认** (已做兼容): 推荐 delivered_ids (交付行 id); "
                     "lead_ids 是候选 id, 仅供对照")
            _a = _alts(nxt["do"], [
                ("vibe_leads", "回内循环领下一批 (还能领 %d)" % claim) if claim else None,
                _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n)])
            if _a:
                nxt["alternatives"] = _a
        else:
            nxt = _base_next(do="vibe_mark_leads", why=_why,
                             delivered_ids=(to_mark_ids or None),
                             outcome="(valid|invalid|contacted)")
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
    if _face:
        # 搜索面为空必须出现在人读的那一行里 —— 否则 summary 与 next 会互相矛盾
        #   ("还差: 待评分 0, 可领 0" 读起来像"没事了")。
        summary += (" [搜索面为空: 订阅 %s —— 先 vibe_sub_list_update 定锚点]"
                    % ", ".join(str(s) for s in _face[:5]))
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
                     # 冷启动配置缺口 (搜索面为空) —— 与 setup.config_missing 同源, 供
                     #   客户端一眼看出"不是没料, 是还没定搜索面"。
                     "face": {"missing_subs": list(_face),
                              "anchor_words_from": (_fa.get("anchor_words_from") or None),
                              "keyword_words_from": (_fa.get("keyword_words_from") or None),
                              "config_missing": bool(_face)},
                     "to_mark": {"n": unmarked_n, "delivered_ids": list(to_mark_ids or []),
                                 "lead_ids": list(to_mark_lead_ids or []),
                                 "scope": scope or "",
                                 "ids_limit": TO_MARK_IDS_LIMIT,
                                 "ids_truncated": unmarked_n > len(to_mark_ids or []),
                                 "outcome_legend": "valid(成交/有效)|invalid(无效)|contacted(已触达)"},
                     "vetoed_n": vetoed_n,
                     # 2026-09-2x (owner: "为什么子代理不领完所有的待领?"): 内循环的**终点**
                     #   以前只有 claimable_now 一个数, 没有任何东西告诉你"还差多少轮 / 有没有领完"。
                     #   现在把"这条路还有多长"直接报出来。
                     "drain": {"unclaimed_total": lim.get("pool_available", 0),
                               "rounds_estimate": (0 - (-int(lim.get("pool_available", 0) or 0)
                                                        // max(1, int(lim.get("gate_limit", 0) or 1)))),
                               "note": ("内循环终点 = 把 unclaimed_total 领空; 若你按自己的预算"
                                        "分批, 请在收尾时说清[本轮领/判了多少 + 还剩多少]——"
                                        "领一批就停不是终点")},
                     "outreach": _evidence(sent_n, alive_n, removed_n, replied_n,
                                           replied_ids, reply_rate, last_checked_at,
                                           self_deleted_n),
                     # 2026-09-2x: 触达欠账的口径 (账号 / 订阅) + 账号口径时摊到订阅
                     "outreach_scope": scope or "",
                     "outreach_by_sub": list(by_sub or []),
                     "limits": lim, "supply": supply or {}},
            "summary": summary,
            "next": nxt}


def outreach_progress(*, delivered_total: int = 0, drafts_missing: int = 0,
                      drafts_written: int = 0, unmarked_n: int = 0,
                      next_delivered_id: int = 0, draft_saved_now: bool = False,
                      claimable_now: int = 0, to_score: int = 0,
                      limits: dict | None = None, drafts_open: int | None = None,
                      vetoed_n: int = 0, to_mark_ids=None, sent_n: int = 0,
                      alive_n: int = 0, removed_n: int = 0, replied_n: int = 0,
                      replied_ids=None, reply_rate=None,
                      last_checked_at=None, self_deleted_n: int = 0,
                      scope: str = "", by_sub=None, to_mark_lead_ids=None) -> dict:
    """outreach 阶段进度 (vibe_outreach_advice 的响应挂在 progress)。"""
    delivered_total, drafts_missing = _i(delivered_total), _i(drafts_missing)
    drafts_written, unmarked_n = _i(drafts_written), _i(unmarked_n)
    claim, to_score = _i(claimable_now), _i(to_score)
    vetoed_n = _i(vetoed_n)
    _open = _i(drafts_open) if drafts_open is not None else max(0, drafts_missing - vetoed_n)
    lim = _limits(limits)
    # 被否决的条目**不阻塞阶段推进** (它们永远不会有草稿; drafts_missing 口径不变)
    done = (_open == 0 and unmarked_n == 0)
    _ev = _evidence(sent_n, alive_n, removed_n, replied_n, replied_ids, reply_rate,
                    last_checked_at, self_deleted_n)

    if _open > 0:
        nxt = _base_next(
            do="vibe_outreach_advice",
            why=("还有 %d 条交付没草稿%s —— 逐条取任务书 (draft_prompt) → 你的 LLM 写 "
                 "≤18 词 → 同一工具 draft= 回传" %
                 (drafts_missing, " (本条已存)" if draft_saved_now else "")),
            delivered_id=next_delivered_id, include_body=True)
        _a = _alts(nxt["do"], [
            _mark_alt(sent_n=sent_n, unmarked_n=unmarked_n,
                      to_mark_ids=to_mark_ids, to_mark_lead_ids=to_mark_lead_ids),
            ("vibe_leads", "回内循环领下一批 (还能领 %d)" % claim) if claim else None])
        if _a:
            nxt["alternatives"] = _a
    elif unmarked_n > 0 and _i(sent_n) == 0:
        # 2026-09-2x (干净 agent 实测 P0): 没发过就没有结果可标
        nxt = _base_next(
            do="vibe_outreach_sent",
            why=("%d 条交付草稿已就绪, 但一条都还没发出去 (sent=0) —— 标记结果的前提是"
                 "**真的发出过**: 发出后调 vibe_outreach_sent(lead_id) 登记 (服务端找到评论即"
                 "自动标 contacted + 起复查时钟); 或等每 6 小时的自动发现" % unmarked_n),
            lead_ids=(to_mark_lead_ids or None),
            delivered_ids=(to_mark_ids or None),
            note="**两个 id 都认** (已做兼容): 推荐 delivered_ids (交付行 id); "
                 "lead_ids 是候选 id, 仅供对照")
        _a = _alts(nxt["do"], [
            ("vibe_leads", "回内循环领下一批 (还能领 %d)" % claim) if claim else None,
            ("vibe_outreach_advice", "%d 条交付还没草稿" % _open) if _open else None])
        if _a:
            nxt["alternatives"] = _a
    elif unmarked_n > 0:
        nxt = _base_next(
            do="vibe_mark_leads",
            why=("%d 条交付还没有结果 —— 客观证据已给你 (已发 %s / 存活 %s / 有人回 %s): "
                 "见 todo.outreach, 然后 outcome=valid|invalid|contacted"
                 % (unmarked_n, _ev["sent"], _ev["alive"], _ev["replied"])),
            delivered_ids=(to_mark_ids or None),
            evidence=("有人回 %s 条 (reply_rate %s)" % (_ev["replied"], _ev["reply_rate"])),
            outcome="(valid|invalid|contacted)")
        _a = _alts(nxt["do"], [
            ("vibe_leads", "回内循环领下一批 (还能领 %d)" % claim) if claim else None,
            ("vibe_mark_leads", "先标这 %d 条的结果" % unmarked_n)])
        if _a:
            nxt["alternatives"] = _a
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

    _bysub_note = ("；另按订阅: " + ", ".join(
        "%s: 欠稿 %d / 待标 %d" % (x.get("sub_id"), x.get("drafts_missing"), x.get("unmarked"))
        for x in list(by_sub or [])[:4])) if (by_sub and not scope.startswith("subscription")) else ""
    summary = ("本阶段(%s) 已交付 %d 条: 有草稿 %d / 还差草稿 %d%s; 已发 %s 存活 %s 被删 %s "
               "有人回 %s (回复率 %s); 未标结果 %d"
               % (STAGE_LABELS[STAGE_OUTREACH], delivered_total, drafts_written,
                  _open, (" (另 %d 条按判定不该回)" % vetoed_n) if vetoed_n else "",
                  _ev["sent"], _ev["alive"], _ev["removed"], _ev["replied"],
                  _ev["reply_rate"], unmarked_n) + _bysub_note)
    return {"stage": STAGE_OUTREACH,
            "stage_index": STAGE_ORDER.index(STAGE_OUTREACH) + 1,
            "stage_total": len(STAGE_ORDER),
            "stage_label": STAGE_LABELS[STAGE_OUTREACH],
            "stage_done": bool(done),
            "round": {"draft_saved_now": bool(draft_saved_now)},
            "todo": {"drafts_missing": drafts_missing, "drafts_open": _open,
                     "vetoed_n": vetoed_n, "drafts_written": drafts_written,
                     "unmarked_delivered": unmarked_n, "delivered_total": delivered_total,
                     "to_mark": {"n": unmarked_n, "delivered_ids": list(to_mark_ids or []),
                                 "lead_ids": list(to_mark_lead_ids or []),
                                 "scope": scope or "",
                                 "ids_limit": TO_MARK_IDS_LIMIT,
                                 "ids_truncated": unmarked_n > len(to_mark_ids or []),
                                 "outcome_legend": "valid(成交/有效)|invalid(无效)|contacted(已触达)"},
                     "outreach": _ev,
                     "outreach_scope": scope or "",
                     "outreach_by_sub": list(by_sub or []),
                     "limits": lim},
            "summary": summary,
            "next": nxt}
