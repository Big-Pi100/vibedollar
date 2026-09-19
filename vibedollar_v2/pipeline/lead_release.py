#!/usr/bin/env python3
"""未判定 (status='sent') 条目的**超时自动释放** + 未判定闸门的**单一真源** (2026-09-19).

## 缺口 (owner 2026-09-19 派单 b 项)
"lead_pool" 里 status='sent' (已领取未判定) 的行**没有任何到期出口**:
  · 既有的 word_optimizer.consume_feedback() 里那条 "sent 超 7 天 → expired"
    是**唯一的**兜底, 而它是**日更 + 7 天**, 门槛太高 —— 实测 2026-09-19 全库
    仍有 206 条 pending, 最早 09-13 (6.6 天), 一条都还没到期。
  · 而 PENDING_LOCK=50 (未判定闸门) 按 status='sent' AND claimed_by='agent'
    计数 → 这些行**卡住同订阅的后续领取**, 且只有"判完"一条路能解 (闸门返回的
    文案就是"判完这批即可继续领取"), 没有"交还/放弃"的出口。
本模块补上出口, 并把闸门常量收成**可配置**。

## 语义 (与既有设计对齐, 不新造概念)
· **只释放 agent 领的**: claimed_by='web' 是**人工待判**, 既有定调是
  "web 端领走的人工待判**不过期**" (S13 2026-09-11) —— 人什么时候判都算。
· **释放目标 = 回池 (status='new')**: 把**名额**还给订阅 —— 行重新变成
  可领取的候选 (与 vibe_recover_lead 的"rejected → 待评分"是两条不同的通道)。
· **绝不重复计费**: 计费点是 lead_pool.first_claimed_at (**首领即计费**),
  释放**只动 status/sent_at/claimed_by, 不动 first_claimed_at** →
  下次领取时 vibe_leads 的 CTE 读到 fca0 <> '' → n_bill 不含它 →
  usage_log.leads_used += 0 / charge = 0。这是**结构性保证**, 不是约定:
  领取语句 (pipeline/lead_order.py::claim_sql) 只在 first_claimed_at='' 时才写它。
· **重复计费的另一条路被唯一键挡住**: post_driven_match 入池是
  INSERT ... ON CONFLICT DO NOTHING + UNIQUE(sub_id, url_hash) ——
  行还在 (new/sent/expired/...) 就不会被当成新候选重新插入, 也就不会重新计费。

## N = 多久 (可判伪)
默认 **24 小时** (VIBE_UNJUDGED_RELEASE_HOURS, 0 = 关闭该自动释放):
  · 闸门自己的注释写的意图就是"**防 24h 内连拿空池**" → 24h 与意图同窗;
  · 实测 agent/编排器的判定闭环在**分钟级**完成 (E2E 一轮 41 条 14:53→15:21),
    24h 对正常流程是**宽松到不可能误伤**的量级;
  · 7 天 (旧兜底) 实测**不够** —— 一周就积了 206 条。
  · 判伪: 造两条 sent (一条 now-25h / 一条 now-23h), 跑一次领取 →
    前者 status='new' 且不计入 pending, 后者**仍**是 sent 且计入 pending。
"""
from __future__ import annotations

import os
import time

TS_FMT = "%Y-%m-%d %H:%M:%S"

# ── 可配置上限 (owner b2「可配置上限」) ────────────────────────────────────
PENDING_LOCK_ENV = "VIBE_PENDING_LOCK"
PENDING_LOCK_DEFAULT = 50          # agent 未判定上限 (原 mcp_server 硬编码常量)
WEB_PENDING_CAP_ENV = "VIBE_WEB_PENDING_CAP"
WEB_PENDING_CAP_DEFAULT = 100      # web 端回吐上限 (原 mcp_server 硬编码常量)
RELEASE_HOURS_ENV = "VIBE_UNJUDGED_RELEASE_HOURS"
RELEASE_HOURS_DEFAULT = 24
WARN_RATIO_ENV = "VIBE_UNJUDGED_WARN_RATIO"
WARN_RATIO_DEFAULT = 0.8           # 用到 80% 就开始预警
RELEASE_BATCH_DEFAULT = 500        # 单次释放行数上限 (短事务, 不长时间锁表)

# 释放时用来判"多旧"的时间列: sent_at 缺失时逐级回退 (老行可能只有首领时间)。
RELEASE_TS_SQL = ("COALESCE(NULLIF(sent_at,''), NULLIF(first_claimed_at,''), "
                  "created_at)")


def _env_int(name: str, default: int, lo: int = 0, hi: int = 10 ** 9) -> int:
    try:
        return max(lo, min(hi, int(str(os.environ.get(name, "")).strip() or default)))
    except Exception:  # noqa: BLE001 — 脏环境变量按默认值, 不让配置错误打挂服务
        return default


def pending_lock() -> int:
    """agent 未判定闸门上限 (默认 50, VIBE_PENDING_LOCK)。"""
    return _env_int(PENDING_LOCK_ENV, PENDING_LOCK_DEFAULT, 1)


def web_pending_cap() -> int:
    """web 端一次回吐上限 (默认 100, VIBE_WEB_PENDING_CAP)。"""
    return _env_int(WEB_PENDING_CAP_ENV, WEB_PENDING_CAP_DEFAULT, 1)


def release_hours() -> int:
    """自动释放阈值 (小时)。0 = 关闭 (只保留既有 7 天 expired 兜底)。"""
    return _env_int(RELEASE_HOURS_ENV, RELEASE_HOURS_DEFAULT, 0, 24 * 90)


def warn_ratio() -> float:
    try:
        v = float(str(os.environ.get(WARN_RATIO_ENV, "")).strip() or WARN_RATIO_DEFAULT)
    except Exception:  # noqa: BLE001
        v = WARN_RATIO_DEFAULT
    return max(0.1, min(0.99, v))


def _parse_ts(ts: str) -> float:
    try:
        return time.mktime(time.strptime(str(ts)[:19], TS_FMT))
    except Exception:  # noqa: BLE001 — 脏时间按当前时刻 (只影响边界, 不致崩)
        return time.time()


def cutoff_ts(hours: int | None = None, now: str | None = None) -> str:
    """释放的时间边界 (字符串, 与库内 TEXT 时间列同口径可比)。"""
    h = release_hours() if hours is None else max(0, int(hours))
    base = _parse_ts(now) if now else time.time()
    return time.strftime(TS_FMT, time.localtime(base - h * 3600))


# ───────────────────────── 释放 (唯一入口) ─────────────────────────
def release_stale(conn, *, hours: int | None = None, sub_id: int | None = None,
                  api_key: str | None = None, now: str | None = None,
                  limit: int | None = RELEASE_BATCH_DEFAULT, dry_run: bool = False,
                  only_agent: bool = True, target: str = "new",
                  audit: bool = True, reason: str = "") -> dict:
    """把超时未判定的 status='sent' 行释放 (默认回池 new)。

    · hours  —— 阈值 (默认取 release_hours(); **0 = 不限年龄**, 一次性清库用)
    · sub_id / api_key —— 可选作用域 (领取路径按订阅释放; 调度/脚本不传=全库)
    · target —— new (回池, 默认; **保留 first_claimed_at 不计费**) /
                expired (终态兜底)
    · limit  —— 单次最多释放多少行 (防一次锁太多行; None = 不限)
    · audit  —— 写一条 run_log (event='unjudged_release') 留痕

    返回 {"released": n, "ids": [...], "cutoff": ts, "hours": h, "target": t,
          "dry_run": bool, "scanned": n}。
    **不提交**: 事务由调用方 commit() (与领取/调度同一事务边界)。
    """
    h = release_hours() if hours is None else max(0, int(hours))
    ts = now or time.strftime(TS_FMT)
    cut = cutoff_ts(h, now=ts) if h > 0 else ""
    conds = ["status='sent'", RELEASE_TS_SQL + " <> ''"]
    args: list = []
    if h > 0:
        conds.append(RELEASE_TS_SQL + " < ?")
        args.append(cut)
    if only_agent:
        # web = 人工待判, 既定语义「不过期」(S13) —— 永不自动释放。
        conds.append("COALESCE(claimed_by,'') <> 'web'")
    if sub_id is not None:
        conds.append("sub_id=?")
        args.append(int(sub_id))
    if api_key:
        conds.append("api_key=?")
        args.append(str(api_key))
    where = " AND ".join(conds)
    sel = ("SELECT id FROM lead_pool WHERE " + where + " ORDER BY id"
           + (" LIMIT ?" if limit else ""))
    sel_args = tuple(args + ([int(limit)] if limit else []))
    ids = [int(r[0]) for r in conn.execute(sel, sel_args).fetchall()]
    out = {"released": 0, "ids": [], "cutoff": cut, "hours": h, "target": target,
           "dry_run": bool(dry_run), "scanned": len(ids), "sub_id": sub_id,
           "release_hours_env": RELEASE_HOURS_ENV}
    if not ids or dry_run:
        return out
    ph = ",".join("?" * len(ids))
    if target == "expired":
        conn.execute("UPDATE lead_pool SET status='expired', delivered_at=? "
                     "WHERE id IN (" + ph + ")", tuple([ts] + ids))
    else:
        # ★ 关键: **不动 first_claimed_at** (计费点) —— 这是"不重复计费"的根据。
        #   sent_at / claimed_by 清掉 → 行看起来就是一条干净的待领候选。
        conn.execute("UPDATE lead_pool SET status='new', sent_at='', claimed_by='' "
                     "WHERE id IN (" + ph + ")", tuple(ids))
    out["released"] = len(ids)
    out["ids"] = ids
    if audit:
        try:
            from vibedollar_v2.pipeline import run_log as _rl
            _rl.log("unjudged_release", True,
                    detail=(f"released={len(ids)} target={target} hours={h} "
                            f"cutoff={cut or '-'} sub={sub_id or '-'} "
                            f"ids={ids[:8]}{'...' if len(ids) > 8 else ''} "
                            + (f"reason={reason}" if reason else "")),
                    product=(str(api_key)[:16] if api_key else ""))
        except Exception:  # noqa: BLE001 — 留痕失败不阻塞释放
            pass
    return out


def release_stale_standalone(**kw) -> dict:
    """开独立连接跑一次释放并**提交** (脚本 / 调度器用)。

    与 vibe_leads 的懒释放**共用同一个入口** (release_stale) —— 两条路不会漂移。
    """
    from vibedollar_v2.pipeline.db import db_conn
    conn = db_conn()
    try:
        r = release_stale(conn, **kw)
        conn.commit()
        return r
    finally:
        conn.close()


# ───────────────────── 未判定闸门 (纯函数 — 单测直接跑) ─────────────────────
def unjudged_gate(agent_count: int, *, limit: int | None = None,
                  warn_ratio_v: float | None = None,
                  release_h: int | None = None) -> dict:
    """未判定闸门判定 —— **计数与名额判定的同一真源** (owner b3-③)。

        blocked   = agent_count >= limit
        level     = blocked | warn (>= limit*ratio) | ok
        remaining = max(0, limit - agent_count)

    返回的字段直接展开进 vibe_leads 各分支的 data (名称统一 —— 杜绝
    "有时 null 有时 int" 与 "计数说 0 却仍被卡")。
    """
    lim = pending_lock() if limit is None else max(1, int(limit))
    ratio = warn_ratio() if warn_ratio_v is None else float(warn_ratio_v)
    h = release_hours() if release_h is None else max(0, int(release_h))
    used = max(0, int(agent_count))
    remaining = max(0, lim - used)
    blocked = used >= lim
    warn = (not blocked) and used >= int(lim * ratio)
    lvl = "blocked" if blocked else ("warn" if warn else "ok")
    _rel = (f"{h} 小时后自动回池 (不计费)" if h > 0
            else "自动回池已关闭, 需人工判定")
    how = ["对清单里每条调用 vibe_submit_score(lead_id, verdict) — relevant/irrelevant\n"
           "都请回传 (评分通过才计费)",
           (f"不判也行: 领取后超过 {h} 小时未判定, 服务端自动把它释放回候选池 "
            f"(status 回 new, first_claimed_at 保留 → 再次领取不重复计费)"
            if h > 0 else "自动释放已关闭 (VIBE_UNJUDGED_RELEASE_HOURS=0)"),
           "想看当前未判定清单: vibe_leads(subscription_id, peek=true) — 只读, 不计费"]
    if blocked:
        code, err = "unjudged_limit", (
            f"未判定已达上限: 你有 {used} 条已领取未判定 (上限 {lim}) — "
            f"本订阅暂停发放新候选, 直到判定或超时释放。")
        msg = (f"你有 {used} 条未判定 (上限 {lim}), 本轮不再发放新候选 — "
               f"判完即可继续领取; {_rel}。")
    elif warn:
        code, err = "unjudged_warn", ""
        msg = (f"你有 {used} 条未判定 (上限 {lim}, 剩 {remaining} 条额度) — "
               f"再领 {remaining} 条后将被闸门拦下 ({_rel})。")
    else:
        code, err = "", ""
        msg = f"你有 {used} 条未判定 (上限 {lim})。"
    return {
        "blocked": blocked, "limit": lim, "used": used, "remaining": remaining,
        "level": lvl, "code": code, "error": err,
        "warning": msg if lvl != "ok" else "", "message": msg,
        "release_hours": h, "release_note": _rel, "how_to_unlock": how,
        "warn_ratio": ratio,
    }


def gate_fields(gate: dict, *, agent: int, web: int) -> dict:
    """vibe_leads 响应里未判定相关字段 (单一真源, 各分支统一展开)。"""
    return {
        # owner b2 点名的字段名; 与既有 pending_* 同源 (unjudged_count == agent 口径,
        # 即**闸门真正统计的那个数** —— 不能用合计, 否则"计数说 0 却仍被卡")。
        "unjudged_count": int(agent),
        "unjudged_count_web": int(web),
        "unjudged_total": int(agent) + int(web),
        "unjudged_limit": gate["limit"],
        "unjudged_remaining": gate["remaining"],
        "unjudged_level": gate["level"],
        "unjudged_release_hours": gate["release_hours"],
        "unjudged_note": gate["message"],
        "how_to_unlock": gate["how_to_unlock"] if gate["level"] != "ok" else [],
    }
