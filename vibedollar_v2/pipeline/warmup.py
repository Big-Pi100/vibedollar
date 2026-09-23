#!/usr/bin/env python3
"""养号社区清单 (karma warm-up) —— **独立于需求线索池** (owner 2026-09-23)。

owner: "需要将养号 sub 独立出来, 例如梗图、猫狗等等, 这些完全没有限制, 并且互动率高的社区,
       这样才可以快速积累 karma 值"。

诚实边界 (与 account_ramp 一致): 服务端**不代养号** —— 不发帖、不发评论、不刷 karma。
本模块只做三件机械事: ① 给出按**我们自己的实测**排序的养号社区清单 ② 按账号当前 karma/年龄
选一档 ③ 说清每天做什么、哪些社区不能碰。

数据来源 (全部是我们抽样得到的, 不是传说):
  · sub_safety.c_removal_rate       该 sub 评论被移除的比例 (100 条抽样)
  · sub_safety.p_removal_rate       发帖被移除的比例
  · sub_safety.sr_restrict_commenting  True = **连评论都要版主批准** → 新号进去没用
  · sub_safety.rules_text           版主自写的发帖须知 (Reddit 官方 rules.json 对本机 403)

为什么与"需求线索池"分开: 这些 sub 的人是来玩梗/看猫的, **不是需求信号**; 把它们混进线索池
只会污染交付质量。养号只为了过各社区的门槛 (karma/账号年龄), 与打分/交付完全解耦。
"""
from __future__ import annotations

import time

# ── 候选清单 (角色 + 分类 + 为什么) ─────────────────────────────────────────
# role=comment: 只用它攒评论 karma (评论移除率低、评论无门槛)
# role=post:    用它发帖攒 karma (发帖移除率低) —— 需要账号有底子后才建议
WARMUP_SEED: list[dict] = [
    # 问答/闲聊类 —— 新号第一天就能用, 评论门槛最低
    {"sub": "NoStupidQuestions", "category": "问答", "role": "comment",
     "why": "评论移除率 0% (100 条抽样), 体量极大, 认真回答就有赞"},
    {"sub": "ProgrammerHumor", "category": "梗(技术)", "role": "comment",
     "why": "评论移除率 0%; 你是技术受众, 有话可说"},
    {"sub": "AskReddit", "category": "问答", "role": "comment",
     "why": "评论移除率 2%; 体量最大, 但回答要真的有用, 别刷"},
    {"sub": "explainlikeimfive", "category": "问答", "role": "comment",
     "why": "评论移除率 7%; 适合你写解释性回答"},
    {"sub": "todayilearned", "category": "冷知识", "role": "comment",
     "why": "评论移除率 4%; 补充资料/来源会被赞"},
    # 宠物/治愈类 —— 评论几乎不被删, 发帖移除率也低 (最好的"发帖攒 karma"去处)
    {"sub": "OneOrangeBraincell", "category": "猫", "role": "post",
     "why": "评论移除 1% / 发帖移除 2% —— 全场最安全, 发猫图命中率最高"},
    {"sub": "cats", "category": "猫", "role": "post",
     "why": "评论移除 5% / 发帖移除 6% —— 大流量 + 低风险"},
    {"sub": "Eyebleach", "category": "治愈", "role": "comment",
     "why": "评论移除 1%"},
    {"sub": "Zoomies", "category": "宠物", "role": "comment",
     "why": "评论移除 1%"},
    {"sub": "rarepuppers", "category": "狗", "role": "comment",
     "why": "评论移除 3%"},
    {"sub": "AnimalsBeingDerps", "category": "宠物", "role": "comment",
     "why": "评论移除 4%"},
    {"sub": "Catmemes", "category": "猫", "role": "comment",
     "why": "评论移除 4%"},
    {"sub": "catsstandingup", "category": "猫", "role": "comment",
     "why": "评论移除 5%"},
]

# 明确不推荐 (证据写清楚, 免得下一个人再踩)
WARMUP_AVOID: list[dict] = [
    {"sub": "memes", "reason": "sr_restrict_commenting=True —— 评论要版主批准, 新号说不上话"},
    {"sub": "dankmemes", "reason": "同上 (评论受限) + 发帖移除率 27%"},
    {"sub": "me_irl", "reason": "评论移除率 17% (全清单最高)"},
    {"sub": "funny", "reason": "发帖移除率 63% —— 新号发帖基本必删"},
    {"sub": "dogpictures", "reason": "规则原文写着 'Let your account age at least one month before posting' + 'Zero tolerance for karma farming' —— 新号发帖 = 撞枪口"},
    {"sub": "aww", "reason": "发帖移除率 31%, 评论 11%; 标题还有硬格式要求"},
]

# 每天做什么 (与账号档位一起返回)
RULES: list[str] = [
    "**不要贴任何链接、不要提产品名** —— 养号期的唯一目标是让人愿意给你点赞",
    "每条评论都要真的对那个帖子有用 (回答/补充/幽默), 不复读、不复制粘贴",
    "同一天不要在同一个 sub 连发多条; 两条之间隔开 30 分钟以上",
    "开头句式每次换 (我们生成的触达草稿里 'Curious how you…' 重复率 32%, 那是封号指纹)",
    "被删了立刻停 —— 本服务有熔断: 同一账号 7 天内被移除 ≥2 条触达会自动暂停 48 小时",
    "不要买 karma / 不要参与互赞群 / 不要搬别人的图 —— 那是封号的直接原因",
]

KARMA_PER_DAY_LO, KARMA_PER_DAY_HI = 5, 15   # 与 account_ramp 同一口径 (保守)


def _tier(karma, age_days) -> dict:
    """按账号当前状态给档位 (纯函数)。"""
    k = int(karma or 0)
    a = int(age_days or 0)
    if k < 50 or a < 7:
        return {"tier": "t0", "name": "只评论 (第 0 档)",
                "target_karma": 50,
                "daily": {"comments": "3-5 条真实对话", "posts": "先不发帖",
                          "why": "新号发帖最容易被 AutoMod 秒删; 先把评论 karma 攒到 50"}}
    if k < 500:
        return {"tier": "t1", "name": "评论 + 少量发帖 (第 1 档)",
                "target_karma": 500,
                "daily": {"comments": "5-8 条", "posts": "每 1-2 天 1 张宠物/生活照",
                          "why": "宠物照的版块发帖移除率最低 (2%-6%), 是性价比最高的 karma 来源"}}
    return {"tier": "t2", "name": "可发帖 (第 2 档)",
            "target_karma": None,
            "daily": {"comments": "5-10 条", "posts": "每天 1 条",
                      "why": "karma 已够大多数社区门槛; 仍避开高移除率版块"}}


def _measure(subs: list[str]) -> dict:
    """一次查询取回这些 sub 的实测 (移除率/样本量/评论是否受限)。"""
    out: dict[str, dict] = {}
    if not subs:
        return out
    try:
        from vibedollar_v2.pipeline.metrics import _conn
        c = _conn()
    except Exception:  # noqa: BLE001
        return out
    try:
        ph = ",".join("?" * len(subs))
        rows = c.execute(
            "SELECT sub, c_removal_rate, c_sample_n, p_removal_rate, p_sample_n, "
            "  sr_restrict_commenting, COALESCE(rules_source, '') "
            "FROM sub_safety WHERE sub IN (" + ph + ")", tuple(subs)).fetchall()
        for r in rows:
            d = dict(r)
            out[str(d.get("sub"))] = d
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 读取实测失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def warmup_plan(api_key: str = "", karma=None, age_days=None) -> dict:
    """养号清单 + 今日该做什么 (零外部请求; 数据来自我们自己的抽样)。

    与需求线索池**完全分开**: 这些社区只用来过门槛, 不参与评分/交付。
    """
    if karma is None or age_days is None:
        try:
            from vibedollar_v2.pipeline import outreach_advice as _oa
            prof = _oa.account_profile(api_key) or {}
            karma = prof.get("reddit_karma") if karma is None else karma
            age_days = prof.get("reddit_account_age_days") if age_days is None else age_days
        except Exception:  # noqa: BLE001
            pass
    t = _tier(karma, age_days)
    targets = [x for x in WARMUP_SEED if x["role"] == "comment"]
    posts = [x for x in WARMUP_SEED if x["role"] == "post"]
    allow_post = t["tier"] in ("t1", "t2")
    chosen = list(targets) + (list(posts) if allow_post else [])
    meas = _measure(sorted({x["sub"].lower() for x in chosen} |
                           {x["sub"].lower() for x in WARMUP_AVOID}))
    subs = []
    for x in chosen:
        m = meas.get(x["sub"].lower()) or {}
        subs.append({
            "sub": x["sub"], "category": x["category"], "role": x["role"],
            "why": x["why"],
            "comment_removal_rate": m.get("c_removal_rate"),
            "post_removal_rate": m.get("p_removal_rate"),
            "sample_n": m.get("c_sample_n"),
            "restrict_commenting": m.get("sr_restrict_commenting"),
            "measured": bool(m),
        })
    subs.sort(key=lambda s: (s["role"] != "comment",
                             float(s["comment_removal_rate"] if s["comment_removal_rate"] is not None else 9)))
    avoid = []
    for x in WARMUP_AVOID:
        m = meas.get(x["sub"].lower()) or {}
        avoid.append({"sub": x["sub"], "reason": x["reason"],
                      "comment_removal_rate": m.get("c_removal_rate"),
                      "post_removal_rate": m.get("p_removal_rate")})
    gap = None
    eta = None
    if t.get("target_karma") and karma is not None:
        gap = max(0, int(t["target_karma"]) - int(karma or 0))
        if gap:
            eta = [max(1, gap // KARMA_PER_DAY_HI), max(1, gap // KARMA_PER_DAY_LO)]
    return {
        "account": {"karma": karma, "age_days": age_days},
        "tier": t["tier"], "tier_name": t["name"], "daily": t["daily"],
        "target_karma": t.get("target_karma"), "gap": gap, "eta_days": eta,
        "subs": subs, "avoid": avoid, "rules": RULES,
        "boundary": ("服务端**不代养号** —— 不发帖/不发评论/不刷 karma; 只给清单与门槛差。",
                     "这些社区与需求线索池完全分开, 不参与打分/交付。"),
        "note": ("移除率是我们抽样的背景值 (100 条评论), 不是该 sub 的保证; 被删就停 —— "
                 "同一账号 7 天内被移除 >=2 条会触发 48 小时熔断。"),
        "as_of": time.strftime("%Y-%m-%d %H:%M"),
    }

