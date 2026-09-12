"""交付评估 (Delivery Assessment) — 2026-09-10 定稿实现 (计费对齐版)。

模型 (docs/delivery-assessment-design-20260910.md + docs/billing-spec-20260910.md):
    计费单位 = 账号当月"首次领取"的候选条目数 (claim) → 评估也以**条目**对齐:
      可交付候选量 = 存量 + 日均供给 × 本月剩余天数
      对照         = 档位月含领取额度 − 本月已领取
      gap ≥ 0  → committed_ok (供给足以填满额度); 否则 shortfall
    质量侧 (参考): 其中预计相关 = 可交付候选量 × 近期通过率

口径 (2026-09-10 计费定稿):
  - `quota` = 档位月含**领取**额度 claimed_quota (free 1,000 / starter 5,000 / pro 30,000)
  - `claimed_month` = 账号本月已领取 (usage_log.leads_used)
  - 通过率 = delivered / (delivered + rejected) — **质量指标**, 不再参与计费
  - 本模块纯查询零 LLM, 只读 lead_pool; 不写任何表。
"""

from __future__ import annotations

import calendar
import time

DAY_SECONDS = 86400
DEFAULT_WINDOW_DAYS = 7
# 通过率低于此值 → 优先归因"词面"(候选宽泛/不精准), 而非"供给不足"
PRECISION_FLOOR = 0.15


def days_left_in_month(today: time.struct_time | None = None) -> int:
    """本月剩余天数 (不含今天; 月末当天返 0)。自然月口径。"""
    t = today or time.localtime()
    last_day = calendar.monthrange(t.tm_year, t.tm_mon)[1]
    return max(0, last_day - t.tm_mday)


def compute_assessment(*, quota: int, claimed_month: int, backlog_stock: int,
                       pass_rate: float, supply_per_day: float, days_left: int,
                       collecting_ok: bool = True, daily_cap: int = 0,
                       scored: int = -1,
                       precision_floor: float = PRECISION_FLOOR) -> dict:
    """纯函数: 由实测输入算出评估块 (无 DB 依赖, 可单测)。

    quota           档位月含领取额度 (条)
    claimed_month   本月已领取 (条)
    backlog_stock   现存可领存量 (lead_pool new+sent)
    pass_rate       近期通过率 (质量指标)
    supply_per_day  日均新增候选 (近 7d 新建候选 ÷ 7)
    days_left       本月剩余天数 (不含今天)
    daily_cap       档位每日交付硬上限 (用于归因)
    scored          已评分样本数 (-1 未知; 0 → no_data)
    """
    quota = max(0, int(quota or 0))
    claimed_month = max(0, int(claimed_month or 0))
    backlog_stock = max(0, int(backlog_stock or 0))
    pass_rate = min(1.0, max(0.0, float(pass_rate or 0.0)))
    supply_per_day = max(0.0, float(supply_per_day or 0.0))
    days_left = max(0, int(days_left or 0))
    daily_cap = max(0, int(daily_cap or 0))

    commitment_remaining = max(0, quota - claimed_month)
    daily_need = ((commitment_remaining / days_left) if days_left > 0
                  else float(commitment_remaining))

    # 供给侧 (候选条目口径 — 与计费单位一致)
    projected_items = int(round(backlog_stock + supply_per_day * days_left))
    gap = projected_items - commitment_remaining

    # 质量侧 (其中预计相关 — 参考)
    backlog_sweep = int(round(backlog_stock * pass_rate))
    increment_per_day = round(supply_per_day * pass_rate, 1)
    increment_projection = int(round(increment_per_day * days_left))
    projected_relevant = backlog_sweep + increment_projection

    status = "committed_ok" if gap >= 0 else "shortfall"
    # 归因 = "瓶颈/风险" (与 status 解耦: 达标时也可能有质量或节流风险, 需如实报出)
    #   status       : 供给能否填满本月额度 (计费口径)
    #   gap_reason   : 限制/风险来源 (供 agent 决策: 扩面 / 换词 / 提额 / 等采集)
    if not collecting_ok:
        reason = "collecting"            # 采集停机/不足 — 扩词无用
    elif scored == 0:
        reason = "no_data"               # 尚无评分样本, 无法判断质量
    elif status == "shortfall" and supply_per_day < daily_need:
        reason = "supply_ceiling"        # 填不满额度且供给速度不够 (面/垂直热度限制)
    elif daily_cap and daily_need > daily_cap:
        reason = "capacity"              # 需求速度 > 每日硬上限 (节流成为瓶颈)
    elif pass_rate < precision_floor:
        reason = "word_face"             # 质量风险: 相关率过低
    else:
        reason = "ok"

    return {
        "status": status,
        "basis": "rolling",              # 滚动 7d 重算
        "backlog_stock": backlog_stock,
        "backlog_pass_rate": round(pass_rate, 3),
        "backlog_sweep": backlog_sweep,
        "supply_per_day": round(supply_per_day, 1),
        "daily_need": round(daily_need, 1),
        "daily_cap": daily_cap,
        "days_left_month": days_left,
        # 条目口径 (与计费单位一致 — 主判据)
        "projected_items_month": projected_items,
        "commitment_remaining": commitment_remaining,
        "gap": gap,
        "gap_reason": reason,
        # 质量口径 (参考: 其中预计相关)
        "increment_per_day": increment_per_day,
        "increment_projection": increment_projection,
        "projected_relevant_month": projected_relevant,
    }


def _window_start(days: int) -> str:
    """近 N 天的起点 (text 时间戳, 与库内格式一致, 可直接字符串比较/LIKE)。"""
    return time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - days * DAY_SECONDS))


def gather_and_assess(conn, subscription_id: int, quota: int, claimed_month: int,
                      collecting_ok: bool = True, daily_cap: int = 0,
                      window_days: int = DEFAULT_WINDOW_DAYS) -> dict:
    """只读采集 + 计算 (供 vibe_sub_health 调用; 异常不应中断健康查询)。"""
    lo = _window_start(window_days)
    now_ts = time.strftime("%Y-%m-%d %H:%M:%S")

    backlog_stock = int(conn.execute(
        "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status IN ('new','sent')",
        (subscription_id,)).fetchone()[0])

    # 近期通过率 (窗口内已评分候选); 窗口内样本不足 5 条 → 回落全量累计
    # 用 SUM(CASE ...) 而非 FILTER — SQLite/PG 双兼容 (开发库走 SQLite)
    row = conn.execute(
        "SELECT SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END) AS d, "
        "       SUM(CASE WHEN status IN ('delivered','rejected') THEN 1 ELSE 0 END) AS t "
        "FROM lead_pool WHERE sub_id=? AND created_at >= ?",
        (subscription_id, lo)).fetchone()
    d_win, t_win = int(row[0] or 0), int(row[1] or 0)
    if t_win < 5:
        row = conn.execute(
            "SELECT SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END), "
            "       SUM(CASE WHEN status IN ('delivered','rejected') THEN 1 ELSE 0 END) "
            "FROM lead_pool WHERE sub_id=?", (subscription_id,)).fetchone()
        d_win, t_win = int(row[0] or 0), int(row[1] or 0)
    pass_rate = (d_win / t_win) if t_win else 0.0

    # 日均新增候选 (近 7d 全部新建候选 ÷ 天数)
    supply_7d = int(conn.execute(
        "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND created_at >= ?",
        (subscription_id, lo)).fetchone()[0])
    supply_per_day = supply_7d / float(window_days)

    out = compute_assessment(
        quota=quota, claimed_month=claimed_month, backlog_stock=backlog_stock,
        pass_rate=pass_rate, supply_per_day=supply_per_day,
        days_left=days_left_in_month(), collecting_ok=collecting_ok,
        daily_cap=daily_cap, scored=t_win)
    # ── 2026-09-12: 供给口径标注 (C5 单订阅候选上限带来的口径变化) ──
    # `backlog_stock` 数的是 lead_pool 里的 new+sent, 而 C5 起单订阅存量被 cap 到
    # 5,000 (超出按 score/新近度裁尾) → 存量项天然有上限。若只看向存量, 会把
    # "已到政策上限"误读成"采集不足", 让 agent 去扩 sub 清单 (扩了也不增存量)。
    # 这里显式标注 + 在 shortfall 文案里区分"政策上限"与"真采集不足";
    # 主判据仍是近 7 天日均新增 (supply_per_day, 不受 cap 影响)。
    try:
        from vibedollar_v2.pipeline.word_optimizer import SUB_CAND_CAP as _cap
    except Exception:  # noqa: BLE001 — 导入失败回落常量
        _cap = 5000
    out["backlog_stock_capped"] = bool(backlog_stock >= _cap)
    out["stock_cap"] = int(_cap)
    out["supply_per_day"] = round(supply_per_day, 1)
    if out["backlog_stock_capped"] and str(out.get("status")) == "shortfall":
        out["gap_reason"] = (str(out.get("gap_reason", "")) +
                             f"（注: 候选存量已到单订阅上限 {_cap} 条 —— 存量项封顶是政策, "
                             "缺口主因看 近 7 天日均新增; 扩 sub 清单不会提高存量上限）")
    out["claimed_month"] = int(claimed_month or 0)
    out["assessed_at"] = now_ts
    out["window_days"] = window_days
    out["scored_in_window"] = t_win
    return out
