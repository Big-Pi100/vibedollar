#!/usr/bin/env python3
"""V3 承诺日线守卫 (2026-08-19 用户定稿: 承诺检测加每日最低量维度)。

用户核心关切: "套餐可以提前兑现完, 但不能用户需要时没有; 每天交付低于
平均线 → 用户怀疑能力" → 日线机制: 当日产出 < 配额/30 → 触发优化流程。

日线定义: quota / 30 (starter 800→27/天, pro 3000→100/天)
当日产出 = 当日 lead_pool 入池数 (2026-08-20 用户定稿: 只看入池)
  —— delivered_log 是用户领取动作, 不参与系统能力判定;
     系统只要每天持续产出 ≥ 日线, 用户随时来领都有货
缺口 → 触发: 词优化 (扩词, 提高产品侧匹配候选) + sub 换血 (提高数据源)

防抖: 每账号每日最多触发 N 次优化 (成本保护), 冷却独立于月投影优化。
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

DAILY_OUTPUT_CAP = 6        # 日线缺口触发优化: 每账号每日最多 6 次 (2026-08-20 用户定稿放开: 交付保底优先)
OPT_TRIGGER_THRESHOLD = 20  # 方案 A (2026-08-23): 候选存量(new+sent) < 20 才是优化信号
MONTH_DAYS = 30             # 日线分母


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def daily_output(api_key: str, tier: str, sub_id: int = 0) -> dict:
    """当日产出 vs 日线 (2026-08-20 用户定稿: 只看入池; E3 修复: 按 sub_id 粒度)。

    日线判定的是【系统生产能力】: 当日 lead_pool 入池数
    (delivered_log 是用户领取动作, 领不领是用户节奏, 不参与系统能力判定)
    quota: starter 800 / pro 3000 (对齐 QUOTA_BY_TIER)。
    E3 (2026-08-20 Review): sub_id 隔离 — 多订阅账号各自独立判线,
    欠产订阅不被其他订阅产出补平。
    """
    quota = {"starter": 800, "pro": 3000}.get(tier, 0)
    if quota == 0:
        return {"api_key": api_key, "sub_id": sub_id, "tier": tier, "quota": 0,
                "line": 0, "today": 0, "ok": True}
    line = max(1, quota // MONTH_DAYS)
    today = time.strftime("%Y-%m-%d")
    c = _conn()
    try:
        # 当日该订阅新入池 (lead_pool created_at 今日 + sub_id) = 该订阅今日产出
        if sub_id:
            pooled_today = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? "
                "AND created_at LIKE ?",
                (sub_id, api_key, today + "%")).fetchone()[0]
        else:
            pooled_today = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE api_key=? AND created_at LIKE ?",
                (api_key, today + "%")).fetchone()[0]
    finally:
        c.close()
    today_total = pooled_today
    return {"api_key": api_key, "sub_id": sub_id, "tier": tier, "quota": quota,
            "line": line, "pooled_today": pooled_today, "today": today_total,
            "ok": today_total >= line}


def _today_opt_count(c, api_key: str) -> int:
    """今日该账号日线缺口已触发次数 (optimize_log date+api_key)。"""
    return c.execute(
        "SELECT COUNT(*) FROM optimize_log WHERE date=? AND api_key=?",
        (time.strftime("%Y-%m-%d"), api_key)).fetchone()[0]


def guard(cfg=None) -> dict:
    """日线守卫 (2026-09-05 P3): 只报告缺口 — 不再触发服务端优化 (零 LLM)。

    返回缺口账号与状态。扩词由消费方 (前端编排器 / skill agent / 营销无头
    agent) 读 vibe_sub_health → 决策 → vibe_keyword_add/remove → vibe_opt_log。
    """
    c = _conn()
    try:
        # 全部 active 订阅 (每订阅独立判线 — 2026-08-20 Review E3 修复:
        # 原按 api_key 聚合, 多订阅用户总产出补平单订阅缺口 → 欠产订阅不优化)
        rows = c.execute(
            "SELECT s.id, s.api_key, a.tier FROM product_subs s "
            "JOIN api_keys a ON a.api_key = s.api_key "
            "WHERE s.status='active' AND a.status='active' AND s.product_id>0").fetchall()
        # P3 (2026-09-03 用户定稿): 内部账号排除 — vibedollar_mkt_ (自家
        # dogfood/内容证据/自跑案例 — 无客户承诺语义 — 100/天日线不现实 →
        # 每日 LLM 优化空转 81 次成本) 与 vibedollar_comp_ (竞品监控 —
        # 交付 0 设计行为) 不参与承诺日线守卫/自动优化。真实客户才触发。
        rows = [r for r in rows
                if not (str(r[1]).startswith("vibedollar_mkt_")
                        or "vibedollar_comp_" in str(r[1]))]
        today = time.strftime("%Y-%m-%d")
        results = []
        # 2026-08-23 方案 A (调查报告): 触发信号 = 候选存量 < 阈值 (new+sent),
        # 优先级按存量升序 (0 候选先优化) — 替代"今日产出<日线"的全触发
        cand_rows = []
        for sid, api_key, tier in rows:
            cand = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? "
                "AND status IN ('new','sent')", (sid,)).fetchone()[0]
            cand_rows.append((cand, sid, api_key, tier))
        cand_rows.sort(key=lambda x: x[0])
        for cand, sid, api_key, tier in cand_rows:
            # 2026-09-05 (P3 后端去 LLM): guard 只报告缺口 — 不再触发
            # optimize_product (服务端零 LLM)。扩词由消费方 (前端编排器 /
            # skill agent / 营销无头 agent) 读 vibe_sub_health → 决策 → 写回。
            # daily_output 保留 (缺口报告 — 消费方触发依据); optimize_events
            # 的历史由 vibe_opt_log (前端) 写。
            try:
                d = daily_output(api_key, tier, sid)
                if d.get("ok") or cand >= OPT_TRIGGER_THRESHOLD:
                    results.append({**d, "triggered": False,
                                    "reason": "ok" if d.get("ok") else "stock ok"})
                    continue
                # 缺口存在 — 报告不触发 (扩词归消费方)
                results.append({**d, "triggered": False,
                                "reason": "gap (consumer-driven — read vibe_sub_health)",
                                "cand_stock": cand})
            except Exception as _de:  # noqa: BLE001 — 循环体整体隔离
                results.append({"api_key": str(api_key)[:12], "sid": sid,
                                "triggered": False,
                                "reason": f"guard err {str(_de)[:80]}"})
                continue
    finally:
        c.close()
    return {"checked": len(results),
            "triggered": sum(1 for r in results if r.get("triggered")),
            "detail": results}


if __name__ == "__main__":
    import json
    from pipeline.config import Config
    env = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT / "prompts")
    r = guard(cfg)
    print(json.dumps(r, ensure_ascii=False, indent=1)[:1500])
