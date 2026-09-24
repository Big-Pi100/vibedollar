#!/usr/bin/env python3
"""**养号 = 一条订阅** (2026-09-24 owner 定调: "把养号真正的和订阅功能归一化, 将养号作为一个订阅")。

为什么归一化 (而不是"再给它加个侧栏入口"):
  养号一直缺的不是"独立入口", 而是**订阅这层状态机** —— 没有开关 (关不掉)、没有清单
  (社区散在代码常量里)、没有配额账本、进不了侧栏 (左侧栏只渲染 product_subs 行)。
  归一化后它和触达订阅共用同一套外壳:
    · product_subs 行 (track_type='warmup')  —— 侧栏 / 工作台 / 暂停 / 取消全部复用;
    · product_sub_list                       —— **养号社区清单** (与需求线索池互不干扰);
    · status                                 —— active / paused / cancelled = 开 / 暂停 / 关;
    · usage_log.leads_used                   —— **同一本配额账** (owner: 占用 leads 配额)。

owner 2026-09-24 的四条口径 (照做, 不再问):
  · **包含在所有付费档** (免费档也能开) —— 不做档位判断;
  · **占用 leads 配额** —— 单位 = **发出的一条养号评论** (不是"取一个帖");
    为什么选这个单位: ① 与 5 条/天 的节奏**同一量纲**, 不打架; ② 只有真发出去才花配额, 诚实;
  · **5 条/天 节奏不变** —— DAILY_CAP=5 既是节奏目标也是配额上限;
  · **默认开** —— 每个账号都自动有这条订阅 (ensure 幂等; 显式 paused/cancelled 才算关)。

深度 (owner 批"同意建议" = 先 1 后 2):
  · **深度 1 (本模块, 已落地)**: 订阅外壳 + 清单 + 状态机 + 配额记账; 产出 / 交付仍走既有养号腿
    (vibe_warmup_subs / threads / prompt / log), 规矩与纪律一条不改;
  · 深度 2 (下一轮): 养号帖也由 run_product_pipeline 产出、由 vibe_leads 统一领取 —— 那样会
    天然共用配额账本 + 轮转公平 + **新上线的新鲜层** (刚发的帖最容易拿赞, 正是攒 karma 的甜点)。
"""
from __future__ import annotations

import time

TRACK_TYPE = "warmup"
DISPLAY_NAME = "Karma Warm-up"      # 侧栏 / 工作台显示名 (界面按语言渲染; 服务端只给这一个名字)
DAILY_CAP = 5                       # owner: "5 条/天 的节奏不变" (= 节奏目标, 也是配额单位上限)
QUOTA_UNIT = "1 条发出的养号评论 = 1 条 leads_used"
QUOTA_NOTE = "包含在所有付费档 (免费档也能开); 占用 leads 配额: " + QUOTA_UNIT


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def seed_communities() -> list:
    """养号社区清单的来源 = WARMUP_SEED 里 role='comment' 的社区 (与面板同一份真源, 不另写一份)。"""
    try:
        from vibedollar_v2.pipeline.warmup import WARMUP_SEED
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for x in WARMUP_SEED:
        s = str(x.get("sub") or "").strip()
        if not s or str(x.get("role") or "") != "comment":
            continue
        if s.lower() in seen:
            continue
        seen.add(s.lower())
        out.append(s)
    return out


def get(api_key: str, conn=None) -> dict:
    """读该账号的养号订阅 (没有 → {})。**不建行** —— 调度 / 只读路径用这个。"""
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return {}
    try:
        r = c.execute("SELECT id, status, product, track_type FROM product_subs "
                      "WHERE api_key=? AND track_type=? ORDER BY id LIMIT 1",
                      (api_key, TRACK_TYPE)).fetchone()
        return dict(r) if r else {}
    except Exception:  # noqa: BLE001
        return {}
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def is_warmup_sub_id(sub_id: int, conn=None) -> bool:
    """该订阅 id 是不是养号订阅 (run_product_pipeline 分流用 —— 不建行)。"""
    if not sub_id:
        return False
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return False
    try:
        r = c.execute("SELECT track_type FROM product_subs WHERE id=?", (int(sub_id),)).fetchone()
        return bool(r) and str(dict(r).get("track_type") or "") == TRACK_TYPE
    except Exception:  # noqa: BLE001
        return False
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def status_of(api_key: str, conn=None) -> str:
    """'active' / 'paused' / 'cancelled' / '' (没有行 = **默认开**, 由 active() 判为开)。"""
    return str((get(api_key, conn) or {}).get("status") or "")


def active(api_key: str, conn=None) -> bool:
    """默认开: 没有行也算开 (owner 定"默认开"); 只有显式 paused/cancelled 才算关。"""
    return status_of(api_key, conn) not in ("paused", "cancelled")


def materialize(sub_id: int, conn=None) -> int:
    """把养号社区清单写进 product_sub_list (幂等: 唯一键 (sub_id, sub))。返回新增条数。"""
    if not sub_id:
        return 0
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    try:
        for s in seed_communities():
            cur = c.execute("INSERT OR IGNORE INTO product_sub_list (sub_id, sub, added_at, source) "
                            "VALUES (?,?,?,'warmup_seed')", (sub_id, s, _now()))
            if getattr(cur, "rowcount", 0):
                n += 1
        c.commit()
    except Exception as e:  # noqa: BLE001
        print("[warmup_sub] 物化社区清单失败 sub=%s: %r" % (sub_id, e), flush=True)
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    return n


def ensure(api_key: str, conn=None) -> dict:
    """保证该账号有一条养号订阅 (幂等, **默认开**) + 社区清单物化。返回 {sub_id, created, communities}。"""
    own = conn is None
    created, sid, n = False, 0, 0
    try:
        c = conn or _conn()
    except Exception as e:  # noqa: BLE001
        return {"sub_id": 0, "created": False, "communities": 0, "error": str(e)[:80]}
    try:
        row = get(api_key, c)
        if row:
            sid = int(row.get("id") or 0)
        else:
            c.execute("INSERT INTO product_subs (api_key, product, status, created_at, product_id, "
                      "lang, track_type, signal_min_weight) VALUES (?,?,?,?,0,'en',?,0)",
                      (api_key, DISPLAY_NAME, "active", _now(), TRACK_TYPE))
            row = get(api_key, c)
            sid = int((row or {}).get("id") or 0)
            created = True
        n = materialize(sid, c)
        c.commit()
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    return {"sub_id": sid, "created": created, "communities": n}


def communities(api_key: str, conn=None) -> list:
    """该账号养号订阅的社区清单 (product_sub_list)。"""
    sid = int((get(api_key, conn) or {}).get("id") or 0)
    if not sid:
        return []
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return []
    try:
        return [str(dict(r).get("sub")) for r in
                c.execute("SELECT sub FROM product_sub_list WHERE sub_id=? ORDER BY sub", (sid,))]
    except Exception:  # noqa: BLE001
        return []
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def today(api_key: str) -> dict:
    """今日养号进度 (used / cap / left + 分社区) —— 节奏与配额同一口径。"""
    used, by_sub, total = 0, [], 0
    try:
        from vibedollar_v2.pipeline.warmup import today_stats
        t = today_stats(api_key) or {}
        used = int(t.get("today") or 0)
        by_sub = t.get("by_sub") or []
        total = int(t.get("total") or 0)
    except Exception:  # noqa: BLE001
        pass
    return {"used": used, "cap": DAILY_CAP, "left": max(0, DAILY_CAP - used),
            "over_cap": used >= DAILY_CAP, "by_sub": by_sub, "total": total}


def charge(api_key: str, n: int = 1, tool: str = "vibe_warmup_log", conn=None) -> dict:
    """**占用 leads 配额** (owner 定): 每发出 1 条养号评论写 1 条 leads_used (同一本账)。

    与触达的区别只在**单位**: 触达是"领一条线索"计费, 养号是"发出一条评论"计费 ——
    因为养号的 5 条/天 节奏本身就是"发出多少条", 用同一个量纲客户才看得懂。
    """
    n = int(n or 0)
    if n <= 0:
        return {"charged": 0}
    own = conn is None
    try:
        c = conn or _conn()
    except Exception as e:  # noqa: BLE001
        return {"charged": 0, "error": str(e)[:80]}
    try:
        c.execute("INSERT INTO usage_log (api_key, tool, cost_usd, ts, leads_used) VALUES (?,?,?,?,?)",
                  (api_key, tool, 0.0, _now(), n))
        c.commit()
        return {"charged": n, "unit": QUOTA_UNIT}
    except Exception as e:  # noqa: BLE001
        print("[warmup_sub] 配额记账失败 %s: %r" % (str(api_key)[:18], e), flush=True)
        return {"charged": 0, "error": str(e)[:80]}
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def set_enabled(api_key: str, enabled: bool, conn=None) -> dict:
    """暂停 / 恢复养号订阅 (owner 2026-09-24 选 A: 加"恢复"入口 —— 取消后能回来)。

    状态语义: enabled=True → 'active'; False → **'paused'** (不是 'cancelled' —— 取消是取消, 暂停可恢复)。
    幂等: 已在目标状态就只回摘要, 不写库。没有行时先 ensure (默认开)。
    """
    own = conn is None
    try:
        c = conn or _conn()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:80]}
    try:
        row = get(api_key, c)
        if not row:
            ensure(api_key, c)
            row = get(api_key, c)
        sid = int((row or {}).get("id") or 0)
        want = "active" if enabled else "paused"
        _cur = str((row or {}).get("status") or "")
        changed = bool(sid) and _cur != want
        if changed:
            c.execute("UPDATE product_subs SET status=? WHERE id=?", (want, sid))
            c.commit()
        return {"ok": bool(sid), "sub_id": sid, "status": want, "changed": changed,
                "from_status": _cur or None, "summary": summary(api_key, conn=c)}
    except Exception as e:  # noqa: BLE001
        print("[warmup_sub] set_enabled 失败 %s: %r" % (str(api_key)[:18], e), flush=True)
        return {"ok": False, "error": str(e)[:100]}
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def mark_lead_delivered(api_key: str, sub: str = "", post_id: str = "",
                        comment_id: str = "", conn=None) -> int:
    """把对应的**养号池行**从 sent 推到 delivered (2026-09-24 收尾)。

    为什么需要: 从 vibe_leads 领养号帖会把行标成 'sent' 并从此不再可领 (对的), 但**"领了"≠"发了"** ——
    只有 vibe_warmup_log (= 真发出去了) 才是这一轮的终点。不回写的话池子里会长期堆着 'sent' 的养号行:
    既看不出哪些真发了, 也和需求侧 (领取→交付) 的阶段语义不一致。
    纪律: 只动**该账号自己那条养号订阅**的行; 只在 status in ('new','sent') 时推 (**幂等**, 不覆盖终态);
    帖 id 用 URL 片段匹配 (lead_pool 没有 post_id 列 —— 帖级行的 url 就是 /comments/<pid>/...)。
    """
    pid = str(post_id or "").strip()
    if not pid:
        return 0
    sid = int((get(api_key, conn) or {}).get("id") or 0)
    if not sid:
        return 0
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return 0
    try:
        cur = c.execute(
            "UPDATE lead_pool SET status='delivered', delivered_at=? "
            "WHERE sub_id=? AND status IN ('new','sent') "
            "  AND COALESCE(track_type,'outreach')='warmup' "
            "  AND url LIKE ?",
            (_now(), sid, "%/comments/" + pid + "/%"))
        n = int(getattr(cur, "rowcount", 0) or 0)
        c.commit()
        return n
    except Exception as e:  # noqa: BLE001
        print("[warmup_sub] 回写养号池行失败 %s: %r" % (str(api_key)[:18], e), flush=True)
        return 0
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def summary(api_key: str, create: bool = False, conn=None, with_effect: bool = False) -> dict:
    """养号订阅摘要 (侧栏 / 工作台 / 回执共用): 状态 + 今日进度 + 配额口径 (+ 可选效果)。

    create=True 时缺行会补建 (调用方 = 用户交互路径); 默认**不建行** (只读路径不写库)。
    with_effect=True 时附**效果块** (存活率 / 累计赞 / 有人回 / 分社区 / 最好的几条) ——
    2026-09-24 (owner: "让养号值不值一眼可见"): 侧栏与面板都要能直接看到"养号有没有在涨 karma",
    而不是只看到"发了几条"。代价是两条 warmup_log 小查询 (只在用户交互路径用)。
    """
    if create:
        ensure(api_key, conn)
    row = get(api_key, conn)
    st = str(row.get("status") or "") or "active"
    out = {"sub_id": int(row.get("id") or 0), "status": st, "track_type": TRACK_TYPE,
           "product": row.get("product") or DISPLAY_NAME,
           "active": st not in ("paused", "cancelled"),
           "communities": len(communities(api_key, conn)),
           "daily": today(api_key), "quota_note": QUOTA_NOTE}
    if with_effect:
        try:
            from vibedollar_v2.pipeline.warmup import effect_stats
            _e = effect_stats(api_key) or {}
            out["effect"] = {"days": _e.get("days"), "logged": _e.get("logged"),
                             "alive": _e.get("alive"), "with_comment_id": _e.get("with_comment_id"),
                             "alive_rate": _e.get("alive_rate"), "score_sum": _e.get("score_sum"),
                             "score_avg": _e.get("score_avg"), "replies_sum": _e.get("replies_sum"),
                             "by_sub": (_e.get("by_sub") or [])[:3],
                             "best": (_e.get("best") or [])[:3],
                             "note": _e.get("note")}
        except Exception as e:  # noqa: BLE001 — 效果只是展示, 失败不影响订阅摘要
            out["effect"] = {"error": str(e)[:80]}
    return out
