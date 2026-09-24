"""触达监控 P2b (§12): 自动发现用户是否真的发了 + 存活复查 + 已发送登记。

文档: docs/outreach-assistant-project-20260913.md §12(监控) / §10.7(频率) / §13.4(列)
零凭据(实测 2026-09-13): Arctic Shift
  · `/comments/search?author=<用户名>&after=<上次>&sort=asc&limit=100` —— 近实时(2–4 分钟,
    4/4 命中), 且 `after` 只取**增量** (limit 上限 = 100, 无 offset)
  · `/comments/ids?ids=` —— 批量 100 个/请求, 用于存活复查
  · `/comments/search?link_id=t3_<post>` —— 数"有没有人回他" (互动)

写 `delivered_log` 的 outreach_* 八列 (+ outcome='contacted' 若为空 —— owner 定案"自动写")。

**红线 (§12.6)**: 只查用户**自己给我们的用户名**; 只与**他自己领过的线索**匹配;
只读不互动; 查不到就标 `unknown`, **不编造**。
"""

from __future__ import annotations

import re
import time
import urllib.parse

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub

# ── 频率 (§10.7 定稿) ──────────────────────────────────────────────────────
DISCOVER_EVERY_HOURS = 6          # 每个用户每 6 小时发现一次 (≈80 请求/天 @20 活跃用户)
DISCOVER_WINDOW_DAYS = 7          # 首次/断档时回看窗口
DISCOVER_LIMIT = 100              # 档案上限 (实测 100 = 单页上限)
DISCOVER_MAX_PAGES = 5            # 一轮最多翻 5 页 (=500 条评论), 防话痨账号吃掉整轮预算
DISCOVER_SAFETY_S = 7200          # 游标**回退** 2 小时再取增量: 档案索引有延迟,
                                  #   卡在"当下"会永久跳过刚发但还没被收录的评论 (重复取无害:
                                  #   _write_match 有 `outreach_comment_id=''` 的对称守卫, 幂等)
RECHECK_TTL = 86400               # 存活复查 TTL = 1 天
RECHECK_STEPS_DAYS = (1, 3, 7)    # T+24h / 72h / 7d
RECHECK_BATCH = 100               # ids 批量
MAX_USERS_PER_RUN = 20
RECHECK_MAX_PER_RUN = 500

# ── 账号安全熔断 (2026-09-23, owner 的号被封之后定的第一道闸) ────────────────
# 由来: 新号 + 在"评论移除率 44%"的版块回推广向评论 → 评论被删 → 反复被删 + 零正常
#   历史 = 垃圾账号指纹 → 账号级封禁。**反复被删是封号的前兆, 必须在第 2 条就停下来。**
PAUSE_REMOVED_N = 2        # 同一 Reddit 账号 7 天内被移除 ≥2 条触达
PAUSE_WINDOW_DAYS = 7      # 熔断统计窗口 (与 pause_state/文档口径一致, 窗口在 Python 里算)
PAUSE_HOURS = 48           # → 暂停该账号的触达建议 48 小时 (自最近一条被移除起算)

# ── 触达节流 (2026-09-23, 第 3 条): 冷号一天只能发这么点 ────────────────────
# 新号一天内连发多条推广向评论 = 最典型的 spam 指纹 (即使每条都不带链接)。
THROTTLE_COLD_KARMA = 50      # karma < 50  或
THROTTLE_COLD_AGE_DAYS = 30   # 账号年龄 < 30 天 → 视为"冷号", 受节流
THROTTLE_MAX_PER_DAY = 2      # 冷号: 每天最多 2 条触达
THROTTLE_MAX_PER_SUB_DAY = 1  # 冷号: 同一个 sub 每天最多 1 条
THROTTLE_MIN_GAP_MIN = 30     # 冷号: 两条之间至少隔 30 分钟

# 存活状态 (outreach_state 取值)
S_ALIVE = "alive"
S_REMOVED = "removed"             # 被 mod/AutoMod 移除
S_SELF = "self_deleted"           # 作者自己删
S_UNKNOWN = "unknown"

# ── 作者归属 (2026-09-24 §3.39 owner: "这个号没被禁吧" → 修熔断漏判) ──────────────
# 评论被移除后，档案里 `author` 会变成 `[deleted]`（实测: 该账号 2 条触达就是
# body=[removed] + author=[deleted]）。而熔断/节流都按 `outreach_author` 计数 ——
# 于是**最该拦的场景**（这一类）永远数不到: 实测 7 天内 2 条被移除，`removed_7d` 还是 0。
# 口径: 发现路径本来就只按**当前用户名**搜（`fetch_author_comments(username)`），
#   所以作者被抹掉时，归属仍然是确定的 —— 存**我们查询的那个用户名**，而不是 `[deleted]`。
#   `outreach_author_src` 如实记下这个事实（'query' = 档案当时没给出可用作者 = 这条被移除得更彻底/更早），报告/统计都用得到。
# ⚠️ 更正 (owner 2026-09-24 一手观察推翻我原先的推断): 那两条其实是**版主手动删的**, 不是平台删的。
#   所以「档案把作者也抹了」**不能推出是谁删的** —— 档案对被移除的评论就是会一并抹掉作者;
#   而公开 API 根本不填 banned_by / mod_reason_title / mod_reports, 拿「这些字段为空」论证
#   「不是版主删的」是无效证据 (我自己就犯过这个错, 记在 §3.39)。这条路径只能回答「被移除了」。
UNKNOWN_AUTHORS = ("", "[deleted]", "[removed]", "deleted", "removed")
SRC_AUTHOR = "author"          # Reddit 如实返回的作者
SRC_QUERY = "query"            # 档案没给出可用作者 → 用查询的用户名归属 (不代表谁删的)


def author_for_store(queried: str, returned: str) -> tuple:
    """决定写进 outreach_author 的值与来源标记 → `(author, src)`。

    为什么不能原样存 `[deleted]`: 熔断（7 天 ≥2 条被移除 → 停 48h）与冷号节流都按
    `outreach_author` 计数，存 `[deleted]` 等于把这批**全漏掉**（实测 2/2 —— 而那两条还是版主删的）。
    反过来也不能一律存查询名: 只有当 Reddit **没给出可用作者**时才回填，
    真作者可用时如实保留（否则"这条在档案里已经被抹了"这个事实就丢了）。
    口径别越界: 回填只解决**计数归属**，**不表示是谁删的**（版主删 / 平台删，档案分不出）。
    """
    r = str(returned or "").strip()
    if r.lower() in UNKNOWN_AUTHORS:
        return str(queried or "").strip(), SRC_QUERY
    return r, SRC_AUTHOR


def _conn():
    return db_conn()


def _one(row):
    if row is None:
        return None
    try:
        return row[0]
    except Exception:  # noqa: BLE001
        try:
            return list(row.values())[0]
        except Exception:  # noqa: BLE001
            return None


def _strip_kind(x) -> str:
    """去 t1_/t3_ 前缀 (不可用 lstrip —— 字符集语义会剥坏 base36 id)。"""
    s = str(x or "").strip()
    low = s.lower()
    for p in ("t1_", "t3_", "t4_", "t6_"):
        if low.startswith(p):
            return s[3:]
    return s


# ── 纯函数 (可单测) ────────────────────────────────────────────────────────

def classify_state(row: dict) -> str:
    """评论对象 → 存活状态。区分"被删"与"自己删" (§7 的存活率要用)。"""
    body = (row.get("body") or "").strip()
    if body == "[removed]":
        return S_REMOVED
    if body == "[deleted]":
        return S_SELF
    if (row.get("removal_reason") or "").strip():
        return S_REMOVED
    if body:
        return S_ALIVE
    return S_UNKNOWN


def match_comments(comments: list[dict], leads: list[dict]) -> list[dict]:
    """把"按用户名取回的评论"匹配到"该用户已交付的线索"。

    leads: [{id, post_id, comment_id, url}]
      · 帖级线索: 评论的 `link_id == t3_<post_id>` 即命中 (在该帖下发了评论)
      · 评论级线索: 评论的 `parent_id == t1_<comment_id>` 即命中 (回复了那条评论)
    返回 [{lead_id, comment_id, form, posted_at, state}] (纯函数, 便于单测)。
    """
    by_post: dict[str, dict] = {}
    by_cid: dict[str, dict] = {}
    for l in leads or []:
        pid = _strip_kind(l.get("post_id") or "")
        if pid:
            by_post.setdefault(pid, l)
        cid = _strip_kind(l.get("comment_id") or "")
        if cid:
            by_cid.setdefault(cid, l)
    out: list[dict] = []
    for c in comments or []:
        cid = _strip_kind(c.get("id") or "")
        if not cid:
            continue
        lid = _strip_kind(c.get("link_id") or "")
        par = _strip_kind(c.get("parent_id") or "")
        # 先看"是不是回复了那条线索评论" (评论级线索的精确语义), 再看"是不是在同帖里"
        # (帖级线索, 或评论级线索但他在同帖另起了一条评论 —— 同样算触达)
        lead = by_cid.get(par) if par else None
        form = "comment"
        if lead is None:
            lead = by_post.get(lid)
            form = "post"
        if lead is None:
            continue
        out.append({"lead_id": lead.get("id"), "comment_id": cid, "form": form,
                    "posted_at": int(c.get("created_utc") or 0),
                    "state": classify_state(c), "score": int(c.get("score") or 0),
                    # 原始 author 一路带到写库，才能区分"档案没给出作者"与"作者就是他" (§3.39)
                    "raw_author": str(c.get("author") or "")})
    return out


def recheck_due_after(checked_at, posted_at, step_days: int = 1) -> bool:
    """是否该复查 (纯函数): 距上次检查 >= step 且距发布 >= step 天。

    节奏: T+24h / 72h / 7d (§10.7) —— 用"发布时间 + 阶梯"判断, 不因漏跑而堆积。
    """
    now = time.time()
    if not posted_at:
        return False
    try:
        age_days = (now - int(posted_at)) / 86400.0
    except Exception:  # noqa: BLE001
        return False
    if age_days < step_days:
        return False
    if checked_at is None:
        return True
    try:
        if isinstance(checked_at, (int, float)):        # epoch 秒 (测试/CLI 直接传数字)
            ts = float(checked_at)
        elif hasattr(checked_at, "timestamp"):
            ts = checked_at.timestamp()
        else:
            ts = time.mktime(time.strptime(str(checked_at)[:19], "%Y-%m-%d %H:%M:%S"))
    except Exception:  # noqa: BLE001
        return True
    return (now - ts) >= RECHECK_TTL


# ── 档案取数 ──────────────────────────────────────────────────────────────

def _get(url: str, timeout: int = 15):
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    return _asp._get(url, timeout=timeout, retries=1, wait_sec=3)


def fetch_author_comments(username: str, since_ts: int, limit: int = DISCOVER_LIMIT):
    """按用户名取**增量**评论 (after + sort=asc → 只回新增)。

    2026-09-25 (owner: "确定能通过账号正确跟踪就好了"): **失败返回 None**, 成功但为空返回 []。
    原来失败也返回 [] —— 调用方分不出"没新评论"和"档案挂了/限流", 照样推进游标 ⇒
    **那段时间的评论被永久跳过** (静默丢触达, 正是 §3.x 那类"沉默失败")。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    u = norm_sub(username)          # 容忍用户填 r/xxx 或 /u/xxx 写错
    u = u.lstrip("/")
    if u.lower().startswith("u/"):
        u = u[2:]
    if not u:
        return []
    url = (f"{_asp.ENDPOINT}/comments/search?author={urllib.parse.quote(u)}"
           f"&after={int(since_ts)}&sort=asc&limit={min(limit, DISCOVER_LIMIT)}")
    data = _get(url)
    if data is None:
        return None            # 取数失败 —— 调用方**不许**推进游标
    return list((data or {}).get("data") or [])


def fetch_ids(ids: list[str], retries: int = 1, wait_sec: int = 3) -> dict:
    """批量精确查 `/comments/ids` (100 个/请求)。

    2026-09-23 (监控时实测): 服务端到档案的读**会间歇性 ReadTimeout** (跑完一次 ~1 万条评论的
    补采之后尤其明显), 而这里原来只有 **1 次尝试** → 一次抖动就让调用方看到"一条都没查到"
    (养号复查把存活写成 unknown)。所以把重试次数做成参数, 关键路径 (养号/触达复查) 用 3 次。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    out: dict[str, dict] = {}
    clean = [_strip_kind(i) for i in (ids or []) if str(i).strip()]
    for i in range(0, len(clean), RECHECK_BATCH):
        chunk = [x for x in clean[i:i + RECHECK_BATCH] if x]
        if not chunk:
            continue
        data = None
        for _try in range(max(1, int(retries))):
            try:
                data = _asp._get(f"{_asp.ENDPOINT}/comments/ids?ids={','.join(chunk)}",
                                 timeout=20, retries=1, wait_sec=int(wait_sec))
            except TypeError:      # 老签名兼容
                data = _get(f"{_asp.ENDPOINT}/comments/ids?ids={','.join(chunk)}", timeout=20)
            if data:
                break
        if not data:
            continue
        for r in (data.get("data") or []):
            rid = _strip_kind(r.get("id") or "")
            if rid:
                out[rid] = r
    return out


def count_replies(post_id: str, our_comment_id: str, limit: int = 100) -> int | None:
    """数"有没有人回他": 同帖评论里 parent_id == t1_<我们的评论> 的条数 (1 个请求)。"""
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    pid = _strip_kind(post_id)
    cid = _strip_kind(our_comment_id)
    if not pid or not cid:
        return None
    data = _get(f"{_asp.ENDPOINT}/comments/search?link_id=t3_{pid}&limit={limit}", timeout=20)
    if not data:
        return None
    n = 0
    for r in (data.get("data") or []):
        if _strip_kind(r.get("parent_id") or "") == cid:
            n += 1
    return n


# ── 写库 ──────────────────────────────────────────────────────────────────

def _write_match(lead_id: int, cid: str, username: str, posted_at: int,
                 state: str, score: int, replies_n=None,
                 author_src: str = SRC_AUTHOR) -> None:
    """登记一次触达: 只写 `outreach_*` 这些**事实**列。

    `username` 是**写进 `outreach_author` 的归属**: 正常是档案返回的作者; 档案不给作者时由
    抹掉时由 `author_for_store()` 回填成我们查询的用户名 (`author_src='query'`) ——
    熔断/节流都按它计数, 存 `[deleted]` 会让「7 天 ≥2 条被移除 → 停 48h」漏判 (§3.39)。

    2026-09-23 (§3.18, owner 实测「刚确认的出现在已结束里」): **不再自动写 outcome**。
    原来"找到评论 → 自动标 contacted"，在现在的阶段模型下等于"一确认就进已结束"，
    于是「已发出 / 已回复」两个 tab 永远是空的 —— 而且它本身是**服务端替消费方做判定**，
    与"判定归消费方"相悖。标记结果仍由人/agent 用 `vibe_mark_leads` 做。
    """
    c = _conn()
    try:
        c.execute(
            "UPDATE delivered_log SET outreach_comment_id=?, outreach_author=?, "
            "outreach_author_src=?, "
            "outreach_state=?, outreach_posted_at=?, outreach_checked_at=now(), "
            "outreach_declared_at=COALESCE(outreach_declared_at, now()), "
            "outreach_score=?, outreach_replies_n=COALESCE(?, outreach_replies_n) "
            # 2026-09-23 (owner A 口径): 守卫与发现查询**对称** —— 声明路径写的是 NULL,
            #   旧数据里可能是空串; 用 COALESCE 才不会被那条''的行锁死 (§3.14)。
            "WHERE id=? AND COALESCE(outreach_comment_id,'')=''",
            (cid, username, str(author_src or SRC_AUTHOR), state,
             time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(posted_at or time.time())),
             score, replies_n, lead_id))
        # 2026-09-23 (§3.18): 这里**故意**不写 outcome —— 见 docstring。
        c.commit()
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[monitor] 登记失败 lead={lead_id}: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _mark_declared(lead_id: int, state=None) -> bool:
    """记一次**声明** (复制草稿 / agent 交付后 / 用户说"我发了"): 只动 declared_at。

    2026-09-23 (owner A 口径, §3.14): 声明 ≠ 已发出 —— `outreach_comment_id` /
    `outreach_posted_at` 只有**在帖里真找到你的评论**时才写。声明只让线索离开
    "待处理"进"待确认"; 重复声明保留**首次**声明时间 (待确认从哪天算起)。
    """
    c = _conn()
    try:
        c.execute(
            "UPDATE delivered_log SET "
            "outreach_declared_at=COALESCE(outreach_declared_at, now()), "
            "outreach_state=COALESCE(NULLIF(outreach_state, ''), ?), "
            "outreach_checked_at=COALESCE(outreach_checked_at, now()), "
            # 2026-09-23 (节流需要一个"谁发的"口径): 声明时补上**当前用户名** ——
            #   不然 outreach_author 为空, 按账号统计的节流/熔断会永远数不到这条。
            "outreach_author=COALESCE(NULLIF(outreach_author, ''), "
            "  (SELECT reddit_username FROM api_keys k WHERE k.api_key = delivered_log.api_key)) "
            "WHERE id=? AND COALESCE(outreach_comment_id, '')=''",
            (state, lead_id))
        c.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[monitor] 声明登记失败 lead={lead_id}: {e!r}", flush=True)
        return False
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def declare_sent(api_key: str, delivered_id: int) -> dict:
    """**声明已发** (零网络请求): 复制草稿 / agent 交付文案后调用 → 进"待确认"。

    owner 2026-09-23: "点击复制草稿就默认用户声明已发, 然后进入确认流程"。
    确认仍归监控腿 (按用户名增量发现 + mark_sent 即时核对): 只有真在帖里找到
    评论才写 `outreach_comment_id`/`outreach_posted_at` → "已发出·已确认", 计入 sent。
    声明**不计入** sent / 回复率分母 —— 否则价值证据自己失真。
    """
    c = _conn()
    try:
        r = c.execute("SELECT outreach_comment_id, outreach_declared_at, "
                      "       COALESCE(subreddit, '') AS sub "
                      "FROM delivered_log WHERE id=? AND api_key=?",
                      (int(delivered_id or 0), api_key)).fetchone()
        if not r:
            return {"ok": False, "error": "lead not found for this account"}
        if str(r[0] or "").strip():
            return {"ok": True, "declared": True, "confirmed": True, "state": "confirmed",
                    "note": "服务端已在这条帖里确认到你的评论 —— 已发出·已确认"}
        _th = outreach_throttle(api_key, str(dict(r).get("sub") or ""))
        if _th.get("limited"):
            return {"ok": False, "throttled": True, "error": "冷号触达节流",
                    "throttle": _th,
                    "note": ("先别发: " + "; ".join(_th.get("reasons") or []) +
                             "。新号一天连发多条 = 最典型的 spam 指纹 (2026-09-23 有号因此被封)")}
        if r[1]:
            return {"ok": True, "declared": True, "confirmed": False, "already": True,
                    "state": "declared",
                    "note": "此前已登记为待确认, 我们继续盯 (找到评论才算已发出)"}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not _mark_declared(int(delivered_id or 0)):
        return {"ok": False, "error": "登记失败"}
    return {"ok": True, "declared": True, "confirmed": False, "state": "declared",
            "note": "已登记为待确认 —— 服务端确认到帖里的评论后才会算已发出 (不计入 sent)"}


def _unregistered_leads(api_key: str, limit: int = 2000) -> list[dict]:
    """该用户"已交付但还没登记触达"的线索 (帖级用 post_id, 评论级用 lead_pool.comment_id)。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT d.id, d.post_id, d.url, d.subreddit, l.comment_id "
            "FROM delivered_log d LEFT JOIN lead_pool l "
            "  ON l.api_key = d.api_key AND l.url = d.url "
            # 2026-09-23: 与 _write_match 守卫同口径 (声明行 comment_id 为 NULL/空串)。
            "WHERE d.api_key=? AND COALESCE(d.outreach_comment_id,'')='' AND d.url <> '' "
            "ORDER BY d.id DESC LIMIT ?", (api_key, limit)).fetchall()
        out = []
        for r in rows:
            out.append({"id": _one(r), "post_id": r[1] or "", "url": r[2] or "",
                        "subreddit": r[3] or "", "comment_id": r[4] or ""})
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] _unregistered_leads 失败: {e!r}", flush=True)
        return []
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def _last_check(api_key: str):
    """发现游标 (增量发现的 `after`) —— **只有发现腿**能推进它。

    2026-09-23 修: 原来取 `MAX(delivered_log.outreach_checked_at)`, 但"声明/立即核对"
    也会写 `outreach_checked_at` → 用户点一次核对就把整个账号的发现窗口推到当下,
    **更早发但还没被发现的评论会被永久跳过** (静默丢触达)。
    现在优先读 `api_keys.outreach_discover_at` (只有 discover_user 写);
    该列为空时回落到旧的 MAX(checked_at) (一次性 bootstrap, 之后自然被覆盖)。
    """
    c = _conn()
    try:
        r = c.execute("SELECT outreach_discover_at FROM api_keys WHERE api_key=?",
                      (api_key,)).fetchone()
        cur = _one(r)
        if cur:
            return cur
        r = c.execute("SELECT max(outreach_checked_at) FROM delivered_log WHERE api_key=?",
                      (api_key,)).fetchone()
        return _one(r)
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


# ── 对外: 发现 / 登记 / 复查 ───────────────────────────────────────────────

def _advance_cursor(api_key: str, ts: float | None = None) -> None:
    """推进发现游标 —— 只允许**发现腿**调用 (2026-09-23)。

    为什么单独一列: 见 `_last_check` 的注释 —— 声明/核对不能动它, 否则会跳过更早的评论。
    2026-09-25: `ts` 可显式给**游标时间** —— 用"已见到的最后一条评论时间 - 安全回退"、
    而不是 `now()`: 卡在当下会跳过档案还没收录的评论; 无新评论时也要回退 DISCOVER_SAFETY_S。
    """
    c = _conn()
    try:
        if ts is None:
            ts = time.time() - DISCOVER_SAFETY_S
        _cur = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
        c.execute("UPDATE api_keys SET outreach_discover_at=? WHERE api_key=?", (_cur, api_key))
        c.commit()
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] 发现游标推进失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def discover_user(api_key: str, username: str | None = None,
                  lead_ids: list[int] | None = None) -> dict:
    """按用户名发现该用户的新触达 (1–2 请求) → 登记 outreach_*。"""
    from vibedollar_v2.pipeline import outreach_advice as _oa
    if not username:
        username = (_oa.account_profile(api_key) or {}).get("reddit_username") or ""
    username = str(username or "").strip()
    if not username:
        return {"api_key_tail": api_key[-6:], "skipped": "no_username"}
    leads = _unregistered_leads(api_key)
    if lead_ids:
        want = {int(x) for x in lead_ids}
        leads = [l for l in leads if int(l["id"]) in want]
    if not leads:
        return {"api_key_tail": api_key[-6:], "skipped": "no_unregistered_leads"}
    last = _last_check(api_key)
    since = int(time.time()) - DISCOVER_WINDOW_DAYS * 86400
    if last is not None:
        try:
            ts = (last.timestamp() if hasattr(last, "timestamp")
                  else time.mktime(time.strptime(str(last)[:19], "%Y-%m-%d %H:%M:%S")))
            since = max(since, int(ts) - 60)     # 留 1 分钟重叠, 防边界丢条
        except Exception:  # noqa: BLE001
            pass
    # 2026-09-25 (owner: "确定能通过账号正确跟踪就好了"): 三处硬化 ——
    #   ① **翻页取全**: 原来是单页 limit=100 + sort=asc, 窗口内超过 100 条时只回"最老的 100 条",
    #      游标却推到当下 ⇒ 后面的评论全丢 (话痨账号/7 天首扫都能撞上);
    #   ② **取数失败不推进游标**: 失败原来是 [] (和"没新评论"无法区分) + 无条件 `_advance_cursor`
    #      ⇒ 档案限流/超时那段时间的评论被永久跳过;
    #   ③ **游标停在最后一条评论 - 安全回退**, 不用 now(): 档案索引有延迟, 卡"当下"会跳过刚发
    #      还没收录的评论 (重复取无害 —— _write_match 的 `outreach_comment_id=''` 守卫幂等)。
    comments: list = []
    pages = 0
    fetch_failed = False
    _since = since
    while pages < DISCOVER_MAX_PAGES:
        page = fetch_author_comments(username, _since)
        if page is None:
            fetch_failed = True
            break
        pages += 1
        comments.extend(page)
        if len(page) < DISCOVER_LIMIT:
            break
        _newest = max([int(c.get("created_utc") or 0) for c in page] or [0])
        if not _newest or _newest <= _since:
            break
        _since = _newest       # 下一页从本页最后一条之后接着取
    if fetch_failed:
        return {"api_key_tail": api_key[-6:], "username": username, "fetch_failed": True,
                "fetched": len(comments), "pages": pages, "leads_unregistered": len(leads),
                "matched": 0, "wrote": 0, "since": since,
                "note": "档案取数失败 —— 游标**未推进**, 下一轮从同一位置重试"}
    _newest_seen = max([int(c.get("created_utc") or 0) for c in comments] or [0])
    # 游标只在这里推进 (成功取回之后) —— 声明/核对永远不动它
    _advance_cursor(api_key, (_newest_seen - DISCOVER_SAFETY_S) if _newest_seen else None)
    # 翻页重叠会带回同一条评论 → 按评论 id 去重再匹配 (否则 wrote 会重复计数)
    _seen_cid: set = set()
    uniq: list = []
    for c in comments:
        _cid = _strip_kind(c.get("id") or "")
        if _cid and _cid not in _seen_cid:
            _seen_cid.add(_cid)
            uniq.append(c)
    hits = match_comments(uniq, leads)
    wrote = 0
    for h in hits:
        rep = None
        lead = next((l for l in leads if str(l["id"]) == str(h["lead_id"])), None)
        if lead and lead.get("post_id"):
            rep = count_replies(lead["post_id"], h["comment_id"])   # 互动 (1 请求/新命中)
        _a, _src = author_for_store(username, h.get("raw_author"))
        _write_match(int(h["lead_id"]), h["comment_id"], _a, h["posted_at"],
                     h["state"], h.get("score") or 0, rep, author_src=_src)
        wrote += 1
    return {"api_key_tail": api_key[-6:], "username": username, "fetched": len(comments),
            "pages": pages, "leads_unregistered": len(leads), "matched": len(hits),
            "wrote": wrote, "cursor_at": int(_newest_seen - DISCOVER_SAFETY_S) if _newest_seen
            else int(time.time()) - DISCOVER_SAFETY_S, "since": since}


def mark_sent(api_key: str, delivered_id: int) -> dict:
    """立刻在**目标帖**里找他的评论 (1 请求, 不吃缓存) —— "声明 + 即时核对"。

    命中 → 登记 (comment_id/发布时间/存活状态/赞数/回复数) + 起存活时钟;
    没找到 → 记 `outreach_state='unknown'` + `outreach_declared_at` (待确认),
      **不写** `outreach_posted_at`/`comment_id` —— 交给下一轮按用户名发现。
    2026-09-23 (owner A 口径 §3.14): "已发出"只认评论证据, 声明不再是发出的证据。
    """
    from vibedollar_v2.pipeline import outreach_advice as _oa
    prof = _oa.account_profile(api_key) or {}
    username = str(prof.get("reddit_username") or "").strip()
    c = _conn()
    try:
        r = c.execute("SELECT id, url, post_id FROM delivered_log WHERE id=? AND api_key=?",
                      (delivered_id, api_key)).fetchone()
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not r:
        return {"ok": False, "error": "lead not found for this account"}
    if not username:
        return {"ok": False, "error": "reddit_username not set",
                "hint": "先在设置里填你的 Reddit 用户名, 我们才能替你确认是否发出"}
    post_id = _strip_kind(r[2] or "")
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    data = _get(f"{_asp.ENDPOINT}/comments/search?link_id=t3_{post_id}&limit={DISCOVER_LIMIT}",
                timeout=20) if post_id else None
    # 2026-09-25 (owner: 确定能通过账号正确跟踪): 取数失败 (None) 与"帖里没有他的评论"必须分开 ——
    #   失败时只记**声明** (那是用户的动作), 不写 state='unknown' (那是个"事实"结论, 而事实没取到)。
    if data is None and post_id:
        _mark_declared(delivered_id)
        return {"ok": True, "declared": True, "confirmed": False, "fetch_failed": True,
                "note": "档案取数失败 —— 已记为待确认 (状态未改动), 下一轮按用户名发现"}
    rows = list((data or {}).get("data") or [])
    mine = [x for x in rows
            if str(x.get("author") or "").strip().lower() == username.lower()]
    if not mine:
        _mark_declared(delivered_id, S_UNKNOWN)
        return {"ok": True, "found": False, "state": S_UNKNOWN, "declared": True,
                "note": "帖子里暂时没找到你的评论 (刚发可能要几分钟才进档案) —— 已登记为"
                        "待确认并继续盯; 确认到评论才算已发出"}
    mine.sort(key=lambda x: int(x.get("created_utc") or 0), reverse=True)
    top = mine[0]
    cid = _strip_kind(top.get("id") or "")
    rep = count_replies(post_id, cid)
    _write_match(delivered_id, cid, username, int(top.get("created_utc") or time.time()),
                 classify_state(top), int(top.get("score") or 0), rep)
    return {"ok": True, "found": True, "comment_id": cid,
            "state": classify_state(top), "score": int(top.get("score") or 0),
            "replies": rep,
            "permalink": f"https://www.reddit.com/r/{norm_sub(r[1] or '').split('/comments/')[0]}/comments/{post_id}/_/{cid}/"}


def parse_comment_permalink(url: str) -> tuple[str, str]:
    """从 Reddit 永久链接里解析 (post_id, comment_id) —— 纯函数, 便于单测。

    支持这些写法 (owner 2026-09-23 实测的那种是第二种):
      /r/<sub>/comments/<post>/<slug>/<cid>/
      /r/<sub>/comments/<post>/comment/<cid>/
      /comments/<post>/<slug>/<cid>
      纯 comment_id
    """
    s = str(url or "").strip()
    if s[:5].lower() == "http" or s[:4].lower() == "http":
        try:
            s = urllib.parse.urlparse(s).path
        except Exception:  # noqa: BLE001
            pass
    parts = [x for x in s.split("/") if x]
    if "comments" in parts:
        rest = parts[parts.index("comments") + 1:]
        post = rest[0] if rest else ""
        cands = [x for x in rest[1:]
                 if x.lower() != "comment" and re.match(r"^[A-Za-z0-9]{5,}$", x)]
        return post, (cands[-1] if cands else "")
    if parts and re.match(r"^[A-Za-z0-9]{5,}$", parts[-1]):
        return "", parts[-1]
    return "", ""


def pause_state(n_removed, last_removed, now=None) -> dict:
    """纯函数: 由"7 天内被移除条数 + 最近一条时间"算熔断状态 (便于单测)。"""
    now = now or time.time()
    if not n_removed or not last_removed:
        return {"paused": False, "removed_7d": int(n_removed or 0), "until": None,
                "hours_left": 0}
    try:
        if isinstance(last_removed, (int, float)):        # epoch 秒 (测试/CLI 传数字)
            ts = float(last_removed)
        elif hasattr(last_removed, "timestamp"):          # datetime (生产: PG 返回)
            ts = last_removed.timestamp()
        else:
            ts = time.mktime(time.strptime(str(last_removed)[:19], "%Y-%m-%d %H:%M:%S"))
    except Exception:  # noqa: BLE001
        return {"paused": False, "removed_7d": int(n_removed or 0), "until": None,
                "hours_left": 0}
    until = ts + PAUSE_HOURS * 3600
    left = max(0.0, (until - now) / 3600.0)
    return {"paused": bool(int(n_removed) >= PAUSE_REMOVED_N and left > 0),
            "removed_7d": int(n_removed),
            "until": time.strftime("%Y-%m-%d %H:%M", time.localtime(until)),
            "hours_left": round(left, 1)}


def outreach_pause(api_key: str) -> dict:
    """账号安全熔断 (按 **Reddit 账号** 算, 不是按 api_key 的人):

    统计该 api_key 下 `outreach_author` == 当前用户名的触达里, 7 天内 `removed` 的条数;
    ≥`PAUSE_REMOVED_N` → 暂停 `PAUSE_HOURS` 小时 (自最近一条被移除起算)。
    只认**当前用户名**: 换号后旧号的移除不牵连新号 (新号是新的指纹; 但换号本身就说明
    上一个号出过事 —— 仍建议先养号)。

    2026-09-24 (§3.39) **修漏判**: 档案对被移除的评论会连作者一起抹掉 —— 这类评论档案里 `author` 会变成
    `[deleted]`, 而归属列存的就是它 → `removed_7d` 恒为 0（实测: 7 天内 2 条被移除, 仍是 0）。
    现在归属列由 `author_for_store()` 写入**我们查询的用户名**（`outreach_author_src='query'`）,
    所以这条 SQL 不用改就数得到了; 顺带把 `removed_scrubbed` (其中档案把作者也抹掉的条数) 报出来, 让界面与巡检都看得见「这批被移除得连作者都没了」。
    ⚠️ 口径更正 (owner 一手观察): 那两条其实是**版主**删的 —— 这个数只说明「被移除得彻底」,
    **不能**推出是平台/站方删的 (详见 §3.39 的更正段)。

    窗口在 Python 里算 (`outreach_checked_at` 与 now 比) 而不是用 PG `interval`: 这样 sqlite
    夹具能跑**真逻辑**（§3.38 的教训: 只有真跑一遍才靠得住）。
    """
    c = _conn()
    try:
        u = c.execute("SELECT COALESCE(reddit_username, '') AS u FROM api_keys WHERE api_key=?",
                      (api_key,)).fetchone()
        uname = str(dict(u).get("u") or "").strip() if u else ""
        if not uname:
            return {"paused": False, "removed_7d": 0, "until": None, "hours_left": 0,
                    "reason": "no_username"}
        cut = time.strftime("%Y-%m-%d %H:%M:%S",
                            time.localtime(time.time() - PAUSE_WINDOW_DAYS * 86400))
        row = c.execute(
            "SELECT COUNT(1) AS n, MAX(outreach_checked_at) AS last, "
            "  SUM(CASE WHEN outreach_author_src=? THEN 1 ELSE 0 END) AS scrubbed "
            "FROM delivered_log "
            "WHERE api_key=? AND outreach_state=? AND outreach_author=? "
            "  AND outreach_checked_at > ?",
            (SRC_QUERY, api_key, S_REMOVED, uname, cut)).fetchone()
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] 熔断查询失败: {e!r}", flush=True)
        return {"paused": False, "removed_7d": 0, "until": None, "hours_left": 0}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    d = dict(row) if row else {}
    out = pause_state(d.get("n"), d.get("last"))
    out["username"] = uname
    # 其中"档案把作者也抹了"的条数 —— 只说明被移除得彻底, 分不出版主/平台 (别读成"站方动的手")
    out["removed_scrubbed"] = int(d.get("scrubbed") or 0)
    try:
        out["last_removed"] = (str(d.get("last"))[:16] if d.get("last") else None)
    except Exception:  # noqa: BLE001
        out["last_removed"] = None
    return out


def throttle_state(cold, today_n, last_at, same_sub_today, now=None) -> dict:
    """纯函数: 由"是否冷号 + 今天已发条数 + 上一条时间 + 该 sub 今天条数"算节流。"""
    now = now or time.time()
    out = {"cold": bool(cold), "limited": False, "today_n": int(today_n or 0),
           "max_per_day": THROTTLE_MAX_PER_DAY, "max_per_sub_day": THROTTLE_MAX_PER_SUB_DAY,
           "next_ok_at": None, "reasons": []}
    if not cold:
        return out
    if int(today_n or 0) >= THROTTLE_MAX_PER_DAY:
        out["limited"] = True
        out["reasons"].append("冷号每天最多 %d 条触达 (今天已 %d 条)" % (THROTTLE_MAX_PER_DAY, int(today_n or 0)))
    if int(same_sub_today or 0) >= THROTTLE_MAX_PER_SUB_DAY:
        out["limited"] = True
        out["reasons"].append("冷号在同一个 sub 每天最多 %d 条 (这个 sub 今天已发)" % THROTTLE_MAX_PER_SUB_DAY)
    if last_at:
        try:
            ts = (float(last_at) if isinstance(last_at, (int, float))
                  else (last_at.timestamp() if hasattr(last_at, "timestamp")
                        else time.mktime(time.strptime(str(last_at)[:19], "%Y-%m-%d %H:%M:%S"))))
            gap = now - ts
            if gap < THROTTLE_MIN_GAP_MIN * 60:
                out["limited"] = True
                nxt = ts + THROTTLE_MIN_GAP_MIN * 60
                out["next_ok_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(nxt))
                out["reasons"].append("距上一条触达不足 %d 分钟 (最早 %s 可再发)"
                                      % (THROTTLE_MIN_GAP_MIN, out["next_ok_at"]))
        except Exception:  # noqa: BLE001
            pass
    return out


def outreach_throttle(api_key: str, sub: str = "") -> dict:
    """冷号触达节流 (按 **Reddit 账号**; 天按本机时区)。

    计数口径: `COALESCE(outreach_posted_at, outreach_declared_at)` —— 用户"说发了"或
    服务端"确认到"都算一次触达 (声明也算, 因为评论此刻已经存在)。
    """
    c = _conn()
    try:
        row = c.execute(
            "SELECT COALESCE(reddit_username, '') AS u, reddit_karma AS k, "
            "       reddit_account_age_days AS a FROM api_keys WHERE api_key=?",
            (api_key,)).fetchone()
        d = dict(row) if row else {}
        if not str(d.get("u") or "").strip():
            return throttle_state(False, 0, None, 0)
        k, a = d.get("k"), d.get("a")
        cold = (k is None or int(k or 0) < THROTTLE_COLD_KARMA) or \
               (a is None or int(a or 0) < THROTTLE_COLD_AGE_DAYS)
        if not cold:
            return throttle_state(False, 0, None, 0)
        agg = c.execute(
            "SELECT COUNT(1) AS n, MAX(COALESCE(outreach_posted_at, outreach_declared_at)) AS last "
            "FROM delivered_log WHERE api_key=? AND outreach_author=? "
            "  AND COALESCE(outreach_posted_at, outreach_declared_at) >= date_trunc('day', now())",
            (api_key, str(d.get("u")))).fetchone()
        ag = dict(agg) if agg else {}
        same = 0
        if sub:
            s2 = c.execute(
                "SELECT COUNT(1) AS n FROM delivered_log WHERE api_key=? AND outreach_author=? "
                "  AND lower(subreddit)=lower(?) "
                "  AND COALESCE(outreach_posted_at, outreach_declared_at) >= date_trunc('day', now())",
                (api_key, str(d.get("u")), sub)).fetchone()
            same = int(dict(s2).get("n") or 0) if s2 else 0
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] 节流查询失败: {e!r}", flush=True)
        return throttle_state(False, 0, None, 0)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    out = throttle_state(cold, ag.get("n"), ag.get("last"), same)
    out["username"] = str(d.get("u") or "")
    out["karma"] = k
    out["age_days"] = a
    out["sub"] = sub or None
    return out


def _record_claim(delivered_id: int, cid: str) -> None:
    """记住"用户说这条评论是他的" (comment_id), 供 `retry_claims()` 反复重查。

    为什么单独存: 公开档案对新评论有几分钟延迟, 被秒删的甚至要先等它进档案再消失; 用户贴了
    链接却查不到时, 我们不能把 id 丢掉 (那是静默失效) —— 记下来按 id 重试, 收录即自动登记。
    """
    c = _conn()
    try:
        c.execute("UPDATE delivered_log SET outreach_claim_comment_id=?, "
                  "outreach_claim_at=COALESCE(outreach_claim_at, now()), "
                  "outreach_claim_checked_at=now(), "
                  "outreach_claim_tries=COALESCE(outreach_claim_tries, 0) + 1, "
                  "outreach_declared_at=COALESCE(outreach_declared_at, now()) "
                  "WHERE id=? AND COALESCE(outreach_comment_id, '')=''", (cid, delivered_id))
        c.commit()
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] 认领登记失败 lead={delivered_id}: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def retry_claims(limit: int = RECHECK_MAX_PER_RUN, keep_days: int = 7) -> dict:
    """按 comment_id 重查"用户贴过链接但档案里还没有"的认领 (每 6 小时一轮, 最多 keep_days 天)。

    单请求批量查 (`/comments/ids`, 100 个/请求)。查到且帖对得上 → 直接登记为已发出; 仍查不到 →
    累加 tries 等下一轮。超过 keep_days 的认领不再重试 (留在待确认, 不会假装在盯)。
    """
    c = _conn()
    rows = []
    try:
        rows = c.execute(
            "SELECT id, COALESCE(outreach_claim_comment_id, '') AS cid, "
            "  COALESCE(post_id, '') AS pid, COALESCE(url, '') AS url, "
            # §3.39: 认领是按 id 查回的作者 —— 档案不给作者时要有"这是我们哪个号"的兜底
            "  (SELECT COALESCE(k.reddit_username, '') FROM api_keys k "
            "     WHERE k.api_key = delivered_log.api_key) AS uname "
            "FROM delivered_log "
            "WHERE COALESCE(outreach_comment_id, '') = '' "
            "  AND COALESCE(outreach_claim_comment_id, '') <> '' "
            "  AND outreach_claim_at > now() - (? || ' days')::interval "
            "  AND (outreach_claim_checked_at IS NULL "
            "       OR outreach_claim_checked_at < now() - interval '1 hour') "
            "ORDER BY outreach_claim_at LIMIT ?", (str(int(keep_days)), limit)).fetchall()
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] 认领选行失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not rows:
        return {"claims": 0, "resolved": 0, "pending": 0, "requests": 0}
    from vibedollar_v2.pipeline.metrics import post_id_from_url
    states = fetch_ids([dict(r)["cid"] for r in rows])
    resolved = pending = 0
    for r in rows:
        d = dict(r)
        cid = _strip_kind(d["cid"])
        row = states.get(cid) or states.get(d["cid"])
        lead_pid = _strip_kind(d["pid"] or "") or _strip_kind(post_id_from_url(d["url"] or ""))
        link_pid = _strip_kind((row or {}).get("link_id") or "")
        if row and (not lead_pid or not link_pid or link_pid == lead_pid):
            rep = count_replies(lead_pid or link_pid, cid)
            _a, _src = author_for_store(d.get("uname"), row.get("author"))
            _write_match(int(d["id"]), cid, _a,
                         int(row.get("created_utc") or time.time()), classify_state(row),
                         int(row.get("score") or 0), rep, author_src=_src)
            resolved += 1
            continue
        pending += 1
        cc = _conn()
        try:
            cc.execute("UPDATE delivered_log SET outreach_claim_checked_at=now(), "
                       "outreach_claim_tries=COALESCE(outreach_claim_tries, 0) + 1 "
                       "WHERE id=?", (int(d["id"]),))
            cc.commit()
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                cc.close()
            except Exception:  # noqa: BLE001
                pass
    return {"claims": len(rows), "resolved": resolved, "pending": pending,
            "requests": (len(rows) + RECHECK_BATCH - 1) // RECHECK_BATCH}


def confirm_by_link(api_key: str, delivered_id: int, permalink: str) -> dict:
    """用户贴**回复链接** → 服务端按 comment_id 查证后登记触达 (2026-09-23 owner 要的入口)。

    口径: 链接由用户提供 (= 他声明"这条评论是我的"), 服务端做的是**查证**: 该评论在不在
    公开档案里、是不是挂在**这条线索的帖**下。成立即写 `outreach_comment_id`/
    `outreach_posted_at` → 计入 sent; 即使档案把作者抹成 `[deleted]`、正文标 `[removed]`
    (Reddit 删评 / AutoMod 秒删) 也照样登记 —— 这正是"按用户名发现"永远认不出的那一类。
    """
    from vibedollar_v2.pipeline.metrics import post_id_from_url
    pid_in, cid = parse_comment_permalink(permalink)
    if not cid:
        return {"ok": False, "error": "没能从链接里解析出评论 id",
                "hint": "Reddit 分享链接形如 https://www.reddit.com/r/<sub>/comments/<post>/<slug>/<comment_id>/"}
    c = _conn()
    try:
        r = c.execute("SELECT id, COALESCE(post_id, '') AS pid, COALESCE(url, '') AS url, "
                      "       COALESCE(subreddit, '') AS sub, "
                      "       (SELECT COALESCE(k.reddit_username, '') FROM api_keys k "
                      "          WHERE k.api_key = delivered_log.api_key) AS uname "
                      "FROM delivered_log WHERE id=? AND api_key=?",
                      (int(delivered_id or 0), api_key)).fetchone()
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    if not r:
        return {"ok": False, "error": "lead not found for this account"}
    d = dict(r)
    lead_pid = _strip_kind(d.get("pid") or "") or _strip_kind(post_id_from_url(d.get("url") or ""))
    if pid_in and lead_pid and pid_in != lead_pid:
        return {"ok": False, "error": "这条评论不在该线索的帖子里",
                "hint": "链接指向 %s, 线索的帖是 %s" % (pid_in, lead_pid)}
    _th = outreach_throttle(api_key, str(d.get("sub") or ""))
    if _th.get("limited"):
        return {"ok": False, "throttled": True, "error": "冷号触达节流", "throttle": _th,
                "note": "先别发: " + "; ".join(_th.get("reasons") or [])}
    rows = fetch_ids([cid])
    row = rows.get(cid) or rows.get(_strip_kind(cid))
    if not row:
        # 2026-09-23 (owner: "会不会一直盯?"): **记住这个 id 并重试** —— 查不到就什么都不做
        #   等于骗用户 (静默失效)。登记认领 → 每 6 小时按 id 重查一次, 最多 7 天。
        _record_claim(int(d["id"]), cid)
        return {"ok": True, "confirmed": False, "comment_id": cid, "claim_queued": True,
                "note": ("公开档案里还没有这个评论 id (刚发可能要几分钟才进档案) —— 已登记认领: "
                         "每 6 小时自动重查一次, 最多 7 天; 档案一收录就自动登记为已发出")}
    link_pid = _strip_kind(row.get("link_id") or "")
    if lead_pid and link_pid and link_pid != lead_pid:
        return {"ok": False, "error": "档案里这条评论不在该帖下",
                "hint": "%s 挂在 %s" % (cid, link_pid)}
    from vibedollar_v2.pipeline.metrics import post_id_from_url as _p2  # noqa: F401
    rep = count_replies(lead_pid or link_pid, cid)
    state = classify_state(row)
    _a, _src = author_for_store(d.get("uname"), row.get("author"))
    _write_match(int(d["id"]), cid, _a,
                 int(row.get("created_utc") or time.time()), state,
                 int(row.get("score") or 0), rep, author_src=_src)
    return {"ok": True, "confirmed": True, "comment_id": cid, "state": state,
            "author_stored": _a, "author_src": _src,
            "author_in_index": str(row.get("author") or ""),
            "score": int(row.get("score") or 0), "replies": rep,
            "provenance": "user_link",
            "note": "已按你给的链接登记触达 —— 档案里若显示 [deleted]/[removed], 说明这条已被删, "
                    "仍算已发出 (后续按 T+24h/72h/7d 复查)"}


def recheck_due(limit: int = RECHECK_MAX_PER_RUN) -> dict:
    """存活复查: 到 T+1/3/7 天的触达, 批量查 (100/请求) → 更新 state/score/checked_at。"""
    c = _conn()
    rows = []
    try:
        rows = c.execute(
            "SELECT id, outreach_comment_id, outreach_checked_at, outreach_posted_at, post_id "
            "FROM delivered_log WHERE outreach_comment_id IS NOT NULL "
            "AND outreach_comment_id <> '' "
            "AND (outreach_checked_at IS NULL "
            "     OR outreach_checked_at < now() - interval '1 day') "
            "ORDER BY outreach_checked_at NULLS FIRST LIMIT ?", (limit,)).fetchall()
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] recheck 选行失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    due = []
    for r in rows:
        try:
            if recheck_due_after(r[2], None if not r[3] else
                                 time.mktime(time.strptime(str(r[3])[:19], "%Y-%m-%d %H:%M:%S")),
                                 RECHECK_STEPS_DAYS[0]):
                due.append({"id": _one(r), "cid": r[1], "post_id": r[4] or ""})
        except Exception:  # noqa: BLE001
            due.append({"id": _one(r), "cid": r[1], "post_id": r[4] or ""})
    if not due:
        return {"due": 0, "checked": 0, "removed": 0, "self_deleted": 0, "alive": 0,
                "requests": 0}
    states = fetch_ids([d["cid"] for d in due])
    checked = removed = selfd = alive = 0
    c = _conn()
    try:
        for d in due:
            row = states.get(d["cid"])
            st = classify_state(row) if row else S_UNKNOWN
            c.execute("UPDATE delivered_log SET outreach_state=?, outreach_checked_at=now(), "
                      "outreach_score=COALESCE(?, outreach_score) WHERE id=?",
                      (st, (int(row.get("score") or 0) if row else None), d["id"]))
            checked += 1
            removed += 1 if st == S_REMOVED else 0
            selfd += 1 if st == S_SELF else 0
            alive += 1 if st == S_ALIVE else 0
        c.commit()
    except Exception as e:  # noqa: BLE001
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[monitor] recheck 写回失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {"due": len(due), "checked": checked, "removed": removed,
            "self_deleted": selfd, "alive": alive,
            "requests": (len(due) + RECHECK_BATCH - 1) // RECHECK_BATCH}


def monitor_step(discover_users: int = MAX_USERS_PER_RUN) -> dict:
    """调度接续步: ① 有用户名的用户做增量发现 ② 到期的触达做存活复查。"""
    c = _conn()
    users = []
    try:
        # 2026-09-23 (§3.15): 到期判定也改用**发现游标** —— 原用 max(outreach_checked_at),
        #   而"声明/立即核对"也写那一列 → 用户点一次核对, 这个账号 6 小时内就不再被扫。
        #   游标只由发现腿推进, 所以"核对"不再影响扫描排期。
        rows = c.execute(
            "SELECT k.api_key, k.outreach_discover_at AS last "
            "FROM api_keys k "
            "WHERE coalesce(k.reddit_username,'') <> '' AND k.status='active' "
            "  AND EXISTS (SELECT 1 FROM delivered_log d WHERE d.api_key = k.api_key) "
            "ORDER BY k.outreach_discover_at NULLS FIRST LIMIT ?", (discover_users,)).fetchall()
        for r in rows:
            last = r[1]
            ok = True
            if last is not None:
                try:
                    ts = (last.timestamp() if hasattr(last, "timestamp")
                          else time.mktime(time.strptime(str(last)[:19], "%Y-%m-%d %H:%M:%S")))
                    ok = (time.time() - ts) >= DISCOVER_EVERY_HOURS * 3600
                except Exception:  # noqa: BLE001
                    ok = True
            if ok:
                users.append(_one(r))
    except Exception as e:  # noqa: BLE001
        print(f"[monitor] monitor_step 选用户失败: {e!r}", flush=True)
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    out = {"users": len(users), "discovered": []}
    for k in users:
        try:
            out["discovered"].append(discover_user(k))
        except Exception as e:  # noqa: BLE001
            out["discovered"].append({"api_key_tail": str(k)[-6:], "err": str(e)[:80]})
    out["recheck"] = recheck_due()
    # 2026-09-23: 用户贴过链接但档案里还没有的认领 —— 按 comment_id 重查 (收录即自动登记)
    out["claims"] = retry_claims()
    return out


# ── CLI ────────────────────────────────────────────────────────────────────

def _arg(name, default=None):
    import sys
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        return True
    return default


def _main() -> int:
    import json
    import sys

    if "--discover" in sys.argv:
        key = _arg("--api-key")
        out = []
        if key and key is not True:
            out.append(discover_user(str(key), _arg("--username")))
        else:
            c = _conn()
            try:
                rows = c.execute("SELECT api_key FROM api_keys "
                                 "WHERE coalesce(reddit_username,'') <> '' AND status='active'"
                                 ).fetchall()
                keys = [_one(r) for r in rows]
            finally:
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
            for k in keys[:int(_arg("--limit", str(MAX_USERS_PER_RUN)) or MAX_USERS_PER_RUN)]:
                out.append(discover_user(k))
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    if "--mark-sent" in sys.argv:
        key = str(_arg("--api-key") or "")
        lid = int(_arg("--lead-id", "0") or 0)
        print(json.dumps(mark_sent(key, lid), ensure_ascii=False, indent=2, default=str))
        return 0

    if "--recheck" in sys.argv:
        print(json.dumps(recheck_due(int(_arg("--limit", str(RECHECK_MAX_PER_RUN))
                                        or RECHECK_MAX_PER_RUN)),
                         ensure_ascii=False, indent=2, default=str))
        return 0

    if "--step" in sys.argv:
        print(json.dumps(monitor_step(), ensure_ascii=False, indent=2, default=str))
        return 0

    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
