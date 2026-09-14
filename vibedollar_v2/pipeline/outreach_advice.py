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
DRAFT_VARIANTS = 3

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


# ── 草稿模板 (零 LLM: 2 形态 × 3 变体; 全部预先通过 L3 自检) ────────────────
_DRAFTS = {
    "post": [   # 帖下评论
        {"text": "What does your current setup look like? Happy to share what finally worked for us.",
         "why": "先问后给 —— 最安全, 也最容易聊起来"},
        {"text": "We hit the same wall last year. Automating the intake step was what moved it.",
         "why": "只分享经验, 一个字不提自己的产品"},
        {"text": "Been through this. The fix turned out smaller than we expected — want the details?",
         "why": "给价值 + 征求同意, 把主动权交给对方"},
    ],
    "comment": [  # 评论下回复评论
        {"text": "Good point. What made you go that way instead of keeping it manual?",
         "why": "接住对方的判断再追问 —— 不抢话"},
        {"text": "We tried it that way too. What eventually worked was shrinking the first step.",
         "why": "认同 + 补充经验, 不推销"},
        {"text": "Curious how you measure that? We ran into the same question and settled on a proxy.",
         "why": "用提问把对话接下去"},
    ],
}


def drafts_for(form: str) -> list[dict]:
    """草稿变体 (form: 'post' = 帖下评论 / 'comment' = 评论下回复)。"""
    return list(_DRAFTS.get(form) or _DRAFTS["post"])


def draft_form_for(lead: dict) -> str:
    """形态判定: 有 comment_id → 回评论('comment'); 否则 → 回帖('post')。"""
    return "comment" if str(lead.get("comment_id") or "").strip() else "post"


# ── 判定合成 (L1+L2+L3+L4 → 一个结论) ──────────────────────────────────────
def build_verdict(l1: dict | None, l2: dict, l3: dict | None, l4: dict | None) -> dict:
    """四层 → {verdict, reasons[], blockers[], unknowns[]}。

    顺序即优先级: L2 一票否决 → L1 政策门槛 → L1 移除率 → 数据缺失 → L4 门槛。
    任何"没数据"都**降级**为 谨慎回 并写进 unknowns —— 不许拿未知当安全。
    """
    reasons: list[str] = []
    blockers: list[str] = []
    unknowns: list[str] = []

    # ── L2: 这一条能不能回 (可一票否决) ──
    if l2.get("stale"):
        unknowns.append("这一条的存活状态是 %s 查的, 已过 1 天 TTL —— 发前请现查一次"
                        % (l2.get("checked_at") or "更早"))
    if l2.get("removed"):
        blockers.append("这条帖/评论**已被移除** —— 回在这里没人看得到")
    if l2.get("locked"):
        blockers.append("这条帖**已锁定** —— 无法新增评论")
    if l2.get("archived"):
        blockers.append("这条帖**已归档** —— 无法新增评论")
    if l2.get("dup_delivered"):
        blockers.append("**已有另一位客户拿到并可能回帖**同一条 —— 避免自家重复触达")
    if l2.get("over18"):
        reasons.append("该帖标记 18+ —— 你的账号设置需允许")
    if l2.get("stickied") or l2.get("distinguished"):
        reasons.append("这是版主/公告帖 —— 在下面回帖推广极易被处理")

    # ── L1: 社区背景 (门槛 + 移除率) ──
    if not l1 or l1.get("known") is False:
        unknowns.append("该 sub 的安全抽样还没就绪 (后台每 30 轮抽 1 个) —— 没有数据不等于安全")
    else:
        if l1.get("restrict_commenting"):
            blockers.append("该社区**限制评论**(需已被批准才能发言)")
        c_rate = l1.get("comment_removal_rate")
        if c_rate is None:
            unknowns.append("该 sub 的评论移除率暂缺")
        elif c_rate >= C_RATE_HARD:
            reasons.append("该 sub 评论移除率 **%.0f%%** (很严) —— 建议换一个社区说同一件事"
                           % (c_rate * 100))
        elif c_rate >= C_RATE_CARE:
            reasons.append("该 sub 评论移除率 %.0f%% (偏严) —— 措辞再像路人聊技术一点"
                           % (c_rate * 100))
        if (l1.get("link_flair_enabled") and not l1.get("restrict_posting")):
            reasons.append("该社区发帖需选 flair (回帖不需要, 但你迟早会发帖)")
        if l1.get("confidence") == "low":
            unknowns.append("该 sub 样本量 < 30 —— 移除率只作参考")

    # ── L3: 内容 (权重最高, 我们能控) ──
    if l3 is not None and not l3.get("pass"):
        reasons.append("草稿自检未过: " + ", ".join(l3.get("failed") or []))

    # ── L4: 账号 (自填; 缺了只提示) ──
    if not l4 or not l4.get("reddit_username"):
        unknowns.append("账号信息未填 (用户名/karma/年龄) —— 无法判断门槛, 建议补上")
    else:
        karma = l4.get("reddit_karma")
        if karma is not None and int(karma) < L4_KARMA_WARN:
            reasons.append("你的账号 karma %s 偏低 —— AutoMod 门槛常拦低 karma 号" % karma)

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


def record_lead_state(delivered_id: int, api_key: str) -> dict | None:
    """按 **delivered_log.id + 归属** 读这条交付线索 + 它所在帖/评论的现查状态 (L2)。

    为什么用 delivered_log.id: app 手上的就是它 (`vibe_delivered` 返回 `delivered_id`,
    `vibe_mark_leads` 也按这个 id 落 `outcome`) —— 与既有契约一致。
    `lead_pool.thread_*` 是 **P1 批量精确校验**写的缓存 (TTL 1 天); 这里**不发外部请求**
    (MCP 请求路径不许现拉外部 API, §10.3)。
    """
    c = _conn()
    try:
        r = c.execute(
            "SELECT id, url, post_id, title, subreddit, ts FROM delivered_log "
            "WHERE id=? AND api_key=?", (delivered_id, api_key)).fetchone()
        if not r:
            return None
        url = r[1] or ""
        out = {"delivered_id": delivered_id, "url": url, "post_id": r[2] or "",
               "title": r[3] or "", "subreddit": r[4] or "", "ts": r[5] or "",
               "comment_id": "", "kw": "",
               "removed": None, "locked": None, "archived": None, "over18": None,
               "stickied": None, "distinguished": None, "dup_delivered": False,
               "checked_at": None, "stale": True, "thread_known": False}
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


def advise(api_key: str, delivered_id: int) -> dict:
    """组装一次完整建议 (零外部请求: L1/L2 全部读缓存)。"""
    from vibedollar_v2.pipeline import sub_safety as _ss
    lead = record_lead_state(delivered_id, api_key)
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
    v = build_verdict(l1, l2, l3, l4)
    return {
        "ok": True,
        "lead_id": delivered_id,
        "url": lead.get("url") or "",
        "title": lead.get("title") or "",
        "sub": lead.get("subreddit") or "",
        "verdict": v["verdict"],
        "verdict_zh": _VERDICT_ZH.get(v["verdict"], v["verdict"]),
        "reasons": v["reasons"],
        "blockers": v["blockers"],
        "unknowns": v["unknowns"],
        "draft_form": form,
        "draft_form_zh": "评论下回复评论" if form == "comment" else "帖下评论",
        "drafts": drafts,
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
