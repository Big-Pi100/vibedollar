"""触达建议 P2 (2026-09-14): 四层复合判定 + ≤18 词价值优先草稿 + L3 内容自检。

文档: docs/outreach-assistant-project-20260913.md
  §3.5 四层模型 / §4 工具面 / §6 红线 / §10 口径 / §11.4 首屏 / §12 监控

**零 LLM**(与全站"服务端零 LLM"一致): 判定是规则, 草稿是模板 + 槽位, 自检是纯函数。
对外只给**一个结论**(可以回 / 谨慎回 / 别回) + 四层明细 —— 用户不需要理解四层模型。

四层各管什么 (§3.5):
  L1 sub 背景   ← sub_safety (评论移除率为主口径 + 政策门槛 + 规则文本)
  L2 这一条     ← lead_pool.thread_* (档案现查缓存, TTL 1 天; 过期即标 stale)
  L3 内容       ← 纯函数自检 (链接/推销/诱饵/长度/全大写/emoji) —— **我们能控, 也是被删主因**
  L4 账号       ← api_keys.reddit_* (客户自填; 缺了只提示, 不阻塞)

红线 (§6): 不代发、不群发、逐条人工确认、不保证安全、不编造。
**绝不因为"没有数据"就说"可以回"** —— 无数据一律降到 谨慎回 并说明原因。
"""

from __future__ import annotations

import collections
import copy
import re
import threading
import time

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub

# ── 结论 ──────────────────────────────────────────────────────────────────
V_OK = "can_reply"        # 可以回
V_CARE = "careful"        # 谨慎回
V_NO = "dont_reply"       # 别回
# publish_verdict 的三个结论 (G2/G3, 2026-09-19) —— 定义在顶部, 供 _PUBLISH_ZH 使用
PUB_GO, PUB_HOLD, PUB_NO = "go", "hold", "no"

DRAFT_MAX_WORDS = 18
DRAFT_VARIANTS = 6        # 每形态 6 条 (2026-09-14 owner: 别每张卡都是同一句)

# L1 阈值 (评论移除率 —— 主口径; 写在一处便于调)
C_RATE_CARE = 0.15        # ≥15% → 谨慎
C_RATE_HARD = 0.30        # ≥30% → 谨慎(强) / 建议换地方
L4_KARMA_WARN = 50        # 低于此值 AutoMod 门槛常拦 (自填数据, 仅提示)

# ── L3 词表 (纯规则, 命中即扣) ─────────────────────────────────────────────
# 2026-09-24 (owner: "选一些已经生成过草稿的, 来做对比测试"): 拿线上 **1017 条已存草稿**实测,
#   发现 no_pitch 的 18 条**全是误报** —— 因为这里是**子串**匹配:
#     · "y**our product**" 含 "our product"; "y**our app**" 含 "our app" → 问对方产品被判"推销自家产品";
#     · "signup-to-paid rate" / "the most real signups" 含 "signup" → 问对方漏斗也被判推销;
#     · "how checkout handles…" 含 "checkout" → 同上。
#   修法: ① 只留**无歧义**的推销短语在 _PITCH; ② 上下文敏感的改用**词边界 + 第一人称所有格**正则
#   (_PITCH_RE) —— "your product" 不再命中, 而 "check out our app / sign up for our beta / we built X"
#   照样命中 (守卫里有正反两组逆测)。
_PITCH = ("dm me", "link in", "free trial", "discount", "promo code",
          "buy now", "limited offer", "affiliate")
_PITCH_RE = re.compile(
    r"\b(?:our|my)\s+(?:product|products|app|apps|tool|tools|saas|platform|service|startup)\b"
    r"|\btry (?:our|my|us)\b"
    r"|\b(?:we|i)(?:'ve| have)?\s+(?:built|launched|shipped)\b"
    r"|\bcheck (?:out|us out|it out|this out)\b"
    r"|\bsign up\b"
    r"|\bjoin (?:our|my)\b", re.I)
_CLICKBAIT = ("you won't believe", "you wont believe", "one trick", "secret trick",
              "mind blown", "game changer", "must see", "insane", "life changing")
_VALUE_MARKERS = ("?", "happy to", "we hit", "been through", "what worked", "we ran into",
                  "good point", "curious", "how did you", "what made you",
                  "finally worked", "eventually worked", "we tried")
# 2026-09-24 (同一次实测): value_first 的另一半误报 —— **陈述式经验/建议**没有问号也没有上面这些词,
#   于是被判"没先帮到人" (85/1017, 逐条读下来几乎全是好草稿: "Been there — check whether foil cost
#   per year beats a new body." / "Cold outreach to 20 handpicked users beat every launch post for us.")。
#   ⇒ 补一组**具体主张/建议**的标记 + "含数字" (具体到可核对) —— 但**纯表态仍判不通过**
#   ("Nice app, good luck!" 依然 fail, 守卫里有逆测)。
_VALUE_CLAIM_MARKERS = ("check whether", "check the", "try ", "usually", "beats", "beat every",
                        "saved me", "saves me", "cut my", "helped", "in my case", "we switched",
                        "switched to", "first, then", "the real constraint", "depends on",
                        "watch out", "instead of", "worked better", "worth it", "keep any",
                        "recruit", "tagged", "burned", "map your", "start with", "go with",
                        "at first", "tip:", "trim the", "lead with", "worked for us")
# "具体性"下限 (2026-09-24 第二轮校准): 只靠上面那串词是打地鼠 —— 拿 1017 条真实草稿量,
#   剩下的 46 条 value_first 失败**逐条读下来全是好草稿** ("Trimmer first on the flat-lying ones,
#   then foil — saves me so many passes." / "Foil gets closer than any trimmer, but prep and
#   pressure matter more than the unit itself.")。所以改成**抓"具体"的通用信号**:
#     数字(含英文数词) / 比较级 / 第二人称所有格+名词 / 句中专名 / 句首祈使建议动词 / 引号。
#   纯表态 ("Nice app, good luck!"、"Looks great, well done.") 一条都命不中 → 仍然判不通过
#   (守卫与本次对比测试里都有这两条负向对照)。
_VALUE_SPECIFIC_RE = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"|\b(?:closer|better|worse|cheaper|faster|easier|harder|cheapest|best)\b"
    r"|\b(?:your|their|his|her)\s+\w+"
    r"|[\"“”']", re.I)
# 句中专名 (大小写敏感 —— 不能并进上面那条: re.I 会把 [A-Z] 变成任意字母, 于是"任何 3 字母词"
#   都算"具体", 负向对照全部误判为通过。2026-09-24 实测踩过这一脚。)
_PROPER_NOUN_RE = re.compile(r"[A-Z][a-z]{2,}")


def _has_proper_noun(t: str) -> bool:
    """句中出现专名 (跳过句首的词) —— "Facebook Buy Nothing Vallejo group" 之类。"""
    for m in _PROPER_NOUN_RE.finditer(t or ""):
        i = m.start()
        if i == 0 or (i > 0 and t[i - 1] in ".!?\n"):
            continue
        return True
    return False
_ADVICE_VERB_RE = re.compile(
    r"(?:^|[.!?;:]\s+)(?:ask|try|check|skip|keep|wait|use|avoid|pick|start|trim|map|test|tag|"
    r"lead|count|ship|track|block|measure|write|set|put|run|log|switch|move|focus|stop|do)\b",
    re.I | re.M)
# 任务书里的**装饰标记**被 agent 抄进草稿 (4/1017 实测: 草稿以 "# 帖下评论" 开头, 发出去就是这行字,
#   还会被 word_count 把中文标签算成词 → 假 length 失败)。修: 保存前**确定性剥掉** + 回执如实说明。
_DRAFT_LABEL_RE = re.compile(
    r"^\s*#{1,6}\s*(?:帖下评论|评论下回复评论|post|comment)\b\s*[:：\-—]*\s*"
    r"|^\s*(?:帖下评论|评论下回复评论)\s*[:：\-—]*\s*", re.I)
_DRAFT_BULLET_RE = re.compile(r"^\s*(?:#{1,6}\s*|[-*•]\s+|\d+[.)]\s+)")
_LINK_RE = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(com|io|net|org|ai|co)\b", re.I)
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
# 2026-09-15 (owner 决策 #3): **不得承诺"我帮你审/测/做/送"** —— 原 L3 只禁推销自家产品,
# 但"我来帮你审一下"是另一种被删主因: 它把回复变成**服务要约**(该 sub 的
# no_service_offers 规则针对的就是这个, 实测 20 个 sub 明确禁"我给你做")。
# 三条式样来自 docs/outreach-rules-wiring-20260915.md §二 A.3。
_SERVICE_OFFER_RE = re.compile(
    r"i'?ll\s+(?:review|audit|check|test|build|make|design)\s+(?:it|this|your)"
    r"|happy to\s+(?:review|build|make)"
    r"|dm me (?:and )?i'?ll", re.I)


def word_count(text: str) -> int:
    """英文按空白分词; CJK 逐字计 1 词 (草稿默认英文)。"""
    t = (text or "").strip()
    if not t:
        return 0
    cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
    latin = len([w for w in re.sub(r"[\u4e00-\u9fff]", " ", t).split() if w.strip()])
    return cjk + latin


def l3_check(text: str) -> dict:
    """L3 内容自检 —— 纯函数, 零数据依赖。返回 {pass, checks[], warn_n}。

    为什么 L3 权重最高: 被删的主因是**内容像广告**(§3.5), 而这一层**完全由我们控制**。
    """
    t = (text or "").strip()
    low = t.lower()
    wc = word_count(t)
    caps = sum(1 for ch in t if ch.isupper())
    emojis = len(_EMOJI_RE.findall(t))
    checks = [
        {"k": "length", "ok": 0 < wc <= DRAFT_MAX_WORDS,
         "note": f"{wc} 词 (限 ≤{DRAFT_MAX_WORDS})"},
        {"k": "no_link", "ok": not _LINK_RE.search(t), "note": "不含链接/域名"},
        {"k": "no_pitch",
         "ok": not any(p in low for p in _PITCH) and not _PITCH_RE.search(t),
         "note": "不含推销句式 (词边界 + 第一人称所有格, 不误伤「your product」)"},
        {"k": "no_markup",
         "ok": not (_DRAFT_BULLET_RE.match(t) or _DRAFT_LABEL_RE.match(t)),
         "note": "不含任务书的装饰标记 (# 标题 / 列表符)"},
        {"k": "no_clickbait", "ok": not any(c in low for c in _CLICKBAIT), "note": "不含点击诱饵"},
        {"k": "no_shouting", "ok": caps <= max(3, int(len(t) * 0.30)), "note": "不是全大写"},
        {"k": "emoji", "ok": emojis <= 1, "note": f"emoji {emojis} 个 (≤1)"},
        {"k": "value_first",
         "ok": (any(m in low for m in _VALUE_MARKERS)
                or any(m in low for m in _VALUE_CLAIM_MARKERS)
                or bool(_VALUE_SPECIFIC_RE.search(t))
                or _has_proper_noun(t)
                or bool(_ADVICE_VERB_RE.search(t))),
         "note": "先帮到人 (提问 / 具体经验 / 具体主张 / 具体信号; 纯表态仍不算)"},
        # 第 8 条 (2026-09-15 决策 #3): 禁"代为审阅/制作/赠送" —— 与 no_pitch 分工不同:
        # no_pitch 管"推销自家产品", 这条管"把自己变成免费服务方"。
        {"k": "no_service_offers", "ok": not _SERVICE_OFFER_RE.search(t),
         "note": "不承诺代为审阅/制作/赠送"},
    ]
    bad = [c for c in checks if not c["ok"]]
    # 2026-09-2x (严格盲测 agent 实测): 失败只给 failed:["no_pitch"] —— 看不到**哪个词**
    #   踩了线, 只能盲改。这里给每个失败项补命中片段 (offending snippet)。
    def _hit(c: dict) -> str:
        k = c.get("k")
        if k == "no_pitch":
            m = _PITCH_RE.search(t)
            return (m.group(0) if m else next((p for p in _PITCH if p in low), ""))
        if k == "no_markup":
            m = _DRAFT_BULLET_RE.match(t) or _DRAFT_LABEL_RE.match(t)
            return (m.group(0).strip() if m else "")
        if k == "no_clickbait":
            return next((p for p in _CLICKBAIT if p in low), "")
        if k == "no_link":
            m = _LINK_RE.search(t)
            return (m.group(0) if m else "")
        if k == "no_service_offers":
            m = _SERVICE_OFFER_RE.search(t)
            return (m.group(0) if m else "")
        return ""
    for c in bad:
        h = _hit(c)
        if h:
            c["hit"] = h
    return {"pass": not bad, "checks": checks, "warn_n": len(bad),
            "failed": [c["k"] for c in bad],
            "failed_detail": [{"k": c["k"], "hit": c.get("hit", ""), "note": c.get("note", "")}
                              for c in bad]}


def sanitize_draft(text: str) -> dict:
    """剥掉 agent 从任务书**抄进去的装饰标记** (# 帖下评论 / 列表符), 并如实回传剥了什么。

    为什么要有这一步 (2026-09-24 对比测试, 线上 1017 条已存草稿):
      · 4 条草稿以 "# 帖下评论" 开头 —— 那是任务书「范例」段的**分节标题**, 直接发出去评论就带着这行字;
      · 它还污染词数 (CJK 逐字计词) → 把本来合规的草稿判成 length 超限 (假失败)。
    纪律: **只剥行首标记**, 不动正文一个字 (内容仍由作者/agent 决定); 剥了什么原样回传, 让用户能核对。
    """
    raw = str(text or "")
    lines, stripped = [], []
    for ln in raw.splitlines():
        s = ln
        for _rx in (_DRAFT_LABEL_RE, _DRAFT_BULLET_RE):
            m = _rx.match(s)
            if m:
                stripped.append((m.group(0).strip() or s.strip())[:30])
                s = _rx.sub("", s, count=1)
        lines.append(s.rstrip())
    new = "\n".join(lines).strip()
    return {"text": new, "changed": new != raw.strip(), "stripped": stripped[:5]}


# ── 草稿模板 (零 LLM: 2 形态 × 6 变体; 全部预先通过 L3 自检) ─────────────────
# 2026-09-14 (owner: "所有草稿都是同一句话"): 从 3 条扩到 6 条, 且 **UI 按线索 id
# 轮转默认变体** (不是每张卡都取 [0]) —— 同一屏不会出现两句一模一样的草稿。
# 语言: Reddit 上回帖就是英文, 所以草稿是英文; UI 会显式标注"英文草稿", 避免
# 被当成界面语言错乱 (界面本身的文案全部走 i18n)。
_DRAFTS = {
    # 2026-09-24 (§3.41, owner: "旧的草稿都应该重新写过"): 这 12 句**原先是清一色问句式**
    #   (11/12 以问号结尾) —— 实测我们 76% 的草稿以问号结尾、第一人称经验 0%, 而社区高赞回复
    #   几乎全是陈述句。**范例就是规范**: 现在全部改成"陈述句为主"的形状 (先给判断/经验, 至多一问)。
    "post": [   # 帖下评论
        {"text": "We hit the same wall last year. Automating the intake step is what moved it.",
         "why_code": "share_exp"},
        {"text": "Been through this. The fix was smaller than we expected — shrinking step one did it.",
         "why_code": "share_exp"},
        {"text": "Same problem here. Cutting the first screen in half is what finally unblocked us.",
         "why_code": "share_exp"},
        {"text": "We tried three approaches; the simplest stuck. Manual first, automate after ten users.",
         "why_code": "offer_details"},
        {"text": "The constraint is usually distribution, not the build. One niche community beat launch day for us.",
         "why_code": "stance_clear"},
        {"text": "Keep the first step under a minute. That is where most people drop off.",
         "why_code": "next_step"},
    ],
    "comment": [  # 评论下回复评论
        {"text": "Good point. Shrinking the first step is what made it stick for us.",
         "why_code": "agree_share"},
        {"text": "We tried it that way too. Splitting it in two is what finally worked.",
         "why_code": "agree_split"},
        {"text": "That matches what we saw. The proxy we settled on was time-to-first-value.",
         "why_code": "agree_share"},
        {"text": "Fair. We kept it whole and trimmed the copy instead, which was faster for us.",
         "why_code": "agree_split"},
        {"text": "Interesting. Ours held up until real traffic, then we had to rethink the queue.",
         "why_code": "share_exp"},
        {"text": "In my experience direction over three months matters more than the absolute numbers.",
         "why_code": "stance_clear"},
    ],
}

# why_code 用于给用户解释"为什么这样写"(界面按语言渲染); why 的中文散文一律不进返回体
# (R14: 服务端只回 code+参数) —— 与 CODES 同样的契约, 由测试断言两边齐备。
DRAFT_WHY_CODES = ["ask_first", "share_exp", "offer_details", "ask_current",
                   "empathize_ask", "curious_other", "agree_ask", "agree_share",
                   "ask_measure", "confirm_ask", "agree_split", "probe_traffic",
                   # 2026-09-24 (§3.41): 陈述句动作的六个新码 (与 poster_intent 的动作一一对应)
                   "affirm_tradeoff", "next_step", "answer_direct",
                   "relate_same", "cheer_specific", "stance_clear"]


# ── 线索意图 (2026-09-24 owner: "触达草稿有点驴唇不对马嘴") ─────────────────────
# 事故实录: r/AppBusiness 那条「Financial Freedom Planner」—— 作者在**招测试者**(贴 Play 商店
#   链接 / "I need testers who try and give feedback" / "I'd be happy to test your app in
#   return"), 我们生成的草稿却是 "What part of the planning flow felt unclear when you
#   first tried it?" —— **把做产品的人当成了用户**。
# 根因不是文笔, 是任务书**从头到尾没说这条线索要什么**:
#   · 只有 verdict(能不能回) + 社区规则 + 硬约束, 没有"对方是谁、他想要什么";
#   · 12 句范例清一色**求助型**形状 (问对方处境 / 给一条我们的经验) → 模型模仿到的形状天然是"提问";
#   · 而 `l3_check` 的 value_first 只要求**含问号** → 任何问句都算"先帮到人", 包括上面那句废话。
# 修法 (全部确定性, 零模型):
#   ① `lead_intent()` 分类 (招测试/求反馈 · 求工具 · 求助 · 抱怨 · 分享 · 未知);
#   ② 任务书加「这条线索要什么」段: 他是谁 + 该写什么 + **别写什么**;
#   ③ 范例**按意图给** (招测试型不再只拿求助型的 12 句当形状);
#   ④ `intent_fit_check()` 进 `draft_check`: 招测试/推广型线索里, "把作者当用户"的句式**直接判不通过**。
LEAD_INTENT_SOLICIT = "soliciting_feedback"   # 招测试 / 求反馈 / 推广自己的作品
LEAD_INTENT_TOOL = "seeking_tool"             # 求工具 / 求推荐 / 求替代
LEAD_INTENT_ADVICE = "seeking_advice"         # 求助 / 问方法
LEAD_INTENT_VENT = "venting"                  # 抱怨 / 踩坑
LEAD_INTENT_STORY = "sharing_experience"      # 分享经验 / 复盘
LEAD_INTENT_UNKNOWN = "unknown"               # 看不出来 (按通用求助型处理)

# 两段判定 (2026-09-24 拿 1017 条**已存草稿**做对比测试后校准):
#   ① INTENT_STRONG_SOLICIT = **明确在招募/推广** (商店链接 / 要测试者 / "would you use" / 求 roast)
#      —— 一票定为招测试型: 它是唯一"回复姿势与其他意图相反"的类别 (对方是 maker 不是 user);
#   ② 其余按下面的优先级列表走。
#   为什么要把"强"单独拆出来: 弱信号 ("我做了个 app") 常常和**提问**同时出现 ——
#     实测 4383「Where can I get genuine internal feedback for my app?」正文是 "I've recently
#     launched a new app … What platforms or communities have…" —— 他在**问方法**, 该给经验/给地方,
#     不是"给一条第一印象" (旧顺序会误判成招测试型)。
INTENT_STRONG_SOLICIT: list = [
    (r"\b(?:need|looking for|want|recruiting)\b[^.\n]{0,24}\btesters?\b", "testers"),
    (r"\bbeta\s*test(?:ers?|ing)?\b", "beta test"),
    (r"\btest (?:my|our|this) (?:app|product|tool|site|saas|game)\b", "test my app"),
    (r"\b(?:play\.google\.com|apps\.apple\.com|producthunt\.com)\b", "商店链接"),
    (r"\b(?:would|do) you (?:guys )?(?:use|want|try)\b", "would you use"),
    (r"\b(?:roast|validate|review) my\b", "roast/validate my"),
    (r"\b(?:any|some|all i (?:want|need) is)\s+feedback\b", "feedback"),
    (r"\bfeedback (?:wanted|appreciated|please|pls)\b", "feedback wanted"),
]

# 判定顺序 = 优先级 (从上往下, 第一个命中即定)。
INTENT_PATTERNS: list = [
    (LEAD_INTENT_TOOL, [
        (r"\b(?:any|which|what)\s+(?:tool|tools|software|platform|service)s?\b", "求工具"),
        (r"\blooking for (?:a |an )?(?:tool|platform|service|software)\b", "looking for a tool"),
        (r"\brecommend(?:ations?)?\b", "要推荐"),
        (r"\balternatives? to\b", "求替代"),
        (r"\bwhat (?:do you|does everyone) use\b", "what do you use"),
        # 2026-09-24 扩召回 (实测 395/1017 落在 unknown, 多是"选哪个"的对比帖):
        (r"\b\w+\s+vs\.?\s+\w+\b", "A vs B 对比"),
        (r"\bbest\b[^.\n]{0,24}\bfor\b", "best ... for"),
        (r"\bworth it\b", "worth it"),
        (r"\bwhich (?:one|brand|model|type)\b", "which one"),
        (r"\bshould i (?:buy|get|go with|pick)\b", "should I buy"),
    ]),
    (LEAD_INTENT_ADVICE, [
        (r"\bhow (?:do|can|should|would) (?:i|we|you)\b", "how do I"),
        (r"\bwhat should (?:i|we)\b", "what should I"),
        (r"\bwhere (?:can|do) i\b", "where can I"),
        (r"\bany (?:advice|tips|suggestions)\b", "any advice"),
        (r"\b(?:need|looking for) (?:help|advice|guidance|ways)\b", "need help"),
        (r"\b(?:struggling|stuck|stumped|at a loss)\b", "struggling"),
    ]),
    # 弱的"我做了个东西"放在**提问之后** (2026-09-24 校准): 实测 4383「Where can I get genuine
    #   internal feedback for my app?」正文 "I've recently launched a new app … What platforms or
    #   communities have…" —— 他在**问方法**, 该给经验/给地方; 放在求助后面才不会误判成招测试型。
    #   没有提问的弱招测试帖 ("I made this, let me know") 仍会落到这里 → 招测试口径。
    (LEAD_INTENT_SOLICIT, [
        (r"\b(?:i|we) (?:made|built|created|launched|shipped|vibe[- ]?coded)\b"
         r"[^.\n]{0,40}\b(?:app|tool|saas|product|site|platform|extension|bot|game|startup|mvp|prototype)\b",
         "我做了个产品"),
        (r"\bmy (?:new |own )?(?:app|saas|tool|product|side project|startup|mvp)\b", "my app"),
        (r"\b(?:the|my) app (?:is )?(?:named|called)\b", "app 名字"),
        (r"\bi(?:'m| am) (?:building|working on|making)\b", "我在做"),
    ]),
    (LEAD_INTENT_VENT, [
        (r"\b(?:frustrated|frustrating|annoyed|annoying|fed up|so tired of|hate|worst)\b", "frustrated"),
        (r"\b(?:scam|ripped off|waste of (?:time|money))\b", "scam"),
    ]),
    (LEAD_INTENT_STORY, [
        (r"\b(?:lessons? learned|what (?:we|i) learned|our journey|after \d+ (?:months|years))\b", "复盘"),
        (r"\b(?:we|i) (?:hit|ran into|tried|ended up)\b", "我们踩过"),
        (r"\bwhat (?:finally|eventually) worked\b", "what worked"),
    ]),
]

# 意图 → 任务书里要说清的三件事 (他是谁 / 该写什么 / **别写什么**)。
# "别写什么"是这次事故的直接产物: 每条都写明**为什么**, 否则模型只会把它当又一条泛泛的禁令。
LEAD_INTENT_BRIEF: dict = {
    LEAD_INTENT_SOLICIT: {
        "zh": "招测试 / 求反馈 / 推广自己的作品 —— **他是做产品的人, 不是用户**",
        "wants": "反馈与用户视角: 想知道东西做出来别人怎么看、哪里卡人",
        "do": ["给一条**具体的第一印象或观察** (哪一步最想看 / 最容易卡住 / 最像半成品)",
               "或问**他的做法**: 最难做的是哪一步、为什么这么设计、用什么做的",
               "语气 = 同行 / 试用者, 不是求助者"],
        "dont": ["**别问他「你用的过程中哪里不清楚 / 你第一次试的时候感觉如何」** —— 那是把他当用户",
                 "别问「你遇到什么问题」: 问题是他要**你**回答的, 不是他回答你",
                 "别复述他帖子里已有的信息 (他已经写了 App 叫什么、干什么)"],
    },
    LEAD_INTENT_TOOL: {
        "zh": "求工具 / 求推荐",
        "wants": "一个能落地的选项或一条选择标准",
        "do": ["给一条**选择标准**或**取舍** (成本 / 上手时间 / 数据归属)",
               "或问他的约束条件 (预算 / 团队 / 合规)"],
        "dont": ["**别报自家产品名 / 链接** —— 推销红线 (L3 直接判不通过)",
                 "别只回「我们用 X」这种没有标准的一句话"],
    },
    LEAD_INTENT_ADVICE: {
        "zh": "求助 / 问方法",
        "wants": "一个具体可执行的办法",
        "do": ["问一个**具体**问题 (他现在怎么做的 / 试过什么)",
               "或给一条**自己的经验** (带具体做法)"],
        "dont": ["别问宽泛的「你试过什么」这种谁都能答的空话"],
    },
    LEAD_INTENT_VENT: {
        "zh": "抱怨 / 踩坑",
        "wants": "被理解 + 一条出路",
        "do": ["先**确认他的处境**, 再给一条具体经验"],
        "dont": ["别辩护、别推销、别讲大道理"],
    },
    LEAD_INTENT_STORY: {
        "zh": "分享经验 / 复盘",
        "wants": "被追问细节 (他已经有答案了)",
        "do": ["追问一个**具体细节**", "或补一个**不同**的数据点 / 反例"],
        "dont": ["别再让他「给建议」—— 他不是来问的"],
    },
    LEAD_INTENT_UNKNOWN: {
        "zh": "看不出来 (按通用求助型处理)",
        "wants": "不确定 —— 用帖子里**独有**的细节问一个具体问题",
        "do": ["问一个只有读过这条帖子才问得出来的问题"],
        "dont": ["**别问通用问题** —— 那等于承认没读帖"],
    },
}


def lead_intent(lead: dict) -> dict:
    """线索意图 (确定性, 零模型): 他是谁 + 他想要什么 + 该写 / 别写什么。

    判据 = 标题 + 正文 + 关键词信号**词面命中** (顺序即优先级, 见 INTENT_PATTERNS); 命中词一并回传,
    让调用方与用户都能核对"为什么判成这个意图" —— **不做语义猜测**: 猜错比不判更糟。
    """
    text = " ".join(str(lead.get(k) or "") for k in ("title", "body", "kw"))
    low = text.lower()
    code, hits = LEAD_INTENT_UNKNOWN, []
    # ① 强招测试/推广 (一票定) → ② 优先级列表
    _strong = [label for pat, label in INTENT_STRONG_SOLICIT if re.search(pat, low, re.I)]
    if _strong:
        code, hits = LEAD_INTENT_SOLICIT, _strong
    else:
        for _code, _pats in INTENT_PATTERNS:
            h = [label for pat, label in _pats if re.search(pat, low, re.I)]
            if h:
                code, hits = _code, h
                break
    b = LEAD_INTENT_BRIEF.get(code) or LEAD_INTENT_BRIEF[LEAD_INTENT_UNKNOWN]
    return {"code": code, "zh": b["zh"], "hits": hits[:6],
            "wants": b["wants"], "do": list(b["do"]), "dont": list(b["dont"]),
            "maker": code in (LEAD_INTENT_SOLICIT,)}


# "把作者当用户"的句式 —— 只在**招测试 / 推广型**线索里判失配 (2026-09-24 owner 报的那句
#   "What part of the planning flow felt unclear when you first tried it?" 命中前两条)。
# 为什么单独放这里而不塞进 l3_check: 同一个句式在**求助型**线索里完全正常 (对方就是用户),
#   判据必须**依赖线索意图**, 所以它是 intent_fit 而不是通用 L3 规则。
_MAKER_AS_USER_RE = re.compile(
    r"when you (?:first )?(?:tried|used|installed|opened|downloaded)\b"
    r"|your (?:first )?(?:experience|impression|thoughts) (?:with|using|on)\b"
    r"|what part of\b[\w\s]{0,30}\b(?:felt|was|seemed) (?:unclear|confusing|hard|difficult|off)\b"
    r"|did you (?:like|try|use|enjoy) (?:it|the app|the tool)\b"
    r"|how did (?:it|the app) feel\b", re.I)


def intent_fit_check(text: str, intent: str | None) -> dict:
    """意图适配自检 (确定性): 只在**招测试 / 推广型**线索里查"把作者当用户"的句式。

    返回 {checked, ok, hit, note}; checked=False = 该类线索不适用这条判据 (**不是**"通过")。
    """
    if intent != LEAD_INTENT_SOLICIT:
        return {"checked": False, "ok": True, "hit": "", "note": "该意图不适用此判据"}
    t = str(text or "")
    m = _MAKER_AS_USER_RE.search(t)
    if not m:
        return {"checked": True, "ok": True, "hit": "",
                "note": "没把做产品的人当用户 (招测试型线索的专属判据)"}
    return {"checked": True, "ok": False, "hit": m.group(0)[:60],
            "note": "这条线索的作者是**做产品的人** (在招测试 / 求反馈), 这句把他当成了用户"}



# ── 发帖人想要什么 (§3.40, 2026-09-24 owner 校准) ────────────────────────────────
# owner 定调: 「当人们发帖的时候, 发帖人希望得到什么 —— 不同类型的帖子, 发帖人希望得到的东西
#   是不同的」; 并指出两条被版主删掉的草稿**不是**信息增量问题, 而是驴唇不对马嘴:
#   · r/SideProject「I built Epidex ... no account and no login」下面我们写
#     "Local-only is the right call. How are you handling multi-device users who still want sync?"
#     —— 后半句是**质疑产品设计** (owner: 这种对产品质疑的, 谁不会把它删除);
#   · r/buildinpublic「I'm 17 and have been building a free financial literacy platform for kids」
#     下面我们写 "what changed most for the 13-17 group?" —— 把**次要分类**当讨论重点, 没碰核心价值。
# 实测对照 (近 45 天: 商业/独立开发社区 26 条高赞顶层回复 + 那两个帖子**全部**回复):
#   · 高赞回复几乎全是**陈述句**: 给一个判断 / 讲一段自己的经历 / 点破一个前提;
#   · 我们已存的 1017 条草稿: **76% 以问号结尾**, 第一人称经验只占 **0%**;
#   · 那两个帖子里活下来的唯一一条 (u/Sea-Location-2456): 先**肯定他做对的取舍**
#     (local-first / 隐私是痛点), 再**顺着他当时的处境**给下一步 (Play 测试要求) —— 一句质疑都没有;
#   · 头部达人 (均赞 15~32 的号) 的共同点不是问得好, 是**每条都在给判断或经历**。
# 所以判据不是"有没有价值", 是**动作与帖子意图配不配**。四种动作 (给答案/给经历/给肯定/给情绪)
#   都可以, 唯独不该是"考问作者"。
POST_LAUNCH = "launch"        # 发布 / 成果 (I built X / 上线了 / 我做了个东西)
POST_QUESTION = "question"    # 求助 / 提问 (How do I… / 求建议)
POST_VENT = "vent"            # 吐槽 / 情绪 (我很惨 / 受不了 / 被坑了)
POST_MILESTONE = "milestone"  # 里程碑 / 自嘲 (第一笔收入 / 0.000 revenue 6 天 / 一周年)
POST_OPINION = "opinion"      # 观点 / 争论 (AI 会不会… / 这行业是不是完了)
POST_UNKNOWN = "unknown"

MOVE_AFFIRM = "affirm"          # 肯定他做对的取舍
MOVE_NEXT = "next_step"         # 顺着他当下的处境给下一步
MOVE_ANSWER = "answer"          # 一个能直接用的答案
MOVE_EXPERIENCE = "experience"  # 一段自己的具体经历
MOVE_RELATE = "relate"          # 共鸣 (我也是 / 我懂)
MOVE_CHEER = "cheer"            # 祝贺 / 鼓励
MOVE_STANCE = "stance"          # 一句明确表态
MOVE_QUESTION = "question"      # 提问 —— 默认**不是**受欢迎的动作

# 顺序即优先级 (先具体后宽泛): 里程碑 → 发布 → 情绪 → 求助 → 观点。
# 为什么 "why do…?" 归观点而不归求助: 那种帖子没人期待标准答案, 期待的是**有人表态**。
_POST_PATTERNS: list = [
    (POST_MILESTONE, [
        (r"\b(?:first|our first|my first) (?:sale|customer|paying|dollar|revenue|signup)\b", "第一笔"),
        (r"\b\d[\d,.]*\s*(?:mrr|arr|users|downloads|signups|subscribers)\b", "数字里程碑"),
        (r"\b(?:anniversary|one year|1 year|6 months|milestone)\b", "里程碑"),
        (r"\b0\.0+\s*revenue\b|\bmade (?:exactly )?[\d$.]+ ?(?:in|from)\b", "自嘲式战绩"),
    ]),
    (POST_LAUNCH, [
        (r"\b(?:i|we) (?:built|made|launched|shipped|created|released|finished)\b", "I built/launched"),
        (r"\b(?:been )?building (?:a|an|my|our)\b", "在做的东西"),
        (r"\b(?:show (?:and tell|off)|side project|my product|new app|is live)\b", "发布"),
        (r"\b(?:feedback|roast|testers?|beta)\b", "求反馈"),
    ]),
    (POST_VENT, [
        (r"\b(?:frustrat\w*|annoy\w*|fed up|so tired of|hate|worst|rant\w*|vent\w*|struggl\w*|giving up|burn(?:t|ed) out)\b", "情绪"),
        # 2026-09-24 (§3.41 owner 认可): "Anyone else…?" 这类**不是求助, 是找同类** ——
        #   实测 "Anyone else not selling today?" 的高赞回复就是一句 "i've been in a slump for 3 weeks"。
        (r"\b(?:anyone else|does anyone else|am i the only one|is it just me)\b", "找同类"),
        (r"\b(?:scam|ripped off|waste of (?:time|money)|no one (?:cares|uses))\b", "被坑"),
    ]),
    (POST_QUESTION, [
        (r"\bhow (?:do|can|should) (?:i|we|you)\b", "how do I"),
        (r"\b(?:what would you do|how would you|where (?:do|should) i start|any tips|where should i)\b", "求具体路径"),
        (r"\b(?:any advice|anyone else|what would you|recommendations?|tips|help me)\b", "求建议"),
        (r"\bwhich (?:one|tool|stack|route) (?:should|do)\b", "求选择"),
    ]),
    (POST_OPINION, [
        (r"\bwhy (?:do|does|is|are|did)\b", "why 式讨论"),
        (r"\b(?:do|did) you (?:think|believe|reckon)\b", "问你怎么看"),
        (r"\b(?:what(?:'s| is) the real|thoughts on|opinions on)\b", "问真正的关键"),
        (r"\b(?:dead|over|finished|the future of|hot take|unpopular opinion)\b", "论断"),
        (r"\b(?:will|is|are|does|should) \w+ (?:ever|still|really)\b", "争论"),
        (r"\b(?:is|are) (?:x|this|that|it|\w+) (?:dead|over|done|finished)\b", "是不是完了"),
        (r"\b(?:do|does) (?:you|anyone) (?:actually|really)\b", "是不是真的"),
    ]),
]

# 发帖人想要什么 → 该做的动作 / 别做的动作 (owner 2026-09-24 逐行校准过, 全部认可)
POST_INTENT_BRIEF: dict = {
    POST_LAUNCH: {
        "zh": "发布 / 成果 —— 他做了个东西, 正在给人看",
        "wants": "被认可 + 有人真用 + 一条**能落地的下一步**",
        "do": ["先**肯定他做对的那个取舍** (数据归属 / 少一个步骤 / 不逼注册这类看得见的选择)",
               "再**顺着他当下卡的地方**给一条具体下一步 (过审 / 第一批用户 / 某个流程)",
               "或给一段**你自己的同类经历** (带具体做法, 不吹)"],
        "dont": ["**别质疑他的产品设计** (「多设备同步怎么办」「那 X 情况呢」= 当面挑刺, 会被删)",
                 "**别把某个次要分类/参数当成讨论重点** (年龄段怎么分、字段怎么命名)",
                 "别只丢一句 Congrats, 也别只有提问 —— 他要的是认可 + 下一步"],
        "wanted_moves": [MOVE_AFFIRM, MOVE_NEXT, MOVE_EXPERIENCE],
        "banned_moves": [MOVE_QUESTION],
    },
    POST_QUESTION: {
        "zh": "求助 / 提问 —— 他想要一个答案",
        "wants": "一个**能直接用的答案** (不是又一轮提问)",
        "do": ["给**最短最具体的答案** (一条判断 / 一个做法 / 一个取舍)",
               "或给**你自己的同类经历**, 带上当时的具体做法与数字"],
        "dont": ["**别把问题反问回去** (「你的计划是什么」「你怎么想」)",
                 "别只问不答 —— 那是把活儿留给提问的人"],
        "wanted_moves": [MOVE_ANSWER, MOVE_EXPERIENCE],
        "banned_moves": [MOVE_QUESTION],
    },
    POST_VENT: {
        "zh": "吐槽 / 情绪 —— 他要的是被理解",
        "wants": "**共鸣**, 不是指导",
        "do": ["先**确认他的处境** (我也是 / 我懂 / 我们踩过同一个坑)",
               "再补一段**同类经历** (同场景、同感受), 或一句幽默"],
        "dont": ["**别说教 / 别急着给建议** (「你应该…」「试试…」)",
                 "别辩护、别推销、别讲大道理"],
        "wanted_moves": [MOVE_RELATE, MOVE_EXPERIENCE],
        "banned_moves": [],
    },
    POST_MILESTONE: {
        "zh": "里程碑 / 自嘲 —— 他在分享一个时刻",
        "wants": "被祝贺、被一起笑",
        "do": ["**祝贺 / 鼓励** (具体的, 不是模板式的)",
               "或接住他的自嘲来一句幽默"],
        "dont": ["别做 KPI 分析、别问增长细节、别泼冷水"],
        "wanted_moves": [MOVE_CHEER, MOVE_RELATE],
        "banned_moves": [],
    },
    POST_OPINION: {
        "zh": "观点 / 争论 —— 他在找人表态",
        "wants": "有人**明确站一边** (可以带情绪, 可以幽默)",
        "do": ["给**一句明确判断**, 最好带一个理由或一段经历",
               "或点破一个前提 (「其实问题不是 X, 是 Y」)"],
        "dont": ["别骑墙 (「看情况」「时间会证明」「都有道理」)",
                 "别只抛一个问题让别人回答"],
        "wanted_moves": [MOVE_STANCE, MOVE_EXPERIENCE],
        "banned_moves": [MOVE_QUESTION],
    },
    POST_UNKNOWN: {
        "zh": "看不出来 —— 按通用求助型处理",
        "wants": "不确定 —— 给一条**具体的**东西, 别考问",
        "do": ["给一条具体观察 / 经验, 用上帖子里独有的细节"],
        "dont": ["别问只有作者能答的通用问题"],
        "wanted_moves": [MOVE_EXPERIENCE, MOVE_ANSWER],
        "banned_moves": [],
    },
}


def poster_intent(lead: dict) -> dict:
    """发帖人想要什么 (确定性, 零模型): 帖子类型 → 他想要的东西 + 该/不该做的动作。

    判据 = 标题优先、再正文, **词面命中** (顺序即优先级, 见 _POST_PATTERNS); 命中词一并回传,
    让人能核对"为什么判成这一类" —— 与 lead_intent 同一纪律: **不做语义猜测**, 猜错比不判更糟。
    """
    title = str(lead.get("title") or "")
    text = " ".join(str(lead.get(k) or "") for k in ("title", "body"))
    code, hits = POST_UNKNOWN, []
    for _code, _pats in _POST_PATTERNS:
        h = [label for pat, label in _pats if re.search(pat, title, re.I)]
        if not h:
            h = [label for pat, label in _pats if re.search(pat, text, re.I)]
        if h:
            code, hits = _code, h
            break
    b = POST_INTENT_BRIEF.get(code) or POST_INTENT_BRIEF[POST_UNKNOWN]
    return {"code": code, "zh": b["zh"], "hits": hits[:6], "wants": b["wants"],
            "do": list(b["do"]), "dont": list(b["dont"]),
            "wanted_moves": list(b["wanted_moves"]), "banned_moves": list(b["banned_moves"])}


# 动作判据用的句式 (确定性)。为什么是这些: 都是从真实数据里拎出来的 ——
#   _CHALLENGE_RE 直接命中那条被删的 "How are you handling multi-device users who still want sync?";
#   _RELATE_RE / _CHEER_RE / _STANCE_RE 是高赞回复里反复出现的开头形状。
_CHALLENGE_RE = re.compile(
    r"\bhow (?:are|do|will) you (?:handling|plan|deal|going to)\b"
    r"|\bwhat about\b|\bhave you (?:considered|thought about)\b"
    r"|\bwhy (?:not|didn't|don't you)\b|\bisn't it\b|\bwon't (?:that|this|it)\b"
    r"|\bdo you worry\b|\bwhat if (?:users|people|customers)\b", re.I)
_RELATE_RE = re.compile(
    r"\b(?:been there|same (?:here|boat)|i (?:had|ran into|went through|hit)|we (?:had|ran into|went through|hit)"
    r"|that's rough|sounds (?:rough|brutal|awful)|i feel you|i know the feeling|we've all)\b", re.I)
_CHEER_RE = re.compile(
    # ⚠️ 前缀词不能带尾 \b: "congratulations" 会被 \bcongrat\b 判不中 (实测踩过, 与 VENT 同一脚)
    r"\b(?:congrat\w*|well done|nice work|love (?:this|it|that)|great (?:work|job)"
    r"|keep (?:going|it up)|rooting|you got this|deserve|wish you)\b", re.I)
_STANCE_RE = re.compile(
    r"\b(?:i (?:think|believe|bet)|honestly|in my experience|the real (?:reason|issue|problem)"
    r"|that's (?:the|exactly)|it's (?:just|mostly)|because)\b", re.I)
_FENCE_RE = re.compile(r"\b(?:it depends|hard to say|time will tell|both sides|not sure|could go either way)\b", re.I)
_ADVICE_RE = re.compile(
    r"\b(?:you should|you could|try |make sure|just |start by|the trick is|what worked for me|i'd )\b", re.I)
_REVERSE_RE = re.compile(
    r"\b(?:what's your plan|how are you planning|what do you plan|any plans|what have you tried)\b", re.I)
_EXP_RE = re.compile(r"\b(?:i |we )(?:have|had|ran|built|tried|use|used|switched|spent)\b", re.I)


_SPEC_CAUSAL_RE = re.compile(
    r"\b(?:because|so that|which means|that's why|ends up|leads to|if you|when you|the reason)\b", re.I)
_SPEC_EXP_RE = re.compile(
    r"\b(?:usually|most people|in my case|in my experience|we tried|we found|i found|we ran|i ran)\b", re.I)
_SPEC_CMP_RE = re.compile(
    r"\b(?:lower|higher|cheaper|faster|slower|better|worse|less|more than|worth more)\b", re.I)
# "区分/反驳"也是具体: 高赞里最典型的一类一句话判断就是这个形状
#   ("Building an app is not the same as maintaining it." 176 赞) —— 只靠数字/因果会漏掉它。
_SPEC_CONTRAST_RE = re.compile(
    r"\b(?:is not|are not|isn't|aren't|not the same|rather than|instead of|the difference)\b", re.I)
_SPEC_STOP = {"about", "after", "again", "against", "another", "because", "been", "before", "being",
              "between", "could", "doing", "every", "first", "found", "going", "having", "their",
              "there", "these", "thing", "things", "think", "those", "through", "under", "where",
              "which", "while", "would", "should", "still", "start", "started", "using", "users"}


def specificity_check(text: str, lead: dict | None = None) -> dict:
    """**具体度**: 这条回复里有没有"可核对的东西" (数字 / 因果 / 自己的经验 / 帖子里的细节)。

    为什么做 (owner 2026-09-24 认可): 数据里最典型的一类高赞是**一句话判断** ——
    "Building an app is not the same as maintaining it."(176 赞) /
    "8k relevant audience is worth way more than 850k random irrelevant viewers"(160 赞)。
    它们不靠提问, 靠**具体**。而我们的草稿大量是"正确但空"的问句。

    ⚠️ 只作**提醒** (warn) 不作硬否决: 高赞里也有纯情绪句 ("i've been in a slump for 3 weeks",
    177 赞) —— 硬否决会误杀情绪类。判据只回答"这句具体吗", 用不用由任务书与写手决定。
    """
    t = str(text or "")
    low = t.lower()
    sig = []
    if re.search(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\b", low, re.I):
        sig.append("数字")
    if _SPEC_CAUSAL_RE.search(low):
        sig.append("因果/条件")
    if _SPEC_EXP_RE.search(low):
        sig.append("自己的经验")
    if _SPEC_CMP_RE.search(low):
        sig.append("比较")
    if _SPEC_CONTRAST_RE.search(low):
        sig.append("区分/反驳")
    lead = lead or {}
    terms = [w for w in re.findall(r"[a-z]{5,}", ("%s %s" % (lead.get("title") or "",
                                                            lead.get("body") or "")).lower())
             if w not in _SPEC_STOP]
    used = [w for w in dict.fromkeys(terms) if w in low][:3]
    if used:
        sig.append("借用了帖子细节 (" + ", ".join(used) + ")")
    return {"checked": True, "ok": bool(sig), "hit": "", "signals": sig,
            "note": (("具体 (信号: %s)" % "、".join(sig)) if sig else
                     "空泛: 没有数字/因果/经验/帖子细节 —— 读起来像一句正确的废话")}


def move_fit_check(text: str, pcode: str | None) -> dict:
    """动作适配自检 (确定性): 这条回复的**动作**跟帖子意图配不配。

    返回 {checked, ok, hit, move, note}; checked=False = 空稿不判 (**不是**"通过")。
    纪律: 只判**结构性**的失配 (质疑产品 / 只有提问 / 说教 / 没祝贺 / 骑墙), 不判文笔, 不判观点对错。
    """
    t = str(text or "").strip()
    if not t:
        return {"checked": False, "ok": True, "hit": "", "move": "", "note": "空稿不判"}
    code = pcode if pcode in POST_INTENT_BRIEF else POST_UNKNOWN
    qn = t.count("?")
    only_q = t.rstrip().endswith("?") and qn == 1

    def _fail(hit, note, move=""):
        return {"checked": True, "ok": False, "hit": hit[:80], "move": move, "note": note}

    # ① 通用: 陈述句为主 —— 两个以上问号 = 把帖子变成采访 (owner 定的方向)
    if code in (POST_LAUNCH, POST_MILESTONE, POST_VENT, POST_OPINION) and qn >= 2:
        return _fail("%d 个问号" % qn, "一条回复里问了 %d 个问题 = 把帖子当采访; 陈述句为主" % qn,
                     MOVE_QUESTION)
    # ② 发布帖: 不许质疑产品设计, 不许只有一句提问
    if code == POST_LAUNCH:
        m = _CHALLENGE_RE.search(t)
        if m:
            return _fail(m.group(0), "发布帖下质疑产品设计 —— 这正是那条被版主删掉的草稿的形状",
                         MOVE_QUESTION)
        if only_q:
            return _fail("只有提问", "发布帖下只有一句提问: 他要的是认可 + 下一步, 不是被考问",
                         MOVE_QUESTION)
    # ③ 求助帖: 不许把问题反问回去, 不许只问不答
    if code == POST_QUESTION:
        m = _REVERSE_RE.search(t)
        if m:
            return _fail(m.group(0), "把问题反问回提问的人 —— 他要的是答案", MOVE_QUESTION)
        if t.rstrip().endswith("?") and not (_ADVICE_RE.search(t) or _EXP_RE.search(t)):
            return _fail("只提问", "求助帖下只反问、没给任何答案或经验", MOVE_QUESTION)
    # ④ 情绪帖: 不许说教 (要共鸣)
    if code == POST_VENT:
        if _ADVICE_RE.search(t) and not _RELATE_RE.search(t):
            return _fail("给建议", "情绪帖下直接给建议 = 说教; 先共鸣 (我也/我懂/我们踩过)", "advice")
    # ⑤ 里程碑: 必须有祝贺/鼓励
    if code == POST_MILESTONE and not _CHEER_RE.search(t):
        return _fail("没祝贺", "里程碑/自嘲帖下没有祝贺或鼓励 —— 那是他唯一想要的", MOVE_ANSWER)
    # ⑥ 观点帖: 不许骑墙
    if code == POST_OPINION:
        m = _FENCE_RE.search(t)
        if m:
            return _fail(m.group(0), "观点帖下骑墙 (看情况/时间会证明) —— 他要的是有人表态", MOVE_STANCE)
    move = ""
    for _m, _re in ((MOVE_AFFIRM, _CHEER_RE), (MOVE_RELATE, _RELATE_RE),
                    (MOVE_STANCE, _STANCE_RE), (MOVE_EXPERIENCE, _EXP_RE), (MOVE_ANSWER, _ADVICE_RE)):
        if _re.search(t):
            move = _m
            break
    return {"checked": True, "ok": True, "hit": "", "move": move,
            "note": "动作与帖子意图匹配 (动作: %s)" % (move or "陈述句")}


def drafts_for(form: str) -> list[dict]:
    """**写作范例** (form: 'post' = 帖下评论 / 'comment' = 评论下回复)。

    ⚠️ G4 (2026-09-19): 这 12 句从今往后**只作任务书里的 few-shot 范例**
    (draft_prompt 的「范例」段, 那里明确写着"不要照抄, 按这条线索改写") ——
    **不再**作为 `advise()` 响应里的 `drafts[]` 兜底。原做法把同一批通用句子
    当"可用草稿"回给每条线索, 实测两条毫不相干的线索拿到**逐字相同**的 6 条,
    与线索内容无关 (报告 G4)。线索草稿现在走 drafts_for_lead()。
    """
    return list(_DRAFTS.get(form) or _DRAFTS["post"])


# ── G4 (2026-09-19): 按 (形态, sub) 分桶的**线索草稿** ────────────────────────
# 纪律 (owner 定调): **无 agent 稿时宁可留空, 不要给通用模板**。
#   通用模板的问题不是"质量差", 而是**与线索无关** —— 它对每条线索都一样,
#   客户复制出去就是一条放之四海皆准的空话, 还会被 Reddit 社区当成模板刷屏。
# 所以: 只有**真的为这个 (形态, sub) 写过**的桶才会被回给调用方; 没有桶 = 回空,
#   并在响应里说清"为什么空 + 该怎么办"(drafts_note), 而不是塞 6 句通用句充数。
# 怎么扩: 在下面加键 —— 键 = (draft_form_for(lead), norm_sub(subreddit));
#   值 = 与 draft 同形状的 [{text, why_code}], **必须全部通过 l3_check**
#   (tests/test_draft_buckets.py 会逐条断言)。
_DRAFT_BUCKETS: dict[tuple, list[dict]] = {}


def drafts_for_lead(form: str, sub: str) -> list[dict]:
    """该 (形态, sub) 的**已分桶**草稿; 没有桶 → [] (不回通用模板 — G4)。"""
    key = (str(form or "post"), norm_sub(sub or ""))
    return [dict(d) for d in (_DRAFT_BUCKETS.get(key) or [])]


# 意图专属范例 (2026-09-24): 通用那 12 句清一色"求助型"形状 —— 拿它们当**唯一**模仿源,
#   模型对"招测试 / 推广"型线索就只会照抄"提问"这个形状 (owner 报的那句就是这么来的)。
# 纪律: 每条必须通过 `l3_check` (≤18 词 / 无链接 / 不推销 / 含 value marker), 与 _DRAFTS 同标准;
#   `why_code` 复用 DRAFT_WHY_CODES 里的既有 code (界面按 code 渲染"为什么这样写")。
INTENT_DRAFTS: dict = {
    LEAD_INTENT_SOLICIT: {
        # 招测试 / 推广型 = 发布帖的一个子集: 形状按 §3.41 改成"肯定取舍 + 下一步 + 自己的经验",
        #   **不再是清一色提问** (原来 6 句全以问号结尾 —— 模型照抄的就是那个形状)。
        "post": [
            {"text": "The lean onboarding is the right call — testers bail in the first 30 seconds, not on content.",
             "why_code": "affirm_tradeoff"},
            {"text": "Been through the beta grind. Getting the testing list filled is the slow part, not the build.",
             "why_code": "share_exp"},
            {"text": "One thing that helped us: instrument the first screen, since that's where drops show up.",
             "why_code": "next_step"},
        ],
        "comment": [
            {"text": "Good point. Keeping the flow that short is what makes it feel finished, not small.",
             "why_code": "agree_share"},
            {"text": "Been through this. Our first ten testers came from one niche community, not a launch post.",
             "why_code": "share_exp"},
            {"text": "We ran into the same thing and shrank setup to one screen; drops fell by half.",
             "why_code": "agree_share"},
        ],
    },
}


# ── 按**帖子意图**给的范例 (§3.41, 2026-09-24 owner: "旧的草稿都应该重新写过") ──────────
# 为什么要有这一层: 通用那 12 句是"求助型"形状, INTENT_DRAFTS 只管"招测试/推广" ——
#   而一条**情绪帖 / 里程碑帖 / 观点帖**该有的形状完全不同 (共鸣 / 祝贺 / 表态)。
# 纪律 (守卫 1bh 逐条断言): 每句都必须 ① 通过 l3_check (≤18 词 / 无链接 / 不推销) 且
#   ② 通过**它自己那条意图的** move_fit_check —— 范例自己过不了判据就不许当范例。
POSTER_DRAFTS: dict = {
    POST_LAUNCH: [
        {"text": "Local-first was the right call — signup walls are usually where users bounce.",
         "why_code": "affirm_tradeoff"},
        {"text": "The next bottleneck is the testing list, not the build. Budget two weeks for that.",
         "why_code": "next_step"},
        {"text": "Same path here. The first ten users came from one niche sub, not launch day.",
         "why_code": "share_exp"},
    ],
    POST_QUESTION: [
        {"text": "Lead with the number you did hit, not the quota you missed. Recruiters check two years.",
         "why_code": "answer_direct"},
        {"text": "Pick the cheaper option first; migrating later is fine once the volume justifies it.",
         "why_code": "answer_direct"},
        {"text": "What worked for us was answering questions where the problem already gets discussed.",
         "why_code": "share_exp"},
    ],
    POST_VENT: [
        {"text": "Been there. We chased the same irritation for months; a cheaper tool fixed it.",
         "why_code": "relate_same"},
        {"text": "Same boat last quarter. Writing every message down was the only thing that helped.",
         "why_code": "relate_same"},
    ],
    POST_MILESTONE: [
        {"text": "Congratulations. Six days in and shipping beats most launches; the next ten users matter more.",
         "why_code": "cheer_specific"},
        {"text": "Love that you posted the zero. Most people only post the wins.",
         "why_code": "cheer_specific"},
    ],
    POST_OPINION: [
        {"text": "It will not stop. When anyone can generate it in minutes, the look gets cheap by association.",
         "why_code": "stance_clear"},
        {"text": "The real constraint is distribution, not tooling. Building was never the hard part.",
         "why_code": "stance_clear"},
    ],
    POST_UNKNOWN: [
        {"text": "One concrete thing: keep the first step under a minute, that is where people drop off.",
         "why_code": "next_step"},
    ],
}


def poster_examples(poster: dict | None) -> list:
    """该**帖子意图**的专属范例 (没有就回空 —— 调用方回落到 lead_intent / 通用池)。"""
    code = (poster or {}).get("code")
    return [dict(x) for x in (POSTER_DRAFTS.get(code) or [])]


def intent_examples(intent: dict | None, form: str) -> list:
    """该意图 + 该形态的专属范例 (没有就回空 —— 调用方回落到通用池)。"""
    code = (intent or {}).get("code")
    return list(((INTENT_DRAFTS.get(code) or {}).get(form)) or [])


def draft_start_index(lead_id, n: int) -> int:
    """默认草稿下标 —— 按线索 id 轮转, 保证同一屏不会全是同一句。"""
    try:
        return int(lead_id) % max(1, int(n))
    except Exception:  # noqa: BLE001
        return 0


def draft_form_for(lead: dict) -> str:
    """形态判定: 有 comment_id → 回评论('comment'); 否则 → 回帖('post')。"""
    return "comment" if str(lead.get("comment_id") or "").strip() else "post"


# ── 给 agent 的写作任务书 (owner 2026-09-14: "让 agent 写, 把 12 句原文作为案例加载 prompt") ──
# 服务端**不生成语言**(全站零 LLM), 只输出: 线索上下文 + 硬约束 + 12 句通过自检的范例。
# agent 用自己那侧的 LLM 按同样约束写"贴题"的一版, 可用 `draft` 参数回传复核。
DRAFT_RULES = [
    "**≤18 个英文词**, 一句话说完",
    "**先帮到人**: 要么问一个具体问题, 要么给一条自己的经验 (别只表态)",
    "**不带链接/域名** (Reddit 对链接极敏感)",
    "**不推销**: 不提自家产品/品牌/试用/折扣/优惠; 不用 check out / sign up / DM me",
    "**不点击诱饵**: 不用 you won't believe / one trick / game changer",
    "**不承诺代为审阅/制作/赠送**: 不说 I'll review it / happy to build this for you /"
    " DM me and I will…(那是服务要约, 不是帮忙)",
    "**不要全大写**, emoji 至多 1 个",
    "**贴合这条线索**: 用对方帖子里/评论里的**具体处境**换掉泛泛的说法 (这是模板做不到的地方)",
]


DRAFT_BODY_EXCERPT = 4000   # 任务书里的正文摘录上限 (回执 body 给全文 ≤40000, 同 vibe_leads);
                            # 摘录只是让任务书自洽 —— 同一响应里也带全文, 调用方要更多可直接取 body。
DRAFT_BODY_CAP = 40000      # 回执 body 上限 (Reddit selftext 官方上限, 与 vibe_leads 同口径)


def _add_rules_brief(out: list, rules: dict, l1: dict | None) -> None:
    """任务书里的「该社区规则要点」段 (决策 #4)。

    只放**命中项 + 原文片段(≤300 字)+ 规则页链接**, 并标注**归档快照** —— 不放整篇规则
    (均值 433 字, 会把 12 句 few-shot 挤掉)。没有归档时**明说未知**, 不写成「没有限制」。
    """
    out.append("【该社区规则要点 (归档快照 —— 发前请自行确认最新)】")
    _url = rules.get("url") or (l1 or {}).get("rules_url")
    if _url:
        out.append("- 规则页: %s" % _url)
    _fet = rules.get("fetched_at")
    if _fet:
        out.append("- 归档时间: %s" % _fet)
    _hit = False
    _sp = rules.get("selfpromo_policy")
    if _sp == "banned":
        out.append("- **禁自我推广** (policy=banned): 别提自家产品/品牌/试用 —— 这是本社区"
                   "最容易招删的一条")
        _hit = True
    elif _sp == "conditional":
        out.append("- **允许有条件推广** (policy=conditional): 可以讲自己的经验, 但"
                   "**别提自家产品名/链接** —— 本社区判据是「相关且对读者真有用」")
        _hit = True
    elif _sp == "allowed":
        out.append("- 自我推广: 归档显示**允许**(但内容仍然不能像广告)")
        _hit = True
    elif RULE_SELF_PROMO in [b.get("code") for b in (rules.get("bans") or [])]:
        # DQ2 (2026-09-19): 兜底来源 (submit_text 抽取) 的 no_selfpromo 只有
        #   「本社区有这条规则」, 没有允许/禁止的**程度** → policy=unknown。
        #   留白会被读成"没这条规则", 所以显式说"有, 按保守写"。
        out.append("- **本社区有禁自我推广规则** (归档只给了规则本身, 没判定允许/"
                   "禁止的程度) —— 按保守写: 别提自家产品名/品牌/链接")
        _hit = True
    for _g, _label in (("gate_account_age", "账号年龄"), ("gate_karma", "karma")):
        if _g in (rules.get("gates") or {}):
            out.append("- 门槛: %s ≥ %s" % (_label, rules["gates"][_g]))
            _hit = True
        elif _g in (rules.get("gates_stated") or []):
            out.append("- 门槛: %s **有要求但归档没给具体数值** —— 无法核对, 保守一点"
                       % _label)
            _hit = True
    # DQ1 (2026-09-19): 抽不到的门槛**显式标出** —— 不列数值, 也不留白。
    # 留白会被读成"该社区没有这项要求"; 列数值又是编数据。第三条路: 说清"不可得"。
    _unav = rules.get("gates_unavailable") or GATES_UNAVAILABLE
    if _unav:
        out.append("- 不可得的门槛 (归档抽不到数值, **不等于没有**): %s"
                   % ", ".join(sorted(_unav.keys())))
        _hit = True
    if RULE_SERVICE_OFFERS in [b.get("code") for b in (rules.get("bans") or [])]:
        out.append("- **禁提供服务要约**: 本社区明确禁止「我帮你审/做/送」(见硬约束第 8 条)")
        _hit = True
    if rules.get("scope"):
        out.append("- 话题范围: %s" % str(rules["scope"].get("text") or "")[:200])
        _hit = True
    _enf = rules.get("enforcement_notes") or []
    if _enf:
        out.append("- 违规后果: %s" % ", ".join(
            "%s=%s" % (e.get("code"), e.get("enforcement")) for e in _enf))
    # 原文片段: 让 agent 看到出处原话, 而不是我的转述(决策 #4 的「原文片段」)
    _ev = [(b.get("code"), b.get("evidence")) for b in (rules.get("bans") or [])
           if b.get("evidence")]
    _ev += [(c, e) for c, e in (rules.get("gate_evidence") or {}).items() if e]
    for _c, _e in _ev[:3]:
        out.append("- 规则原文(%s): %s" % (_c, _e))
    if not rules.get("available"):
        out.append("- **本社区暂无规则归档 → 限制情况未知**; 没写不等于没有"
                   "(没命中 ≠ 没限制), 按保守写")
    elif not _hit:
        out.append("- 归档里没有命中我们接的这 4 类规则 —— **这只是「没命中」, 不等于"
                   "「没有限制」**, 按保守写")


_PUBLISH_ZH = {PUB_GO: "可以发", PUB_HOLD: "先别发 (条件还不具备)",
               PUB_NO: "别在这里发"}


def _add_publish_brief(out: list, publish: dict | None, sub: str) -> None:
    """任务书里的「该不该发 / 发在哪」段 (G3, 2026-09-19)。

    为什么单独一段: 任务书原先只教"怎么写", 不回答"该不该在这里发" —— agent 会把
    一条合格的草稿发给一个账号根本发不进去的社区 (新号/低 karma 被 AutoMod 拦)。
    段里的平台级先验**必须**带 heuristic 标注 (它不是归档规则, 是平台级经验)。
    """
    out.append("【该不该发 / 发在哪 (发布者账号 x 本社区门槛)】")
    if not publish:
        out.append("- 未评估 (缺少账号或规则数据)")
        return
    _v = publish.get("verdict")
    out.append("- 目标社区: r/%s" % (sub or "?"))
    out.append("- 结论: %s — %s" % (_v, _PUBLISH_ZH.get(_v, _v)))
    out.append("- 依据: %s" % (publish.get("basis") or "-"))
    _acct = publish.get("account") or {}
    out.append("- 发布者账号: %s (karma=%s / 年龄=%s 天)" % (
        "已填" if _acct.get("filled") else "**未填** (vibe_outreach_profile 补)",
        _acct.get("reddit_karma"), _acct.get("reddit_account_age_days")))
    _gk = (publish.get("gates") or {}).get("known") or {}
    if _gk:
        out.append("- 已知门槛: %s" % ", ".join(
            "%s need=%s have=%s" % (c, (d or {}).get("need"), (d or {}).get("have"))
            for c, d in sorted(_gk.items())))
    else:
        out.append("- 已知门槛: 归档里没有可核对的数值门槛")
    _unav = (publish.get("gates") or {}).get("unavailable") or GATES_UNAVAILABLE
    out.append("- 不可得的门槛 (归档抽不到, **不等于没有**): %s"
               % ", ".join(sorted(_unav.keys())))
    _pr = publish.get("prior") or {}
    if _pr.get("applied"):
        out.append("- **平台级先验命中 (启发式, **不是**归档规则)**: %s" % ", ".join(
            "%s have=%s prior_min=%s" % (h.get("code"), h.get("have"), h.get("prior_min"))
            for h in (_pr.get("hits") or [])))
        out.append("  → %s" % (_pr.get("why") or ""))
    else:
        out.append("- 平台级先验: 未命中")
    _blk = publish.get("blocks") or []
    if _blk:
        out.append("- **阻塞 (硬结论)**: %s" % ", ".join(
            "%s need=%s have=%s" % (b.get("code"), b.get("need"), b.get("have"))
            for b in _blk))
    out.append("- 口径: publish_verdict 回答「我这个账号在这个社区发得出去吗」; "
               "它与「这条线索能不能回」是两个问题, 可以不一致。")


# 2026-09-23 (owner: "更贴近高互动的做法是相对排名"): 阈值改成**相对口径** ——
#   每帖取**它自己的** top N (不设绝对赞数门槛), 只留一个噪声底线 (0/1 分的多半是没被看到的)。
#   这样小社区里 3 赞也能算"该帖最高赞", 大社区则自动往上取。
# 2026-09-23 实测修正: 小社区的评论入库时**赞数常常还是 0**(采集早于投票累积),
#   所以绝对门槛只能压到 1 (0 分的"最高赞"没有意义); 真正决定"高互动"的是**同一批候选里的
#   相对排名** (每帖取自己的 top N, 再按整体赞数排) + 同类帖**跨 sub** 找高分回复。
TOP_REPLY_MIN_SCORE = 2       # 相关帖池跨帖比较的下限 (同帖那条线用相对排名, 不受它限制)

# 2026-09-23 (owner): "能带转化的形态" —— 回复下面**有人追问** (can you share / DM me / link?) 的,
#   才是既高互动又可能带转化的。词面匹配 (确定性, 零模型), 命中数当排序主键。
ASK_PATTERNS = ("%share%", "%dm me%", "%send me%", "%send you%", "%link%", "%interested%",
                "%how can i%", "%where can i%", "%what tool%", "%which tool%", "%sign me up%",
                "%can you send%", "%do you have%", "%hook me up%")
TOP_REPLY_PER_THREAD = 2      # 每帖最多贡献它自己的前 2 条
TOP_REPLY_SIMILAR_POSTS = 60  # 同类帖候选 (跨 sub, 按讨论热度; 再从中按赞数取参考)
TOP_REPLY_LIMIT = 5
# 2026-09-23: 高赞 ≠ 可参考 —— "nice try nerd" 也能拿 10 赞。加两个**确定性**质量下限:
#   够长 + 够多词 (经验/解释型回复; 一句话吐槽会被滤掉), 但不过滤内容语义 (那归消费方)。
TOP_REPLY_MIN_CHARS = 40
TOP_REPLY_MIN_WORDS = 8


_EXAMPLE_URL_RE = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:redd\.it|reddit\.com|imgur\.com)\S*)", re.I)


def clean_example(body: str) -> str:
    """例子正文**去掉链接** (2026-09-24 owner 实测: 养号范例里混着 preview.redd.it 链接, 而同一份任务书的
    硬约束写着「绝对禁止任何链接」—— 自己打自己的脸, 模型还可能照抄那个链接)。

    只做两件确定性的事: 删链接 token + 归一空白。不做任何语义改写。
    """
    t = _EXAMPLE_URL_RE.sub(" ", str(body or ""))
    return re.sub(r"\s+", " ", t).strip()


def _substantive(body: str) -> bool:
    """够长够多词 = 值得当参考 (确定性判据, 不做语义判断)。"""
    t = str(body or "").strip()
    return len(t) >= TOP_REPLY_MIN_CHARS and len(t.split()) >= TOP_REPLY_MIN_WORDS
TOP_REPLY_BODY_CAP = 400


def top_replies(lead: dict, limit: int = TOP_REPLY_LIMIT,
                min_score: int = TOP_REPLY_MIN_SCORE,
                api_key: str = "", sub_id: int | None = None) -> list[dict]:
    """同类/同帖的**高互动回复** (本地 comment_store, 零外部请求)。

    owner 2026-09-23: "触达评论应该去找同类型帖子的高互动率回复进行综合参考, 不然一来用词有可能
    显得 AI, 二来说的话可能互动率低 —— 目的是学真人说话、看看怎样的回复才有高互动率"。

    取两条线 (都只给**事实**: 赞数 + 原文, 不判断好坏):
      ① **同帖**最高赞回复 —— 这条帖的读者实际为什么点赞;
      ② **相关帖池** —— 该订阅**已交付的全部线索帖**里的高赞回复 (owner 2026-09-23: "所有相关贴
         我们都已经筛选出来了…只要在这些相关线索里找高回复评论就可以适用所有 695 条相关线索")。
         为什么这条更好: 交付集本身就**已经是相关的** —— 不需要再按标题去猜"哪个帖相似"
         (那套 FTS 匹配既复杂又会跑偏, 已删除)。
    消费方 (agent/人) 决定怎么用; 任务书里明确写"学语气与结构, **不要抄内容**"。
    """
    pid = str(lead.get("post_id") or "").strip()
    sub = norm_sub(lead.get("subreddit") or "")
    title = str(lead.get("title") or "").strip()
    out: list[dict] = []
    c = None
    try:
        from vibedollar_v2.pipeline.metrics import _conn
        c = _conn()

        def _thread_tops(pids: list, source: str) -> list:
            """每帖取**它自己的** top N (相对排名) —— 小社区 3 赞可能就是最高赞。"""
            if not pids:
                return []
            ph = ",".join("?" * len(pids))
            rows = c.execute(
                "SELECT post_id, comment_id, score, body FROM comment_store "
                "WHERE post_id IN (" + ph + ") AND COALESCE(score,0) >= ? "
                "ORDER BY score DESC LIMIT 60", tuple(pids) + (int(min_score),)).fetchall()
            per: dict = {}
            maxs: dict = {}
            for r in rows:
                d = dict(r)
                p = str(d.get("post_id") or "")
                maxs[p] = max(maxs.get(p, 0), int(d.get("score") or 0))
                if len(per.setdefault(p, [])) < TOP_REPLY_PER_THREAD:
                    per[p].append(d)
            flat = [x for p in per for x in per[p]]
            flat.sort(key=lambda x: -int(x.get("score") or 0))
            return [{"source": source, "comment_id": d.get("comment_id"),
                     "score": int(d.get("score") or 0), "post_id": d.get("post_id"),
                     "thread_max": maxs.get(str(d.get("post_id") or "")),
                     "body": clean_example(str(d.get("body") or ""))[:TOP_REPLY_BODY_CAP]}
                    for d in flat]

        def _ask_counts(comment_ids: list) -> dict:
            """每个候选评论下面有多少条**追问型**子回复 (parent_id = t1_<cid>)。"""
            res: dict = {}
            ids = [str(x) for x in comment_ids if x]
            if not ids:
                return res
            ph = ",".join("?" * len(ids))
            cond = " OR ".join(["body ILIKE ?"] * len(ASK_PATTERNS))
            try:
                rows = c.execute(
                    "SELECT parent_id, COUNT(1) AS n FROM comment_store "
                    "WHERE parent_id IN (" + ph + ") AND (" + cond + ") "
                    "GROUP BY parent_id", tuple(["t1_" + i for i in ids]) + ASK_PATTERNS).fetchall()
                for r in rows:
                    d = dict(r)
                    res[str(d.get("parent_id") or "").replace("t1_", "")] = int(d.get("n") or 0)
            except Exception as e:  # noqa: BLE001
                print(f"[outreach] ask_counts 失败: {e!r}", flush=True)
            return res

        def _ask_samples(comment_ids: list, cap: int = 2) -> dict:
            """追问原文 (给消费方看"被追问成什么样")。"""
            res: dict = {}
            ids = [str(x) for x in comment_ids if x]
            if not ids:
                return res
            ph = ",".join("?" * len(ids))
            cond = " OR ".join(["body ILIKE ?"] * len(ASK_PATTERNS))
            try:
                rows = c.execute(
                    "SELECT parent_id, body FROM comment_store WHERE parent_id IN (" + ph + ") "
                    "  AND (" + cond + ") LIMIT 60",
                    tuple(["t1_" + i for i in ids]) + ASK_PATTERNS).fetchall()
                for r in rows:
                    d = dict(r)
                    k = str(d.get("parent_id") or "").replace("t1_", "")
                    lst = res.setdefault(k, [])
                    if len(lst) < cap:
                        lst.append(str(d.get("body") or "")[:160])
            except Exception:  # noqa: BLE001
                pass
            return res

        if pid:
            out += _thread_tops([pid], "same_thread")[:int(limit)]
        # ② 相关帖池 (owner 2026-09-23): 该订阅**已交付的全部线索帖**里的高赞回复。
        #   交付集本身就**已经是"相关帖"** —— 不需要再按标题猜相似 (那套 FTS 已删除)。
        if len(out) < limit and api_key:
            try:
                sid = sub_id
                if sid is None and lead.get("delivered_id"):
                    rr = c.execute("SELECT COALESCE(sub_id,0) AS s FROM delivered_log WHERE id=?",
                                   (int(lead.get("delivered_id")),)).fetchone()
                    sid = int(dict(rr).get("s") or 0) if rr else 0
                if sid:
                    # 2026-09-23 (实测: 一个订阅横跨多个 sub, 池子里可能是**别的社区**的语气 ——
                    #   参考到 r/pets 的"我家合同不允许别人进屋"显然不对题): 池内**优先同社区**,
                    #   不够时再退到订阅其它社区 (排序里 same_sub 在前, 取满即止)。
                    rows = c.execute(
                        "SELECT cs.comment_id, cs.score, cs.body, cs.post_id, "
                        "       COALESCE(cs.sub, '') AS ref_sub, "
                        "       (lower(COALESCE(cs.sub, '')) = lower(?)) AS same_sub "
                        "FROM comment_store cs JOIN delivered_log d ON d.post_id = cs.post_id "
                        "WHERE d.api_key=? AND d.sub_id=? AND COALESCE(cs.score,0) >= ? "
                        "  AND cs.post_id <> ? "
                        "ORDER BY same_sub DESC, cs.score DESC LIMIT ?",
                        (sub or "", api_key, int(sid), max(2, int(min_score)), pid or "",
                         max(40, int(limit) * 8))).fetchall()
                    for r in rows:
                        d = dict(r)
                        _b = str(d.get("body") or "")
                        if not _substantive(_b):
                            continue
                        out.append({"source": "lead_pool", "comment_id": d.get("comment_id"),
                                    "score": int(d.get("score") or 0), "post_id": d.get("post_id"),
                                    "ref_sub": str(d.get("ref_sub") or ""),
                                    "same_sub": bool(d.get("same_sub")),
                                    "body": clean_example(_b)[:TOP_REPLY_BODY_CAP]})
                        if len(out) >= int(limit):
                            break
            except Exception as e:  # noqa: BLE001
                print(f"[outreach] 相关帖池查询失败: {e!r}", flush=True)

        # 追问维度 (owner: "能带转化的形态"): 给每条候选补 ask_n / ask_samples,
        #   并把"有人追问"的排前面 (同分时) —— 消费方一眼看出哪种回复能带转化。
        if out:
            _ac = _ask_counts([x.get("comment_id") for x in out])
            _as = _ask_samples([x.get("comment_id") for x in out])
            for x in out:
                k = str(x.get("comment_id") or "")
                x["ask_n"] = int(_ac.get(k, 0))
                if _as.get(k):
                    x["ask_samples"] = _as[k]
            out.sort(key=lambda x: (-int(x.get("ask_n") or 0), -int(x.get("score") or 0)))
    except Exception as e:  # noqa: BLE001
        print(f"[outreach] top_replies 失败: {e!r}", flush=True)
    finally:
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    return out[:int(limit)]


def _refs_brief(out: list[str], refs: list[dict], lang: str = "zh") -> None:
    """把高互动参考写进任务书 (学语气/结构, 不许抄)。

    lang='en': 整段用英文 —— 2026-09-24 修「任务书语言漏进正文」(见 warmup.prompt_for 的注释)。
    """
    if not refs:
        return
    _en = str(lang or "zh") == "en"
    out.append("")
    if _en:
        out.append("[High-engagement replies (same thread / related lead pool) - study the TONE and "
                   "STRUCTURE, never copy content or reuse a product name]")
        out.append("These two shapes earn the most interaction on Reddit:")
        out.append("  (a) concrete experience/numbers: we did X and got Y - informative, checkable;")
        out.append("  (b) a capability statement with no pitch - people come and ask you "
                   "(mention it only when it truly helps, never attach a link).")
        _asked = [r for r in refs if int(r.get("ask_n") or 0) > 0]
        if _asked:
            out.append("Note: %d of the replies below got follow-up asks (can you share / DM me / "
                       "link?) - that shape converts best; study those first." % len(_asked))
        for r in refs:
            where = "same thread" if r.get("source") == "same_thread" else "lead pool"
            _ask = (" (%d ask(s)%s)" % (r.get("ask_n"),
                                        (": " + str((r.get("ask_samples") or [""])[0])[:80])
                                        if r.get("ask_samples") else "")) if int(r.get("ask_n") or 0) > 0 else ""
            out.append("- [%s · %s upvotes]%s %s" % (where, r.get("score"), _ask,
                                                     str(r.get("body") or "")[:300]))
        out.append("-> For your comment: use your own words; **no sentence above may appear verbatim**.")
        return
    out.append("【同类高互动回复参考 —— 学**语气与结构**, 绝对不要抄内容/不要用同样的产品名】")
    out.append("这两类回复在 Reddit 上最容易拿到互动:")
    out.append("  (a) 具体经历/数字: \"我们当时做了 X, 结果 Y\" —— 有信息量、可验证;")
    out.append("  (b) 一句能力/资源陈述且**不推销**: \"我自己写了个 lead finder + cold DM 工具\" "
               "—— 别人会主动来问你要 (注意: 只在真的能帮到对方时才提, 不要附链接).")
    _asked = [r for r in refs if int(r.get("ask_n") or 0) > 0]
    if _asked:
        out.append("注意: 下面**%d 条**回复底下有人追问 (\"can you share / DM me / link?\") —— "
                   "这种\"给信息、不推销\"的形态最容易带来转化, 优先学它们。" % len(_asked))
    for r in refs:
        where = "同帖" if r.get("source") == "same_thread" else "相关帖池"
        _ask = ("（%d 人追问%s）" % (r.get("ask_n"),
                                    (": " + str((r.get("ask_samples") or [""])[0])[:80])
                                    if r.get("ask_samples") else "")) if int(r.get("ask_n") or 0) > 0 else ""
        out.append("- [%s · %s赞]%s %s" % (where, r.get("score"), _ask,
                                           str(r.get("body") or "")[:300]))
    out.append("→ 你要写的这条: 用你自己的话, 挑上面哪种形态更合适就用哪种; **不要**出现上面任何一条的原文句子。")




# ── 社区头部写手的「范例富集」(owner 2026-09-23) ─────────────────────────────────────
# owner: "方法不是给每个人找一个代表案例, 而是要**集中学习几个特别好的, 案例富集, 进行模仿学习**"
#        (随后澄清: "我说的集中几个特别好的还是用户 —— 即我们自己算出来的头部评论者")。
# 所以这里分三步, 全部确定性 (零模型):
#   ① 选**人**: 该 sub 内条数 >= min_n 且均赞 >= min_avg 的作者, 按均赞排, 取前 picks 个 —— **集中**;
#   ② 富集**案例**: 每人取该 sub 里够长够多词的前 N 条高赞评论 —— **不是每人一条代表作**;
#   ③ 提**风格统计**: 长度/句数/含数字/第一人称/结尾问句/高频开头词 —— 让"模仿"有可核对的抓手。
STYLE_PICK_N = 4               # 集中学几个人 (owner: "几个特别好的")
STYLE_PICK_MIN_N = 6           # 候选人至少 6 条评论 (一条爆款不算"写得好")
STYLE_PICK_MIN_MEDIAN = 2.0    # 2026-09-23 (owner): 选人看**平均值**, 而且要**剔偶发爆款** ——
                               #   用**中位赞**当主键 (一条 187 赞拉不动中位数), 均赞只作展示。
STYLE_ONE_HIT_SHARE = 0.5      # 单条占他总赞 >= 50% = 偶发爆款 (一条撑起全部) → 剔除
STYLE_MIN_SCORED = 3           # 有赞的评论至少 3 条 (只有 1-2 条有赞的不算"稳定写得好")
STYLE_PICK_MIN_PICKS = 2       # 目标社区至少选出 2 个人; 不够就换**同类 sub**, **不降标准**
STYLE_FALLBACK_MAX_SUBS = 4    # 最多看几个同类 sub
STYLE_PICK_MIN_AVG = 2.5       # [保留给旧调用方/展示] 均赞参考线
STYLE_EXAMPLES_PER_AUTHOR = 8  # 每人几条案例 (富集)
STYLE_EXAMPLES_TOTAL = 24      # 总共几条 (工具口径)
STYLE_PROMPT_EXAMPLES = 14     # 写进任务书的条数 (token 预算)
STYLE_BODY_CAP = 220

# ── 语料缓存 (2026-09-24 owner: "触达建议需要每次额外生成吗? 每次拉取都很慢?") ─────
# 事实: style_corpus 是**确定性**的 (同 sub + 同参数 → 同结果), 但原来**每次调用都重算**:
#   实测单次 7.5–12 s, 其中 8–12 s 是"跨 sub 分布"那条 SQL (author 无索引 → 8.3 GB
#   全表扫; 见 scripts/pg_add_comment_lookup_indexes.py), 且**与线索无关**。
# 写稿是一次会话里逐条取任务书 (每条线索一次建议) —— 同一天同一 sub 会被问很多次,
# 每次都重算同一份语料。所以加**进程内 TTL 缓存**:
#   · 命中就复用 (mcp-server 是长驻进程 → 跨请求有效);
#   · 如实标注 `cached` / `age_sec` / `computed_at` —— 复用**不隐藏** (可核对是否新鲜);
#   · 只缓存**成功**结果 (含"确实选不出人"), **错误不缓存** (瞬时故障不粘住);
#   · TTL 10 分钟: 语料学的是"声音"(写稿风格), 不是"事实" —— 少几分钟不影响正确性,
#     但足够覆盖一次连续写稿; 要最新值传 `fresh=True`。
STYLE_CACHE_TTL = 600          # 秒
STYLE_CACHE_MAX = 96           # 条目上限 (每个 sub 的 picks+examples 只有几十 KB)
_STYLE_CACHE: "collections.OrderedDict[tuple, tuple]" = collections.OrderedDict()
_STYLE_CACHE_LOCK = threading.Lock()
_STYLE_CACHE_STATS = {"hit": 0, "miss": 0, "evict": 0}


def _style_cache_key(sub, picks, min_n, min_median, per_author, total, fallback_subs) -> tuple:
    """缓存键 = **全部影响结果**的入参 (含 fallback 顺序 —— 选人顺序会改变 picks)。"""
    try:
        return (norm_sub(sub or "").lower(), int(picks), int(min_n), float(min_median),
                int(per_author), int(total),
                tuple(norm_sub(x or "").lower() for x in (fallback_subs or [])))
    except Exception:  # noqa: BLE001 — 入参不规整就不缓存, 绝不能因缓存报错
        return ()


def _style_cache_get(key: tuple):
    """命中返回 (value, age_sec); 未命中/过期返回 None (过期即摘除)。"""
    if not key:
        return None
    now = time.time()
    with _STYLE_CACHE_LOCK:
        ent = _STYLE_CACHE.get(key)
        if not ent:
            return None
        ts, val = ent
        if (now - ts) > STYLE_CACHE_TTL:
            _STYLE_CACHE.pop(key, None)
            _STYLE_CACHE_STATS["evict"] += 1
            return None
        _STYLE_CACHE.move_to_end(key)
        _STYLE_CACHE_STATS["hit"] += 1
        return val, (now - ts)


def _style_cache_put(key: tuple, val: dict) -> None:
    if not key or not isinstance(val, dict) or val.get("error"):
        return
    with _STYLE_CACHE_LOCK:
        _STYLE_CACHE[key] = (time.time(), val)
        _STYLE_CACHE.move_to_end(key)
        while len(_STYLE_CACHE) > STYLE_CACHE_MAX:
            _STYLE_CACHE.popitem(last=False)
            _STYLE_CACHE_STATS["evict"] += 1


def style_cache_stats() -> dict:
    """缓存观测 (命中/未命中/淘汰/条目数) —— 供巡检与排障。"""
    with _STYLE_CACHE_LOCK:
        return {"ttl_sec": STYLE_CACHE_TTL, "max": STYLE_CACHE_MAX,
                "entries": len(_STYLE_CACHE), **_STYLE_CACHE_STATS}


def clear_style_cache() -> None:
    """清空缓存 (测试 / 需要立刻看最新语料时)。"""
    with _STYLE_CACHE_LOCK:
        _STYLE_CACHE.clear()


def _style_patterns(examples: list) -> dict:
    """确定性风格统计 (零模型) —— 让"模仿"有可核对的抓手。"""
    bodies = [str(e.get("body") or "").strip() for e in (examples or []) if str(e.get("body") or "").strip()]
    n = len(bodies)
    if not n:
        return {}
    openers: collections.Counter = collections.Counter()
    for t in bodies:
        w = re.findall(r"[A-Za-z']+", t.lower())
        if w:
            openers[w[0]] += 1
    return {
        "n": n,
        "avg_chars": int(sum(len(t) for t in bodies) / n),
        "avg_sentences": round(sum(len([x for x in re.split(r"[.!?]+", t) if x.strip()])
                                   for t in bodies) / n, 1),
        "with_number_pct": round(100 * sum(1 for t in bodies if re.search(r"\d", t)) / n),
        "first_person_pct": round(100 * sum(1 for t in bodies if re.match(r"^\s*(i|we)\b", t, re.I)) / n),
        "endswith_question_pct": round(100 * sum(1 for t in bodies if t.endswith("?")) / n),
        "top_openers": [w for w, _ in openers.most_common(5)],
    }




# ── 作者画像: "这个人在哪些 sub 活跃" (2026-09-23 owner: "这 4 人在哪些 sub 活跃") ──────────
# 两条线各说一半, 缺一不可:
#   ① **我们库里** (零请求): 他只在我们采集过的社区里可见 —— 视野窄, 但赞数/原文是我们自己的快照;
#   ② **公开档案** (1 个请求/人): 他**真实的活跃面** —— 实测 r/Accounting 那位 Helpful_Dev,
#      我们库里只有 3 个 sub, 档案里最近 100 条却是 Warhammer/3D 打印为主 (r/Accounting 只占 11%)。
# 结论口径 (确定性): 目标 sub 占他最近活跃的比例 >= 30% = **常驻**; 10-30% = **兼有**; < 10% = **路过**。
COMMENTER_RESIDENT_SHARE = 30
COMMENTER_ARCHIVE_LIMIT = 100


def commenter_profile(author: str, focus_sub: str = "",
                      limit: int = COMMENTER_ARCHIVE_LIMIT) -> dict:
    """某个作者**在哪些社区活跃** + 他在我们库里的战绩 (owner 提问的直接答案)。

    focus_sub: 传了就额外算"这个 sub 占他最近活跃的比例"并给 **常驻/兼有/路过** 的确定性判定 ——
    这是"该不该把这个人当这个社区的语气样板"的关键: 路过型高手写得再好, 也**不代表这个社区**。
    """
    a = str(author or "").strip().lstrip("u/").strip()
    if not a:
        return {"error": "author 不能为空"}
    fs = norm_sub(focus_sub or "")
    lim = min(max(10, int(limit or COMMENTER_ARCHIVE_LIMIT)), 300)
    our_subs: list = []
    our_top: list = []
    our_n = 0
    try:
        from vibedollar_v2.pipeline.metrics import _conn
        c = _conn()
        try:
            for r in c.execute(
                    "SELECT sub, COUNT(*) AS n, SUM(COALESCE(score,0)) AS s, MAX(COALESCE(score,0)) AS mx "
                    "FROM comment_store WHERE author=? GROUP BY sub ORDER BY s DESC LIMIT 12",
                    (a,)).fetchall():
                d = dict(r)
                our_subs.append({"sub": d.get("sub"), "n": int(d.get("n") or 0),
                                 "score_sum": int(d.get("s") or 0), "score_max": int(d.get("mx") or 0)})
                our_n += int(d.get("n") or 0)
            for r in c.execute(
                    "SELECT comment_id, post_id, sub, score, body FROM comment_store WHERE author=? "
                    "ORDER BY score DESC LIMIT 5", (a,)).fetchall():
                d = dict(r)
                our_top.append({"sub": d.get("sub"), "score": int(d.get("score") or 0),
                                "comment_id": d.get("comment_id"), "post_id": d.get("post_id"),
                                "body": str(d.get("body") or "")[:STYLE_BODY_CAP]})
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        print(f"[advice] 作者画像(本地)失败: {e!r}", flush=True)
    # 档案: 最近活跃面
    arch_subs: list = []
    fetched = 0
    arch_err = ""
    arch_ok = False
    try:
        from vibedollar_v2.pipeline import outreach_monitor as _om
        from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
        url = "%s/comments/search?author=%s&limit=%d" % (_asp.ENDPOINT, a, lim)
        # 2026-09-23 (实测踩到): 档案请求**失败**与"这个人没有近期评论"在旧写法里长得一模一样
        #   (都变成 fetched=0) —— 实测 Pristine_Shirt_3244 第一次返回 0、重试就 100 条。这类
        #   静默失效正是 §1.1 的老毛病: 失败要**重试 + 显式报错**, 绝不能冒充"他没活动"。
        data = None
        for _try in range(2):
            data = _om._get(url, timeout=30)
            if data:
                break
        if not data:
            arch_err = ("档案请求失败 (可能限流/超时) —— **这次没取到**, 不要把它当成「这个人没有活动」; "
                        "重试即可")
            fetched = None
            rows = []
        else:
            arch_ok = True
            rows = data.get("data") or []
            fetched = len(rows)
        cnt: dict = {}
        for r in rows:
            sub = str(r.get("subreddit") or "")
            if not sub:
                continue
            e = cnt.setdefault(sub, {"sub": sub, "n": 0, "score_sum": 0})
            e["n"] += 1
            e["score_sum"] += int(r.get("score") or 0)
        arch_subs = sorted(cnt.values(), key=lambda x: (-x["n"], -x["score_sum"]))
    except Exception as e:  # noqa: BLE001
        arch_err = "%s: %s" % (type(e).__name__, str(e)[:100])
    focus_n = next((x["n"] for x in arch_subs if str(x["sub"]).lower() == fs.lower()), 0) if fs else 0
    # fetched=None 表示"没取到" —— 这时**不给判定** (否则会把限流误判成"路过")
    share = (round(100.0 * focus_n / fetched) if (fs and fetched) else None)
    verdict = ""
    if share is not None:
        verdict = ("resident" if share >= COMMENTER_RESIDENT_SHARE
                   else ("mixed" if share >= 10 else "passer_by"))
    return {
        "author": a, "focus_sub": fs or None,
        "our_corpus": {"total": our_n, "subs": our_subs, "top_comments": our_top},
        "archive": {"ok": arch_ok, "fetched": fetched, "subs": arch_subs, "err": arch_err or None,
                    "note": ("档案 = 他**最近**的公开评论 (最多取 %d 条; 分数是索引时的快照)。"
                             "这一面才是他真实的活跃面 —— 我们库里只看得见我们采集过的社区。" % lim)},
        "focus_sub_share_pct": share,
        "verdict": verdict,
        "verdict_zh": {"resident": "常驻 (目标社区占他最近活跃 >= %d%%)" % COMMENTER_RESIDENT_SHARE,
                       "mixed": "兼有 (10-30%)", "passer_by": "路过 (< 10%)"}.get(verdict, ""),
        "why": ("学语气要挑**目标社区里的常驻**写手 —— 路过型高手写得再好, 也不代表这个社区的说法; "
                "反过来, 要看他最活跃的社区是哪几个, 就知道他的写作风格是在哪种语境里练出来的。"),
    }


def same_domain_subs(api_key: str, exclude_sub: str = "",
                     limit: int = STYLE_FALLBACK_MAX_SUBS) -> list:
    """**同类 sub** = 同一个订阅清单里的其它社区 (同一个产品域, 天然同类)。

    owner 2026-09-23: "如果一个 sub 没有平均值以上的也不用强行降低标准找, 因为总有同类型 sub 有合适案例"
    —— 这就是那份"同类型"名单的来源: 该订阅自己的 sub 清单 (`product_sub_list`), 而不是我们猜。
    """
    key = str(api_key or "").strip()
    if not key:
        return []
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    out: list = []
    try:
        for r in c.execute(
                "SELECT l.sub FROM product_sub_list l JOIN product_subs p ON p.id = l.sub_id "
                "WHERE p.api_key=? AND lower(l.sub) <> lower(?) ORDER BY l.added_at DESC LIMIT ?",
                (key, norm_sub(exclude_sub or ""), int(limit))).fetchall():
            v = str(tuple(r)[0] or "").strip()
            if v:
                out.append(v)
    except Exception as e:  # noqa: BLE001
        print(f"[advice] 同类 sub 查询失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    # 同样按**评论语料量**重排 (2026-09-23): 兜底只看前几个, 语料多的才可能选出达人。
    if out:
        try:
            from vibedollar_v2.pipeline import warmup as _w
            out = _w._corpus_size_order(out, limit)
        except Exception:  # noqa: BLE001
            pass
    return out


def _robust_authors(c, sub: str, min_n: int, min_median: float, limit: int,
                    exclude: set | None = None) -> tuple:
    """该 sub 的**稳健**头部作者: 看**中位赞** (一条爆款拉不动它) + 剔**偶发爆款**。

    owner 2026-09-23: "选的标准是看平均值并且要剔除「偶发爆款」" —— 中位数就是抗爆款的"平均值";
    再把"单条占他总赞 >= 一半"或"有赞的评论 < 3 条"的人剔掉 (那是一个爆款撑起来的一次性选手)。
    返回 (picks, dropped)。
    """
    rows = c.execute(
        "SELECT author, COUNT(*) AS n, "
        "  COUNT(*) FILTER (WHERE COALESCE(score,0) > 0) AS n_scored, "
        "  SUM(COALESCE(score,0)) AS s, MAX(COALESCE(score,0)) AS mx, "
        "  ROUND(AVG(COALESCE(score,0)), 2) AS av, "
        "  percentile_cont(0.5) WITHIN GROUP (ORDER BY COALESCE(score,0)) AS med, "
        "  ROUND((SUM(COALESCE(score,0)) - MAX(COALESCE(score,0)))::numeric "
        "        / GREATEST(COUNT(*) - 1, 1), 2) AS trim "
        "FROM comment_store WHERE lower(sub)=lower(?) AND author <> '' AND author <> '[deleted]' "
        "GROUP BY author HAVING COUNT(*) >= ? "
        "  AND percentile_cont(0.5) WITHIN GROUP (ORDER BY COALESCE(score,0)) >= ? "
        "ORDER BY med DESC, trim DESC, n DESC LIMIT ?",
        (sub, int(min_n), float(min_median), int(limit))).fetchall()
    keep: list = []
    dropped: list = []
    for r in rows:
        d = dict(r)
        au = str(d.get("author") or "")
        if _BOT_AUTHOR_RE.search(au) or (exclude and au in exclude):
            continue
        mx = int(d.get("mx") or 0)
        sm = int(d.get("s") or 0)
        share = (mx / float(sm)) if sm > 0 else 0.0
        rec = {"author": au, "from_sub": sub, "n": int(d.get("n") or 0),
               "n_scored": int(d.get("n_scored") or 0), "score_sum": sm, "score_max": mx,
               "score_avg": float(d.get("av") or 0), "score_median": float(d.get("med") or 0),
               "score_trimmed_avg": float(d.get("trim") or 0), "top_share": round(share, 2)}
        if share >= STYLE_ONE_HIT_SHARE or rec["n_scored"] < STYLE_MIN_SCORED:
            rec["excluded"] = ("one_hit" if share >= STYLE_ONE_HIT_SHARE else "too_few_scored")
            dropped.append(rec)
            continue
        keep.append(rec)
    return keep, dropped


def _style_corpus_compute(sub: str, picks: int = STYLE_PICK_N, min_n: int = STYLE_PICK_MIN_N,
                         min_median: float = STYLE_PICK_MIN_MEDIAN,
                         per_author: int = STYLE_EXAMPLES_PER_AUTHOR,
                         total: int = STYLE_EXAMPLES_TOTAL,
                         fallback_subs: list | None = None) -> dict:
    """**范例富集** —— **每个 sub 各自选人** + 每人多条案例, 给写稿的 LLM 当模仿语料。

    owner 2026-09-23 定的口径 (三轮迭代后的定论):
      ① **每个 sub 各自选人** (不跨社区混着排);
      ② 选人**看平均值, 且剔「偶发爆款」** —— 用中位赞当主键 + "单条占总赞 >= 一半"直接剔除;
      ③ 目标 sub 选不出人时**不降标准**, 改用**同类 sub** (触达 = 同一订阅的其它社区;
         养号 = 同类目养号社区) —— "总有同类型 sub 有合适案例"。
    这样任何订阅的触达/养号都能拿到**充足的余料**, 而不需要把门槛调低。
    """
    s = norm_sub(sub or "")
    if not s:
        return {"error": "sub 不能为空"}
    pk = min(max(1, int(picks or STYLE_PICK_N)), 10)
    mn = max(1, int(min_n or STYLE_PICK_MIN_N))
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    picks_out: list[dict] = []
    examples: list[dict] = []
    dropped: list = []
    fallback_used: list = []
    try:
        # ① 目标 sub: 标准不降
        keep, drop = _robust_authors(c, s, mn, float(min_median or 0), pk * 4)
        dropped += drop
        picks_out = keep[:pk]
        # ② 不够就换同类 sub (仍然不降标准)
        if len(picks_out) < STYLE_PICK_MIN_PICKS:
            for fb in (fallback_subs or []):
                if len(picks_out) >= pk:
                    break
                fbs = norm_sub(fb or "")
                if not fbs or fbs.lower() == s.lower():
                    continue
                k2, d2 = _robust_authors(c, fbs, mn, float(min_median or 0), pk * 4,
                                         exclude={a["author"] for a in picks_out})
                dropped += d2
                if not k2:
                    continue
                take = k2[:max(1, pk - len(picks_out))]
                picks_out += take
                fallback_used.append({"sub": fbs, "picks": len(take)})
        names = [(a["author"], a["from_sub"]) for a in picks_out]
        if names:
            phd = ",".join("?" * len(names))
            dist: dict = {}
            for r in c.execute(
                    "SELECT author, sub, COUNT(*) AS n, SUM(COALESCE(score,0)) AS s "
                    "FROM comment_store WHERE author IN (" + phd + ") "
                    "GROUP BY author, sub ORDER BY author, s DESC",
                    tuple(n for n, _ in names)).fetchall():
                d = dict(r)
                dist.setdefault(str(d.get("author")), []).append(
                    {"sub": d.get("sub"), "n": int(d.get("n") or 0), "score_sum": int(d.get("s") or 0)})
            for a in picks_out:
                a["subs_in_our_corpus"] = (dist.get(a["author"]) or [])[:6]
            # 案例: **从他被选中的那个 sub 里取** (跨社区时标注 from_sub, 不混为一谈)
            per: dict = {}
            for au, fsub in names:
                rows = c.execute(
                    "SELECT comment_id, post_id, score, body FROM comment_store "
                    "WHERE lower(sub)=lower(?) AND author=? ORDER BY score DESC LIMIT 40",
                    (fsub, au)).fetchall()
                for r in rows:
                    d = dict(r)
                    body = str(d.get("body") or "")
                    if not _substantive(body):
                        continue
                    if len(per.get(au, [])) >= max(1, int(per_author or STYLE_EXAMPLES_PER_AUTHOR)):
                        break
                    _clean = clean_example(body)
                    if len(_clean) < 40:
                        continue      # 只剩链接/太短的例子不算范例 (免得教模型带链接)
                    per.setdefault(au, []).append({
                        "author": au, "from_sub": fsub, "score": int(d.get("score") or 0),
                        "comment_id": d.get("comment_id"), "post_id": d.get("post_id"),
                        "body": _clean[:STYLE_BODY_CAP]})
            for au, _f in names:                       # 按"人"轮转, 避免第一个人的案例塞满
                for ex in per.get(au, []):
                    if len(examples) >= max(1, int(total or STYLE_EXAMPLES_TOTAL)):
                        break
                    examples.append(ex)
    except Exception as e:  # noqa: BLE001
        return {"error": "范例富集失败: %s" % str(e)[:120], "sub": s}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not picks_out:
        note = ("这个社区 (以及给的同类社区) **都没有达到口径的写手** —— 按 owner 的口径**不硬凑**: "
                "换一个同类社区, 或等语料长起来。")
    else:
        note = ("这是**模仿学习的语料**: 每个 sub 各自选人 (中位赞排序, 剔偶发爆款), 集中几个写得最好的人"
                " + 他们的多条案例。只学**语气与结构**, 不许抄句子/抄内容。"
                + ("⚠️ 本社区达标的人不足 %d 个, 案例来自**同类社区**: %s (已逐条标 from_sub)。"
                   % (STYLE_PICK_MIN_PICKS, "、".join("r/" + x["sub"] for x in fallback_used))
                   if fallback_used else ""))
    return {"sub": s, "picks": picks_out, "examples": examples,
            "patterns": _style_patterns(examples),
            "target_sub_picks": sum(1 for a in picks_out if a["from_sub"].lower() == s.lower()),
            "fallback_used": fallback_used,
            "excluded_one_hit": sum(1 for x in dropped if x.get("excluded") == "one_hit"),
            "excluded_thin": sum(1 for x in dropped if x.get("excluded") == "too_few_scored"),
            # 剔了谁也要能核对 (否则"剔爆款"是个黑箱) —— 按中位赞给出前几个被剔的人
            "excluded_sample": sorted(
                [{"author": x.get("author"), "from_sub": x.get("from_sub"),
                  "excluded": x.get("excluded"), "score_median": x.get("score_median"),
                  "score_max": x.get("score_max"), "score_sum": x.get("score_sum"),
                  "top_share": x.get("top_share")} for x in dropped],
                key=lambda y: (-(y.get("score_median") or 0), -(y.get("score_max") or 0)))[:5],
            "method": ("**每个 sub 各自选人**: 条数 >= %d, 中位赞 >= %s, 且剔掉"
                       "「单条占总赞 >= %d%%」与「有赞评论 < %d 条」的偶发爆款/薄记录; "
                       "按中位赞排 (均赞只作展示)。目标社区不足 %d 人时**不降标准**, 改用同类社区。"
                       "案例 = 每人 <= %d 条够长够多词的高赞评论, 轮转 <= %d 条。"
                       % (mn, min_median, int(STYLE_ONE_HIT_SHARE * 100), STYLE_MIN_SCORED,
                          STYLE_PICK_MIN_PICKS, per_author, total)),
            "note": note}


def style_corpus(sub: str, picks: int = STYLE_PICK_N, min_n: int = STYLE_PICK_MIN_N,
                 min_median: float = STYLE_PICK_MIN_MEDIAN,
                 per_author: int = STYLE_EXAMPLES_PER_AUTHOR,
                 total: int = STYLE_EXAMPLES_TOTAL,
                 fallback_subs: list | None = None, fresh: bool = False) -> dict:
    """**范例富集** (带进程内 TTL 缓存; 计算口径见 `_style_corpus_compute`)。

    2026-09-24: 结果对**入参确定** (同 sub + 同参数 → 同结果), 而调用侧是"逐条线索取任务书"
    —— 同一 sub 一次写稿会话里会被问很多次, 原来每次都重算 (实测 7.5–12 s/次, 且与线索无关)。
    这里按入参缓存 STYLE_CACHE_TTL 秒; `fresh=True` 绕过缓存取最新。
    复用**如实标注**: 回执带 `cached` / `age_sec` / `computed_at`。
    """
    key = _style_cache_key(sub, picks, min_n, min_median, per_author, total, fallback_subs)
    if not fresh:
        hit = _style_cache_get(key)
        if hit is not None:
            val, age = hit
            out = copy.deepcopy(val)
            out["cached"] = True
            out["age_sec"] = round(float(age), 1)
            return out
        if key:
            with _STYLE_CACHE_LOCK:
                _STYLE_CACHE_STATS["miss"] += 1
    out = _style_corpus_compute(sub, picks=picks, min_n=min_n, min_median=min_median,
                                per_author=per_author, total=total, fallback_subs=fallback_subs)
    if isinstance(out, dict):
        out = dict(out)
        out["cached"] = False
        out["age_sec"] = 0
        out["computed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _style_cache_put(key, out)
    return out

def style_brief(out: list[str], corpus: dict | None, cap: int = STYLE_PROMPT_EXAMPLES,
                lang: str = "zh") -> None:
    """把"头部写手的范例富集"写进任务书 (与 _refs_brief 并列: 那个讲**内容**, 这个讲**声音**)。

    lang='en': 段落文字用英文 (范例本身已是英文) —— 避免任务书语言漏进正文 (2026-09-24)。
    """
    if not corpus or corpus.get("error"):
        return
    pk = corpus.get("picks") or []
    ex_all = list(corpus.get("examples") or [])
    if not ex_all or not pk:
        return
    cap_n = max(1, int(cap or STYLE_PROMPT_EXAMPLES))
    by_author: dict = {}
    for e in ex_all:
        by_author.setdefault(str(e.get("author")), []).append(e)
    # **轮转取满 cap** (2026-09-23 实测): 旧写法按作者顺序 append, 前两位达人就能把 14 条配额吃光
    #   → 最后一位在任务书里**根本不出现** (lead 4301 的第 4 位就是这样被截掉的)。改成一人一条轮着来,
    #   保证每位被选中的达人都至少有案例进任务书。
    ex: list = []
    idx = 0
    while len(ex) < cap_n:
        added = False
        for a in pk:
            rows = by_author.get(str(a.get("author"))) or []
            if idx < len(rows):
                ex.append(rows[idx])
                added = True
                if len(ex) >= cap_n:
                    break
        if not added:
            break
        idx += 1
    _en = str(lang or "zh") == "en"
    out.append("")
    _n_sub = sum(1 for a in pk
                 if str(a.get("from_sub") or "").lower() == str(corpus.get("sub") or "").lower())
    if _en:
        out.append("[How the BEST writers in this community talk - study structure and tone, "
                   "never copy sentences]")
        out.append("Picked the steadiest %d authors on r/%s (ranked by MEDIAN upvotes, one-hit "
                   "wonders removed%s); below are their **real comments** (%d):"
                   % (len(pk), corpus.get("sub"),
                      ("; %d from sibling communities" % (len(pk) - _n_sub)) if _n_sub < len(pk) else "",
                      len(ex)))
    else:
        out.append("【这个社区里**写得最好的人**是怎么说话的 —— 学结构与语气, 绝对不要抄句子】")
        out.append("选出来的是 r/%s 上写得最稳的 %d 位作者 (按**中位赞**排, 已剔掉「偶发爆款」%s), "
                   "下面是他们的**真实评论** (%d 条):"
                   % (corpus.get("sub"), len(pk),
                      ("; 其中 %d 位来自同类社区" % (len(pk) - _n_sub)) if _n_sub < len(pk) else "",
                      len(ex)))
    for a in pk:
        au = str(a.get("author"))
        rows = by_author.get(au)
        if not rows:
            continue
        _from = str(a.get("from_sub") or "")
        _sib = bool(_from and _from.lower() != str(corpus.get("sub") or "").lower())
        if _en:
            _tag = (" [from sibling sub r/%s]" % _from) if _sib else ""
            out.append("- u/%s (median %s · avg %s · %s comments)%s:" %
                       (au, a.get("score_median"), a.get("score_avg"), a.get("n"), _tag))
        else:
            _tag = (" [来自同类社区 r/%s]" % _from) if _sib else ""
            out.append("- u/%s (中位赞 %s · 均赞 %s · 共 %s 条)%s:" %
                       (au, a.get("score_median"), a.get("score_avg"), a.get("n"), _tag))
        for e in rows:
            out.append(("    [%s upvotes] %s" if _en else "    [%s赞] %s")
                       % (e.get("score"), str(e.get("body") or "")[:STYLE_BODY_CAP]))
    p = corpus.get("patterns") or {}
    if p:
        if _en:
            out.append("Style stats (deterministic, for calibration): avg %s sentences / %s chars; "
                       "%s%% contain a number; %s%% start with I/we; %s%% end with a question; "
                       "top openers: %s"
                       % (p.get("avg_sentences"), p.get("avg_chars"), p.get("with_number_pct"),
                          p.get("first_person_pct"), p.get("endswith_question_pct"),
                          ", ".join(p.get("top_openers") or [])))
        else:
            out.append("风格统计 (确定性, 供你对照): 平均 %s 句 / %s 字; 含具体数字的占 %s%%; "
                       "以 I/we 开头的占 %s%%; 以问句结尾的占 %s%%; 高频开头词: %s"
                       % (p.get("avg_sentences"), p.get("avg_chars"), p.get("with_number_pct"),
                          p.get("first_person_pct"), p.get("endswith_question_pct"),
                          "、".join(p.get("top_openers") or [])))
    if _en:
        out.append("-> Imitate how they TALK (concrete, informative, like an old regular) but the "
                   "content must be **your own**; no sentence above may appear verbatim.")
    else:
        out.append("→ 模仿他们的**说话方式** (具体、有信息量、像这个社区的老用户), 但内容必须是**你自己的**; "
                   "上面任何一句都不要原样出现。")


def _add_intent_brief(out: list, intent: dict | None) -> None:
    """任务书里的「这条线索要什么」段 (2026-09-24 owner: 草稿驴唇不对马嘴)。

    为什么必须有这一段: 任务书原来只有"能不能回"(verdict/规则/硬约束), **没有"对方是谁"** ——
    于是模型对一条"作者在招测试者"的帖子写出了"你第一次试的时候哪里不清楚" (把 maker 当 user)。
    这一段把**他是谁 / 他要什么 / 该写什么 / 别写什么**摊开, 并把判据 (命中的词) 一并给出,
    让 agent 能核对, 也能在判错时一眼看出来。
    """
    if not intent or not intent.get("code"):
        return
    out.append("")
    out.append("【这条线索要什么 (意图: %s)】" % intent.get("zh"))
    _hits = intent.get("hits") or []
    if _hits:
        out.append("- 判据 (命中): %s" % ", ".join(str(h) for h in _hits))
    out.append("- 他想要: %s" % intent.get("wants"))
    for _d in (intent.get("do") or []):
        out.append("- ✅ 该这么写: %s" % _d)
    for _d in (intent.get("dont") or []):
        out.append("- ⛔ 别这么写: %s" % _d)


def _add_poster_brief(out: list, poster: dict | None) -> None:
    """任务书里的「他发这条想要什么」段 (§3.40, 2026-09-24 owner 逐行校准)。

    为什么单独成段: 「这条线索要什么」讲的是**他是谁** (做产品的人 / 求助的人),
    这一段讲的是**帖子类型 → 他此刻想要什么 → 该做什么动作** —— 两条被删的草稿就是错在这里:
    发布帖下质疑产品设计、把次要分类当重点。四种动作 (给答案/给经历/给肯定/给情绪) 都可以,
    唯独不该是"考问作者"。
    """
    if not poster or not poster.get("code"):
        return
    out.append("")
    out.append("【他发这条想要什么 (帖子类型: %s)】" % poster.get("zh"))
    _h = poster.get("hits") or []
    if _h:
        out.append("- 判据 (命中): %s" % ", ".join(str(x) for x in _h))
    out.append("- 他想要: %s" % poster.get("wants"))
    for _d in (poster.get("do") or []):
        out.append("- ✅ 该做的动作: %s" % _d)
    for _d in (poster.get("dont") or []):
        out.append("- ⛔ 别做的动作: %s" % _d)
    out.append("- 纪律: **陈述句为主**; 一条回复最多一个问号, 且只在真的需要他回答时才问")
    out.append("- 具体度: 至少给一个**可核对的东西** (数字 / 因果 / 你自己的经验 / 帖子里的细节)"
               " —— 正确但空的话没人接 (高赞回复都具体)")
    out.append("- 真实反例 (发出去就被版主删了, 别重复): "
               "「Local-only is the right call. How are you handling multi-device users who still "
               "want sync?」/「Curious how the two age tiers differ — what changed most for the "
               "13-17 group?」")


def draft_prompt(lead: dict, l1: dict | None, verdict: str,
                 reasons: list | None = None, rules: dict | None = None,
                 publish: dict | None = None, refs: list | None = None,
                 style: dict | None = None, intent: dict | None = None,
                 poster: dict | None = None) -> str:
    """给 agent 的写作任务书 (纯文本)。含: 线索上下文 + **这条线索要什么(意图)** + 该社区规则要点
    + 8 条硬约束 + 范例 (本意图专属 + 通用 12 句)。

    `rules` (来自 `rules_view`): 决策 #4 —— 只放**命中项 + 原文片段(≤300 字)+ 规则页链接**,
    并**标注"归档快照"**(r/SaaS 归档 7 条 vs 当前 11 条); 不放整篇规则(均值 433 字会挤掉 few-shot)。
    没有规则归档时**明说"未知"**, 绝不写成"没有限制"(决策 #5)。
    """
    form = draft_form_for(lead)
    out: list[str] = []
    out.append("【任务】为下面这条 Reddit 线索写一条**价值优先**的英文回复"
               f"(形态: {'评论下回复评论' if form == 'comment' else '帖下评论'})。")
    out.append("")
    out.append("【线索】")
    out.append("- sub: r/%s" % (norm_sub(lead.get("subreddit") or "") or "?"))
    out.append("- 标题: %s" % (str(lead.get("title") or "")[:300] or "-"))
    _body = str(lead.get("body") or "").strip()
    if _body:
        out.append("- 正文/评论摘录: %s" % _body[:DRAFT_BODY_EXCERPT])
    out.append("- 关键词信号: %s" % (lead.get("kw") or "-"))
    out.append("- 我们的结论: %s" % verdict)
    if reasons:
        out.append("- 判定理由(code): %s" % ", ".join(
            str(r.get("code")) for r in reasons if isinstance(r, dict)))
    if l1 and l1.get("known"):
        try:
            _rate = round(float(l1.get("comment_removal_rate") or 0) * 100)
        except Exception:  # noqa: BLE001
            _rate = "-"
        out.append("- 该社区: 评论移除率 %s%% / 发帖 flair %s / 评论门槛 %s" % (
            _rate,
            "需选择" if l1.get("link_flair_enabled") else "无要求",
            "限制评论" if l1.get("restrict_commenting") else "无限制"))
    _add_intent_brief(out, intent)
    _add_poster_brief(out, poster)
    if rules:
        out.append("")
        _add_rules_brief(out, rules, l1)
    # G3 (2026-09-19): 「该不该发 / 发在哪」—— 原先任务书只教"怎么写", 不回答
    #   "该不该在这个社区发". 结论来自 publish_verdict (账号 x 门槛 x 平台级先验)。
    out.append("")
    _add_publish_brief(out, publish, norm_sub(lead.get("subreddit") or ""))
    out.append("")
    out.append("【硬约束 (写完请自检; 也可把成稿放进 draft 参数让服务端复核)】")
    for _i, _r in enumerate(DRAFT_RULES, 1):
        out.append("%d. %s" % (_i, _r))
    out.append("")
    # 2026-09-23 (owner): 高互动参考放在"硬约束"之后、"范例"之前 —— 先看真人怎么说话,
    #   再看我们自己的合规范例。
    _refs_brief(out, list(refs or []))
    # 2026-09-23 (owner: "集中学习几个特别好的, 案例富集, 进行模仿学习"): 除了"同类高互动回复",
    #   再给一段**该社区头部写手的范例富集** —— 前者讲"这条线索该说什么", 后者讲"这个社区的人
    #   怎么说话" (集中几个写得最好的人 + 每人多条真实评论)。
    style_brief(out, style)
    out.append("【范例 —— 全部通过自检; **不要照抄**, 按上面这条线索改写】")
    out.append("(下面的 `# 帖下评论` / `- ` 只是**分节标记**,"
               " 草稿里**不要**写这些符号)")
    _pex = poster_examples(poster)
    if _pex:
        out.append("# 这个帖子想要的形状 (%s) —— **最优先学这个**"
                   % ((poster or {}).get("zh") or ""))
        for _d in _pex:
            out.append("- %s" % _d["text"])
    _iex = intent_examples(intent, form)
    if _iex:
        out.append("# 本条线索的意图 (%s) —— **优先学这个形状**"
                   % ((intent or {}).get("zh") or ""))
        for _d in _iex:
            out.append("- %s" % _d["text"])
        out.append("# 通用形状 (**陈述句为主**: 先给判断或经验, 至多一个问号)")
    for _f, _label in (("post", "帖下评论"), ("comment", "评论下回复评论")):
        out.append("# %s" % _label)
        for _d in drafts_for(_f):
            out.append("- %s" % _d["text"])
    return "\n".join(out)


# ── 该社区规则 (sub_catalog.rules_json = **归档快照**) ────────────────────────
# 数据形状: docs/sub-rules-schema-v1-20260914.md §2; **消费纪律 §6**(必须遵守):
#   ① missing:true = 归档无规则 → 卡片显示「未知 + 规则页链接」, **绝不能显示"无限制"**
#   ② 规则是**快照**(r/SaaS 归档 7 条 vs 当前 11 条) → 一律带 fetched_at + 规则页链接
#   ③ 没命中 ≠ 没限制 (关键词/LLM 只覆盖可机读的部分)
# owner 2026-09-15 决策 #6: **第一批只接 4 个 code** —— no_selfpromo(三态) /
# gate_account_age / gate_karma / no_service_offers; 其余 18 个 code 只随 layers 带出,
# 不产判定、不写卡片文案(避免一次性铺 22 条 zh/en)。
RULE_SELF_PROMO = "no_selfpromo"
RULE_SERVICE_OFFERS = "no_service_offers"
# 对外只暴露 code (与 R14 一致); 门槛 code ↔ structured.gates 字段名
GATE_CODE_FIELD = {"gate_account_age": "min_account_age_days",
                   "gate_karma": "min_karma"}
# ── DQ1 (2026-09-19, 数据质量①): 归档**抽不到**的门槛字段 ───────────────────
# 实测: sub_catalog.rules_json.structured.gates 的 min_link_karma /
#   min_comment_karma / negative_karma_moderated 在 **158,676 行里全为 NULL**
#   (0 行非空); 对照 min_karma=883 / min_account_age_days=589 行有值。
#   根因在数据源: 抽取器拿不到 Reddit 规则里"分维度 karma"的数值,
#   merge_sub_rules.py 直接把这三项写成 None (不是漏填, 是抽不到)。
# 纪律: 「抽不到」≠「没有门槛」。所以 ① **不**把它们当门槛宣传 (任务书/卡片都不列数值),
#   但 ② **显式标"不可得"** —— 否则空白会被读成"该社区对评论 karma 没要求"。
GATES_UNAVAILABLE: dict[str, str] = {
    "min_comment_karma": "评论 karma 门槛 (Reddit 按维度写, 归档抽不到数值)",
    "min_link_karma": "链接 karma 门槛 (同上)",
    "negative_karma_moderated": "负 karma 是否送审 (审核策略, 同样抽不到)",
}
GATES_UNAVAILABLE_NOTE = ("归档**抽不到**这几项的数值 —— 「不可得」不等于「没有要求」, "
                          "别当成「没有门槛」")
DRAFT_RULE_EXCERPT = 300     # 任务书里的规则原文片段上限(规则均值 433 字, 放全文会挤掉 few-shot)
# 中性 reason: **不参与降级**。no_selfpromo=conditional 是"允许有条件推广" ——
# 决策 #2 要求它"显式中性/加分", 若按普通 reason 处理会被降成"谨慎回"(等于误伤)。
NEUTRAL_REASON_CODES = ("rule_selfpromo_conditional",)


def _as_int(v) -> int | None:
    """门槛值归一: 只认**干净的十进制数字**。

    gates 里的值实测有三种形态: JSON 数字、数字字符串、以及字面量 "stated"
    (= 归档说"有门槛"但没给数值; 实测 40+ 个 sub 的 min_account_age_days/min_karma
    都是它)。"stated" **不猜成 0、也不当没有** —— 返回 None, 由调用方按"门槛存在但
    无法核对"降级(→ unknowns), 绝不静默丢弃。
    """
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    s = str(v).strip()
    return int(s) if s.isdigit() else None


def rules_view(rules_json, submit_text: str = "") -> dict:
    """sub_catalog.rules_json → 判定与展示用的**极简视图** (纯函数: 无 DB、无外部请求)。

    只取第一批 4 个 code + scope 文本(决策 #6); 其余 code 原样留在 layers 里。
    **绝不因为"没读到"就产出"没有限制"** —— 读不到一律 available=False(决策 #5)。
    返回:
      available        bool   归档里有规则原文(raw 非空) —— 只有它为 True 才谈得上"有规则"
      source           str    rules_api | submit_text | none (决策 #5 的出处标签)
      missing          bool   归档**明确**无规则(负缓存 raw:[]+missing:true)
      url / fetched_at 规则页链接 + 抓取时间(快照必须标出来)
      bans[]          第一批的禁令(code/policy/applies_to/enforcement/evidence 原文片段)
      selfpromo_policy banned | conditional | allowed | unknown | None (三态, 决策 #2)
      gates{}         {gate_account_age|gate_karma: int} —— **按 code 作键**(与 R14 一致)
      gates_stated[]  归档说"有门槛"但没给数值的 code(→ 无法核对, 不是没过)
      gate_evidence{} 门槛的规则原文片段(决策 #4 的"原文片段")
      enforcement_notes[]  [ {code, enforcement} ] —— 上卡片(决策 #5)
      scope           话题范围 {text} 或 None(是"允许什么", 不是约束)
    """
    out = {"available": False, "source": "none", "missing": False,
           "fetched_at": None, "url": None, "bans": [],
           "selfpromo_policy": None, "gates": {}, "gates_stated": [],
           "gate_evidence": {}, "enforcement_notes": [], "scope": None,
           # DQ1: 抽不到的门槛字段 (恒存在 —— 空着会被读成"没有门槛")
           "gates_unavailable": dict(GATES_UNAVAILABLE),
           "gates_unavailable_note": GATES_UNAVAILABLE_NOTE}
    if not isinstance(rules_json, dict):
        # 从未抓到 / 读取失败: 与"归档无规则"分开记(前者是我们没查过, 后者是查过且确认没有)
        out["source"] = "submit_text" if (submit_text or "").strip() else "none"
        return out
    st = rules_json.get("structured")
    st = st if isinstance(st, dict) else {}
    raw = rules_json.get("raw")
    raw = raw if isinstance(raw, list) else []
    out["missing"] = bool(rules_json.get("missing"))
    out["fetched_at"] = str(rules_json.get("fetched_at") or "") or None
    out["url"] = rules_json.get("rules_url") or None
    # DQ2 (2026-09-19): 拆成两个信号 —— raw_available 保持原语义("规则 API 给了原文"),
    #   available 在下面按 **structured 是否有可判定内容** 重算 (含 merge 从 submit_text
    #   兜底补进来的 code)。原判据只看 raw, 于是 r/petsitting (raw=[] 但 structured
    #   兜底有 no_selfpromo) 会报 "暂无规则归档", 与同一份 structured 直接打架。
    out["raw_available"] = bool(raw) and not out["missing"]
    out["available"] = out["raw_available"]
    out["source"] = "rules_api" if out["raw_available"] else (
        "submit_text" if (submit_text or "").strip() else "none")

    # ── 禁令 (只留第一批 2 个 bans code) ──
    entries = st.get("bans")
    entries = entries if isinstance(entries, list) else []
    for b in entries:
        if not isinstance(b, dict):
            continue
        code = str(b.get("code") or "")
        if code not in (RULE_SELF_PROMO, RULE_SERVICE_OFFERS):
            continue
        out["bans"].append({
            "code": code,
            "policy": b.get("policy") or None,
            "applies_to": b.get("applies_to") or None,
            "enforcement": b.get("enforcement") or None,
            "evidence": str(b.get("evidence") or "")[:DRAFT_RULE_EXCERPT],
        })
        enf = b.get("enforcement")
        if enf and enf != "unknown":
            pair = {"code": code, "enforcement": enf}
            if pair not in out["enforcement_notes"]:
                out["enforcement_notes"].append(pair)

    # ── 门槛 (结构化 gates 是三源合并的**权威**产物: r/fashionreps 的 30 天
    #    **只在 submit_text 里**, raw 规则数组里没有 —— 见交接文档 §二.8) ──
    g = st.get("gates")
    g = g if isinstance(g, dict) else {}
    # 2026-09-15 (P4-③ 同步消费侧): 合并脚本已把「有门槛但**没给数值**」从 gates 里
    #   **移出**到 structured.gates_stated[] (gates.* 现在是严格 int|null)。
    #   本函数原先靠"gates[field] 不是 int"**反推**, gates[field] 一旦变成 None 就会
    #   走上面那条 continue → 把"有门槛无数值"误判成"没有门槛" (**违反纪律**:
    #   有门槛无数字 != 没有门槛, 必须显示未知)。现在两个来源都认:
    #     ① 新形状 structured.gates_stated[]
    #     ② 旧形状 gates[field] == 非数字字面量 (历史数据 / 尚未重跑的行)
    _stated_codes = set(st.get("gates_stated") or [])
    for code, field in GATE_CODE_FIELD.items():
        _val = g.get(field)
        if _val is None:
            # 两种写法都认: code(gate_karma, 契约规定) 或 field(min_karma, 防御性兼容)
            if code in _stated_codes or field in _stated_codes:
                out["gates_stated"].append(code)
            continue
        n = _as_int(_val)
        if n is None:
            out["gates_stated"].append(code)
        else:
            out["gates"][code] = n
    # 门槛的原文片段 + enforcement(来自同 code 的 bans 条目)
    for b in entries:
        if not isinstance(b, dict):
            continue
        code = str(b.get("code") or "")
        if code not in GATE_CODE_FIELD:
            continue
        if code not in out["gate_evidence"]:
            out["gate_evidence"][code] = str(b.get("evidence") or "")[:DRAFT_RULE_EXCERPT]
        enf = b.get("enforcement")
        if enf and enf != "unknown":
            pair = {"code": code, "enforcement": enf}
            if pair not in out["enforcement_notes"]:
                out["enforcement_notes"].append(pair)

    # ── DQ2: available 重算 (structured 有内容即算"有归档") ──
    _has_structured = bool(
        out["bans"] or out["gates"] or out["scope"]
        or (st.get("topic_bans") or []) or (st.get("process") or [])
        or (st.get("content_form") or []))
    out["available"] = out["raw_available"] or _has_structured
    if _has_structured and not out["raw_available"]:
        out["source"] = "submit_text"
        out["available_note"] = (
            "规则原文 (raw) 为空 —— 本社区**没有** rules API 归档; 下面的规则来自"
            "**版规文本 (submit_text) 抽取** (structured.by 标了 submit_text), "
            "所以是 archived=False 但 available=True")

    # ── no_selfpromo 三态 (决策 #2) ──
    pol = [b["policy"] for b in out["bans"]
           if b["code"] == RULE_SELF_PROMO and b["policy"]]
    if pol:
        # 同一 sub 可能**同时**有 banned 与 conditional 两条 —— 实测 14 个, r/SaaS 就是:
        #   "Promotion is ok here, but … Overdoing it results in a ban." → 判 banned
        #   "You may submit your blog post as long as …"                → 判 conditional
        # 合并脚本按 (code, applies_to) 去重, 而这两条 applies_to 不同(both/post) → 没合并。
        # **取"有条件允许"**: ① 决策 #1 的立论就是归档规则不许一票否决/误杀
        # ② 两条 evidence 的本意都是"可以推广, 但…" ③ 验收 §三.2 要求 r/SaaS 不得被降级。
        if "conditional" in pol:
            out["selfpromo_policy"] = "conditional"
        elif "banned" in pol:
            out["selfpromo_policy"] = "banned"
        elif "allowed" in pol:
            out["selfpromo_policy"] = "allowed"
        else:
            out["selfpromo_policy"] = "unknown"
    elif out["available"] or out["missing"]:
        # 有归档却没提到自我推广 = **未知**, 不是"允许"(消费纪律 §6 ③)
        out["selfpromo_policy"] = "unknown"

    # ── scope: 话题范围(独立字段, 不是禁令) ──
    sc = st.get("scope")
    if isinstance(sc, dict) and str(sc.get("text") or "").strip():
        out["scope"] = {"text": str(sc.get("text"))[:DRAFT_RULE_EXCERPT]}
    return out


# ── 判定合成 (L1+L2+L3+L4 → 一个结论) ──────────────────────────────────────
# **稳定 code**: 服务端只回 code + 参数, 由调用方按语言渲染 (仓库 R14: 服务端文案
# 按语言取)。前端 `site/js/app-texts.js` 里有 `out.r.<code>` 的 zh/en 两份;
# 改动任一 code 都等于契约变更, `_tools/test_outreach_advice.py` 会断言两边一致。
CODES = {
    # 2026-09-15: acct_age_block / karma_block = 该社区**已归档的门槛**与 L4 **已填**值
    # 交叉出的硬 blocker(决策 #1: 规则类里**只有**这一种允许否决, 其余一律只作提示)。
    "blockers": ["thread_removed", "thread_locked", "thread_archived",
                 "dup_delivered", "restrict_commenting",
                 "acct_age_block", "karma_block"],
    # rule_no_selfpromo: 该社区**禁**自我推广(降级"谨慎回"+"别提自家产品名")。
    # rule_selfpromo_conditional: **允许有条件推广**(中性/加分 —— 见 NEUTRAL_REASON_CODES)。
    "reasons": ["over18", "mod_post", "c_rate_hard", "c_rate_care", "flair_required",
                "karma_low", "l3_failed",
                "rule_no_selfpromo", "rule_selfpromo_conditional"],
    # gate_unverifiable: 该社区**有**门槛(gates/同一份里 gates_stated), 但要么客户没填
    # 账号信息、要么归档只写"有门槛"没给数值 → **无法核对**。这是数据缺口, 不是"过了"。
    "unknowns": ["l2_stale", "l2_unchecked", "l1_missing", "l1_rate_missing",
                 "l1_low_sample", "l4_missing", "gate_unverifiable"],
}


def build_verdict(l1: dict | None, l2: dict, l3: dict | None, l4: dict | None,
                  rules: dict | None = None) -> dict:
    """四层 + 该社区规则 → {verdict, blockers[], reasons[], unknowns[]} (**code + 参数, 无散文**)。

    顺序即优先级: L2 一票否决 → L1 政策门槛 → L1 移除率 → 数据缺失 → L4 门槛 → 规则门槛。
    任何"没数据"都**降级**为 谨慎回 并写进 unknowns —— 不许拿未知当安全。

    `rules` (来自 `rules_view`, 归档快照, 可缺省): 决策 #1 规定它是**唯一**能产生
    规则类 blocker 的来源, 且**仅在 L4 已填**时 —— 规则是快照(r/SaaS 归档 7 条 vs
    当前 11 条), 拿它一票否决会误杀; 其余规则一律只作提示(reason/unknown)。
    """
    reasons: list[dict] = []
    blockers: list[dict] = []
    unknowns: list[dict] = []

    # ── L2: 这一条能不能回 (可一票否决) ──
    if l2.get("removed"):
        blockers.append({"code": "thread_removed"})
    if l2.get("locked"):
        blockers.append({"code": "thread_locked"})
    if l2.get("archived"):
        blockers.append({"code": "thread_archived"})
    if l2.get("dup_delivered"):
        blockers.append({"code": "dup_delivered"})
    if l2.get("stale"):
        # 从没查过 与 查过但过期 分开出码 —— 否则 {at} 为空会渲染成"checked at ,"这种残句
        if l2.get("checked_at"):
            unknowns.append({"code": "l2_stale", "at": str(l2.get("checked_at"))})
        else:
            unknowns.append({"code": "l2_unchecked"})
    if l2.get("over18"):
        reasons.append({"code": "over18"})
    if l2.get("stickied") or l2.get("distinguished"):
        reasons.append({"code": "mod_post"})

    # ── L1: 社区背景 (门槛 + 移除率) ──
    if not l1 or l1.get("known") is False:
        unknowns.append({"code": "l1_missing"})
    else:
        if l1.get("restrict_commenting"):
            blockers.append({"code": "restrict_commenting"})
        c_rate = l1.get("comment_removal_rate")
        if c_rate is None:
            unknowns.append({"code": "l1_rate_missing"})
        elif c_rate >= C_RATE_HARD:
            reasons.append({"code": "c_rate_hard", "rate": round(c_rate * 100)})
        elif c_rate >= C_RATE_CARE:
            reasons.append({"code": "c_rate_care", "rate": round(c_rate * 100)})
        if l1.get("link_flair_enabled") and not l1.get("restrict_posting"):
            reasons.append({"code": "flair_required"})
        if l1.get("confidence") == "low":
            unknowns.append({"code": "l1_low_sample"})

    # ── L3: 内容 (权重最高, 我们能控) ──
    if l3 is not None and not l3.get("pass"):
        reasons.append({"code": "l3_failed", "failed": l3.get("failed") or []})

    # ── L4: 账号 (自填; 缺了只提示) ──
    if not l4 or not l4.get("reddit_username"):
        unknowns.append({"code": "l4_missing"})
    else:
        karma = l4.get("reddit_karma")
        if karma is not None and int(karma) < L4_KARMA_WARN:
            reasons.append({"code": "karma_low", "karma": int(karma)})

    # ── 该社区规则 (归档快照; 决策 #1/#2) ──
    # 只有"L4 已填 + 门槛已知 + 确实不达标"才否决; 其余(没填/没给数值/只是提示)一律
    # 走 unknowns 或中性 reason —— **绝不拿没数据当"过了"**, 也绝不拿快照一票否决。
    _rv = rules if isinstance(rules, dict) else None
    if _rv:
        # 2026-09-19 (G2/G3): 门槛交叉逻辑抽到 gate_rows() —— publish_verdict 用
        #   **同一份**判定 (原先两处各写一遍, 迟早漂移出新旧不一致的 blocker)。
        _gblocks, _unver = gate_rows(l4, _rv)
        blockers.extend(_gblocks)
        if _unver:
            unknowns.append({"code": "gate_unverifiable", "gates": _unver})
        _sp = _rv.get("selfpromo_policy")
        if _sp == "banned":
            reasons.append({"code": "rule_no_selfpromo"})
        elif _sp == "conditional":
            # 中性提示: **不参与降级**(决策 #2 —— "允许有条件推广"不该被说成"别回")
            reasons.append({"code": "rule_selfpromo_conditional"})

    _downgrade = [r for r in reasons
                  if r.get("code") not in NEUTRAL_REASON_CODES]
    if blockers:
        verdict = V_NO
    elif unknowns or _downgrade:
        verdict = V_CARE
    else:
        verdict = V_OK
    return {"verdict": verdict, "reasons": reasons, "blockers": blockers,
            "unknowns": unknowns}


_VERDICT_ZH = {V_OK: "可以回", V_CARE: "谨慎回", V_NO: "别回"}


# ── publish_verdict (G2+G3, 2026-09-19): 「该不该发 / 发在哪」 ────────────────
# 为什么单开一个结论: 原有 verdict 只回答"**这条线索**能不能回", 完全不看
#   **发布者账号**。实测 (报告 G2/G3): 一个 0 天 / 0 karma 的新号, 在没有任何
#   归档门槛的 sub 上也会拿到 verdict=can_reply —— 而 Reddit 现实是新号在哪都
#   容易被 AutoMod 拦/被当 spam。发不出去, 草稿写得再好也没用。
# 分工 (两个结论**可以合法地不一致**, 响应里都带):
#   verdict          = 这条线索能不能回 (L1 移除率 / L2 帖子状态 / L3 草稿 / L4 提示)
#   publish_verdict  = 我这个账号在**这个 sub** 发得出去吗 (账号 x 该 sub 门槛 x 先验)
# 平台级先验 (启发式 —— **不是**归档规则, 响应里必须带 heuristic 标记)
#
# 为什么需要: 归档门槛只覆盖 min_karma (883/158676) 与 min_account_age_days
#   (589/158676) —— 99.5% 的 sub 归档里根本没写门槛。但 Reddit 的平台级现实是
#   **新号 / 低 karma 在哪都容易被 AutoMod 拦**. 这不是我们从归档里读到的规则,
#   所以: ① 显式标 heuristic=true; ② **只降级到 hold**(绝不单独否决成 no) ——
#   规则类硬否决的唯一来源仍然是"归档给了数值且确实不达标"(决策 #1)。
PLATFORM_PRIOR_MIN_AGE_DAYS = 30
PLATFORM_PRIOR_MIN_KARMA = L4_KARMA_WARN      # 50 —— 与 L4 提示阈值同源, 不搞两套数
PLATFORM_PRIOR_CODE = "platform_prior_new_or_low_karma"
PLATFORM_PRIOR_LABEL = "启发式 (平台级经验, **不是**该社区的归档规则)"


def source_disposition(lead: dict) -> dict:
    """判定来源的**诚实**描述 (G8e, 2026-09-19)。

    原实现**无条件**写死「关键词命中(服务端评分) — 不是人工筛选」, 而:
      · 服务端**从不打分** (全站零 LLM; lead_pool.score 是"未预评分"哨兵, 多为 0);
      · 大量线索是**人**在 app 里判的 (lead_pool.claimed_by='web') —— 把它说成
        "服务端评分"等于把人的判断记到系统账上, 既不诚实也会让复盘读错来源。

    返回 {judged_by, prescored, text} —— judged_by: human|agent|unknown。
    """
    who = str(lead.get("claimed_by") or "").strip().lower()
    judged_by = "human" if who == "web" else ("agent" if who == "agent" else "unknown")
    prescored = int(lead.get("pre_score") or 0) > 0
    if prescored:
        text = ("关键词命中 + 服务端预评分(参考) —— 最终判定由调用方回传 "
                "(user_verdict); 本工具只做匹配与规则核对")
    elif judged_by == "human":
        text = ("关键词命中 —— **服务端没有评分**; 这条是**人工判定**"
                "(web 端领取并回传 user_verdict) 的结果")
    elif judged_by == "agent":
        text = ("关键词命中 —— **服务端没有评分**; 判定由调用方的 agent 回传 "
                "(user_verdict)")
    else:
        text = ("关键词命中 —— **服务端没有评分**; 判定来源未知"
                "(未记录领取方/回传方)")
    return {"judged_by": judged_by, "prescored": prescored, "text": text}


def gate_rows(l4: dict | None, rules: dict | None) -> tuple[list, list]:
    """(硬门槛判定, 无法核对的门槛) —— 与 build_verdict 同一套交叉逻辑, 抽出来共用。

    返回 (blocks, unver):
      blocks  [{code: karma_block|acct_age_block, need, have}] —— 归档给数值且不达标
      unver   [code...] —— 归档说"有门槛"但没给数值 / 客户没填这一项 (**不猜**)
    """
    blocks: list = []
    unver: list = []
    _rv = rules if isinstance(rules, dict) else None
    if not _rv:
        return blocks, unver
    _need = _rv.get("gates") if isinstance(_rv.get("gates"), dict) else {}
    _stated = _rv.get("gates_stated") or []
    _have = {"gate_account_age": _as_int((l4 or {}).get("reddit_account_age_days")),
             "gate_karma": _as_int((l4 or {}).get("reddit_karma"))}
    for _code in GATE_CODE_FIELD:
        _n = _as_int(_need.get(_code))
        if _n is None:
            if _code in _stated:
                unver.append(_code)
            continue
        _h = _have.get(_code)
        if _h is None:
            unver.append(_code)
        elif _h < _n:
            blocks.append({"code": ("acct_age_block" if _code == "gate_account_age"
                                    else "karma_block"),
                           "need": _n, "have": _h})
    return blocks, unver


def publish_verdict(l4: dict | None, rules: dict | None) -> dict:
    """**该不该在这个社区发** (go|hold|no) —— 发布者账号 x 该 sub 的门槛 (+先验)。

    结论:
      no   —— 归档给了数值门槛且账号**确实不达标** (唯一的硬否决来源, 决策 #1)
      hold —— ① 账号没填 (无法核对); ② 归档只说"有门槛"没给数值
              (**不再**包含"命中平台级先验": 那是建议, 见 prior.advisory)
      go   —— 账号已填、无已知门槛、未命中先验

    只回 code + 参数 (与全站 R14 契约一致), 散文由调用方按语言渲染。
    """
    _l4 = l4 or {}
    filled = bool(str(_l4.get("reddit_username") or "").strip())
    karma = _as_int(_l4.get("reddit_karma"))
    age = _as_int(_l4.get("reddit_account_age_days"))
    blocks, unver = gate_rows(_l4, rules)
    reasons: list = []
    prior = {"applied": False, "code": PLATFORM_PRIOR_CODE, "heuristic": True,
             "label": PLATFORM_PRIOR_LABEL}
    prior_hits: list = []
    if blocks:
        verdict = PUB_NO
    else:
        if not filled:
            reasons.append({"code": "l4_missing"})
        if unver:
            reasons.append({"code": "gate_unverifiable", "gates": unver})
        # 平台级先验: 只在**账号信息已填**时才有依据 (没填已经 hold 了)
        if filled:
            if age is not None and age < PLATFORM_PRIOR_MIN_AGE_DAYS:
                prior_hits.append({"code": "account_age_below_prior", "have": age,
                                   "prior_min": PLATFORM_PRIOR_MIN_AGE_DAYS})
            if karma is not None and karma < PLATFORM_PRIOR_MIN_KARMA:
                prior_hits.append({"code": "karma_below_prior", "have": karma,
                                   "prior_min": PLATFORM_PRIOR_MIN_KARMA})
            if prior_hits:
                prior["applied"] = True
                prior["hits"] = prior_hits
                prior["why"] = ("新号 / 低 karma 在 Reddit 上普遍容易被 AutoMod 拦或"
                                "被当成 spam —— 这是**平台级经验**, 不是该社区归档里"
                                "写着的规则; 建议先养号再用, 或换成熟账号发。")
        # 2026-09-2x (owner 实测反馈): 平台级先验 (新号/低 karma) **只是经验值, 不是该社区的
        #   规则** —— 老板在多个 sub 用同账号发过评论, 并没有被删。所以它**不再单独把结论压成
        #   hold**(那等于拿没有证据的先验挡掉真实触达); 只有**有证据**的情况才 hold: 账号没填、
        #   归档只说有门槛不给数值 (无法核对)、或归档门槛确实不达标 (上面 → no)。
        #   先验改成 advisory: 结论照 go, 但把"先在小社区试水并观察"写进 note/reasons。
        verdict = PUB_HOLD if reasons else PUB_GO
        if prior["applied"]:
            prior["advisory"] = True
            reasons.append({"code": "platform_prior_advisory", "heuristic": True,
                            "hits": prior_hits})
    _gate_vals = {}
    _rv = rules if isinstance(rules, dict) else {}
    _g = _rv.get("gates") if isinstance(_rv.get("gates"), dict) else {}
    _have_age = _as_int(_l4.get("reddit_account_age_days"))
    _have_karma = _as_int(_l4.get("reddit_karma"))
    for _code, _field in GATE_CODE_FIELD.items():
        if _code in _g:
            _gate_vals[_code] = {
                "need": _as_int(_g.get(_code)),
                "have": (_have_age if _code == "gate_account_age" else _have_karma),
            }
    return {
        "verdict": verdict,
        "basis": ("archive_gate" if (blocks or unver)
                  else ("platform_prior_advisory" if prior.get("applied")
                        else ("account_profile" if filled else "insufficient_data"))),
        "reasons": reasons,
        "blocks": blocks,
        "account": {"filled": filled,
                    "reddit_username": _l4.get("reddit_username") or "",
                    "reddit_karma": karma,
                    "reddit_account_age_days": age},
        "gates": {"known": _gate_vals,
                  "stated": list(_rv.get("gates_stated") or []),
                  "unavailable": dict(GATES_UNAVAILABLE)},
        "prior": prior,
        "note": ("publish_verdict = 「该不该在这个社区发」(发布者账号 x 该 sub 门槛); "
                 "与 verdict(「这条线索能不能回」) 是两个问题, 可以不一致。"
                 "⚠️ **平台级先验 (新号/低 karma) 只是建议 (prior.advisory=true), 不构成 hold** —— "
                 "它不是该社区的规则; 实测同账号在多个社区评论并未被删。被 hold/no 只可能是"
                 "有证据的情形: 账号没填 / 归档门槛抽不到数值 / 归档门槛确实不达标。"
                 "平台级先验标了 heuristic=true —— 它**不是**归档规则。"),
    }


# ── 组装 (给 MCP 工具) ────────────────────────────────────────────────────

def _conn():
    return db_conn()


def read_sub_rules(sub: str) -> dict:
    """按 sub 读**归档规则** → `rules_view` (只读, 零外部请求; 失败 → available=False)。

    归一化表达式与唯一索引 `uq_sub_catalog_norm` **逐字相同** —— 实测 EXPLAIN 走
    Index Scan; 若写成 `lower(display_name)=lower(?)` 就退化成 95k 行全表扫
    (仓库记录过同类坑: 归一化不一致 → 守卫失效/索引失效, 见交接文档 §五.9)。
    """
    s = norm_sub(sub or "")
    if not s:
        return rules_view(None)
    c = _conn()
    try:
        r = c.execute(
            "SELECT rules_json, COALESCE(submit_text,'') FROM sub_catalog "
            "WHERE lower(btrim(regexp_replace(display_name,'^/?r/','','i')))=lower(?) "
            "LIMIT 1", (s,)).fetchone()
        if not r:
            return rules_view(None)
        rj = r[0]
        if isinstance(rj, str):
            import json as _json
            try:
                rj = _json.loads(rj)
            except Exception:  # noqa: BLE001 — 坏 JSON 当没数据, 不编造
                rj = None
        return rules_view(rj, r[1] or "")
    except Exception as e:  # noqa: BLE001 — 规则读不到不该让整条建议失败
        print(f"[outreach] read_sub_rules 失败 {s}: {e!r}", flush=True)
        return rules_view(None)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def record_lead_state(delivered_id: int, api_key: str,
                      include_body: bool = True) -> dict | None:
    """按 **delivered_log.id + 归属** 读这条交付线索 + 它所在帖/评论的现查状态 (L2)。

    为什么用 delivered_log.id: app 手上的就是它 (`vibe_delivered` 返回 `delivered_id`,
    `vibe_mark_leads` 也按这个 id 落 `outcome`) —— 与既有契约一致。
    `lead_pool.thread_*` 是 **P1 批量精确校验**写的缓存 (TTL 1 天); 这里**不发外部请求**
    (MCP 请求路径不许现拉外部 API, §10.3)。

    2026-09-14: 增读**线索正文** (多源回退) —— 原实现只取标题, 导致 `draft_prompt`
    里那行"正文/评论摘录"永不触发, 写草稿的 agent 只能靠标题泛泛而谈。
    """
    c = _conn()
    try:
        r = c.execute(
            "SELECT id, url, post_id, title, subreddit, ts, outreach_draft, "
            "COALESCE(body,''), COALESCE(sub_id,0), COALESCE(url_hash,'') "
            "FROM delivered_log "
            "WHERE id=? AND api_key=?", (delivered_id, api_key)).fetchone()
        if not r:
            return None
        url = r[1] or ""
        out = {"delivered_id": delivered_id, "url": url, "post_id": r[2] or "",
               "title": r[3] or "", "subreddit": r[4] or "", "ts": r[5] or "",
               "outreach_draft": (r[6] or ""),
               "comment_id": "", "kw": "",
               "removed": None, "locked": None, "archived": None, "over18": None,
               "stickied": None, "distinguished": None, "dup_delivered": False,
               "checked_at": None, "stale": True, "thread_known": False,
               "claimed_by": "", "pre_score": 0}
        # 正文 (2026-09-14 owner 定调: 回执给全文, 与 vibe_leads 同口径):
        # 多源回退 交付快照 → lead_pool → post_store → comment_store ——
        # 全是 DB 查询, 仍**不发外部请求** (§10.3)。取不到不影响建议本身。
        # `include_body=False` (app 端回收流量用; 它从交付详情取正文, 不读这里):
        # 干脆不查、不回传 —— 回执 body 为空 + body_source=omitted, 任务书自然也不带摘录。
        if not include_body:
            out["body"] = ""
            out["body_source"] = "omitted"
        else:
            _snap = r[7] or ""
            _body, _bsrc = _snap, ("snapshot" if _snap.strip() else "")
            try:
                from vibedollar_v2.pipeline.metrics import delivered_body
                _body, _bsrc = delivered_body(c, api_key, int(r[8] or 0), url,
                                              r[9] or "", snapshot=_snap)
            except Exception as _e:  # noqa: BLE001 — 取正文失败不该让整条建议失败
                print(f"[outreach] delivered_body 失败: {_e!r}", flush=True)
            out["body"] = (_body or "")[:DRAFT_BODY_CAP]
            out["body_source"] = _bsrc or ("empty" if not (_body or "").strip() else "unknown")
        # 关联 lead_pool (同 api_key + 同 url) 取 thread_* / comment_id / kw
        # P4 (2026-09-18): 顺手把**候选 id** (lead_pool.id) 也带出来 —— 回执里
        #   delivered_id 与 lead_id 同时可见, 调用方不必猜哪个是哪个。
        lp = c.execute(
            # G8e (2026-09-19): 末尾多带两列 —— claimed_by (谁领的: agent/web →
            #   人工判定的判据) 与 score (服务端预评分; 0 = 没有预评分)。
            "SELECT thread_removed, thread_locked, thread_archived, thread_over18, "
            "thread_stickied, thread_distinguished, thread_dup_hit, thread_checked_at, "
            "comment_id, kw, subreddit, id, COALESCE(claimed_by,''), "
            "COALESCE(score,0) FROM lead_pool "
            "WHERE api_key=? AND url=? LIMIT 1",
            (api_key, url)).fetchone()
        if lp:
            vals = list(lp)
            checked = vals[7]
            stale = True
            if checked is not None:
                import time as _t
                try:
                    ts = (checked.timestamp() if hasattr(checked, "timestamp")
                          else _t.mktime(_t.strptime(str(checked)[:19], "%Y-%m-%d %H:%M:%S")))
                    stale = (_t.time() - ts) > 86400
                except Exception:  # noqa: BLE001
                    stale = True
            out.update({
                "removed": bool(vals[0]) if vals[0] is not None else None,
                "locked": bool(vals[1]) if vals[1] is not None else None,
                "archived": bool(vals[2]) if vals[2] is not None else None,
                "over18": bool(vals[3]) if vals[3] is not None else None,
                "stickied": bool(vals[4]) if vals[4] is not None else None,
                "distinguished": bool(vals[5]) if vals[5] is not None else None,
                "dup_delivered": (str(vals[6] or "") == "dup_delivered"),
                "checked_at": str(checked) if checked else None, "stale": stale,
                "thread_known": checked is not None,
                "comment_id": vals[8] or "", "kw": vals[9] or "",
                "subreddit": out["subreddit"] or (vals[10] or ""),
                "lead_id": int(vals[11]) if vals[11] is not None else None,
                # G8e: 判定来源判据 (claimed_by=web → 人领的 → 人工判定)
                "claimed_by": str(vals[12] or ""),
                "pre_score": int(vals[13] or 0),
            })
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[outreach] record_lead_state 失败: {e!r}", flush=True)
        return None
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def account_profile(api_key: str) -> dict:
    """L4 客户自填账号 (P1 建列; 表单在 P2b 的 app 端)。缺列时返回空。"""
    c = _conn()
    try:
        r = c.execute("SELECT reddit_username, reddit_karma, reddit_account_age_days "
                      "FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
        if not r:
            return {}
        return {"reddit_username": r[0], "reddit_karma": r[1],
                "reddit_account_age_days": r[2]}
    except Exception:  # noqa: BLE001
        return {}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def save_draft(delivered_id: int, text: str) -> bool:
    """存下 agent/用户写的那版草稿 —— app 卡片优先显示它 (决定权仍在人手里, 不代发)。"""
    t = str(text or "").strip()
    if not t:
        return False
    c = _conn()
    try:
        c.execute("UPDATE delivered_log SET outreach_draft=?, draft_updated_at=now() WHERE id=?",
                  (t[:2000], delivered_id))
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[outreach] save_draft 失败 (列可能还没建): {e!r}", flush=True)
        return False
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def id_space_error(api_key: str, given_id: int) -> dict:
    """P4: 本工具按 **delivered_id** (delivered_log.id) 定位 —— 找不到时**说清该传哪个**。

    为什么单独写一条 (2026-09-18, owner 已拍板): 旧实现只回
    "lead not found for this account" + hint "it must be a delivered_log id" ——
    而客户手上最自然的 id 恰恰是 `vibe_export_leads` 的 id (= lead_pool.id),
    于是"传了 id 却报 lead not found"成了最容易踩的坑 (e2e 实测 P4)。
    现在把两套 id 空间**当场分辨出来**, 并在该候选已交付时**直接把正确的
    delivered_id 告诉调用方** —— 报错本身就是修复指引。
    """
    c = None
    try:
        c = _conn()
        r = c.execute("SELECT id, url, COALESCE(sub_id,0), COALESCE(status,''), "
                      "COALESCE(comment_id,'') FROM lead_pool "
                      "WHERE id=? AND api_key=?", (int(given_id), api_key)).fetchone()
        if r:
            _dl = None
            try:
                from vibedollar_v2.pipeline.db import url_hash as _uh
                _dl = c.execute(
                    "SELECT id FROM delivered_log WHERE api_key=? AND url_hash=? "
                    "AND sub_id=? ORDER BY id DESC LIMIT 1",
                    (api_key, _uh(r[1] or ""), int(r[2] or 0))).fetchone()
            except Exception:  # noqa: BLE001 — 查不到就当没交付行
                _dl = None
            if _dl:
                return {"ok": False, "id_kind_expected": "delivered_id",
                        "error": ("id=%s 是**候选 id** (lead_pool.id), 本工具要的是"
                                  "**交付 id** (delivered_log.id)。该候选已交付, "
                                  "对应的 delivered_id=%s —— 请改传 %s。"
                                  % (given_id, _dl[0], _dl[0])),
                        "hint": ("pass delivered_id (a delivered_log id): "
                                 "use %s instead of %s (vibe_export_leads returns "
                                 "both: delivered_id / lead_id)" % (_dl[0], given_id)),
                        "lead_id": int(given_id), "delivered_id": int(_dl[0])}
            return {"ok": False, "id_kind_expected": "delivered_id",
                    "error": ("id=%s 是**候选 id** (lead_pool.id, status='%s'), "
                              "本工具要的是**交付 id** (delivered_log.id; 该候选"
                              "还没有交付行 —— 先用 vibe_submit_score 判定 relevant, "
                              "再用回执里的 delivered_id 调本工具)。"
                              % (given_id, r[3] or "")),
                    "hint": ("pass delivered_id, not lead_pool.id; submit a score "
                             "(vibe_submit_score) to get a delivered_id first"),
                    "lead_id": int(given_id),
                    "status": r[3] or "", "comment_id": r[4] or ""}
        return {"ok": False, "id_kind_expected": "delivered_id",
                "error": ("id=%s 在本账号下既不是**交付 id** (delivered_log.id) "
                          "也不是**候选 id** (lead_pool.id)。本工具要的是 delivered_id "
                          "= vibe_export_leads 的 delivered_id 字段 (或 vibe_delivered "
                          "的 id)。" % given_id),
                "hint": "check the id (delivered_id from vibe_export_leads / vibe_delivered)"}
    except Exception as e:  # noqa: BLE001 — 兜底: 分辨失败也给可读结论
        return {"ok": False, "id_kind_expected": "delivered_id",
                "error": ("未找到该 id 的交付行 (delivered_log.id=%s), 且分辨 id 空间时"
                          "出错: %s" % (given_id, type(e).__name__)),
                "hint": "pass delivered_id (from vibe_export_leads.delivered_id)"}
    finally:
        try:
            if c is not None:
                c.close()
        except Exception:  # noqa: BLE001
            pass


SUB_RISK_HIGH = 0.15     # 评论移除率 ≥15% → 高风险版块 (对冷号)
SUB_RISK_MED = 0.08      # ≥8% → 中等


def _sub_risk(l1: dict | None) -> dict:
    """该版块的评论移除风险 (纯展示, 判定归消费方) —— 数据来自 L1 抽样。"""
    rate = None
    n = None
    if isinstance(l1, dict):
        # safety_view 的键名是 comment_removal_rate / comment_sample_n;
        # 表列名是 c_removal_rate / c_sample_n —— 两种都认, 免得将来改一处就静默变 unknown。
        rate = l1.get("comment_removal_rate", l1.get("c_removal_rate"))
        n = l1.get("comment_sample_n", l1.get("c_sample_n"))
    try:
        rate = float(rate) if rate is not None else None
    except Exception:  # noqa: BLE001
        rate = None
    if rate is None:
        level = "unknown"
    elif rate >= SUB_RISK_HIGH:
        level = "high"
    elif rate >= SUB_RISK_MED:
        level = "medium"
    else:
        level = "low"
    return {"comment_removal_rate": rate, "sample_n": n, "level": level,
            "thresholds": {"high": SUB_RISK_HIGH, "medium": SUB_RISK_MED},
            "note": ("版块评论移除率 = 抽样里被移除的评论占比 (AutoMod/版主); 对**新号/低 karma** "
                     "尤其致命 —— 反复被删会触发账号级封禁。"
                     if level in ("high", "medium") else "")}


def _throttle_of(api_key: str, sub: str = "") -> dict:
    """冷号触达节流状态 (规则唯一实现在 outreach_monitor.throttle_state)。"""
    try:
        from vibedollar_v2.pipeline import outreach_monitor as _om
        return _om.outreach_throttle(api_key, sub)
    except Exception:  # noqa: BLE001
        return {"cold": False, "limited": False}


def _pause_of(api_key: str) -> dict:
    """账号熔断状态 (规则唯一实现在 outreach_monitor.pause_state)。"""
    try:
        from vibedollar_v2.pipeline import outreach_monitor as _om
        return _om.outreach_pause(api_key)
    except Exception:  # noqa: BLE001
        return {"paused": False, "removed_7d": 0}


def advise(api_key: str, delivered_id: int, draft: str = "",
            include_body: bool = True, include_prompt: bool = True) -> dict:
    """组装一次完整建议 (零外部请求: L1/L2 全部读缓存)。

    `draft`: agent(或用户)自己写的一版草稿 —— 传进来会按**同一套 L3 规则**复核并返回
    `draft_check`; 不传则只回模板与任务书。

    `include_body`: 是否回传线索正文 (默认 True = ≤40000 全文, 与 `vibe_leads` 同口径)。
    agent 写草稿需要它; app 端只渲染判定与草稿、正文另有来源 → 传 False 省流量
    (回执 body 为空 + `body_source="omitted"`, 任务书也不带摘录)。
    """
    from vibedollar_v2.pipeline import sub_safety as _ss
    lead = record_lead_state(delivered_id, api_key, include_body=include_body)
    if not lead:
        return id_space_error(api_key, delivered_id)
    # 2026-09-24 (owner: "触达草稿有点驴唇不对马嘴"): 先判**这条线索要什么** ——
    #   它既是任务书的一段, 也是 draft_check 的一条判据 (招测试型线索里"把 maker 当 user"判不通过)。
    _intent = lead_intent(lead)
    # §3.40: **他发这条想要什么** (帖子类型 → 该做的动作) —— 与 _intent (他是谁) 并列,
    #   一起进任务书, 并作为 draft_check 的一条判据 (动作失配直接判不通过)。
    _poster = poster_intent(lead)
    l2 = {k: lead[k] for k in ("removed", "locked", "archived", "over18", "stickied",
                               "distinguished", "dup_delivered", "checked_at", "stale")}
    if not lead.get("thread_known"):
        l2["stale"] = True          # 从没查过 → 当作 stale, 提示发前现查
    l1 = None
    sub = norm_sub(lead.get("subreddit") or "")
    if sub:
        try:
            l1 = _ss.safety_view(sub)
        except Exception as e:  # noqa: BLE001
            print(f"[outreach] safety_view 失败 {sub}: {e!r}", flush=True)
    l4 = account_profile(api_key)
    # 该社区**归档规则** (决策 #1~#7; 只读缓存, 零外部请求) —— 与 L1(safety_view) 分开:
    # L1 是抽样统计(移除率), 这里是规则原文的机器视图。读不到 → available=False(未知)。
    rules = read_sub_rules(sub) if sub else rules_view(None)
    form = draft_form_for(lead)
    # G4 (2026-09-19): 只回**为该 (形态, sub) 分过桶**的草稿; 没有桶就回空,
    #   不再拿通用范例充当"可用草稿"(通用句与线索无关, 两条不相干线逐字相同)。
    drafts = drafts_for_lead(form, sub)
    l3 = l3_check(drafts[0]["text"]) if drafts else None
    # G2/G3 (2026-09-19): 「该不该发 / 发在哪」——账号 x 该 sub 门槛 (+ 启发式先验)。
    publish = publish_verdict(l4, rules)
    # G8e: 判定来源 (人工 / agent / 未知) —— 供 evidence_level 诚实描述
    _disp = source_disposition(lead)
    # 交稿: 传了 draft = 复核 + 落库 (app 卡片会优先显示它)
    # 2026-09-24: 先**剥掉抄进来的装饰标记** (# 帖下评论 / 列表符) 再复核与落库 —— 见 sanitize_draft。
    _san = sanitize_draft(draft or "")
    own = _san["text"]
    own_check = l3_check(own) if own else None
    if own_check is not None:
        # 意图适配 = 第 9 条自检, 但**只对该意图适用** (checked=False = 不适用, 不是"通过")。
        _ifc = intent_fit_check(own, _intent.get("code"))
        if _ifc.get("checked"):
            own_check["checks"] = list(own_check.get("checks") or []) + [
                {"k": "intent_fit", "ok": bool(_ifc.get("ok")),
                 "note": _ifc.get("note"), "hit": _ifc.get("hit") or ""}]
            if not _ifc.get("ok"):
                own_check["pass"] = False
                own_check["failed"] = list(own_check.get("failed") or []) + ["intent_fit"]
                own_check["failed_detail"] = list(own_check.get("failed_detail") or []) + [
                    {"k": "intent_fit", "hit": _ifc.get("hit") or "", "note": _ifc.get("note")}]
                own_check["warn_n"] = int(own_check.get("warn_n") or 0) + 1
        # 动作适配 = 第 10 条自检 (§3.40): 动作与帖子意图配不配 (质疑产品 / 只有提问 / 说教 / 没祝贺 / 骑墙)
        _mfc = move_fit_check(own, _poster.get("code"))
        if _mfc.get("checked"):
            own_check["checks"] = list(own_check.get("checks") or []) + [
                {"k": "move_fit", "ok": bool(_mfc.get("ok")),
                 "note": _mfc.get("note"), "hit": _mfc.get("hit") or "",
                 "move": _mfc.get("move") or ""}]
            if not _mfc.get("ok"):
                own_check["pass"] = False
                own_check["failed"] = list(own_check.get("failed") or []) + ["move_fit"]
                own_check["failed_detail"] = list(own_check.get("failed_detail") or []) + [
                    {"k": "move_fit", "hit": _mfc.get("hit") or "", "note": _mfc.get("note")}]
                own_check["warn_n"] = int(own_check.get("warn_n") or 0) + 1
        # 具体度 = 第 11 条自检 (§3.41): **只提醒, 不否决** —— 高赞里也有纯情绪句 (177 赞那条),
        #   硬否决会误杀情绪类; 判据只回答"这句具体吗"。
        _sfc = specificity_check(own, lead)
        own_check["checks"] = list(own_check.get("checks") or []) + [
            {"k": "specificity", "ok": bool(_sfc.get("ok")), "note": _sfc.get("note"),
             "signals": _sfc.get("signals") or []}]
        if not _sfc.get("ok"):
            own_check["warn_n"] = int(own_check.get("warn_n") or 0) + 1
    saved = save_draft(delivered_id, own) if own else False
    if saved:
        lead["outreach_draft"] = own
    v = build_verdict(l1, l2, l3, l4, rules)
    # 2026-09-23 (owner): 高互动参考 —— **一次算完**, 同时喂任务书与回执。
    #   数据源 = ① 本帖自己的高赞回复 ② 该订阅**已交付线索池**里的高赞回复 (适用全部线索)。
    refs = top_replies(lead, api_key=api_key)
    # 同一"证据面"里再算一次头部写手的范例富集 (零外部请求; 失败不影响建议生成)
    _style: dict = {}
    try:
        _lead_sub = lead.get("subreddit") or ""
        _style = style_corpus(_lead_sub, fallback_subs=same_domain_subs(api_key, _lead_sub))
    except Exception as e:  # noqa: BLE001
        _style = {"error": str(e)[:120]}
    return {
        "ok": True,
        # P4: 两个 id 同时回传, 语义显式 —— 本工具**按 delivered_id 定位**
        #   (delivered_log.id)。lead_id 是候选本体 id (lead_pool.id), 只作对照,
        #   不可回传给本工具 (旧版这里把 delivered_id 叫 lead_id, 正是混淆之源)。
        "delivered_id": delivered_id,
        "lead_id": lead.get("lead_id"),
        "id_note": ("delivered_id = delivered_log.id (本工具定位键); "
                    "lead_id = lead_pool.id (候选本体, 仅对照)。"
                    "vibe_export_leads 同时给这两个字段。"),
        "url": lead.get("url") or "",
        "title": lead.get("title") or "",
        # 正文 (2026-09-14 owner 定调): **回执给全文** (≤40000, 与 vibe_leads 同口径) ——
        # 写草稿的 agent 看不到正文就只能靠标题泛泛而谈。body_source 标来源可追溯。
        "body": lead.get("body") or "",
        "body_source": lead.get("body_source") or "",
        "sub": lead.get("subreddit") or "",
        "verdict": v["verdict"],
        "verdict_zh": _VERDICT_ZH.get(v["verdict"], v["verdict"]),
        "reasons": v["reasons"],
        "blockers": v["blockers"],
        "unknowns": v["unknowns"],
        # ── 该社区规则 (=归档快照的机器视图; 决策 #5: 卡片要用它出「规则要点 + 出处标签」)。
        #    数据形状见 docs/sub-rules-schema-v1-20260914.md §2; available=False 时
        #    界面必须显示「未知」而**不是**「无限制」(§6 纪律②)。
        "rules": rules,
        "draft_form": form,
        "draft_form_zh": "评论下回复评论" if form == "comment" else "帖下评论",
        "drafts": drafts,
        # G4: 空 drafts 时必须说清"为什么空 + 该怎么办", 否则调用方会当成故障。
        "drafts_note": (("本 (形态, sub) 暂无**贴合线索**的模板草稿 —— 通用模板与线索无关, "
                         "已按 G4 停用; 请用 draft_prompt 让你这侧的 LLM 写一版, "
                         "或用 draft 参数回传成稿 (会按同一套 L3 规则复核)")
                        if not drafts else "drafts 是该 (形态, sub) 专用的模板变体"),
        # 默认取哪一条: 按线索 id 轮转 —— 同一屏不会每张卡都是同一句
        "draft_start": draft_start_index(delivered_id, len(drafts)),
        # G2/G3 (2026-09-19): 「该不该发 / 发在哪」的结论, 与 verdict 并列回传。
        "publish_verdict": publish,
        # 2026-09-14 owner 定调: **草稿由 agent 写** —— 服务端零 LLM, 只给任务书:
        # 线索上下文 + 8 条硬约束 + 12 句通过自检的范例 (few-shot) + 「该不该发」段。
        # 2026-09-23 (owner): 同类/同帖的**高互动回复**作为参考 (学语气与结构, 不抄内容)
        "top_replies": (refs if include_prompt else []),
        # 2026-09-23 (owner): **头部写手的范例富集** (集中几个人 + 每人多条) —— 与 top_replies
        #   并列: top_replies 是"内容像什么", style_corpus 是"声音像什么"。
        "style_corpus": {"sub": _style.get("sub"), "picks": _style.get("picks") or [],
                         "examples_n": len(_style.get("examples") or []),
                         "patterns": _style.get("patterns") or {},
                         # 2026-09-24: 语料是缓存的 → 回执必须能看出"这是复用的, 多久前的"
                         "cached": bool(_style.get("cached")),
                         "age_sec": _style.get("age_sec"),
                         "computed_at": _style.get("computed_at"),
                         "note": _style.get("note") or _style.get("error") or ""},
        # 2026-09-24: 这条线索要什么 (意图) —— 任务书按它给"该写 / 别写", draft_check 按它判失配
        "lead_intent": _intent,
        # §3.40: 他发这条想要什么 + 该做的动作 (任务书与 draft_check 共用同一套判据)
        "poster_intent": _poster,
        "draft_prompt": (draft_prompt(lead, l1, v["verdict"], v["reasons"], rules,
                                      publish=publish, refs=refs, style=_style,
                                      intent=_intent, poster=_poster)
                         if include_prompt else ""),
        "prompt_omitted": (not include_prompt),
        # 传了 draft → 按同一套规则复核 + 落库; 这里回执给调用方
        "draft_check": own_check,
        # G8a (2026-09-19): 原字段名叫 draft_saved, 但语义是"**本次调用写入了吗**";
        #   实测同响应里出现 draft_saved=false **同时**带着 outreach_draft (那是上一次
        #   调用存下的稿) —— 读的人以为"有草稿却没保存", 自相矛盾。
        #   现: draft_written = 本次调用是否写入 (权威名); draft_stored = 该交付行当前
        #   是否存有草稿 (与本次调用无关); draft_saved 保留一版作**兼容别名**。
        # 抄了任务书标记 → 已自动剥掉 (剥了什么原样回传; 存的是剥后的版本)
        "draft_sanitized": ({"changed": bool(_san.get("changed")),
                             "stripped": _san.get("stripped") or []} if own else None),
        "draft_written": bool(saved),
        "draft_stored": bool((lead.get("outreach_draft") or "").strip()),
        "draft_saved": bool(saved),   # [deprecated] = draft_written; 下版删除
        "draft_saved_deprecated": ("draft_saved 已更名为 draft_written (同值); "
                                  "draft_stored 才表示「当前是否存有草稿」"),
        # agent/用户写的那版 (app 卡片优先显示; 没有则用 drafts[] 兜底)
        "outreach_draft": (lead.get("outreach_draft") or None),
        "draft_source": ("agent" if (lead.get("outreach_draft") or "").strip()
                         else ("template" if drafts else "none")),
        # 2026-09-23 (§3.20, owner 的号被封之后): 把**该版块的评论移除率**和**账号熔断状态**
        #   摆在回执里 —— 数据一直有 (sub_safety.c_removal_rate), 只是从没出现在决策点上。
        "risk": _sub_risk(l1),
        "pause": _pause_of(api_key),
        # 2026-09-23 (第 3 条): 冷号触达节流 (每天 ≤2 条 / 同 sub ≤1 条 / 间隔 ≥30 分钟)
        "throttle": _throttle_of(api_key, sub),
        "layers": {
            "L1_sub": l1,
            "L2_thread": l2,
            "L3_draft": l3,
            "L4_account": {"filled": bool(l4.get("reddit_username")), **l4},
        },
        "evidence_level": {
            # G8e (2026-09-19): 原为**写死**的"关键词命中(服务端评分)" —— 对人工
            #   判定的线索是错的 (服务端从不打分)。现按 lead 的真实来源生成。
            "source_disposition": _disp["text"],
            "judged_by": _disp["judged_by"],
            "prescored": _disp["prescored"],
            "retrieval": "档案抽样(零凭据)",
            "engagement": "unknown (监控 P2b 上线后才有)",
            "outcome": "unknown (等人工标记或监控)",
        },
        "note": ("**逐条人工确认**: 草稿由你(或你的账号)决定发不发 —— 我们不代发。"
                 "抽样率只是参考权重, **不是安全保证**; 发前请再看一眼原帖。"),
    }

# ── 社区头部评论者 (2026-09-23 owner: "有一些用户有'前 1% 最受欢迎的评论者'的标签, 这些用户能找到吗?") ──
# 结论先说: **那个徽章本身拿不到** —— 它是 Reddit 侧的 achievement, 不在评论对象的字段里
#   (实测: 3 个 sub × 100 条原始档案行, 全文扫 "achievement/percent/badge/commenter" **零命中**;
#    档案的 author_flair_text 只带**社区用户 flair**, 例如 AITA 的 "Partassipant [1]")。
# 但"谁是这个社区里被点赞最多的人"这件事**我们自己的库就能算**: comment_store 有 1000 万条评论 +
#   真实 score。而且对我们更有用 —— 徽章是 Reddit 全站/滚动窗口的荣誉, 我们是**按你关心的社区 +
#   我们手里的真实赞数**算出来的。
# 口径写死 (确定性, 零模型, 零外部请求): 该 sub 内、条数 >= min_n 的作者, 按**总赞数**排;
#   过滤机器人/版主/[deleted]; 只给事实 (条数/总赞/均赞/最高赞/代表作), 不判断"值不值得合作"。
TOP_COMMENTER_MIN_N = 3
TOP_COMMENTER_LIMIT = 20
TOP_COMMENTER_BODY_CAP = 300
_BOT_AUTHOR_RE = re.compile(r"(automoderator|moderator|[-_ ]?bot$|^bot[-_])", re.I)


def top_commenters(sub: str, limit: int = TOP_COMMENTER_LIMIT, min_n: int = TOP_COMMENTER_MIN_N,
                   include_bots: bool = False, sort: str = "total", min_avg: float = 0.0) -> dict:
    """该社区的**头部评论者** (按我们手里的真实赞数) —— 用于"学这个社区里最会说话的人"。

    owner 2026-09-23: "有一些用户有'前 1% 最受欢迎的评论者'的标签, 这些用户能找到吗?"
    那个徽章拿不到 (见文件内注释: 档案原始字段里没有 achievement), 但**同一种人**可以用行为找出来:

      · 统计范围 = `comment_store` 里**该 sub 的全部存量评论** (含真实 score);
      · 门槛 `min_n` (默认 3 条) 防止"一条爆款"混进来;
      · 排序 = **总赞数** (并列按均赞); 机器人/版主默认剔除 (`include_bots=true` 可看);
      · 每个作者给一条**代表作** (该 sub 内他最高赞的那条, 含原文片段) —— 这才是能用来学语气的样本。

    **边界**: 只输出公开数据的事实 (作者名/条数/赞数/评论原文), 不提供 DM 名单、不代发、不判断
    "该不该联系他" —— 拿去私信拉客是 spam, 后果自负 (见 skill 的边界段)。
    """
    s = norm_sub(sub or "")
    if not s:
        return {"error": "sub 不能为空", "hint": "pass the subreddit name without r/"}
    lim = min(max(1, int(limit or TOP_COMMENTER_LIMIT)), 100)
    mn = max(1, int(min_n or TOP_COMMENTER_MIN_N))
    # 两种口径的差别 (实测: 纯按总赞会把"88 条 × 1.3 赞"的刷量号排到前面):
    #   sort=total → "谁在这个社区**最有影响力**" (总赞数, 含高频贡献者);
    #   sort=avg   → "谁的**单条**最被认可" (学语气用这个, 配 min_n>=5 更稳)。
    _by_avg = str(sort or "total").lower() == "avg"
    order_by = "av DESC, s DESC" if _by_avg else "s DESC, av DESC"
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    authors: list[dict] = []
    try:
        rows = c.execute(
            "SELECT author, COUNT(*) AS n, SUM(COALESCE(score,0)) AS s, "
            "  MAX(COALESCE(score,0)) AS mx, ROUND(AVG(COALESCE(score,0)), 1) AS av "
            "FROM comment_store WHERE lower(sub)=lower(?) AND author <> '' "
            "  AND author <> '[deleted]' "
            "GROUP BY author HAVING COUNT(*) >= ? AND AVG(COALESCE(score,0)) >= ? "
            "ORDER BY " + order_by + " LIMIT ?",
            (s, mn, float(min_avg or 0), lim * 3 if not include_bots else lim)).fetchall()
        for r in rows:
            d = dict(r)
            au = str(d.get("author") or "")
            if not include_bots and _BOT_AUTHOR_RE.search(au):
                continue
            authors.append({"author": au, "n": int(d.get("n") or 0),
                            "score_sum": int(d.get("s") or 0),
                            "score_max": int(d.get("mx") or 0),
                            "score_avg": float(d.get("av") or 0)})
            if len(authors) >= lim:
                break
        # 代表作: 选中的作者在该 sub 内赞数最高的一条 (一条 SQL 批量取, 再把每人第一条留下)
        names = [a["author"] for a in authors]
        best: dict = {}
        if names:
            ph = ",".join("?" * len(names))
            for r in c.execute(
                    "SELECT author, comment_id, post_id, score, body FROM comment_store "
                    "WHERE lower(sub)=lower(?) AND author IN (" + ph + ") "
                    "ORDER BY score DESC LIMIT " + str(max(20, lim * 5)),
                    tuple([s] + names)).fetchall():
                d = dict(r)
                a = str(d.get("author") or "")
                if a not in best:
                    best[a] = {"comment_id": d.get("comment_id"), "post_id": d.get("post_id"),
                               "score": int(d.get("score") or 0),
                               "url": ("https://www.reddit.com/r/%s/comments/%s/comment/%s/"
                                       % (s, d.get("post_id"), d.get("comment_id"))),
                               "body": str(d.get("body") or "")[:TOP_COMMENTER_BODY_CAP]}
        for a in authors:
            a["best"] = best.get(a["author"])
        # 2026-09-23 (owner: "这 4 人在哪些 sub 活跃"): 每个作者补一份**跨 sub 分布** ——
        #   注意这只反映**我们采集过的**社区 (零外部请求), 要看他真实的活跃面得用 commenter_profile。
        if names:
            ph2 = ",".join("?" * len(names))
            dist: dict = {}
            for r in c.execute(
                    "SELECT author, sub, COUNT(*) AS n, SUM(COALESCE(score,0)) AS s "
                    "FROM comment_store WHERE author IN (" + ph2 + ") "
                    "GROUP BY author, sub ORDER BY author, s DESC", tuple(names)).fetchall():
                d = dict(r)
                dist.setdefault(str(d.get("author")), []).append(
                    {"sub": d.get("sub"), "n": int(d.get("n") or 0), "score_sum": int(d.get("s") or 0)})
            for a in authors:
                a["subs_in_our_corpus"] = (dist.get(a["author"]) or [])[:6]
        total = None
        try:
            total = int(tuple(c.execute("SELECT COUNT(*) FROM comment_store WHERE lower(sub)=lower(?)",
                                        (s,)).fetchone())[0])
        except Exception:  # noqa: BLE001
            total = None
    except Exception as e:  # noqa: BLE001
        return {"error": "统计失败: %s" % str(e)[:120], "sub": s}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {
        "sub": s, "min_n": mn, "min_avg": float(min_avg or 0), "sort": ("avg" if _by_avg else "total"),
        "returned": len(authors), "corpus_comments": total,
        "authors": authors,
        "method": ("条数 >= %d (且均赞 >= %s) 的作者, 按**%s**排; 机器人/版主默认剔除。"
                   "赞数来自我们自己的评论快照 (comment_store), 不是 Reddit 的成就徽章。"
                   "口径差别: total=总赞数(谁最有影响力, 含高频贡献者); avg=均赞(谁的单条最被认可 —— "
                   "学语气建议 sort=avg 且 min_n>=5)。"
                   % (mn, min_avg or 0, "均赞" if _by_avg else "总赞数")),
        "boundary": ("只给公开事实 (作者名/条数/赞数/评论原文片段)。**不提供 DM 名单、不代发、不判断"
                     "该不该联系** —— 拿去做批量私信是 spam (Reddit 会封号), 后果自负。"),
        "why_not_badge": ("Reddit 的「前 1% 评论者」是 achievement, **不在**评论对象的字段里 "
                          "(实测档案原始行里没有 achievement/percent/badge 字段), 所以拿不到徽章本身; "
                          "这里给的是**行为等价物**: 用我们手里的真实赞数算出的该社区头部评论者。"),
    }

