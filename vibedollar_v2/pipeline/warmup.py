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


def is_warmup_sub(sub: str) -> bool:
    """这个 sub 是不是我们养号清单里的社区 (决定"同类 sub"该按哪一套找)。"""
    s = str(sub or "").strip().lower()
    return any(str(x.get("sub", "")).lower() == s for x in WARMUP_SEED)


def _corpus_size_order(subs: list, limit: int) -> list:
    """把候选社区按**我们库里的评论量**重排 (多的在前) —— 语料多的才可能选出达人。

    2026-09-23 实测踩到: 养号清单顺序是 seed 顺序, 前 4 个 (NoStupidQuestions/ProgrammerHumor/
    AskReddit/explainlikeimfive) **全是 0 条评论**的社区 → 兜底"试了 4 个都没人"就放弃了, 而真正
    有 1200+ 条评论的 Eyebleach 排在第 6 位、根本没被看。按语料量重排后第一次就命中。
    """
    if not subs:
        return []
    try:
        from vibedollar_v2.pipeline.metrics import _conn
        c = _conn()
        try:
            ph = ",".join("?" * len(subs))
            rows = c.execute("SELECT lower(sub) AS s, COUNT(*) AS n FROM comment_store "
                             "WHERE lower(sub) IN (" + ph + ") GROUP BY lower(sub)",
                             tuple(str(x).lower() for x in subs)).fetchall()
            size = {str(dict(r)["s"]): int(dict(r)["n"] or 0) for r in rows}
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        return sorted(subs, key=lambda x: -size.get(str(x).lower(), 0))[:max(1, int(limit or 4))]
    except Exception:  # noqa: BLE001
        return list(subs)[:max(1, int(limit or 4))]


def same_kind_subs(sub: str, limit: int = 8) -> list:
    """养号社区的"同类 sub": **同类目**优先 (问答/猫/狗/梗...), 不够再补其它养号社区。

    owner 2026-09-23: "如果一个 sub 没有平均值以上的也不用强行降低标准找, 因为总有同类型 sub 有合适案例"。
    注意养号社区与订阅清单无关 —— 所以**不能**拿订阅的 sub 当同类 (那是另一个产品域)。
    """
    s = str(sub or "").strip().lower()
    cat = next((x.get("category") for x in WARMUP_SEED
                if str(x.get("sub", "")).lower() == s), "")
    others = [x for x in WARMUP_SEED
              if x.get("role") == "comment" and str(x.get("sub", "")).lower() != s]
    same = [x["sub"] for x in others if cat and x.get("category") == cat]
    rest = [x["sub"] for x in others if x["sub"] not in same]
    # 同类目优先 (它们最"同类型"), 同类目内部与其余社区都按**评论语料量**排 —— 见 _corpus_size_order
    lim = max(1, int(limit or 8))
    return _corpus_size_order(same, lim) + _corpus_size_order(rest, max(1, lim - len(same)))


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


# 2026-09-24 (owner 实测: "任务书是中文的…llm 生成的评论也很大概率是中文的, 也有时是英文"):
#   **任务书的语言会漏进正文** —— 指令是中文 + 输出要求只有一句"只回一条评论正文", 模型就按中文写。
#   修法 (确定性): ① 任务书**按目标语言出** (英文社区 → 整份英文任务书, 含 "Write in English" 硬约束);
#   ② check_draft 加 lang 判据 (英文目标 + 出现 CJK → 直接判不过), 让 agent 当场看到"这条不合格"。
#   语言判定不查库: 帖子的 title/body 以 ASCII 为主 → en, CJK 占比高 → zh (养号社区都是英文, 默认 en)。
WARMUP_PROMPT_RULES_EN: list[str] = [
    "**Write the comment in ENGLISH.** This community is English - a Chinese comment is invalid.",
    "This is **warm-up**, not promotion. Your only goal: read like a normal user of this community.",
    "Write 1-3 sentences of your **real take / experience / follow-up question**; if you have nothing "
    "to say about this topic, **skip this post** (do not force it).",
    "**Never**: links, product/company names, we/our product, recruiting or salesy tone, emoji spam.",
    "Do not restate the title; do not open with a cliche (e.g. Curious how you...); vary every opener.",
    "Do not mention where you came from, never say I am building... - during warm-up you are just a user.",
    "Q&A subs (AskReddit / NoStupidQuestions): give a **concrete** experience or answer, not generalities.",
]

_WARMUP_EN_LABELS = {"title": "Title", "body": "Body", "score": "Upvotes",
                     "comments_count": "Comments", "url": "URL"}


def _is_cjk_text(text: str) -> bool:
    """文本以中文为主吗 (确定性, 零依赖): CJK 字数 > 字母数的 20% → 算中文。"""
    s = str(text or "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", s))
    latin = len(re.findall(r"[A-Za-z]", s))
    if cjk == 0:
        return False
    return cjk * 5 > latin


def target_lang(sub: str = "", post: dict | None = None) -> str:
    """该养号任务书/复核该用哪种语言: 'en' (默认) / 'zh'。

    判据 = **帖子本身**的语言 (社区语言就是它): title+body 以中文为主 → zh, 否则 en。
    养号社区清单 (WARMUP_SEED) 全是英文社区, 所以默认 en 是对的; 判 zh 只为了不误伤中文社区。
    """
    p = post or {}
    return "zh" if _is_cjk_text("%s %s" % (p.get("title") or "", p.get("body") or "")) else "en"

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


def check_draft(draft: str, title: str = "", lang: str = "en") -> dict:
    """养号稿的**确定性复核** (零 LLM): 形状与触达的 draft_check 一致。

    lang: 目标语言 (默认 'en')。2026-09-24 (owner 实测"任务书是中文的 → 生成的评论也常是中文"):
      英文目标下**出现 CJK 字符即判不过** —— 确定性, 让 agent 当场看到 failed_detail 里的 lang 命中,
      而不是等发出去才发现。中文社区 (lang='zh') 不做这条判断。

    返回 {checked, ok, failed, failed_n, failed_detail[{k,hit,note}], checks[]}。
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
    # 2026-09-24: 语言判据 (英文社区交中文稿 = 直接不合格; 这条正是 owner 报的现象)
    _cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
    add("lang", (str(lang or "en") == "en" and _cjk > 0), str(_cjk),
        "这条社区是英文社区: 评论必须是**英文** (出现中文一律不合格)")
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


def prompt_for(sub: str, post: dict | None = None, lang: str | None = None) -> str:
    """养号评论的任务书 (给 agent 写; 服务端零 LLM) —— 与触达的 draft_prompt 同形不同规矩。

    **语言** (2026-09-24 owner 实测: "任务书是中文的…llm 生成的评论也很大概率是中文的, 也有时是英文"):
      任务书的语言会**漏进正文** —— 所以这里按目标语言整份出:**英文社区给整份英文任务书**
      (硬约束第一条就是 Write the comment in ENGLISH), 中文社区保持中文。目标语言由**帖子本身**判定
      (见 target_lang), 默认 en (养号社区清单全是英文社区)。
    """
    p = post or {}
    lg = str(lang or target_lang(sub, p) or "en")
    en = (lg == "en")
    if en:
        out = ["# Warm-up comment task book (r/%s)" % sub, "", "## Hard rules"]
        out += ["- " + x for x in WARMUP_PROMPT_RULES_EN]
    else:
        out = ["# 养号评论任务书 (r/%s)" % sub, "", "## 硬约束"]
        out += ["- " + x for x in WARMUP_PROMPT_RULES]
    if p:
        out += ["", ("## Facts about this post" if en else "## 这条帖子的事实")]
        _labels = (dict(_WARMUP_EN_LABELS, flair="flair") if en else
                   {"title": "标题", "body": "正文", "score": "赞数",
                    "comments_count": "评论数", "flair": "flair", "url": "链接"})
        for k in ("title", "body", "score", "comments_count", "flair", "url"):
            if p.get(k) not in (None, "", 0):
                out.append("- %s: %s" % (_labels.get(k, k), str(p[k])[:600]))
    else:
        out += ["", ("## No post selected yet" if en else "## 还没有选帖")]
        if en:
            out.append("- First scan this sub with vibe_sub_corpus(sub=\"%s\", limit=200), pick one you "
                       "genuinely have something to say about;" % sub)
            out.append("- then paste that post title/body back here and I return a task book with its facts.")
        else:
            out.append("- 先用 vibe_sub_corpus(sub=\"%s\", limit=200) 扫这个 sub 的本地语料, 挑一条你有话说的;" % sub)
            out.append("- 再把那条帖的 title/正文贴回来, 我补一份带事实的任务书。")
    # 2026-09-23 (owner): 养号也要"学真人说话" —— 把该帖/同类帖的**高互动回复**当参考
    #   (只给事实: 赞数 + 原文), 但规矩更严: 连"像在讲产品"都不许。
    try:
        from vibedollar_v2.pipeline import outreach_advice as _oa
        refs = _oa.top_replies({"post_id": p.get("post_id"), "subreddit": sub,
                                "title": p.get("title")})
    except Exception:  # noqa: BLE001
        refs = []
    if refs:
        if en:
            out += ["", "## High-engagement replies (study TONE and STRUCTURE; never copy a sentence, "
                       "never mention a product or a link)"]
        else:
            out += ["", "## 同类高互动回复参考（学**语气与结构**；不许抄句子，更不许提产品/链接）"]
        out += ["- [%s · %s赞] %s" % ("同帖" if r.get("source") == "same_thread" else "同类帖",
                                     r.get("score"), str(r.get("body") or "")[:280])
                for r in refs]
        out += (["-> See WHY they got upvotes: usually a concrete experience, a specific number, or one "
                 "useful piece of information. Write your own words in that **way of speaking**."] if en else
                ["→ 看它们「为什么」有人赞: 通常是具体经历、具体数字、或者一句有用的信息; "
                 "照这个**说话方式**写你自己的话。"])
    # 2026-09-23 (owner: "集中学习几个特别好的, 案例富集, 进行模仿学习"): 养号稿也要**集中学**该
    #   社区写得最好的那几个人 —— 不是每人一条代表作, 而是几个人 + 每人多条真实评论。
    try:
        from vibedollar_v2.pipeline import outreach_advice as _oa2
        # 同类 sub = 同一类目的**养号社区** (梗图/猫狗/问答) —— 本社区选不出达标的写手时用它,
        #   **不降标准** (owner: "总有同类型 sub 有合适案例")。
        _fb = same_kind_subs(sub, limit=6)
        _sc = _oa2.style_corpus(sub, picks=3, total=10, fallback_subs=_fb)
        _oa2.style_brief(out, _sc, cap=10, lang=lg)
    except Exception:  # noqa: BLE001
        pass
    if en:
        out += ["", "## Output",
                "- Reply with the **comment text only** (1-3 sentences), in **English**. "
                "No explanation, no markdown heading."]
    else:
        out += ["", "## 输出", "- 只回**一条**评论正文 (1-3 句), 不要解释、不要 markdown 标题。"]
    return chr(10).join(out)


def log_activity(api_key: str, sub: str, post_id: str = "", draft: str = "",
                 comment_id: str = "", username: str = "", permalink: str = "") -> dict:
    """记一次养号动作 (独立台账, 与交付/线索无关) —— **并把它送进监控**。

    2026-09-23 (owner 实测踩到): 他在 app 的「我已发」里粘的是**评论永久链接**, 而那个框当时
    收的是"评论正文" → 链接被当成 draft 存了下来, `comment_id` 是空的 ⇒ **完全没进监控**,
    卡片上什么状态都看不到 ("也不知道在哪监控")。现在**链接和 id 都收**: 传 `permalink`
    (或把链接塞进 `comment_id`) 就解析出 `comment_id` + `post_id`, 立刻查一次存活/赞数;
    `draft` 没给就从**已存的草稿**补 (用户只粘链接时台账里也该有那条稿)。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    if not username:
        try:
            from vibedollar_v2.pipeline import outreach_advice as _oa
            username = str((_oa.account_profile(api_key) or {}).get("reddit_username") or "")
        except Exception:  # noqa: BLE001
            username = ""
    # ── 1. 把"用户粘进来的东西"变成 comment_id (链接 / 纯 id 都行) ──────────────────
    raw = str(comment_id or permalink or "").strip()
    cid, link_post, link_parsed, link_warn = "", "", False, ""
    if raw:
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om
            link_post, cid = _om.parse_comment_permalink(raw)
            link_parsed = bool(cid)
        except Exception as e:  # noqa: BLE001
            link_warn = "链接解析失败: %s" % str(e)[:60]
        if not cid:
            cid = raw          # 也可能是直接给的 comment_id
    if link_post:
        post_id = link_post    # 链接里的帖 id 是权威 (用户可能点错卡片)
    if raw and not link_parsed and not re.match(r"^[A-Za-z0-9]{5,}$", cid):
        link_warn = "这串既不像 Reddit 评论链接、也不像 comment_id —— 存下来了, 但**查不了证**"
        cid = ""
    # ── 2. draft 没给就从已存草稿补 (界面只让用户粘链接) ─────────────────────────
    if not str(draft or "").strip() and post_id:
        try:
            draft = (drafts_map(api_key, sub, [post_id]) or {}).get(str(post_id), "")
        except Exception:  # noqa: BLE001
            pass
    # ── 3. 有 id 就当场查一次 (存活/赞数/有人回) ───────────────────────────────
    state, score, replies = "", None, None
    if cid:
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om
            rows = _om.fetch_ids([cid])
            row = rows.get(cid) or rows.get(cid.replace("t1_", ""))
            if row:
                state = _om.classify_state(row)
                score = int(row.get("score") or 0)
                try:
                    replies = _om.count_replies(str(post_id or ""), cid)
                except Exception:  # noqa: BLE001
                    replies = None
            else:
                state = "unknown"
        except Exception as e:  # noqa: BLE001
            state, link_warn = "unknown", (link_warn or "档案查询失败: %s" % str(e)[:60])
    c = _conn()
    today = 0
    try:
        c.execute("INSERT INTO warmup_log (api_key, username, sub, post_id, comment_id, draft, state, "
                  "score, replies_n, checks_n, declared_at, checked_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now(), now())",
                  (api_key, username, sub, post_id, cid, str(draft or "")[:1000], state,
                   score, replies, (1 if cid else 0)))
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
    return {"ok": True, "logged": True, "sub": sub, "post_id": post_id or None,
            "comment_id": cid or None, "state": state or None, "score": score,
            "replies_n": replies,
            # 台账里有没有留下那条稿 (只粘链接时服务端会用已存草稿补 —— 回执要说清补到没有)
            "draft_saved": bool(str(draft or "").strip()),
            "draft_len": len(str(draft or "").strip()),
            "link": {"parsed": link_parsed, "given": bool(raw),
                     "post_id_from_link": link_post or None, "warn": link_warn or None},
            "today_warmup_n": today,
            "monitor": ({"enabled": True, "interval_h": WARMUP_RECHECK_MIN_H,
                         "days": WARMUP_RECHECK_DAYS,
                         "note": ("已进入监控: 每 %d 小时复查一次存活/赞数/有人回 (最近 %d 天), "
                                  "名单见 vibe_warmup_logged —— app 养号页的「已发」页就是它。"
                                  % (WARMUP_RECHECK_MIN_H, WARMUP_RECHECK_DAYS))}
                        if cid else
                        {"enabled": False,
                         "note": ("**没有 comment_id, 查不了证** —— 把那条评论的链接(Reddit「分享→复制链接」)"
                                  "用 vibe_warmup_log(comment_id=...) 再交一次, 就会进监控。")}),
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


# ── 养号效果复查 (2026-09-23 owner: "养号的帖子发出去会监控效果吗? 和触达那样") ──────────────
# 养号唯一的产出 = **这条评论活着 + 拿到赞** (评论赞 ≈ karma)。不复查就不知道哪个社区/哪种写法
# 真的有效, 下一轮还是瞎猜 —— 所以与触达的 recheck_due 同构: 6 小时一轮、按 comment_id 批量直查
# (养号不依赖"按用户名发现"), 写回 state/score/replies_n/checked_at。
WARMUP_RECHECK_MIN_H = 6
WARMUP_RECHECK_DAYS = 7
WARMUP_RECHECK_BATCH = 200
WARMUP_RECHECK_REPLIES_CAP = 40   # 数"有没有人回"要逐条请求 → 每轮封顶, 别把预算吃光


def recheck_logged(days: int = WARMUP_RECHECK_DAYS, limit: int = WARMUP_RECHECK_BATCH,
                   force: bool = False, api_key: str = "") -> dict:
    """复查已记账的养号评论: 存活状态 + 赞数 + 有没人回 (零 LLM, 批量档案查询)。

    只查**带了 comment_id** 的行 (没 id 的记账无法查证 —— 那不是"监控", 是账本)。
    `force=True` 忽略 6 小时节奏 (界面点「复查」/ 首轮)。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    rows = []
    try:
        _sql = ("SELECT id, comment_id, post_id, sub FROM warmup_log "
                "WHERE comment_id IS NOT NULL AND comment_id <> '' "
                "AND declared_at >= now() - interval '%d days' "
                "AND (checked_at IS NULL OR checked_at < now() - interval '%d hours') "
                % (int(days), 0 if force else WARMUP_RECHECK_MIN_H))
        _args: list = []
        if api_key:
            _sql += "AND api_key=? "
            _args.append(api_key)
        # 2026-09-24 (归一化): 养号 = 一条订阅 (track_type='warmup') —— 它被**暂停/取消**后
        #   就不该再复查 (没有新动作, 复查只是白烧档案请求)。以前没有"关掉养号"这回事。
        _sql += ("AND api_key NOT IN (SELECT api_key FROM product_subs "
                 "WHERE track_type='warmup' AND status IN ('paused','cancelled')) ")
        _sql += "ORDER BY checked_at NULLS FIRST LIMIT ?"
        _args.append(int(limit))
        rows = c.execute(_sql, tuple(_args)).fetchall()
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 复查选行失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not rows:
        return {"due": 0, "checked": 0, "alive": 0, "removed": 0, "self_deleted": 0,
                "unknown": 0, "score_sum": 0, "replies_checked": 0, "requests": 0}
    from vibedollar_v2.pipeline import outreach_monitor as _om
    ids = [str(dict(r)["comment_id"]) for r in rows]
    states = {}
    try:
        # 关键路径用 3 次尝试 (实测服务端↔档案会间歇 ReadTimeout; 见 fetch_ids 的 docstring)
        states = _om.fetch_ids(ids, retries=3, wait_sec=5)
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 复查取数失败: {e!r}", flush=True)
    # 2026-09-23 (实测踩到): 批量查询**失败**时 fetch_ids 返回空 dict, 旧写法会把所有行写成
    #   state='unknown' —— 于是一次限流就把"存活"改成"查不到", effect 里的存活率直接掉到 0
    #   (owner 那条 pbj87ut 就从 alive 变成了 unknown, 而它其实还在)。ids 都是真实 comment_id,
    #   一行都没回来 = 请求失败, 这时**不写状态**, 只报错让下一轮重试。
    if ids and not states:
        return {"due": len(rows), "checked": 0, "alive": 0, "removed": 0, "self_deleted": 0,
                "unknown": 0, "score_sum": 0, "replies_checked": 0, "requests": 0,
                "fetch_ok": False,
                "error": ("档案批量查询没有返回任何行 (可能限流/超时) —— 本轮**不写状态**, "
                          "保留上一次的结论, 下一轮重试"),
                "note": "失败与「查不到」必须分开: 前者不该冒充「这条评论没了」。"}
    alive = removed = selfd = unknown = 0
    score_sum = replies_checked = 0
    c = _conn()
    try:
        for r in rows:
            d = dict(r)
            cid = str(d.get("comment_id") or "")
            row = states.get(cid) or states.get(cid.replace("t1_", "")) or None
            st = _om.classify_state(row) if row else "unknown"
            sc = (int(row.get("score") or 0) if row else None)
            rep = None
            if row and replies_checked < WARMUP_RECHECK_REPLIES_CAP and d.get("post_id"):
                try:
                    rep = _om.count_replies(str(d["post_id"]), cid)
                    replies_checked += 1
                except Exception:  # noqa: BLE001
                    rep = None
            c.execute("UPDATE warmup_log SET state=?, checked_at=now(), "
                      "score=COALESCE(?, score), replies_n=COALESCE(?, replies_n), "
                      "checks_n=COALESCE(checks_n, 0) + 1 WHERE id=?",
                      (st, sc, rep, int(d["id"])))
            if st == "alive":
                alive += 1
            elif st == "removed":
                removed += 1
            elif st == "self_deleted":
                selfd += 1
            else:
                unknown += 1
            if sc:
                score_sum += sc
        c.commit()
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[warmup] 复查写回失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {"due": len(rows), "checked": len(rows), "alive": alive, "removed": removed,
            "self_deleted": selfd, "unknown": unknown, "score_sum": score_sum,
            "replies_checked": replies_checked, "fetch_ok": True,
            "requests": (len(ids) + 99) // 100 + replies_checked}


def effect_stats(api_key: str, days: int = 30) -> dict:
    """养号**效果**汇总 (零外部请求): 发了多少 / 存活率 / 累计赞数(≈karma) / 分社区。

    这回答 owner 的问题"养号发出去会监控效果吗"里**"效果"那半句**: 不只看"还在不在",
    还要看"值不值" —— 哪个社区、哪种写法真的在涨。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    tot = {}
    by_sub = []
    best = []
    try:
        rows = c.execute(
            "SELECT sub, COUNT(1) AS n, "
            "  SUM(CASE WHEN comment_id IS NOT NULL AND comment_id <> '' THEN 1 ELSE 0 END) AS with_id, "
            "  SUM(CASE WHEN state='alive' THEN 1 ELSE 0 END) AS alive, "
            "  SUM(CASE WHEN state='removed' THEN 1 ELSE 0 END) AS removed, "
            "  SUM(CASE WHEN state='self_deleted' THEN 1 ELSE 0 END) AS self_deleted, "
            "  SUM(COALESCE(score, 0)) AS score_sum, SUM(COALESCE(replies_n, 0)) AS replies_sum "
            "FROM warmup_log WHERE api_key=? AND declared_at >= now() - interval '%d days' "
            "GROUP BY sub ORDER BY SUM(COALESCE(score, 0)) DESC, COUNT(1) DESC" % int(days),
            (api_key,)).fetchall()
        for r in rows:
            d = dict(r)
            n = int(d.get("n") or 0)
            wid = int(d.get("with_id") or 0)
            al = int(d.get("alive") or 0)
            by_sub.append({"sub": d.get("sub"), "n": n, "with_id": wid, "alive": al,
                           "removed": int(d.get("removed") or 0),
                           "self_deleted": int(d.get("self_deleted") or 0),
                           "score_sum": int(d.get("score_sum") or 0),
                           "replies_sum": int(d.get("replies_sum") or 0),
                           "alive_rate": (round(al / wid, 3) if wid else None)})
        try:
            # 2026-09-24 (owner: "把养号效果接进订阅侧仪表盘, 让养号值不值一眼可见"):
            #   best 要把 **post_id + 永久链接** 带上 —— 界面要能直接点开那条评论看。
            for r in c.execute(
                    "SELECT comment_id, sub, post_id, score, replies_n, state FROM warmup_log "
                    "WHERE api_key=? AND state='alive' AND COALESCE(score,0) > 0 "
                    "ORDER BY score DESC LIMIT 3", (api_key,)).fetchall():
                d = dict(r)
                _cid = str(d.get("comment_id") or "")
                _post = str(d.get("post_id") or "")
                d["permalink"] = ("https://www.reddit.com/r/%s/comments/%s/comment/%s/"
                                  % (d.get("sub"), _post, _cid) if (_cid and _post) else None)
                best.append(d)
        except Exception:  # noqa: BLE001
            best = []
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 效果汇总失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    logged = sum(x["n"] for x in by_sub)
    with_id = sum(x["with_id"] for x in by_sub)
    alive = sum(x["alive"] for x in by_sub)
    score_sum = sum(x["score_sum"] for x in by_sub)
    tot = {"days": int(days), "logged": logged, "with_comment_id": with_id,
           "alive": alive, "removed": sum(x["removed"] for x in by_sub),
           "self_deleted": sum(x["self_deleted"] for x in by_sub),
           "unknown": max(0, with_id - alive - sum(x["removed"] for x in by_sub)
                          - sum(x["self_deleted"] for x in by_sub)),
           "alive_rate": (round(alive / with_id, 3) if with_id else None),
           "score_sum": score_sum,
           "score_avg": (round(score_sum / with_id, 2) if with_id else None),
           "replies_sum": sum(x["replies_sum"] for x in by_sub),
           "by_sub": by_sub, "best": best}
    tot["note"] = ("赞数来自公开档案的评论分数 (≈karma 增量); 只统计**带了 comment_id** 的记账 —— "
                   "没 id 的记账查不了证。复查每 6 小时一轮 (与触达同节奏)。")
    return tot


def list_logged(api_key: str, sub: str = "", days: int = 30, limit: int = 50) -> dict:
    """已发的养号评论清单 = **监控页的数据源** (每条: 存活/赞数/有人回 + 帖标题/链接)。

    2026-09-23 (owner: "我点了我已发…帖子还在养号里, 也不知道在哪监控"): 界面需要一个
    "我发过什么、现在怎么样"的**清单**, 而不是把已发的卡混在待发列表里。零外部请求。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    lim = min(max(1, int(limit or 50)), 200)
    args: list = [api_key]
    sql = ("SELECT l.id, l.sub, l.post_id, l.comment_id, l.draft, l.state, l.score, l.replies_n, "
           "l.checks_n, l.declared_at, l.checked_at, p.title, p.url "
           "FROM warmup_log l LEFT JOIN post_store p ON p.post_id = l.post_id "
           "WHERE l.api_key=? AND l.declared_at >= now() - interval '%d days'" % int(days))
    if sub:
        sql += " AND lower(l.sub)=lower(?)"
        args.append(sub)
    sql += " ORDER BY l.id DESC LIMIT ?"
    args.append(lim)
    items = []
    c = _conn()
    try:
        for r in c.execute(sql, tuple(args)).fetchall():
            d = dict(r)
            cid = str(d.get("comment_id") or "")
            post = str(d.get("post_id") or "")
            items.append({
                "id": int(d.get("id") or 0), "sub": d.get("sub"), "post_id": post,
                "title": d.get("title") or "", "url": d.get("url") or "",
                "comment_id": cid or None, "monitored": bool(cid),
                "permalink": ("https://www.reddit.com/r/%s/comments/%s/comment/%s/"
                              % (d.get("sub"), post, cid) if (cid and post) else None),
                "draft": str(d.get("draft") or "")[:200],
                "state": d.get("state") or None, "score": d.get("score"),
                "replies_n": d.get("replies_n"), "checks_n": d.get("checks_n"),
                "declared_at": str(d.get("declared_at") or "")[:16],
                "checked_at": str(d.get("checked_at") or "")[:16]})
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 已发清单读取失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    st = {"monitored": sum(1 for x in items if x["monitored"]),
          "unmonitored": sum(1 for x in items if not x["monitored"]),
          "alive": sum(1 for x in items if x["state"] == "alive"),
          "removed": sum(1 for x in items if x["state"] == "removed"),
          "self_deleted": sum(1 for x in items if x["state"] == "self_deleted"),
          "pending": sum(1 for x in items if x["monitored"] and not x["state"]),
          "score_sum": sum(int(x["score"] or 0) for x in items)}
    return {"sub": sub or None, "days": int(days), "returned": len(items), "items": items,
            "stages": st,
            "note": ("已发清单 = 监控名单。**没 comment_id 的行查不了证** —— app 里点「我已发」时"
                     "粘那条评论的链接即可补上; 每 %d 小时复查一轮存活/赞数/有人回。"
                     % WARMUP_RECHECK_MIN_H)}



# ── 养号帖"必须新鲜" (2026-09-23 owner 截图: 卡片全是 146 小时前 / ▲1 / 💬0) ─────────────
# owner 把养号界面贴回来: 一屏全是 **146 小时前 (6 天)** 的帖、赞数 1、评论 0 —— 这种帖子
# 没人看, 评论上去也攒不到 karma。根因不是排序, 而是**数据源**: 这些养号社区不在任何订阅里,
# 主程序从不刷新它们的语料, post_store 里还是 2026-09-13 那次养号调研的快照。
#
# 修法: 打开某个养号社区时**按 TTL 增量拉一次真·最新帖** (走 arctic 档案), 再排"新 + 有草稿"。
# 一个坑 (实测): providers.get_providers() 按**绝对包名** pipeline.providers.* 装载, 业务机上
# 那是另一份较旧的副本 —— 它返回的帖子**没有 created_utc**, 而 post_store.upsert_posts 对缺失
# 时间戳的兜底是"现在" → 3 天前的帖会被盖成"刚刚"(假新鲜)。仓库同源的那份 (vibedollar_v2
# 树, md5 与仓库一致) 才带 created_utc/真实赞数, 所以这里**显式**用它。
WARMUP_FRESH_TTL_MIN = 10      # 自动路径: 同一个 sub 10 分钟内不重复拉
WARMUP_FRESH_LIMIT = 100       # ArcticShift 单次上限
WARMUP_FRESH_DAYS = 3          # 拉最近 3 天
WARMUP_FRESH_MAX_AGE_H = 72    # 展示口径: 超过 3 天的帖不排前面 (够多时直接不显示)
WARMUP_FRESH_MIN_KEEP = 5      # 新鲜帖少于这个数就不筛 (冷社区别让界面空掉)


def _fresh_provider():
    """拿一个**带 created_utc / 真实赞数**的 arctic 通道实例 (见上: 绝对包名那份会丢时间戳)。"""
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    return ArcticShiftProvider()


def _corpus_age_min(sub: str):
    """该 sub 在 post_store 里的快照有多旧 (分钟); 没数据返回 None。"""
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    try:
        r = c.execute("SELECT EXTRACT(EPOCH FROM (now() - MAX(fetched_at)::timestamptz)) / 60.0 AS m "
                      "FROM post_store WHERE lower(sub)=lower(?)", (sub,)).fetchone()
        v = dict(r).get("m") if r else None
        return float(v) if v is not None else None
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _touch_fresh(posts: list) -> int:
    """把**已有**行的赞数/评论数/时间刷新成最新 —— `upsert_posts` 是 INSERT OR IGNORE, 不更新。

    没有这一步, 库里永远是新帖刚发布时的 `comments_count=0` —— "有没有人聊"这个热度信号是死的,
    排序也就只能靠"新"。返回更新行数。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    from vibedollar_v2.pipeline.post_store import _post_id as _pid
    c = _conn()
    n = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        for x in posts or []:
            pid = _pid(x)
            if not pid:
                continue
            cur = c.execute("UPDATE post_store SET score=?, comments_count=?, created_utc=?, fetched_at=? "
                            "WHERE post_id=?",
                            (int(x.get("score") or 0), int(x.get("comments_count") or 0),
                             int(x.get("created_utc") or 0), now, pid))
            n += int(getattr(cur, "rowcount", 0) or 0)
        c.commit()
    except Exception as e:  # noqa: BLE001
        print(f"[warmup] 刷新已有帖热度失败: {e!r}", flush=True)
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return n


def refresh_sub(sub: str, ttl_min: int | None = None, force: bool = False) -> dict:
    """按 TTL 增量刷新该 sub 的帖快照 → 养号卡片上的是**真·最新帖**, 不是几周前的调研快照。

    失败**不阻断**(返回 err, 调用方照旧给库里的行): 养号界面的可用性优先于新鲜度。
    """
    ttl = WARMUP_FRESH_TTL_MIN if ttl_min is None else int(ttl_min)
    age0 = _corpus_age_min(sub)
    out = {"sub": sub, "refreshed": False, "age_min_before": (round(age0, 1) if age0 is not None else None),
           "fetched": 0, "new": 0, "err": ""}
    if not force and age0 is not None and age0 < ttl:
        out["skipped"] = "fresh_enough"
        # TTL 内跳过时也要回"快照多旧" —— 界面表头靠它显示「快照 M 分钟前」, 缺了就是空白。
        out["age_min_after"] = round(age0, 1)
        return out
    try:
        prov = _fresh_provider()
        posts = prov.fetch_subreddit_posts(sub, limit=WARMUP_FRESH_LIMIT, days=WARMUP_FRESH_DAYS) or []
    except Exception as e:  # noqa: BLE001
        out["err"] = "%s: %s" % (type(e).__name__, str(e)[:120])
        return out
    # 时间戳缺失的**一律不要** —— upsert 会把它们盖成"现在", 那是假新鲜 (宁可少, 不可假)
    keep = [x for x in posts if int(x.get("created_utc") or 0) > 0]
    out["fetched"] = len(posts)
    out["dropped_no_ts"] = len(posts) - len(keep)
    if keep:
        try:
            from vibedollar_v2.pipeline.post_store import upsert_posts
            out["new"] = int(upsert_posts(keep) or 0)
            out["updated"] = _touch_fresh(keep)
        except Exception as e:  # noqa: BLE001
            out["err"] = "upsert: %s" % str(e)[:120]
    out["refreshed"] = True
    age1 = _corpus_age_min(sub)
    out["age_min_after"] = (round(age1, 1) if age1 is not None else None)
    return out


# 取帖排序 (2026-09-23 owner 追问: "养号不能找最新的帖子…这么旧的帖子评论了也没用"):
#   "最新"不是目标, "**有人看**"才是。但档案通道这些社区 score 恒为 1、刚发布的帖 c=0, 所以可用
#   信号只有"新"+"评论数"。默认口径取**折中**: 6 小时内的帖算"甜点窗"(评论还来得及被看见),
#   其内先看有没有人聊 (c>0), 再按新; 纯"最新" (`new`) 和纯"热" (`hot`) 各留一个 order,
#   等效果数据攒起来 (`warmup_log.score`) 再用我们自己的成活率/赞数去校准。
WARMUP_TRACTION_H = 6


def threads(api_key: str, sub: str, limit: int = 20, order: str = "best",
            refresh: bool = True, force: bool = False) -> dict:
    """养号帖列表 (界面/agent 同款): **先按 TTL 刷新**, 再排「有草稿的在前 + 新的在前」。

    排序 (写死, 免得每个调用方自己发明):
      · `order="new"` (默认): ① 有草稿的在前 (刚交的稿别沉下去) ② created_utc 降序;
      · `order="hot"`: ① 有草稿的在前 ② 评论数降序 ③ created_utc 降序 (看"有人聊"的帖)。
    超过 `WARMUP_FRESH_MAX_AGE_H` 的帖: 新鲜帖够多 (>= WARMUP_FRESH_MIN_KEEP) 时**不显示**。
    """
    from vibedollar_v2.pipeline.metrics import _conn
    lim = min(max(1, int(limit or 20)), 60)
    fresh = refresh_sub(sub, force=force) if refresh else {"sub": sub, "refreshed": False,
                                                           "skipped": "off"}
    rows, drafts, logged, effect = [], {}, set(), {}
    c = _conn()
    try:
        rows = [dict(r) for r in c.execute(
            "SELECT post_id, title, body, author, score, comments_count, created_utc, url, flair "
            "FROM post_store WHERE lower(sub)=lower(?) ORDER BY created_utc DESC LIMIT ?",
            (sub, lim * 3)).fetchall()]
        ids = [str(x.get("post_id")) for x in rows]
        # 2026-09-23 (实测踩到): 刷新一次加了 100 条新帖之后, **已交稿的帖 (6 天前) 直接落在
        #   "最近 3×limit 行"之外** → 用户刚拿到的草稿从列表里消失。草稿帖必须**无条件进候选**。
        try:
            dids = [str(dict(r)["post_id"]) for r in c.execute(
                "SELECT post_id FROM warmup_draft WHERE api_key=? AND lower(sub)=lower(?)",
                (api_key, sub)).fetchall()]
        except Exception:  # noqa: BLE001
            dids = []
        missing = [x for x in dids if x and x not in ids]
        if missing:
            ph = ",".join("?" * len(missing))
            for r in c.execute(
                    "SELECT post_id, title, body, author, score, comments_count, created_utc, url, flair "
                    "FROM post_store WHERE post_id IN (" + ph + ")", tuple(missing)).fetchall():
                rows.append(dict(r))
            ids = [str(x.get("post_id")) for x in rows]
        drafts = drafts_map(api_key, sub, ids) if ids else {}
        if ids:
            try:
                ph = ",".join("?" * len(ids))
                # 除"记过账"外, 把**这条评论现在的效果**(存活/赞数/有人回)一起带出来 —— 卡片上
                # 直接能看到"我发的那条还活着吗、拿到赞了吗"(2026-09-23 owner 要的监控)
                for r in c.execute(
                        "SELECT post_id, state, score, replies_n FROM warmup_log "
                        "WHERE api_key=? AND lower(sub)=lower(?) AND post_id IN (" + ph + ") "
                        "ORDER BY id", tuple([api_key, sub] + ids)).fetchall():
                    d2 = dict(r)
                    logged.add(str(d2["post_id"]))
                    effect[str(d2["post_id"])] = {"state": d2.get("state") or "",
                                                  "score": d2.get("score"),
                                                  "replies_n": d2.get("replies_n")}
            except Exception:  # noqa: BLE001
                logged = set()
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    now = int(time.time())
    for x in rows:
        pid = str(x.get("post_id"))
        x["post_id"] = pid
        x["body"] = str(x.get("body") or "")[:1200]
        x["draft"] = drafts.get(pid) or None
        x["logged"] = pid in logged
        _e = effect.get(pid) or {}
        x["logged_state"] = _e.get("state") or None
        x["logged_score"] = _e.get("score")
        x["logged_replies"] = _e.get("replies_n")
        x["age_h"] = round((now - int(x.get("created_utc") or 0)) / 3600.0, 1)
    # 只筛"没草稿"的行 —— 有草稿的帖哪怕旧也要显示 (用户手上那版就挂在这条帖上)
    fresh_rows = [x for x in rows if x["draft"] or x["age_h"] <= WARMUP_FRESH_MAX_AGE_H]
    dropped_old = 0
    if len(fresh_rows) >= min(WARMUP_FRESH_MIN_KEEP, len(rows)):
        dropped_old = len(rows) - len(fresh_rows)
        rows = fresh_rows
    od = str(order or "best").lower()
    if od == "hot":
        rows.sort(key=lambda x: (not x["draft"], -int(x.get("comments_count") or 0),
                                 -int(x.get("created_utc") or 0)))
    elif od == "new":
        rows.sort(key=lambda x: (not x["draft"], -int(x.get("created_utc") or 0)))
    else:
        rows.sort(key=lambda x: (not x["draft"],
                                 x["age_h"] > WARMUP_TRACTION_H,
                                 int(x.get("comments_count") or 0) <= 0,
                                 -int(x.get("comments_count") or 0),
                                 -int(x.get("created_utc") or 0)))
    rows = rows[:lim]
    n_draft = sum(1 for x in rows if x.get("draft"))
    return {"sub": sub, "order": od, "returned": len(rows),
            "with_draft": n_draft, "drafts_missing": max(0, len(rows) - n_draft),
            "posts": rows,
            "freshness": {"refreshed": bool(fresh.get("refreshed")),
                          "skipped": fresh.get("skipped") or "",
                          "age_min_before": fresh.get("age_min_before"),
                          "age_min_after": fresh.get("age_min_after"),
                          "fetched": fresh.get("fetched", 0), "new": fresh.get("new", 0),
                          "dropped_no_ts": fresh.get("dropped_no_ts", 0),
                          "dropped_old": dropped_old,
                          "ttl_min": WARMUP_FRESH_TTL_MIN,
                          "max_age_h": WARMUP_FRESH_MAX_AGE_H,
                          "err": fresh.get("err") or "",
                          "note": ("打开这个社区时按 TTL 增量拉最新帖 (老快照没人看, 评论攒不到 karma); "
                                   "有草稿的排最前。")}}

