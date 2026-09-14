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
    "**不要全大写**, emoji 至多 1 个",
    "**贴合这条线索**: 用对方帖子里/评论里的**具体处境**换掉泛泛的说法 (这是模板做不到的地方)",
]


DRAFT_BODY_EXCERPT = 4000   # 任务书里的正文摘录上限 (回执 body 给全文 ≤40000, 同 vibe_leads);
                            # 摘录只是让任务书自洽 —— 同一响应里也带全文, 调用方要更多可直接取 body。
DRAFT_BODY_CAP = 40000      # 回执 body 上限 (Reddit selftext 官方上限, 与 vibe_leads 同口径)


def draft_prompt(lead: dict, l1: dict | None, verdict: str,
                 reasons: list | None = None) -> str:
    """给 agent 的写作任务书 (纯文本)。含: 线索上下文 + 7 条硬约束 + 12 句范例。"""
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


# ── 判定合成 (L1+L2+L3+L4 → 一个结论) ──────────────────────────────────────
# **稳定 code**: 服务端只回 code + 参数, 由调用方按语言渲染 (仓库 R14: 服务端文案
# 按语言取)。前端 `site/js/app-texts.js` 里有 `out.r.<code>` 的 zh/en 两份;
# 改动任一 code 都等于契约变更, `_tools/test_outreach_advice.py` 会断言两边一致。
CODES = {
    "blockers": ["thread_removed", "thread_locked", "thread_archived",
                 "dup_delivered", "restrict_commenting"],
    "reasons": ["over18", "mod_post", "c_rate_hard", "c_rate_care", "flair_required",
                "karma_low", "l3_failed"],
    "unknowns": ["l2_stale", "l2_unchecked", "l1_missing", "l1_rate_missing",
                 "l1_low_sample", "l4_missing"],
}


def build_verdict(l1: dict | None, l2: dict, l3: dict | None, l4: dict | None) -> dict:
    """四层 → {verdict, blockers[], reasons[], unknowns[]} (**code + 参数, 无散文**)。

    顺序即优先级: L2 一票否决 → L1 政策门槛 → L1 移除率 → 数据缺失 → L4 门槛。
    任何"没数据"都**降级**为 谨慎回 并写进 unknowns —— 不许拿未知当安全。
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

    if blockers:
        verdict = V_NO
    elif unknowns or reasons:
        verdict = V_CARE
    else:
        verdict = V_OK
    return {"verdict": verdict, "reasons": reasons, "blockers": blockers,
            "unknowns": unknowns}


_VERDICT_ZH = {V_OK: "可以回", V_CARE: "谨慎回", V_NO: "别回"}


# ── 组装 (给 MCP 工具) ────────────────────────────────────────────────────

def _conn():
    return db_conn()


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
        lp = c.execute(
            "SELECT thread_removed, thread_locked, thread_archived, thread_over18, "
            "thread_stickied, thread_distinguished, thread_dup_hit, thread_checked_at, "
            "comment_id, kw, subreddit FROM lead_pool WHERE api_key=? AND url=? LIMIT 1",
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
        return {"ok": False, "error": "lead not found for this account",
                "hint": "check the lead_id (it must be a delivered_log id of your account)"}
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
    form = draft_form_for(lead)
    drafts = drafts_for(form)
    l3 = l3_check(drafts[0]["text"]) if drafts else None
    # 交稿: 传了 draft = 复核 + 落库 (app 卡片会优先显示它)
    own = str(draft or "").strip()
    own_check = l3_check(own) if own else None
    saved = save_draft(delivered_id, own) if own else False
    if saved:
        lead["outreach_draft"] = own
    v = build_verdict(l1, l2, l3, l4)
    return {
        "ok": True,
        "lead_id": delivered_id,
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
        "draft_form": form,
        "draft_form_zh": "评论下回复评论" if form == "comment" else "帖下评论",
        "drafts": drafts,
        # 默认取哪一条: 按线索 id 轮转 —— 同一屏不会每张卡都是同一句
        "draft_start": draft_start_index(delivered_id, len(drafts)),
        # 2026-09-14 owner 定调: **草稿由 agent 写** —— 服务端零 LLM, 只给任务书:
        # 线索上下文 + 7 条硬约束 + 12 句通过自检的范例 (few-shot)。
        "draft_prompt": draft_prompt(lead, l1, v["verdict"], v["reasons"]),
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
