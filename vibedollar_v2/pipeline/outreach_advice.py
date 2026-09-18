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

import re

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub

# ── 结论 ──────────────────────────────────────────────────────────────────
V_OK = "can_reply"        # 可以回
V_CARE = "careful"        # 谨慎回
V_NO = "dont_reply"       # 别回

DRAFT_MAX_WORDS = 18
DRAFT_VARIANTS = 6        # 每形态 6 条 (2026-09-14 owner: 别每张卡都是同一句)

# L1 阈值 (评论移除率 —— 主口径; 写在一处便于调)
C_RATE_CARE = 0.15        # ≥15% → 谨慎
C_RATE_HARD = 0.30        # ≥30% → 谨慎(强) / 建议换地方
L4_KARMA_WARN = 50        # 低于此值 AutoMod 门槛常拦 (自填数据, 仅提示)

# ── L3 词表 (纯规则, 命中即扣) ─────────────────────────────────────────────
_PITCH = ("check out", "checkout", "our product", "our tool", "our app", "our saas",
          "try our", "we built", "i built", "we launched", "my product", "sign up",
          "signup", "dm me", "link in", "free trial", "discount", "promo code",
          "buy now", "limited offer", "affiliate")
_CLICKBAIT = ("you won't believe", "you wont believe", "one trick", "secret trick",
              "mind blown", "game changer", "must see", "insane", "life changing")
_VALUE_MARKERS = ("?", "happy to", "we hit", "been through", "what worked", "we ran into",
                  "good point", "curious", "how did you", "what made you",
                  "finally worked", "eventually worked", "we tried")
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
        {"k": "no_pitch", "ok": not any(p in low for p in _PITCH), "note": "不含推销句式"},
        {"k": "no_clickbait", "ok": not any(c in low for c in _CLICKBAIT), "note": "不含点击诱饵"},
        {"k": "no_shouting", "ok": caps <= max(3, int(len(t) * 0.30)), "note": "不是全大写"},
        {"k": "emoji", "ok": emojis <= 1, "note": f"emoji {emojis} 个 (≤1)"},
        {"k": "value_first", "ok": any(m in low for m in _VALUE_MARKERS),
         "note": "先帮到人(提问或分享经验)"},
        # 第 8 条 (2026-09-15 决策 #3): 禁"代为审阅/制作/赠送" —— 与 no_pitch 分工不同:
        # no_pitch 管"推销自家产品", 这条管"把自己变成免费服务方"。
        {"k": "no_service_offers", "ok": not _SERVICE_OFFER_RE.search(t),
         "note": "不承诺代为审阅/制作/赠送"},
    ]
    bad = [c for c in checks if not c["ok"]]
    return {"pass": not bad, "checks": checks, "warn_n": len(bad),
            "failed": [c["k"] for c in bad]}


# ── 草稿模板 (零 LLM: 2 形态 × 6 变体; 全部预先通过 L3 自检) ─────────────────
# 2026-09-14 (owner: "所有草稿都是同一句话"): 从 3 条扩到 6 条, 且 **UI 按线索 id
# 轮转默认变体** (不是每张卡都取 [0]) —— 同一屏不会出现两句一模一样的草稿。
# 语言: Reddit 上回帖就是英文, 所以草稿是英文; UI 会显式标注"英文草稿", 避免
# 被当成界面语言错乱 (界面本身的文案全部走 i18n)。
_DRAFTS = {
    "post": [   # 帖下评论
        {"text": "What does your current setup look like? Happy to share what finally worked for us.",
         "why_code": "ask_first"},
        {"text": "We hit the same wall last year. Automating the intake step was what moved it.",
         "why_code": "share_exp"},
        {"text": "Been through this. The fix turned out smaller than we expected — want the details?",
         "why_code": "offer_details"},
        {"text": "How are you handling this today? We tried three approaches before one stuck.",
         "why_code": "ask_current"},
        {"text": "Same problem here. What ended up helping you get past it?",
         "why_code": "empathize_ask"},
        {"text": "Curious what made you pick that route — we went the other way and learned a lot.",
         "why_code": "curious_other"},
    ],
    "comment": [  # 评论下回复评论
        {"text": "Good point. What made you go that way instead of keeping it manual?",
         "why_code": "agree_ask"},
        {"text": "We tried it that way too. What eventually worked was shrinking the first step.",
         "why_code": "agree_share"},
        {"text": "Curious how you measure that? We ran into the same question and settled on a proxy.",
         "why_code": "ask_measure"},
        {"text": "That matches what we saw. Which part gave you the most trouble in practice?",
         "why_code": "confirm_ask"},
        {"text": "Fair. We ended up splitting it in two — what made you keep it whole?",
         "why_code": "agree_split"},
        {"text": "Interesting — did that hold up once it got real traffic? We had to rethink ours.",
         "why_code": "probe_traffic"},
    ],
}

# why_code 用于给用户解释"为什么这样写"(界面按语言渲染); why 的中文散文一律不进返回体
# (R14: 服务端只回 code+参数) —— 与 CODES 同样的契约, 由测试断言两边齐备。
DRAFT_WHY_CODES = ["ask_first", "share_exp", "offer_details", "ask_current",
                   "empathize_ask", "curious_other", "agree_ask", "agree_share",
                   "ask_measure", "confirm_ask", "agree_split", "probe_traffic"]


def drafts_for(form: str) -> list[dict]:
    """草稿变体 (form: 'post' = 帖下评论 / 'comment' = 评论下回复)。"""
    return list(_DRAFTS.get(form) or _DRAFTS["post"])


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
    for _g, _label in (("gate_account_age", "账号年龄"), ("gate_karma", "karma")):
        if _g in (rules.get("gates") or {}):
            out.append("- 门槛: %s ≥ %s" % (_label, rules["gates"][_g]))
            _hit = True
        elif _g in (rules.get("gates_stated") or []):
            out.append("- 门槛: %s **有要求但归档没给具体数值** —— 无法核对, 保守一点"
                       % _label)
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


def draft_prompt(lead: dict, l1: dict | None, verdict: str,
                 reasons: list | None = None, rules: dict | None = None) -> str:
    """给 agent 的写作任务书 (纯文本)。含: 线索上下文 + 该社区规则要点 + 8 条硬约束 + 12 句范例。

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
    if rules:
        out.append("")
        _add_rules_brief(out, rules, l1)
    out.append("")
    out.append("【硬约束 (写完请自检; 也可把成稿放进 draft 参数让服务端复核)】")
    for _i, _r in enumerate(DRAFT_RULES, 1):
        out.append("%d. %s" % (_i, _r))
    out.append("")
    out.append("【范例 —— 全部通过自检; **不要照抄**, 按上面这条线索改写】")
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
           "gate_evidence": {}, "enforcement_notes": [], "scope": None}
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
    out["available"] = bool(raw) and not out["missing"]
    out["source"] = "rules_api" if out["available"] else (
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
        _need = _rv.get("gates") if isinstance(_rv.get("gates"), dict) else {}
        _stated = _rv.get("gates_stated") or []
        _have = {"gate_account_age": _as_int((l4 or {}).get("reddit_account_age_days")),
                 "gate_karma": _as_int((l4 or {}).get("reddit_karma"))}
        _unver: list[str] = []
        for _code in GATE_CODE_FIELD:
            _n = _as_int(_need.get(_code))
            if _n is None:
                if _code in _stated:
                    _unver.append(_code)     # 归档说"有门槛"但没给数值("stated")
                continue                     # 该 sub 根本没这条门槛
            _h = _have.get(_code)
            if _h is None:
                _unver.append(_code)         # 客户没填这一项 → 无法核对(**不猜**)
            elif _h < _n:
                blockers.append({
                    "code": "acct_age_block" if _code == "gate_account_age"
                            else "karma_block",
                    "need": _n, "have": _h})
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
               "checked_at": None, "stale": True, "thread_known": False}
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
            "SELECT thread_removed, thread_locked, thread_archived, thread_over18, "
            "thread_stickied, thread_distinguished, thread_dup_hit, thread_checked_at, "
            "comment_id, kw, subreddit, id FROM lead_pool "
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
        c.execute("UPDATE delivered_log SET outreach_draft=? WHERE id=?",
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


def advise(api_key: str, delivered_id: int, draft: str = "",
           include_body: bool = True) -> dict:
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
    drafts = drafts_for(form)
    l3 = l3_check(drafts[0]["text"]) if drafts else None
    # 交稿: 传了 draft = 复核 + 落库 (app 卡片会优先显示它)
    own = str(draft or "").strip()
    own_check = l3_check(own) if own else None
    saved = save_draft(delivered_id, own) if own else False
    if saved:
        lead["outreach_draft"] = own
    v = build_verdict(l1, l2, l3, l4, rules)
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
        # 默认取哪一条: 按线索 id 轮转 —— 同一屏不会每张卡都是同一句
        "draft_start": draft_start_index(delivered_id, len(drafts)),
        # 2026-09-14 owner 定调: **草稿由 agent 写** —— 服务端零 LLM, 只给任务书:
        # 线索上下文 + 7 条硬约束 + 12 句通过自检的范例 (few-shot)。
        "draft_prompt": draft_prompt(lead, l1, v["verdict"], v["reasons"], rules),
        # 传了 draft → 按同一套规则复核 + 落库; 这里回执给调用方
        "draft_check": own_check,
        "draft_saved": bool(saved),
        # agent/用户写的那版 (app 卡片优先显示; 没有则用 drafts[] 模板兜底)
        "outreach_draft": (lead.get("outreach_draft") or None),
        "draft_source": "agent" if (lead.get("outreach_draft") or "").strip() else "template",
        "layers": {
            "L1_sub": l1,
            "L2_thread": l2,
            "L3_draft": l3,
            "L4_account": {"filled": bool(l4.get("reddit_username")), **l4},
        },
        "evidence_level": {
            "source_disposition": "关键词命中(服务端评分) — 不是人工筛选",
            "retrieval": "档案抽样(零凭据)",
            "engagement": "unknown (监控 P2b 上线后才有)",
            "outcome": "unknown (等人工标记或监控)",
        },
        "note": ("**逐条人工确认**: 草稿由你(或你的账号)决定发不发 —— 我们不代发。"
                 "抽样率只是参考权重, **不是安全保证**; 发前请再看一眼原帖。"),
    }
