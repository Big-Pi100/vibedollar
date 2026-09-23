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

import re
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
# 2026-09-23 (隔离跑发现): 原来第 3 条写"同一天不要在同一个 sub 连发多条", 与 daily.comments
#   "3-5 条" 字面打架 —— 读的人不知道 3 条该分散到几个社区。真实口径是"**每天 3-5 条, 分散社区**;
#   同一社区连发要隔开", 并显式点破"存稿 ≠ 今天发完"。同时说明养号评论**不进**触达熔断。
RULES: list[str] = [
    "**不要贴任何链接、不要提产品名** —— 养号期的唯一目标是让人愿意给你点赞",
    "每条评论都要真的对那个帖子有用 (回答/补充/幽默), 不复读、不复制粘贴",
    "每天 3-5 条, **尽量分散到 2-3 个社区**; 同一个社区连发要隔开 30 分钟以上 "
    "(Reddit 反 spam 看的是短时间内在同一个社区刷屏)",
    "开头句式每次换 (我们生成的触达草稿里 'Curious how you…' 重复率 32%, 那是封号指纹)",
    "被删了立刻停 —— 同一账号 7 天内被移除 ≥2 条**触达**评论会触发 48 小时熔断 "
    "(养号评论不参与这个熔断, 但被删同样是「这个社区/写法不行」的信号)",
    "不要买 karma / 不要参与互赞群 / 不要搬别人的图 —— 那是封号的直接原因",
    "**草稿可以多备, 发要按上面的纪律** —— 服务端存稿不等于让你今天全发出去",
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
    try:
        progress = today_stats(api_key) if api_key else {"today": 0, "by_sub": [], "total": 0}
    except Exception:  # noqa: BLE001
        progress = {"today": 0, "by_sub": [], "total": 0}
    return {
        "account": {"karma": karma, "age_days": age_days},
        "progress": progress,
        "tier": t["tier"], "tier_name": t["name"], "daily": t["daily"],
        # 2026-09-23 (隔离跑发现): 同一个回执里 tier="t0" 与 rate.tier="starter" 两套词表并存,
        #   文档没解释 —— 显式说明"养号档位"与"计费档位"是两回事。
        "tier_note": ("tier=t0/t1/t2 是**养号档位** (按 karma / 账号年龄); 与回执 rate.tier 的"
                      "**计费档位** (free/starter/pro) 是两套词表, 不要混读。"),
        "target_karma": t.get("target_karma"), "gap": gap, "eta_days": eta,
        "subs": subs, "avoid": avoid, "rules": RULES,
        # 2026-09-23 (隔离跑发现): 并列移除率时没有 tie-break —— 直接把"服务端的推荐"摆出来,
        #   并写死排序规则, 免得每个 agent 自己发明一套。
        "pick": ({"sub": subs[0]["sub"], "role": subs[0]["role"], "why": subs[0]["why"],
                  "rule": ("排序 = 评论移除率(我们实测)升序; 并列时按这份人工清单的固定顺序 "
                           "(问答/闲聊类在前 —— 新号在问答里最容易给出**具体答案**, 被赞概率最高)。"
                           "pick 就是 subs[0]; 今天要发多条就顺着往下取, 别都发在同一个社区。")}
                 if subs else None),
        "boundary": ("服务端**不代养号** —— 不发帖/不发评论/不刷 karma; 只给清单与门槛差。",
                     "这些社区与需求线索池完全分开, 不参与打分/交付。"),
        "note": ("移除率是我们抽样的背景值 (100 条评论), 不是该 sub 的保证; 被删就停 —— "
                 "同一账号 7 天内被移除 >=2 条会触发 48 小时熔断。"),
        "as_of": time.strftime("%Y-%m-%d %H:%M"),
    }

# ── 养号动作: 任务书 + 台账 (2026-09-23 owner: "养号能否做成触达界面") ─────────
WARMUP_PROMPT_RULES: list[str] = [
    "这是**养号**, 不是推广。你唯一的目标是让这条评论看起来像这个社区里一个正常用户说的话。",
    "写 1-3 句你的**真实想法/经验/追问**; 如果是你不了解的话题, 就**跳过这条** (别硬写)。",
    "**绝对禁止**: 任何链接、产品名、公司名、我们/our product、招聘/推销语气、emoji 堆砌。",
    "不要复述标题; 不要用套话开头 (例如 Curious how you…); 每条的开头都不一样。",
    "不要提及你从哪来、不要说 I am building… —— 养号期你就是个普通用户。",
    "问答类 (AskReddit / NoStupidQuestions) 要给具体经历或具体答案, 别泛泛而谈。",
]


# ── 养号稿的确定性复核 (2026-09-23 隔离跑发现: 触达有 draft_check, 养号没有) ──────────
# 与触达的 l3_check 同理: **只报命中, 不做语义判断**; 而且**不影响落库** —— 存稿是存稿,
# 通过与否是另一件事 (agent 自己决定要不要改一版)。隔离跑里 agent 的原话:
# "养号回执里完全没有 draft_check/failed_detail, 所以 agent 无法知道稿子是通过了规则复核,
#  还是根本没被复核。"
_LINK_RE = re.compile(r"(https?://|www\.|\breddit\.com/r/|\bu/[A-Za-z0-9_-]{2,})", re.I)
_PROMO_RE = re.compile(
    r"(\bi\s+(built|made|created|launched|run|am\s+building)\b|\bmy\s+(product|app|tool|saas|startup|service)\b|"
    r"\bour\s+(product|app|tool|company)\b|\bdm\s+me\b|\bcheck\s+(it|this|us)\s+out\b|\bsign\s+up\b|"
    r"\bwould\s+you\s+mind\s+(answering|filling)\b|\bi'?m\s+(doing|conducting)\s+(research|a\s+survey)\b)", re.I)
_CLICHE_RE = re.compile(r"^\s*(curious how|great question|as someone who|i'?ve been there|"
                        r"this is a great|what a great|totally agree)", re.I)
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")

WARMUP_SENTENCE_MAX = 3


def check_draft(draft: str, title: str = "") -> dict:
    """养号稿的**确定性复核** (零 LLM): 形状与触达的 `draft_check` 一致。

    返回 `{checked, ok, failed, failed_n, failed_detail[{k,hit,note}], checks[]}`。
    """
    t = str(draft or "").strip()
    checks: list[dict] = []

    def add(k: str, bad: bool, hit: str = "", note: str = "") -> None:
        checks.append({"k": k, "ok": not bad, "hit": str(hit or "")[:120], "note": note})

    m = _LINK_RE.search(t)
    add("no_link", bool(m), m.group(0) if m else "", "养号评论任何时候都不许带链接/点名账号")
    m = _PROMO_RE.search(t)
    add("no_promo", bool(m), m.group(0) if m else "", "不许产品名/公司名/自我推销/求填问卷")
    n_sent = len([x for x in re.split(r"[.!?。！？]+", t) if x.strip()])
    add("sentences", n_sent > WARMUP_SENTENCE_MAX, str(n_sent),
        "任务书要求 1-3 句 (再长就不像随手评论了)")
    m = _CLICHE_RE.search(t)
    add("no_cliche_opener", bool(m), m.group(0) if m else "",
        "套话开头是封号指纹 (触达草稿里 'Curious how you…' 重复率 32%)")
    emojis = _EMOJI_RE.findall(t)
    add("no_emoji", len(emojis) > 1, "".join(emojis), "养号评论少用 emoji (堆 emoji 像营销号)")
    tw = [w for w in re.findall(r"[A-Za-z']+", str(title or "").lower()) if len(w) > 2]
    echo = ""
    if len(tw) >= 4 and " ".join(tw[:4]) in t.lower():
        echo = " ".join(tw[:4])
    add("no_title_echo", bool(echo), echo, "不要在稿子里复述标题 (读者知道你回的是哪条)")
    add("length", len(t) < 15 or len(t) > 900, str(len(t)),
        "太短像敷衍, 太长像软文")
    failed = [{"k": c["k"], "hit": c["hit"], "note": c["note"]} for c in checks if not c["ok"]]
    return {"checked": bool(t), "ok": not failed, "failed": bool(failed), "failed_n": len(failed),
            "failed_detail": failed, "checks": checks,
            "note": ("确定性复核 (零 LLM): 只报命中, 不做语义判断, **也不拦截落库**; "
                     "命中就改一版再交 —— 用户在 app 复制的永远是你最后一版。")}


def scan_hint(sub: str) -> dict:
    """养号扫描提示: 该 sub 的实测数据 + 去哪扫 (复用 vibe_sub_corpus, 零外部请求)。"""
    m = _measure([sub.lower()]).get(sub.lower()) or {}
    return {
        "sub": sub,
        "scan_with": {"tool": "vibe_sub_corpus",
                      "args": {"sub": sub, "limit": 200, "order": "new"},
                      "why": ("服务端只确定性翻页给**原文事实** (title/score/comments_count/flair); "
                              "挑哪条由你/agent 判 —— 服务端不做语义筛选")},
        "comment_removal_rate": m.get("c_removal_rate"),
        "post_removal_rate": m.get("p_removal_rate"),
        "sample_n": m.get("c_sample_n"),
        "restrict_commenting": m.get("sr_restrict_commenting"),
        "pick_hint": "优先挑你有真实经历/说得出话的开放式提问; 避开新闻/争议/招聘/推广帖",
    }


def prompt_for(sub: str, post: dict | None = None) -> str:
    """养号评论的任务书 (给 agent 写; 服务端零 LLM) —— 与触达的 draft_prompt 同形不同规矩。"""
    p = post or {}
    out = ["# 养号评论任务书 (r/%s)" % sub, "", "## 硬约束"]
    out += ["- " + x for x in WARMUP_PROMPT_RULES]
    if p:
        out += ["", "## 这条帖子的事实"]
        for k, label in (("title", "标题"), ("body", "正文"), ("score", "赞数"),
                         ("comments_count", "评论数"), ("flair", "flair"), ("url", "链接")):
            if p.get(k) not in (None, "", 0):
                out.append("- %s: %s" % (label, str(p[k])[:600]))
    else:
        out += ["", "## 还没有选帖",
                "- 先用 vibe_sub_corpus(sub=\"%s\", limit=200) 扫这个 sub 的本地语料, 挑一条你有话说的;" % sub,
                "- 再把那条帖的 title/正文贴回来, 我补一份带事实的任务书。"]
    # 2026-09-23 (owner): 养号也要"学真人说话" —— 把该帖/同类帖的**高互动回复**当参考
    #   (只给事实: 赞数 + 原文), 但规矩更严: 连"像在讲产品"都不许。
    try:
        from vibedollar_v2.pipeline import outreach_advice as _oa
        refs = _oa.top_replies({"post_id": p.get("post_id"), "subreddit": sub,
                                "title": p.get("title")})
    except Exception:  # noqa: BLE001
        refs = []
    if refs:
        out += ["", "## 同类高互动回复参考（学**语气与结构**；不许抄句子，更不许提产品/链接）"]
        out += ["- [%s · %s赞] %s" % ("同帖" if r.get("source") == "same_thread" else "同类帖",
                                     r.get("score"), str(r.get("body") or "")[:280])
                for r in refs]
        out += ["→ 看它们「为什么」有人赞: 通常是具体经历、具体数字、或者一句有用的信息; "
                "照这个**说话方式**写你自己的话。"]
    out += ["", "## 输出", "- 只回**一条**评论正文 (1-3 句), 不要解释、不要 markdown 标题。"]
    return chr(10).join(out)


def log_activity(api_key: str, sub: str, post_id: str = "", draft: str = "",
                 comment_id: str = "", username: str = "") -> dict:
    """记一次养号动作 (独立台账, 与交付/线索无关); 给了 comment_id 就顺便查存活。"""
    from vibedollar_v2.pipeline.metrics import _conn
    if not username:
        try:
            from vibedollar_v2.pipeline import outreach_advice as _oa
            username = str((_oa.account_profile(api_key) or {}).get("reddit_username") or "")
        except Exception:  # noqa: BLE001
            username = ""
    state = ""
    if comment_id:
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om
            rows = _om.fetch_ids([comment_id])
            row = rows.get(comment_id) or rows.get(str(comment_id).strip())
            if row:
                state = _om.classify_state(row)
        except Exception:  # noqa: BLE001
            state = ""
    c = _conn()
    today = 0
    try:
        c.execute("INSERT INTO warmup_log (api_key, username, sub, post_id, comment_id, draft, state, declared_at, checked_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, now(), now())",
                  (api_key, username, sub, post_id, comment_id, str(draft or "")[:1000], state))
        c.commit()
        r = c.execute("SELECT COUNT(1) AS n FROM warmup_log WHERE api_key=? "
                      "AND declared_at >= date_trunc('day', now())", (api_key,)).fetchone()
        today = int(dict(r).get("n") or 0) if r else 0
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "error": "记录失败: %s" % type(e).__name__}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "logged": True, "sub": sub, "post_id": post_id,
            "comment_id": comment_id or None, "state": state or None,
            "today_warmup_n": today,
            "target": "冷号建议 3-5 条/天 (低移除率社区); 养号不受触达节流限制",
            "note": "已记入养号台账 (与线索/交付完全分开)。"}


def save_draft(api_key: str, sub: str, post_id: str, draft: str) -> bool:
    """存一份养号草稿 (agent 写的) —— 与触达同构: agent 写库, 用户在 app 里复制。

    2026-09-23 (owner): "养号也应该让 agent 去完成, 就像触达一样, 直接复制草稿, 而不是复制任务书"。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    t = str(draft or "").strip()
    if not t:
        return False
    c = _conn()
    try:
        c.execute("INSERT INTO warmup_draft (api_key, sub, post_id, draft, created_at, updated_at) "
                  "VALUES (?, ?, ?, ?, now(), now()) "
                  "ON CONFLICT (api_key, sub, post_id) DO UPDATE "
                  "SET draft=EXCLUDED.draft, updated_at=now()",
                  (api_key, sub, post_id, t[:1000]))
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 存草稿失败: {e!r}", flush=True)
        return False
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def drafts_map(api_key: str, sub: str, post_ids: list) -> dict:
    """批量取这些帖的养号草稿 (给界面一次渲染完, 不用逐卡扇出)。"""
    from vibedollar_v2.pipeline.metrics import _conn
    ids = [str(x) for x in (post_ids or []) if str(x or "").strip()]
    if not ids:
        return {}
    c = _conn()
    try:
        ph = ",".join("?" * len(ids))
        rows = c.execute("SELECT post_id, draft FROM warmup_draft "
                         "WHERE api_key=? AND sub=? AND post_id IN (" + ph + ")",
                         tuple([api_key, sub] + ids)).fetchall()
        return {str(dict(r)["post_id"]): (dict(r)["draft"] or "") for r in rows}
    except Exception:  # noqa: BLE001
        return {}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def today_stats(api_key: str) -> dict:
    """今天的养号量 + 分社区分布 (给界面显示进度)。"""
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    rows, tot = [], None
    try:
        rows = c.execute("SELECT sub, COUNT(1) AS n FROM warmup_log WHERE api_key=? "
                         "AND declared_at >= date_trunc('day', now()) GROUP BY sub ORDER BY n DESC",
                         (api_key,)).fetchall()
        tot = c.execute("SELECT COUNT(1) AS n FROM warmup_log WHERE api_key=?", (api_key,)).fetchone()
    except Exception:  # noqa: BLE001
        return {"today": 0, "by_sub": [], "total": 0}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {"today": sum(int(dict(r).get("n") or 0) for r in rows),
            "by_sub": [{"sub": dict(r)["sub"], "n": int(dict(r)["n"] or 0)} for r in rows],
            "total": int(dict(tot).get("n") or 0) if tot else 0}

