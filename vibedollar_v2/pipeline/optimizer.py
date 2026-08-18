#!/usr/bin/env python3
"""扩词/sub 自适应优化器 (方案 v4.1.1, M2 承诺检查 + M3 优化触发)。

稳态/优化态闸门:
  - 稳态: 承诺可兑现 → 用现词/sub 池跑管线, 零扩词成本
  - 优化态: 承诺不兑现 + 活跃 + 观测充足 → LLM 基于表现生成新词 → 替换+备份

表:
  optimize_log (date, api_key, tier, product, n_new_kw, n_new_sub, n_replaced, ts)
"""
import os
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.getenv("VIBEDOLLAR_DB",
                         str(Path(__file__).parent.parent.parent / "data" / "mcp_store.db")))

# ── M2 承诺检查常量 (方案 v4.1.1 决策点) ──
QUOTA_BY_TIER = {"starter": 800, "pro": 3000}
FULFILL_RATIO = 0.9        # projected >= quota × 0.9 → 可兑现 (安全线)
INACTIVE_DAYS = 7          # 最近 N 天无活动 → 不触发优化 (用户不活跃, 非词质量问题)
OPTIMIZE_DAILY_CAP = 3     # 每日优化上限 (防 LLM 反复调)
SAME_KEY_DAILY = 1         # 同一 api_key 每日 ≤1 次 (防单用户占满)
PRODUCT_COOLDOWN = 24 * 3600  # 同一产品优化后 24h 冷却


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""CREATE TABLE IF NOT EXISTS optimize_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL, api_key TEXT NOT NULL, tier TEXT,
        product TEXT, n_new_kw INTEGER DEFAULT 0, n_new_sub INTEGER DEFAULT 0,
        n_replaced INTEGER DEFAULT 0, ts TEXT)""")
    conn.commit()
    return conn


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str,
                        ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


# ── M2-A: 承诺兑现检查 ────────────────────────────────
def check_user_commitment(api_key: str) -> dict:
    """单用户承诺检查 (v4.1.1 §4.2):
       projected = delivered_actual / 运行天数 × 当月天数
       运行天数 = now - MAX(最早订阅激活, 月首) (v3: 月中订阅不误判)
       can_fulfill = projected >= quota × 0.9
    """
    conn = _conn()
    try:
        now = time.time()
        month_prefix = time.strftime("%Y-%m")
        month_start = time.mktime(time.strptime(month_prefix + "-01", "%Y-%m-%d"))

        ak = conn.execute("SELECT tier, last_active_at FROM api_keys WHERE api_key=?",
                          (api_key,)).fetchone()
        if not ak:
            return {"api_key": api_key, "error": "no such key"}
        tier, last_active = ak
        quota = QUOTA_BY_TIER.get(tier, 0)
        if quota == 0:
            return {"api_key": api_key, "tier": tier, "quota": 0,
                    "can_fulfill": True, "reason": "free tier no quota"}

        # 活跃过滤 (v2: 防"不领取"污染 — 用户不活跃非词质量问题)
        if last_active:
            days_inactive = (now - time.mktime(
                time.strptime(last_active, "%Y-%m-%d %H:%M:%S"))) / 86400
        else:
            days_inactive = INACTIVE_DAYS + 1  # 从未活跃 → 视为不活跃
        is_active = days_inactive <= INACTIVE_DAYS

        # delivered_actual: 该用户当月 delivered_log 计数
        delivered = conn.execute(
            "SELECT COUNT(*) FROM delivered_log "
            "WHERE api_key=? AND ts >= ?", (api_key, month_prefix + "-01")).fetchone()[0]

        # 运行天数: now - MAX(最早订阅激活, 月首) (v4.1.1 §4.6-4: min(created_at))
        earliest = conn.execute(
            "SELECT MIN(created_at) FROM product_subs WHERE api_key=? AND status='active'",
            (api_key,)).fetchone()[0]
        if earliest:
            try:
                activated = time.mktime(time.strptime(earliest, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                activated = month_start
            run_days = max(1, (now - max(activated, month_start)) / 86400)
        else:
            run_days = max(1, (now - month_start) / 86400)

        month_days = 30  # 近似当月天数
        projected = int(delivered / run_days * month_days)
        can_fulfill = projected >= quota * FULFILL_RATIO
        return {"api_key": api_key, "tier": tier, "quota": quota,
                "delivered_actual": delivered, "run_days": round(run_days, 1),
                "projected": projected, "can_fulfill": can_fulfill,
                "is_active": is_active, "days_inactive": round(days_inactive, 1)}
    finally:
        conn.close()


def check_all_users_commitment() -> list[dict]:
    """遍历 active 订阅用户, 返回不兑现+活跃的 (缺口最大优先)。"""
    conn = _conn()
    try:
        keys = [r[0] for r in conn.execute(
            "SELECT DISTINCT api_key FROM product_subs WHERE status='active'").fetchall()]
    finally:
        conn.close()
    results = []
    for k in keys:
        try:
            s = check_user_commitment(k)
            if not s.get("can_fulfill") and s.get("is_active"):
                results.append(s)
        except Exception:  # noqa: BLE001
            continue
    # 缺口最大优先 (projected/quota 最小)
    results.sort(key=lambda s: s["projected"] / max(1, s["quota"]))
    return results


# ── M2-B: 优化触发 (每日 3 次上限 + 观测门槛) ──────────
def _optimize_available() -> tuple[int, set[str]]:
    """今日已用次数 + 今日已优化过的 api_key 集合。"""
    conn = _conn()
    try:
        today = time.strftime("%Y-%m-%d")
        n = conn.execute("SELECT COUNT(*) FROM optimize_log WHERE date=?",
                         (today,)).fetchone()[0]
        keys = {r[0] for r in conn.execute(
            "SELECT api_key FROM optimize_log WHERE date=?", (today,)).fetchall()}
        return n, keys
    finally:
        conn.close()


def _has_observation(product: str) -> bool:
    """观测门槛 (v4.1.1 §4.2): 产品至少 1 次管线 + 词观测 ≥ MIN_QUERIES(3)。"""
    conn = _conn()
    try:
        # 有 active 订阅且跑过管线
        sub = conn.execute(
            "SELECT 1 FROM product_subs WHERE product=? AND status='active' "
            "AND last_run_at != '' LIMIT 1", (product,)).fetchone()
        if not sub:
            return False
        # 词观测 ≥ 3 (kw_feedback 有数据; 表不存在/空 → 门槛不过)
        try:
            row = conn.execute(
                "SELECT MAX(query_count) FROM kw_feedback").fetchone()
        except sqlite3.OperationalError:
            return False
        return bool(row and row[0] and row[0] >= 3)
    finally:
        conn.close()


def maybe_optimize() -> dict:
    """调度内调用: 找缺口最大用户 → (M3 占位: LLM 生成 → 替换)。每日上限 3 次。"""
    today_done, today_keys = _optimize_available()
    if today_done >= OPTIMIZE_DAILY_CAP:
        return {"triggered": False, "reason": "daily cap reached",
                "done": today_done}

    candidates = check_all_users_commitment()
    if not candidates:
        return {"triggered": False, "reason": "no under-fulfilling active user"}

    # 跳过: 今日已优化过的 key
    for s in candidates:
        if s["api_key"] in today_keys:
            continue
        # 观测门槛: 该用户任一产品有数据
        conn = _conn()
        try:
            products = [r[0] for r in conn.execute(
                "SELECT product FROM product_subs WHERE api_key=? AND status='active'",
                (s["api_key"],)).fetchall()]
        finally:
            conn.close()
        product = products[0] if products else ""
        if product and _has_observation(product):
            # M3 占位: llm_optimize_kw_subs + replace_low_value (下个里程碑)
            # 此处仅记录触发意图, 实际优化在 M3 实现
            conn = _conn()
            try:
                conn.execute(
                    "INSERT INTO optimize_log (date, api_key, tier, product, ts) "
                    "VALUES (?,?,?,?,?)",
                    (time.strftime("%Y-%m-%d"), s["api_key"], s["tier"],
                     product, time.strftime("%Y-%m-%d %H:%M:%S")))
                conn.commit()
            finally:
                conn.close()
            return {"triggered": True, "api_key": s["api_key"],
                    "product": product, "projected": s["projected"],
                    "quota": s["quota"], "done": today_done + 1}
        elif product:
            return {"triggered": False, "reason": "no observation yet",
                    "api_key": s["api_key"]}
    return {"triggered": False, "reason": "all candidates exhausted today"}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        for s in check_all_users_commitment():
            print(f"  {s['api_key'][:16]:18} {s['tier']:8} "
                  f"delivered={s['delivered_actual']} projected={s['projected']} "
                  f"quota={s['quota']} active={s['is_active']}")
    else:
        r = maybe_optimize()
        print(r)
