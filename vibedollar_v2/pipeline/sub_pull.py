#!/usr/bin/env python3
"""V3 sub_pull 拉取调度 (M2, 2026-08-19 V3 方案 §4.1/§4.4b/§4.4c)。

sub 自适应拉取频率 + 三态废止机制 (active/paused/retired):
- sub_pull_state: 每 sub 独立间隔, 重复率反馈 ±5min/±30min (1h 起步, §10.5 校准; 5min~24h 边界)
- 三态: active(拉取) → paused(停拉观察7天) → retired(出池删记录)
- 3 信号 (任一 → paused): 产出低 / 活跃死亡 / 源熔断
- 调度: tick_once() JOIN sub_monitor status='active' 到期拉取

依赖: post_store (入库), sub_monitor (池), sub_feedback (产出信号),
      source_circuit (健康信号)
"""
import json
from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent

# 自适应频率参数 (v6 §10.2, §10.5 实测校准 2026-08-19)
INIT_INTERVAL = 3600       # 1h 起步 (实测: 20 sub 建议间隔全 >2.5h, 600s 纯浪费)
MIN_INTERVAL = 300         # 5min 下限 (防 422)
MAX_INTERVAL = 86400       # 24h 上限 (防饿死)
STEP_INTERVAL = 300        # ±5min 步进 (部分重复)
BIG_STEP_INTERVAL = 1800   # 100% 重复大步降 +30min (快速收敛到低频)
REPEAT_DOWN_THRESHOLD = 0.20   # 重复率 >20% → 降频

# 废止信号参数 (v3.3 §4.4b)
PAUSE_OBSERVE_DAYS = 7         # paused → retired 观察期
EMPTY_STREAK_LIMIT = 3         # 连续 3 次空结果
DEAD_WINDOW_DAYS = 7           # 方案 B (2026-08-19): 窗口内无新帖判定 (max created_utc > 7d)
MIN_OBS = 3                    # 产出信号最低观测 (对齐 feedback)
LOW_HIT_RATIO = 1 / 3          # avg_score ≤ 1/3 (每 3 次拉取 ≤1 帖命中)
# 2026-09-07 (ArcticShift 悬挂防护): 每轮到期 sub 上限 — 悬挂时单轮
# 不瘫痪 (限 N/轮, 下轮继续); 正常期到期 sub 通常远小于 N, 无行为变化。
TICK_BATCH = 40


def _conn():
    conn = db_conn()
    # 2026-08-19: WAL + busy_timeout — 多进程 (mcp-server/v3-backend) 写冲突防护
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    init_tables(conn)
    return conn


def init_tables(conn: sqlite3.Connection | None = None) -> None:
    """幂等建表: sub_pull_state + sub_monitor (对齐 monitor.py, 干净库可用)。"""
    own = conn is None
    c = conn or db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS sub_monitor (
        sub TEXT PRIMARY KEY,
        avg_hit REAL DEFAULT 0,
        query_count INT DEFAULT 0,
        last_observed TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        created_at TEXT DEFAULT '')""")
    c.execute("""CREATE TABLE IF NOT EXISTS sub_pull_state (
        sub TEXT PRIMARY KEY,
        current_interval INTEGER DEFAULT 600,
        last_pull_at TEXT DEFAULT '',
        last_post_ids TEXT DEFAULT '{}',
        last_repeat_rate REAL DEFAULT 0,
        empty_streak INTEGER DEFAULT 0,
        repeat_full_streak INTEGER DEFAULT 0,
        paused_at TEXT DEFAULT '',
        created_at TEXT)""")
    # v5.0 (2026-08-20 增量水位): 记录已拉到的最高帖子时间戳
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(sub_pull_state)")]
        if "last_max_utc" not in cols:
            c.execute("ALTER TABLE sub_pull_state ADD COLUMN last_max_utc INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    # 2026-09-09 (v2.2 sub 锚点 — docs/sub-anchor-search-redesign-20260909.md
    # §5.1③): sub_pull_request — 池外 sub 批量取货请求队列 (全局串行执行)。
    # agent 清单 (vibe_sub_list_update) 引用的池外 sub → 入队 → 独立取货
    # worker 串行帖+评滚动拉 (fetch_subreddit_posts_roll/comments_roll) →
    # 入库 + ensure_sub。帖:评 双通道, 目标 max(7d 窗口, 3000 条)。
    c.execute("""CREATE TABLE IF NOT EXISTS sub_pull_request (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub TEXT NOT NULL UNIQUE,
        req_sub_id INTEGER DEFAULT 0,   -- 请求订阅 (归属; 0=全局/深补拉)
        days INTEGER DEFAULT 7,         -- 取货窗口 (7=浅试货; 90=deep 深补拉)
        status TEXT DEFAULT 'pending',  -- pending/running/done/failed
        created_at TEXT DEFAULT '',
        started_at TEXT DEFAULT '',
        finished_at TEXT DEFAULT '',
        n_posts INTEGER DEFAULT 0,
        n_comments INTEGER DEFAULT 0,
        err TEXT DEFAULT '',
        UNIQUE(sub))""")
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(sub_pull_request)")]
        if "days" not in cols:
            c.execute("ALTER TABLE sub_pull_request ADD COLUMN days INTEGER DEFAULT 7")
    except sqlite3.OperationalError:
        pass
    c.commit()
    if own:
        c.close()


def ensure_sub(sub: str) -> dict:
    """新 sub 入池 (v3.3 §4.4b): sub_monitor active + sub_pull_state 1h 起步 (§10.5 校准)。
    重新发现同名 retired sub → re-active (1h 起步重建)。

    (2026-08-19 review 修复): INSERT OR REPLACE → INSERT OR IGNORE —
    已 active 的 sub 保留原 current_interval (防每次 ensure 重置自适应收敛值;
    daily 换血/词搜发现的重复 ensure 不再破坏收敛)。"""
    sub = norm_sub(sub)
    c = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        row = c.execute("SELECT status FROM sub_monitor WHERE sub=?", (sub,)).fetchone()
        if row:
            # 2026-08-20 Review D2 修复: 仅 retired (出池后重新发现) 才复活;
            # paused (低产观察期) 保持 — 否则词搜每 30min 会立即复活暂停 sub
            if row[0] == "retired":
                c.execute("UPDATE sub_monitor SET status='active' WHERE sub=?", (sub,))
        else:
            c.execute("INSERT OR IGNORE INTO sub_monitor "
                      "(sub, status, created_at) VALUES (?, 'active', ?)", (sub, now))
        # 已存在保留原间隔; 新 sub / re-active 才 1h 起步
        cur = c.execute("INSERT OR IGNORE INTO sub_pull_state "
                        "(sub, current_interval, created_at) VALUES (?, ?, ?)",
                        (sub, INIT_INTERVAL, now))
        created = cur.rowcount > 0
        interval = created and INIT_INTERVAL or \
            c.execute("SELECT current_interval FROM sub_pull_state WHERE sub=?",
                      (sub,)).fetchone()[0]
        c.commit()
        # 2026-08-20 Review D3 修复: 返回 created (调用方不再用 interval==3600 猜)
        return {"sub": sub, "interval": interval, "created": created}
    finally:
        c.close()


# ── v2.2 池外 sub 批量取货 (2026-09-09 — docs/sub-anchor-search-redesign ──
#    §5.1③): agent 清单引用的池外 sub → sub_pull_request 队列 → 独立 worker
#    串行帖+评滚动拉 (双通道, 目标 max(7d 窗口, 3000 条)) → 入库 + 入池。
#    与 60s tick 共享 ArcticShift 全局锁 (provider._ARCTIC_LOCK) — 天然串行防风暴。
BULK_PULL_DAYS = 7      # 首次取货窗口 (7d; deep 深补拉 90d 由 reserve 触发)
BULK_PULL_CAP = 3000    # 每通道保底/封顶条数 (max(7d, 3000) 的 3000 分量)


def account_daily_ingest(sub_id: int, day_prefix: str) -> int:
    """账号当日入库量 (帖子+评论) — 公平使用口径 (2026-09-10 计费定稿)。

    入库 = 我方后台"拉取+匹配"工作量 (不计费、客户不可见); 计到此账号**面部所有 sub**
    今日新增入库的条目数。用于 daily_ingest_cap 闸 (超出顺延次日, 不丢货)。
    """
    c = _conn()
    try:
        row = c.execute("SELECT api_key FROM product_subs WHERE id=?",
                        (int(sub_id),)).fetchone()
        if not row:
            return 0
        subs = [r[0] for r in c.execute(
            "SELECT DISTINCT sub FROM product_sub_list WHERE sub_id IN "
            "(SELECT id FROM product_subs WHERE api_key=?)", (row[0],)).fetchall()]
        total = 0
        for s in subs:
            sl = (s or "").lower()
            try:
                total += int(c.execute(
                    "SELECT COUNT(*) FROM post_store WHERE LOWER(sub)=? "
                    "AND fetched_at LIKE ?", (sl, day_prefix + "%")).fetchone()[0] or 0)
                total += int(c.execute(
                    "SELECT COUNT(*) FROM comment_store WHERE LOWER(sub)=? "
                    "AND fetched_at LIKE ?", (sl, day_prefix + "%")).fetchone()[0] or 0)
            except Exception:  # noqa: BLE001 — 老库列名差异兜底
                pass
        return total
    finally:
        c.close()


def enqueue_bulk_pull(sub: str, req_sub_id: int = 0, days: int = 7) -> dict:
    """池外 sub 取货入队 (幂等 — UNIQUE(sub); 已在池跳过)。

    days: 取货窗口 — 7=浅试货 (默认) / 90=deep 深补拉 (reserve 升 deep 触发)。
    已有行: pending/running 跳过 (在途); done/failed → 重置 pending
    (failed 重试 / done 若换 days 更深的窗口如 7→90 也重拉补历史)。
    触发: vibe_sub_list_update 列出 needs_pull sub; reserve_sync 升 deep。

    公平使用 (2026-09-10 计费定稿): req_sub_id>0 且该账号当日入库已达
    daily_ingest_cap → 不立即拉, 把请求 created_at 设为**次日 00:00**
    (worker 只跑 created_at<=now 的 pending) → 自然顺延、不丢货、不计费。
    """
    sub = norm_sub(sub)
    if not sub:
        return {"ok": False, "err": "empty"}
    from vibedollar_v2.pipeline.billing import (
        TIER_LIMITS, ingest_allowed, next_day_start)
    c = _conn()
    try:
        in_pool = c.execute(
            "SELECT 1 FROM sub_monitor WHERE sub=? AND status='active'",
            (sub,)).fetchone()
        if in_pool:
            return {"ok": True, "queued": False, "reason": "in_pool"}
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        # 公平使用闸 (仅对带归属订阅的请求)
        deferred_at = ""
        if int(req_sub_id or 0) > 0:
            try:
                trow = c.execute(
                    "SELECT a.tier FROM product_subs s JOIN api_keys a "
                    "ON a.api_key=s.api_key WHERE s.id=?", (int(req_sub_id),)).fetchone()
                tier = (trow[0] if trow else "") or "free"
                cap = int(TIER_LIMITS.get(tier, TIER_LIMITS["free"])["daily_ingest_cap"])
                used = account_daily_ingest(int(req_sub_id), now[:10])
                gate = ingest_allowed(used=used, cap=cap)
                if not gate["allowed"]:
                    deferred_at = next_day_start(now)
                    now = deferred_at          # 入队时间 = 次日 00:00 → worker 顺延
            except Exception:  # noqa: BLE001 — 闸失败不阻塞正常拉取
                deferred_at = ""
        row = c.execute(
            "SELECT status, days FROM sub_pull_request WHERE sub=?", (sub,)).fetchone()
        if row:
            st, prev_days = row[0], int(row[1] or 7)
            if st in ("pending", "running"):
                return {"ok": True, "queued": False, "reason": f"already {st}"}
            if days <= prev_days and st == "done":
                return {"ok": True, "queued": False, "reason": "done"}
            # failed 重试 或 done 需更深窗口 → 重置 pending
            c.execute(
                "UPDATE sub_pull_request SET status='pending', days=?, "
                "err='', finished_at='', n_posts=0, n_comments=0, "
                "created_at=? WHERE sub=?",
                (days, now, sub))
            c.commit()  # 独立连接 — 显式 commit (close 回滚丢队列)
            if deferred_at:
                return {"ok": True, "queued": False, "reason": "fair_use_deferred",
                        "deferred_to": deferred_at,
                        "message": (f"今日入库额度已满 — 该 sub 顺延至 {deferred_at} "
                                    "自动拉取 (不丢货, 不计费)")}
            return {"ok": True, "queued": True, "reason": "requeue"}
        cur = c.execute(
            "INSERT OR IGNORE INTO sub_pull_request "
            "(sub, req_sub_id, days, status, created_at) VALUES (?,?,?, 'pending', ?)",
            (sub, int(req_sub_id or 0), int(days or 7), now))
        c.commit()  # 独立连接 — 必须显式 commit (否则 close 回滚, 队列丢失)
        if deferred_at:
            return {"ok": True, "queued": False, "reason": "fair_use_deferred",
                    "deferred_to": deferred_at,
                    "message": (f"今日入库额度已满 — 该 sub 顺延至 {deferred_at} "
                                "自动拉取 (不丢货, 不计费)")}
        return {"ok": True, "queued": cur.rowcount > 0}
    finally:
        c.close()


def run_bulk_pull_once(sub: str | None = None) -> dict:
    """取货执行器 (worker 每轮调): 处理一个 pending 请求。

    按请求的 days 窗口: 帖 (fetch_subreddit_posts_roll) + 评
    (fetch_subreddit_comments_roll) 各自滚动拉 → upsert_posts / upsert_comments
    → ensure_sub 入池 (tick 增量接管)。返回统计; 失败标记 failed (err 留档)。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    c = _conn()
    try:
        _now = time.strftime("%Y-%m-%d %H:%M:%S")
        # created_at <= now: 公平使用顺延的请求 (created_at=次日 00:00) 当日不跑
        if sub is not None:
            row = c.execute(
                "SELECT id, sub, days, req_sub_id FROM sub_pull_request WHERE sub=? "
                "AND status='pending' AND created_at <= ?", (sub, _now)).fetchone()
        else:
            row = c.execute(
                "SELECT id, sub, days, req_sub_id FROM sub_pull_request "
                "WHERE status='pending' AND created_at <= ? ORDER BY id LIMIT 1",
                (_now,)).fetchone()
        if not row:
            return {"ran": False}
        rid, s, days = int(row[0]), str(row[1]), int(row[2] or BULK_PULL_DAYS)
        req_sub_id = int(row[3] or 0)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        c.execute("UPDATE sub_pull_request SET status='running', started_at=? "
                  "WHERE id=?", (now, rid))
        c.commit()
    finally:
        c.close()
    res: dict = {"ran": True, "sub": s, "rid": rid, "n_posts": 0, "n_comments": 0}
    status = "done"
    try:
        prov = ArcticShiftProvider()
        pr = prov.fetch_subreddit_posts_roll(s, days=days, cap=post_store.SHALLOW_KEEP_TOP)
        res["n_posts"] = post_store.upsert_posts(pr["posts"])
        cr = prov.fetch_subreddit_comments_roll(s, days=days, cap=post_store.SHALLOW_KEEP_TOP)
        res["n_comments"] = post_store.upsert_comments(cr["comments"])
        ensure_sub(s)  # 入池 (低频起步; 评分 relevant ≥1 后升频 — HIGH 由 reserve)
        res["err"] = None
    except Exception as e:  # noqa: BLE001
        res["err"] = str(e)[:120]
        status = "failed"
    c = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        c.execute(
            "UPDATE sub_pull_request SET status=?, finished_at=?, n_posts=?, "
            "n_comments=?, err=? WHERE id=?",
            (status, now, res["n_posts"], res["n_comments"], res.get("err") or "",
             rid))
        c.commit()
    finally:
        c.close()
    # e2e 问题⑤ (2026-09-09): 取货 done 即触发关联订阅匹配 — 新语料就位
    # 立即入候选, 不等 30min 管线轮 (否则晚入池 sub 的货要等下轮匹配波,
    # agent 误判为无货)。req_sub_id>0 → 直接跑该订阅; =0 (deep 深补拉) →
    # 查 product_sub_list 引用该 sub 的全部 active 订阅跑。
    if status == "done" and not res.get("err"):
        try:
            from vibedollar_v2.pipeline import product_match
            target_subs = [req_sub_id] if req_sub_id > 0 else []
            if not target_subs:
                _c2 = _conn()
                try:
                    target_subs = [int(r[0]) for r in _c2.execute(
                        "SELECT ps.id FROM product_sub_list psl "
                        "JOIN product_subs ps ON ps.id = psl.sub_id "
                        "WHERE LOWER(psl.sub)=LOWER(?) AND ps.status='active'",
                        (s,)).fetchall()]
                finally:
                    _c2.close()
            for _sid in dict.fromkeys(target_subs):
                try:
                    product_match.run_product_pipeline(int(_sid))
                except Exception:  # noqa: BLE001 — 单订阅触发失败不影响取货
                    pass
        except Exception:  # noqa: BLE001
            pass
    return res


def pause_sub(sub: str, reason: str) -> None:
    """paused: 停拉 (sub_pull_state 保留, 观察期)。"""
    c = _conn()
    try:
        c.execute("UPDATE sub_monitor SET status='paused' WHERE sub=?", (sub,))
        c.execute("UPDATE sub_pull_state SET paused_at=? WHERE sub=?",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), sub))
        c.commit()
    finally:
        c.close()


def retire_sub(sub: str) -> None:
    """retired: 出池, 删除 sub_pull_state (彻底停拉, v3.3)。"""
    c = _conn()
    try:
        c.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
        c.execute("DELETE FROM sub_pull_state WHERE sub=?", (sub,))
        c.commit()
    finally:
        c.close()


def _adjust_interval(prev_ids: list[str], cur_ids: list[str],
                     interval: int, empty_streak: int,
                     is_incremental: bool = False) -> tuple[int, int]:
    """自适应频率 (v6 §10.2 + §10.5 实测校准 2026-08-19): 重复率反馈。

    实测: 20 sub 建议间隔全部 >2.5h (最快 171min), 10min 起步纯浪费
    → INIT_INTERVAL 600→3600; 降频步长分级 (100% 重复大步降, 快速收敛)
    v5.0 (2026-08-20 增量水位): is_incremental=True 时空结果(无新帖)不判死 —
      增量拉取 fetched=0 是小 sub 正常更新慢, 不是 dead (防误暂停)。
    返回 (新间隔, 新 empty_streak)。"""
    if not cur_ids:
        if is_incremental:
            # 增量模式: 无新帖 → 间隔适度拉长, empty_streak 不累计 (不判死)
            return min(interval + STEP_INTERVAL, MAX_INTERVAL), empty_streak
        # 冷启动空结果 → 不提升频率 (sub 冷清, 非漏帖), empty_streak 递增
        return max(interval, MIN_INTERVAL), empty_streak + 1
    if not prev_ids:
        # 首次拉取, 维持
        return interval, 0
    inter = len(set(prev_ids) & set(cur_ids))
    rate = inter / len(prev_ids) if prev_ids else 0
    if rate > REPEAT_DOWN_THRESHOLD:
        # 太勤 (大多是旧帖) → 降频; 分级步长: >95% 完全没新帖 → 大步 +30min
        step = BIG_STEP_INTERVAL if rate >= 0.95 else STEP_INTERVAL
        return min(interval + step, MAX_INTERVAL), 0
    if rate <= 0:
        # 无重复且两次都有帖 → 太稀 (limit 截断漏帖) → 提频
        # 2026-08-20 Review D1 修复: 增量模式按新帖数分档 —
        #   增量时 prev=旧水位 cur=全新帖, rate 恒 0, 原逻辑每次提频 → 5min 风暴
        #   分档: 新帖多(≥10) → 小步提频(活跃需更勤); 新帖少(1-9) → 维持;
        #         空 → 上方分支微升。冷启动(非增量)仍用原重复率逻辑
        if is_incremental:
            if len(cur_ids) >= 10:
                return max(interval - STEP_INTERVAL, MIN_INTERVAL), 0
            return interval, 0
        return max(interval - STEP_INTERVAL, MIN_INTERVAL), 0
    # 0 < rate ≤ 20% → 合适, 维持
    return interval, 0


def _check_pause_signals(sub: str, empty_streak: int) -> str | None:
    """2 信号 (v3.3 §4.4b, 任一 → paused)。返回 reason 或 None。

    2026-09-02 (rereview A3 — 复活机制/信号口径修正): **移除原信号 1
    (sub_feedback 产出低 low_output)** — sub 全量拉取架构下 post_store 供给
    与产品词匹配解耦: sub_pull 拉帖 = 无条件供给 (给所有产品共享匹配);
    sub_feedback.avg_score = 产品词命中率 (产品侧信号 — 因客户产品不同而
    不同 — 单产品词表变化/退订会拉低) — 用它判 sub 停拉 = 产品信号误杀
    供给健康 sub (帖仍新鲜 — 未来词/新产品仍可命中)。sub_pull 只按
    【供给侧】判死 (信号 2: 空结果/窗口无新帖)。产品侧信号由 decide_sub
    管 (只影响优先级 — 不删 sub_pull_state — 复活靠 ensure_sub: 词搜/
    扩池注册重新发现 retired → active — L1 由 stage_6 每日 ensure)。
    容错: sub_feedback/source_circuit 表可能不存在 (M2 阶段未建) → 跳过。"""
    c = _conn()
    try:
        # 信号 2a: 连续 3 次空结果
        if empty_streak >= EMPTY_STREAK_LIMIT:
            return f"dead_sub: {empty_streak} empty"
        # 信号 2b (方案 B, 2026-08-19 用户定稿): 24h 上限 + post_store 窗口内无新帖
        # 不再累计 repeat_full_streak (冷清 sub 100% 重复属正常, 不判死)
        iv_row = c.execute("SELECT current_interval FROM sub_pull_state WHERE sub=?",
                           (sub,)).fetchone()
        if iv_row and iv_row[0] >= MAX_INTERVAL:
            ps_row = c.execute(
                "SELECT MAX(created_utc) FROM post_store WHERE sub=?", (sub,)).fetchone()
            max_utc = ps_row[0] if ps_row and ps_row[0] else 0
            if max_utc and (int(time.time()) - max_utc) > DEAD_WINDOW_DAYS * 86400:
                return f"dead_sub: no new posts {DEAD_WINDOW_DAYS}d (max_utc={max_utc})"
        return None
    finally:
        c.close()


# ── V2 复兴阶段 2-A1: sub → 承诺缺口映射 (2026-08-27) ──────────
# 复用 commitment_guard.daily_output 日线口径: 当日入池 < quota/30 → 欠产。
# gap_level: 0=健康/无关联, 1=欠产 (当日入池>0 但 <日线), 2=严重欠产 (当日入池=0)
# 用途: A2 tick_once 拉取优先级 + A3 capacity_evict 承诺保护。
def _sub_commitment_map(c, subs: list[str], now_str: str = "") -> dict[str, int]:
    """sub → 承诺缺口等级 (阶段 2-A1, 拉取优先级排序用)。

    关联路径: lead_pool.subreddit → sub_id → product_subs(api_key,tier)
    日线口径与 commitment_guard.daily_output 一致 (quota/30, starter 27, pro 100)。
    每轮到期 sub 通常 0-3 个 → 开销可忽略; 失败降级全 0 (不影响拉取)。
    """
    if not subs:
        return {}
    today = now_str[:10] or time.strftime("%Y-%m-%d")
    gap = {s: 0 for s in subs}
    try:
        in_marks = ",".join("?" * len(subs))
        rows = c.execute(
            "SELECT subreddit, sub_id FROM lead_pool "
            "WHERE subreddit != '' AND sub_id > 0 AND subreddit IN (" + in_marks + ")",
            list(subs)).fetchall()
        sub_to_sids: dict[str, set[int]] = {}
        for sr, sid in rows:
            s = norm_sub(sr)
            if s in gap:
                sub_to_sids.setdefault(s, set()).add(sid)
        if not sub_to_sids:
            return gap
        sids = {x for v in sub_to_sids.values() for x in v}
        sid_marks = ",".join("?" * len(sids))
        sub_meta = {}
        for r in c.execute(
            "SELECT s.id, s.api_key, a.tier FROM product_subs s "
            "JOIN api_keys a ON a.api_key = s.api_key "
            "WHERE s.status='active' AND s.id IN (" + sid_marks + ")", list(sids)).fetchall():
            sub_meta[r[0]] = (r[1], r[2])
        for s, ids in sub_to_sids.items():
            worst = 0
            for sid in ids:
                meta = sub_meta.get(sid)
                if not meta:
                    continue
                api_key, tier = meta
                quota = {"starter": 800, "pro": 3000}.get(tier, 0)
                if quota <= 0:
                    continue
                line = max(1, quota // 30)
                n_today = c.execute(
                    "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? "
                    "AND created_at LIKE ?", (sid, api_key, today + "%")).fetchone()[0]
                if n_today == 0:
                    worst = max(worst, 2)
                elif n_today < line:
                    worst = max(worst, 1)
            if worst:
                gap[s] = worst
    except Exception:  # noqa: BLE001 — 承诺映射失败降级全 0 (不影响拉取)
        pass
    return gap


def tick_once(provider=None, now_ts: int | None = None) -> dict:
    """单次调度 (§4.4c): JOIN sub_monitor status='active' 到期拉取。
    provider: 传入或延迟构造 ArcticShiftProvider。返回统计。

    V2 复兴阶段 2-A2: 承诺优先排序 — 同到期窗口内, 关联欠产订阅的
    sub 先拉 (gap_level DESC), 其余按到期先后; 不绕过到期条件 (防饿死)。
    """
    from vibedollar_v2.pipeline import post_store
    now_ts = now_ts or int(time.time())
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    pulled, paused, errors = [], [], []
    n_prioritized = 0
    _gap: dict[str, int] = {}

    c = _conn()
    try:
        # TICK_BATCH (2026-09-07): 每轮到期 sub 上限 — ArcticShift 部分悬挂
        # (连接成功但不发响应头) 时, 每 sub 硬等 23s → 全量到期 sub (数百)
        # 单轮拖死调度 (心跳停摆实据 04:14-04:2x)。限 N/轮, 下轮继续 —
        # 悬挂 sub 最多拖慢 N×23s, 不瘫痪整链。正常期到期 sub 通常 <N,
        # LIMIT 不改变行为。
        rows = c.execute(
            "SELECT s.sub, s.current_interval, s.last_pull_at, s.last_post_ids, "
            "       s.empty_streak, s.last_max_utc "
            "FROM sub_pull_state s JOIN sub_monitor m "
            "  ON m.sub = s.sub AND m.status='active' "
            "WHERE s.last_pull_at = '' OR s.last_pull_at <= ? "
            "LIMIT ?",
            (now_str, TICK_BATCH)).fetchall()
        if len(rows) > 1:
            _gap = _sub_commitment_map(c, [r[0] for r in rows], now_str)
            rows = sorted(rows, key=lambda r: (-_gap.get(r[0], 0), r[2] or ""))
    finally:
        c.close()

    for sub, interval, last_pull, last_ids_json, empty_streak, last_max_utc in rows:
        if _gap.get(sub, 0) > 0:
            n_prioritized += 1
        try:
            # M6 (2026-08-19): 熔断检查 (死代码接线) — arctic open → 跳过, 避免 422 风暴
            from vibedollar_v2.pipeline.monitoring import (circuit_state, update_circuit,
                                                           record_source_stats)
            SRC = "arctic_shift"
            cst = circuit_state(SRC)
            if cst["skip"]:
                errors.append({"sub": sub, "err": "circuit open (skip)"})
                continue
            if provider is None:
                from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
                    ArcticShiftProvider)
                provider = ArcticShiftProvider()
            # v5.0 增量水位: 有水位 → 只拉水位之后的新帖 (new>0 → 自适应提频)
            # 冷启动 (水位=0) → after=None → 近 7/90 天全量首拉 (2026-09-03 B2:
            # 拉取窗口按储备层推导 — deep 90 天深储备全量历史; shallow/none 7 天
            # 轻量首拉 — 防浅储备 sub 冷启动拉 90 天 (cleanup 每日只留 7 天 —
            # API 浪费 + 存量瞬时膨胀))
            after_ts = int(last_max_utc) if last_max_utc else None
            _days = post_store.POST_WINDOW_DAYS
            if after_ts is None:
                _tier = "shallow"
                try:
                    _c3 = _conn()
                    try:
                        _rr = _c3.execute(
                            "SELECT tier FROM sub_reserve WHERE sub=?", (sub,)).fetchone()
                        if _rr:
                            _tier = _rr[0]
                    finally:
                        _c3.close()
                except Exception:  # noqa: BLE001 — sub_reserve 未建/不可读 → 默认浅
                    pass
                _days = (post_store.POST_WINDOW_DAYS if _tier == "deep"
                         else post_store.SHALLOW_WINDOW_DAYS)
            res = post_store.pull_sub(sub, provider, days=_days, after=after_ts)
            # M6: 健康记录 + 熔断更新 (每次拉取后)
            ok = res.get("err") is None
            update_circuit(SRC, ok)
            record_source_stats(sub, {SRC: {"ok": ok, "n": res.get("fetched", 0),
                                            "t": res.get("t", 0)}})
            # v5.0 水位推进: 用拉取返回的 max created_utc (覆盖 new=0 冷启动,
            # 不再依赖 post_store 旧数据 created_utc=0 的聚合)
            if ok and res.get("max_utc", 0):
                try:
                    c2 = _conn()
                    try:
                        c2.execute("UPDATE sub_pull_state SET last_max_utc=? WHERE sub=?",
                                   (int(res["max_utc"]), sub))
                        c2.commit()
                    finally:
                        c2.close()
                except Exception:  # noqa: BLE001 — 水位失败不影响主流程
                    pass
            cur_ids = _extract_ids(res)
            # 2026-09-07 (摄入停滞根因): last_post_ids 脏数据 ("'{}'" 带外层
            # 引号 — 历史写入 bug) → json.loads 抛 'Expecting value' → 单 sub
            # 拉取成功但 tick 循环崩 → 40 sub 全入 errors → pulled=0 → 摄入
            # 停滞 (12:33 实证 1232 到期 sub 9h 未拉)。_safe_loads 脏数据
            # 当空列表 — 拉取不中断; 顺带清洗存量脏行。
            prev_ids = _safe_loads(last_ids_json)
            new_interval, new_empty = _adjust_interval(
                prev_ids, cur_ids, interval, empty_streak,
                is_incremental=after_ts is not None)
            repeat_rate = (_repeat_rate(prev_ids, cur_ids))
            c = _conn()
            try:
                c.execute(
                    "UPDATE sub_pull_state SET current_interval=?, last_pull_at=?, "
                    "last_post_ids=?, last_repeat_rate=?, empty_streak=? WHERE sub=?",
                    (new_interval, now_str, json.dumps(cur_ids), repeat_rate,
                     new_empty, sub))
                c.commit()
            finally:
                c.close()
            pulled.append({"sub": sub, "new": res.get("new", 0),
                           "fetched": res.get("fetched", 0), "interval": new_interval})
            # 信号检查 → paused (方案 B: 不再传 repeat_full_streak)
            reason = _check_pause_signals(sub, new_empty)
            if reason:
                pause_sub(sub, reason)
                paused.append({"sub": sub, "reason": reason})
        except Exception as e:  # noqa: BLE001 — 单 sub 失败不阻塞
            errors.append({"sub": sub, "err": str(e)[:80]})

    retired = _finalize_paused()
    return {"pulled": pulled, "paused": paused, "errors": errors,
            "retired": retired, "ts": now_str,
            "prioritized": n_prioritized}


def _extract_ids(res: dict) -> list[str]:
    """拉取结果 → 帖 id 集合 (重复率计算)。"""
    return list(res.get("ids") or [])


def _safe_loads(raw) -> list:
    """安全解析 last_post_ids (2026-09-07): 脏数据 ("'{}'" 带外层引号 / 损坏)
    当空列表 — 防 json.loads 抛 'Expecting value' 中断 tick 循环。"""
    if not raw:
        return []
    try:
        v = json.loads(raw)
        return v if isinstance(v, list) else []
    except Exception:  # noqa: BLE001 — 脏数据降级空
        return []


def _repeat_rate(prev: list[str], cur: list[str]) -> float:
    if not prev:
        return 0.0
    return len(set(prev) & set(cur)) / len(prev)


def _advance_watermark(sub: str) -> int | None:
    """v5.0 增量水位: 该 sub 已入库最高 created_utc (从 post_store 聚合)。"""
    from vibedollar_v2.pipeline import post_store
    c = post_store._conn()
    try:
        r = c.execute("SELECT MAX(created_utc) FROM post_store WHERE sub=?",
                      (sub,)).fetchone()
    finally:
        c.close()
    return int(r[0]) if r and r[0] else None


def _finalize_paused() -> list[str]:
    """paused 满 7 天仍无改善 → retired + 删除 sub_pull_state (v3.3)。

    2026-09-02 (rereview A3 — 复活机制): retire 前检查【供给侧是否恢复】—
    paused 期间若该 sub 有新帖被拉入 (post_store max_utc 近 DEAD_WINDOW_DAYS)
    → 复活回 active (不 retire — 供给恢复了 — 删除仅因产品侧误判的旧 pause);
    无新帖 → 真死 → retired。复活 = ensure_sub 重新发现 (词搜/扩池 —
    L1 由 stage_6 每日 ensure) — retired 后任何重新注册即 active (1h 起步)。
    """
    c = _conn()
    retired = []
    revived = []
    try:
        rows = c.execute(
            "SELECT sub, paused_at FROM sub_pull_state WHERE paused_at != ''").fetchall()
        for sub, paused_at in rows:
            try:
                pts = time.mktime(time.strptime(paused_at, "%Y-%m-%d %H:%M:%S"))
                if time.time() - pts < PAUSE_OBSERVE_DAYS * 86400:
                    continue
                # 复活检查: paused 期间该 sub 是否重新有新帖 (供给侧恢复)
                ps_row = c.execute(
                    "SELECT MAX(created_utc) FROM post_store WHERE sub=?",
                    (sub,)).fetchone()
                max_utc = ps_row[0] if ps_row and ps_row[0] else 0
                if max_utc and (int(time.time()) - max_utc) <= DEAD_WINDOW_DAYS * 86400:
                    # 供给恢复 → 复活 (清 paused — 保持 active 从 1h 重新拉)
                    c.execute(
                        "UPDATE sub_monitor SET status='active' WHERE sub=?", (sub,))
                    c.execute(
                        "UPDATE sub_pull_state SET paused_at='', "
                        "current_interval=?, empty_streak=0, last_pull_at='' "
                        "WHERE sub=?", (INIT_INTERVAL, sub))
                    revived.append(sub)
                    continue
                # 真死 (窗口内无新帖) → retired + 删除 (等待 ensure_sub 复活)
                c.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (sub,))
                c.execute("DELETE FROM sub_pull_state WHERE sub=?", (sub,))
                retired.append(sub)
            except ValueError:
                pass
        c.commit()
        if revived:
            print(f"[sub-pull] paused 复活 {len(revived)}: {revived[:5]} (供给恢复)")
        return retired
    finally:
        c.close()


def scheduler_loop(interval_sec: int = 60) -> None:
    """常驻调度循环 (每 60s 一次 tick)。CLI: python -m vibedollar_v2.pipeline.sub_pull --daemon"""
    print(f"[sub-pull] 调度循环启动 (tick={interval_sec}s)")
    while True:
        try:
            r = tick_once()
            if r["pulled"] or r["paused"] or r["retired"]:
                print(f"[sub-pull] {r['ts']}: pulled={len(r['pulled'])} "
                      f"paused={len(r['paused'])} retired={len(r['retired'])}")
        except Exception as e:  # noqa: BLE001
            print(f"[sub-pull] tick 异常: {e}")
        time.sleep(interval_sec)


if __name__ == "__main__":
    import sys
    if "--once" in sys.argv:
        print(json.dumps(tick_once(), ensure_ascii=False, indent=1))
    elif "--daemon" in sys.argv:
        scheduler_loop()
    else:
        print("用法: --once 单次调度 / --daemon 常驻循环")
