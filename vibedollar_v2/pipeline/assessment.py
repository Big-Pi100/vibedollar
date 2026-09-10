"""交付评估 (Delivery Assessment) — 2026-09-10 定稿实现。

模型 (docs/delivery-assessment-design-20260910.md, owner 已拍板 Q1-Q4):
    月预期交付 = 存量清面 + 增量预期 × 本月剩余天数
    存量清面   = 现存可评存量 × 近期通过率
    增量预期   = 日均新增相关供给 = (近 7d 新增候选 ÷ 7) × 通过率
    对照口径   = 月承诺剩余 (quota − claimed_month)   [自然月]
    status     = committed_ok / shortfall; 始终与承诺口径并存展示

口径细节 (已核实):
  - quota = 当月"已交付"条数配额 (TIER 字段 delivered_scope: starter 800/mo, pro 3000/mo);
    line = 2 × (quota // 30) 是**入池供给线** (不是交付线), 仅用于归因判断。
  - 通过率窗口 = 近 7d 已评分候选 (delivered + rejected); 不足则回落到全量累计。
  - 本模块**纯查询零 LLM**, 只读 lead_pool; 不写任何表, 不产生副作用。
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
                       collecting_ok: bool = True, scored: int = -1,
                       precision_floor: float = PRECISION_FLOOR) -> dict:
    """纯函数: 由实测输入算出评估块 (无 DB 依赖, 可单测)。

    口径 (2026-09-10 计费定稿后): `quota` = 档位**月含领取额度** (claimed_quota),
    `claimed_month` = 账号本月已领取条目数 (usage_log) —— 不再锚"已交付(delivered)"。
    backlog_stock   现存可评存量 (lead_pool new+sent)
    pass_rate       近期通过率 = delivered / (delivered + rejected)  [质量指标]
    supply_per_day  日均新增候选 (近 7d 新建候选 ÷ 7)
    days_left       本月剩余天数 (不含今天)
    scored          已评分样本数 (-1 = 未知); 0 时归因 no_data 而非 word_face
    """
    quota = int(quota or 0)
    claimed_month = int(claimed_month or 0)
    backlog_stock = int(backlog_stock or 0)
    pass_rate = float(pass_rate or 0.0)
    supply_per_day = float(supply_per_day or 0.0)
    days_left = int(days_left or 0)

    line = 2 * max(1, quota // 30) if quota else 0        # 入池供给线
    backlog_sweep = int(round(backlog_stock * pass_rate))
    increment_per_day = round(supply_per_day * pass_rate, 1)
    increment_projection = int(round(increment_per_day * days_left))
    projected_month = backlog_sweep + increment_projection
    commitment_remaining = max(0, quota - claimed_month)
    gap = projected_month - commitment_remaining
    status = "committed_ok" if gap >= 0 else "shortfall"

    if status == "committed_ok":
        reason = "ok"
    elif not collecting_ok:
        reason = "collecting"            # 采集停机/不足 — 扩词无用
    elif scored == 0:
        reason = "no_data"               # 尚无评分样本, 不做词面/供给归因
    elif pass_rate < precision_floor:
        reason = "word_face"            # 候选宽泛命中, 相关率过低
    elif supply_per_day < line:
        reason = "supply_ceiling"       # 垂直供给顶 (面已穷尽)
    else:
        reason = "capacity"             # 供给够, 瓶颈在配额/评分侧

    return {
        "status": status,
        "basis": "rolling",              # 滚动 7d 重算 (设计: 收敛判定 + 滚动复核)
        "backlog_stock": backlog_stock,
        "backlog_pass_rate": round(pass_rate, 3),
        "backlog_sweep": backlog_sweep,
        "supply_per_day": round(supply_per_day, 1),
        "increment_per_day": increment_per_day,
        "days_left_month": days_left,
        "increment_projection": increment_projection,
        "projected_month": projected_month,
        "commitment_remaining": commitment_remaining,
        "gap": gap,
        "gap_reason": reason,
        "line_per_day": line,
    }


def _window_start(days: int) -> str:
    """近 N 天的起点 (text 时间戳, 与库内格式一致, 可直接字符串比较/LIKE)。"""
    return time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - days * DAY_SECONDS))


def gather_and_assess(conn, subscription_id: int, quota: int, claimed_month: int,
                      collecting_ok: bool = True,
                      window_days: int = DEFAULT_WINDOW_DAYS) -> dict:
    """只读采集 + 计算 (供 vibe_sub_health 调用; 任何异常都不应中断健康查询)。"""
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
        days_left=days_left_in_month(), collecting_ok=collecting_ok, scored=t_win)
    out["assessed_at"] = now_ts
    out["window_days"] = window_days
    out["scored_in_window"] = t_win
    return out
