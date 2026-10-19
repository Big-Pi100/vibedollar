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
TICK_BATCH = 60
# C3 (2026-09-11) 价值分层调度: 池小的时候保持旧值 40 (防单轮瘫痪),
# 池 ≥ 10k (全量浅池目标) 时用 60 —— 27.5k sub 且 tail 24h 时每小时到期
# ~1,148 个, 40×60=2,400 够但没余量, 且要给 hot/warm 留优先位。
TICK_BATCH_SMALL = 40
POOL_SMALL = 10000
# C3 限流韧性 (2026-09-11): 429 = 持久限流。原实现有**两个**问题:
#   ① tick 撞 429 后仍继续打下一个 sub (每个都是 429) → 白烧限流窗口,
#      还把并行的体量回填 (C2) 一起挤死 (24h 内实测两进程互相 429);
#   ② 429 走的是 `pull_sub` 的 err/空结果路径 → 被当成"这个 sub 没帖" →
#      `empty_streak+1`, 连续 3 次就 `pause_sub('dead_sub: 3 empty')` 把活 sub **判死**
#      (生产实证: 1 个 sub 已被误伤, 231 个 active 里 5 个/轮被 429 打)。
# 现在: 撞 429 → **立即结束整轮** + 指数退避 (1h→2h→4h→6h 上限), 且**不写**
# empty_streak / 不动间隔 / 不判死 —— 那只是"没拿到数据", 不是"没内容"。
RL_BACKOFF_BASE = 3600        # 首轮退避 1h
RL_BACKOFF_MAX = 6 * 3600     # 上限 6h
RL_WARN_STREAK = 3            # 连续 N 轮限流 → 显式告警 (退避已 ≥4h, 相当于暂停队列)
ERR_RETRY_DELAY = 900         # 非限流错误 (422/超时): 该 sub 顺延 15 分钟 (排队尾)
# ── C4 (2026-09-12): 稳态分层频率 ────────────────────────────────
# §3.4 的核心问题: 池子到 27.5k 后, "统一间隔"要么超预算 (全 6h → 4,594 请求/小时),
# 要么饿死热门 sub。分层由**业务价值**驱动 (与 C3 的 _value_tiers 同一判据):
#   hot  1h  / warm 6h / tail 24h    → 500@1h + 3,000@6h + 24k@24h ≈ 2,003 请求/小时
# 语义: 分层间隔是**新鲜度上限** (只收紧不放松) —— `interval = min(自适应间隔, 层上限)`,
# 保留自适应 AIMD 的"内容驱动提频", 同时保证"客户在等的 sub 最多 1 小时陈旧"。
# 预算守卫: 若按层上限算出的请求/小时 > 预算, 先给 hot 保底 (1h 不可动), 缺口由
# warm/tail **等比例拉长**兜 —— 永不出现"为了 tail 把 hot 挤掉"。
TIER_INTERVAL = {2: 3600, 1: 21600, 0: 86400}      # hot / warm / tail (秒)
PULL_BUDGET_PER_HOUR = 1800                        # §3.2 规划预算 (tick 侧)
_TIER_NAME = {2: "hot", 1: "warm", 0: "tail"}
# 进程内限流状态 (调度器是单进程常驻; 重启即复位 — 可接受)
_RL_STREAK = 0
_RL_UNTIL = 0.0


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
    # 2026-10-18 晚 (评论腿漏帖修复): 评论增量腿的**内容时间水位**。
    # 为什么必须新开一张表: 原来的水位是 `comment_store.MAX(fetched_at)` —— 那是
    # **我们的入库时刻**, 却被直接当 `after` 传给上游(上游按 created_utc 过滤) →
    # 两个不同的时钟混用。后果: 只覆盖"上次拉取前 6 小时回退窗"内的评论(靠
    # COMMENT_FETCH_OVERLAP_S 兜), 更早漏掉的永远不会再拉; 且 desc 取最新 + 水位前进
    # = 中间成片丢失(与帖腿同一个 bug)。
    #   last_max_utc — 已**连续覆盖**的内容时间上界 (created_utc); asc 模式下单调前进
    #   last_pull_at — 我们上次拉取时刻 (自有时钟, 只用于 min_interval 节流)
    # 引导: 没有记录 = 从 `now - bootstrap_s` 起步(等价旧行为的覆盖窗), **不回填历史**。
    # 为什么不从历史聚合引导(`SELECT MAX(created_utc) FROM comment_store`):
    #   ① 存量里 78% 的 created_utc 为 0(老数据) → 聚合出来是 0, 等于没有水位;
    #   ② comment_store 只有 (lower(sub), fetched_at) 索引, **没有 (sub, created_utc)** →
    #      逐 sub 聚合会全扫 1900 万行。
    # 所以水位只由**新拉到的批次**推进(`_save_comment_state(max_utc)`), 存量不参与。
    c.execute("""CREATE TABLE IF NOT EXISTS comment_pull_state (
        sub TEXT PRIMARY KEY,
        last_max_utc INTEGER DEFAULT 0,
        last_pull_at TEXT DEFAULT '',
        created_at TEXT DEFAULT '')""")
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
        # 2026-09-13 (owner 定调 ①): 写穿登记 — 入池即补进 sub_catalog
        # (原注册表只由枚举扫描写; 池内/清单里的 niche sub 不在目录 →
        #  P2 只遍历 sub_catalog, 永远补不了它的货; 见 catalog_ensure 注释)
        try:
            from vibedollar_v2.pipeline import post_store as _ps
            if _ps.catalog_ensure(sub):
                print(f"[sub-pull] 目录补登记: {sub} (fetched=0 → C2 下轮补体量)")
        except Exception as _ce:  # noqa: BLE001 — 登记失败不影响入池
            print(f"[sub-pull] 目录补登记跳过 {sub}: {str(_ce)[:60]}")
        # 2026-08-20 Review D3 修复: 返回 created (调用方不再用 interval==3600 猜)
        return {"sub": sub, "interval": interval, "created": created}
    finally:
        c.close()


# ── v2.2 池外 sub 批量取货 (2026-09-09 — docs/sub-anchor-search-redesign ──
#    §5.1③): agent 清单引用的池外 sub → sub_pull_request 队列 → 独立 worker
#    串行帖+评滚动拉 (双通道; 目标 = 窗口内最新 <= BULK_PULL_CAP 条) → 入库 + 入池。
#    与 60s tick 共享 ArcticShift 全局锁 (provider._ARCTIC_LOCK) — 天然串行防风暴。
BULK_PULL_DAYS = 7      # 首次取货窗口 (7d; deep 深补拉 90d 由 reserve 触发)
# (原 BULK_PULL_CAP=3000 于 2026-09-16 删除: 它是**死常量** —— 全仓唯一引用就是它自己,
#  实际生效的是 post_store.BULK_PULL_CAP, 见 run_bulk_pull_once。留着只会让人改错那个。
#  另外它旧注释写的 "max(7d, 3000)" 是**已废弃的保底口径**, 保留规则现在是
#  "30 天窗 + 上限按档位帽" —— 见 post_store 顶部与 docs/core/02-data-model.md §5。)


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
        # 2026-09-16: 队列 roll 上限改用独立常量 BULK_PULL_CAP —— 不再复用
        # SHALLOW_KEEP_TOP(保留保底, 已改 300), 否则 deep 深补拉会被压到 300 条。
        pr = prov.fetch_subreddit_posts_roll(s, days=days, cap=post_store.BULK_PULL_CAP)
        res["n_posts"] = post_store.upsert_posts(pr["posts"])
        cr = prov.fetch_subreddit_comments_roll(s, days=days, cap=post_store.BULK_PULL_CAP)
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


# ── ① sub 锚点评论刷新 (2026-09-13 owner 定调) ─────────────────────────────
# 背景: enqueue_bulk_pull 对**已在池**的 sub 直接跳过 (reason=in_pool) → 只有
# 新加 sub 才有新评论; 线上 comment_store 最后写入停在 2026-09-10 18:24,
# 207 个锚点里 152 个陈旧 >3 天 / 50 个从未有评论 → 评论线索枯竭。
# owner 定调: "评论与帖子无需考察对应, 都是独立线索" + "评论搜索也应该和帖子
# 一样, 用 sub 做锚点" → 锚点 = 订阅清单(active) ∪ 池内(sub_monitor active);
# 按 comment_store 该 sub 最新 fetched_at 判陈旧, 只重拉陈旧的。
REFRESH_COMMENTS_MAX_SUBS = 60     # 单次 CLI/脚本调用上限 (锚点 207 → 约 3.4 天轮一遍)
REFRESH_COMMENTS_EVERY_TICKS = 20  # tick 内节奏: 每 N 轮刷一批 (≈20 分钟)
REFRESH_COMMENTS_PER_STEP = 1      # 每批刷新几个 sub (≈72/天 → 207 锚点约 2.9 天轮一遍)
REFRESH_COMMENTS_STALE_DAYS = 3    # 陈旧阈值 (天)
REFRESH_COMMENTS_DAYS = 7          # 拉取窗口 (新鲜度窗 — 与帖子浅层窗口同口径)
# 2026-09-13 owner 定调 (方案 A): **本腿只管新鲜度, 深度归 P2**。
# 背景: relay P2 (`shallow_pool_sweep --tier hot --both`, 90 天窗) 给 hot sub 做深挖;
# 2026-09-16 起 P2 的评论帽 = 与帖同一套**分档帽** (300/800/1500),
# 而 P2 的评论缺口是 `分档帽 - count(comment_store)` 算的 → 若本腿用 7 天窗把计数顶到该帽,
# P2 会判定"无缺口"而**跳过深挖** (实测已发生: 20 个最活跃 hot sub 的评论
# 全部只有近 7 天, `总 == 7d`)。
# 故本腿 cap 压到 300 (7 天窗内最新 300 条): 只保证"新鲜 + 水位不停更",
# 给 P2 留下 ≥2700 的缺口 → 两者互补永不遮蔽。需要一次性深挖时用
# CLI `--refresh-comments --days 90 --cap 3000` 显式放大。
REFRESH_COMMENTS_CAP = 300         # 每 sub 条数上限 (新鲜度口径 — 见上; 勿调回 3000)
_TICK_SEQ = 0                      # 进程内 tick 计数 (评论刷新节奏)

# ── P1-1 (2026-09-17 owner "同意"): 评论 **tick 增量腿** ────────────────────
# 背景: 评论此前**没有** tick 增量腿 —— 只有 ①锚点刷新 (206 锚点, 1 sub/20 分钟,
#   7 天窗 / 300 帽) ②队列浅试货 (新 sub 一次性) ③P2 (--tier hot)。
#   实测 2026-09-17: 有评论的 sub 只有 **448** 个 (目录已体检 36,886) = 覆盖 1.2%,
#   且过去 4 小时零入库 —— 评论语料是"按帽封顶的批次", 不是自然积累。
# 现在与帖**同一套口径**: 窗口按 tier (deep 90 / 非 deep 30 天), 与帖同轮**接续**拉
#   (同线程、共用 429 信号), 帽不在这里管 (入库后由 cleanup_expired 按同一套分档帽裁)。
# 三个护栏 (防"评论腿把上游额度吃掉"):
#   ① 同一 sub 两次评论拉取间隔 >= COMMENT_MIN_INTERVAL_S;
#   ② 单轮最多 COMMENT_TICK_MAX_PER_ROUND 个 sub;
#   ③ **预算口径**: compute_tier_intervals / apply_tier_intervals 已把评论腿的
#      请求量算进 budget (否则 tick 请求量翻倍会挤掉 C2/P1/P2)。
COMMENT_TICK_ENABLED = True        # False = 回到"只有锚点腿"的旧行为 (一键回滚)
COMMENT_PAGE = 100                 # 单页条数 (URL 上限就是 100; 原 50 只吃一半额度)
COMMENT_MIN_INTERVAL_S = 1800      # 同 sub 评论拉取最小间隔 (30 分钟)
COMMENT_FETCH_OVERLAP_S = 6 * 3600  # 水位回退重叠 (upsert 幂等 → 重叠只花带宽, 不脏数据)
COMMENT_TICK_MAX_PER_ROUND = 12    # 单轮最多给多少个 sub 拉评论


def comment_anchor_subs() -> list[str]:
    """评论刷新锚点 (小写去重): 订阅清单(active) ∪ 池内(sub_monitor active)。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl "
            "JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active' "
            "UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'"
        ).fetchall()
        return sorted({str(r[0]).strip().lower() for r in rows if r and r[0]})
    except Exception:  # noqa: BLE001 — 表缺失/不兼容 → 空锚点 (不误删任何东西)
        return []
    finally:
        c.close()


def _comment_state(subs: list[str]) -> dict[str, tuple[str, int]]:
    """{sub: (last_pull_at, last_max_utc)} —— 评论腿的内容时间水位 (2026-10-18 晚)。

    空值语义: 没有记录 → `("", 0)`, 由 `comment_after_and_skip` 决定引导起点。
    读不到表(老库/未迁移) → 全部返回空 → 当引导, **不会漏**(会重拉一段重叠)。
    """
    out = {s: ("", 0) for s in subs}
    if not subs:
        return out
    c = _conn()
    try:
        marks = ",".join("?" * len(subs))
        for r in c.execute(
                f"SELECT lower(sub) AS s, last_pull_at, COALESCE(last_max_utc, 0) "
                f"FROM comment_pull_state WHERE lower(sub) IN ({marks})",
                tuple(subs)).fetchall():
            out[str(r[0]).strip().lower()] = (str(r[1] or ""), int(r[2] or 0))
    except Exception:  # noqa: BLE001 — 表缺失 → 当引导 (重拉, 不会漏)
        pass
    finally:
        c.close()
    return out


def _save_comment_state(sub: str, last_max_utc: int, now_ts: int | None = None) -> None:
    """回写评论腿水位。`last_max_utc` 只**单调前进** (取 max), 防乱序/并发回退。

    为什么必须单调: asc 模式下水位的语义是"已连续覆盖到哪", 后退会重复拉一大段;
    而多进程(mcp-server/v3-backend)可能同时写 —— 取 max 是唯一安全的合并方式。
    """
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts or time.time()))
    c = _conn()
    try:
        cur = c.execute("SELECT COALESCE(last_max_utc, 0) FROM comment_pull_state "
                        "WHERE lower(sub)=lower(?)", (sub,)).fetchone()
        prev = int(cur[0] or 0) if cur else 0
        newv = max(prev, int(last_max_utc or 0))
        if cur:
            c.execute("UPDATE comment_pull_state SET last_max_utc=?, last_pull_at=? "
                      "WHERE lower(sub)=lower(?)", (newv, ts, sub))
        else:
            c.execute("INSERT INTO comment_pull_state (sub, last_max_utc, last_pull_at, "
                      "created_at) VALUES (?,?,?,?)", (sub, newv, ts, ts))
        c.commit()
    except Exception:  # noqa: BLE001 — 写不进不影响本轮已入库的数据
        pass
    finally:
        c.close()


def _comment_last_pull_map(subs: list[str]) -> dict[str, str]:
    """{sub: comment_pull_state.last_pull_at}（空串 = 从未拉过）。

    2026-10-19 修复: `refresh_stale_comments` 原来调 `_comment_last_fetch`
    （按 comment_store.MAX(fetched_at) 聚合）—— 那个函数在 2026-10-18 晚改成
    `_comment_state` 时被我删掉，却漏了这个调用点，导致该腿 11 小时里静默失败 8 次
    （`name '_comment_last_fetch' is not defined`）。

    现在统一读 `comment_pull_state.last_pull_at`（我们的拉取时刻，与"陈旧"判据同义），
    不再扫 comment_store 的 1900 万行。
    """
    out = {s: "" for s in subs}
    if not subs:
        return out
    c = _conn()
    try:
        marks = ",".join("?" * len(subs))
        for r in c.execute(
                f"SELECT lower(sub), last_pull_at FROM comment_pull_state "
                f"WHERE lower(sub) IN ({marks})", tuple(subs)).fetchall():
            out[str(r[0]).strip().lower()] = str(r[1] or "")
    except Exception:  # noqa: BLE001 — 读不到当"从未拉过"(会重拉, 不会漏)
        pass
    finally:
        c.close()
    return out


def comment_after_and_skip(last_pull_at: str, last_max_utc: int, now_ts: int, *,
                           min_interval_s: int = COMMENT_MIN_INTERVAL_S,
                           bootstrap_s: int = COMMENT_FETCH_OVERLAP_S
                           ) -> tuple[int | None, bool]:
    """评论增量腿的**决策** (纯函数, 便于单测): 返回 (after, skip)。

    ## 2026-10-18 晚重写 —— 原实现有个量纲错误

    原版把 `comment_store.MAX(fetched_at)`（**我们的入库时刻**）减 6 小时当 `after`
    传给上游，而上游的 `after` 过滤的是 **created_utc**（Reddit 的发帖时刻）。
    两个时钟混用 → 实际覆盖范围只是"上次入库前 6 小时"，更早漏掉的永远拉不到；
    叠加 `sort=desc`（取最新）+ 水位前进 = 中间成片丢失。与帖腿是同一个 bug。

    ## 现在

    · `last_max_utc` = 已**连续覆盖**的内容时间上界（created_utc），配合 `sort=asc`
      单调前进、永不跳跃
    · `last_pull_at` = 自有时钟，**只用于节流**（同 sub 最小间隔），不参与 after

    返回:
      · 节流期内 → `(None, True)` 跳过
      · `last_max_utc > 0` → `(last_max_utc, False)`
      · 无有效水位（首轮/脏值） → `(now - bootstrap_s, False)` 引导，
        **不回填历史**（等价旧行为的覆盖窗；深度回填归 P2 的 roll 腿）
    """
    if int(now_ts) - _parse_ts(last_pull_at) < int(min_interval_s) and last_pull_at:
        return None, True
    mx = int(last_max_utc or 0)
    if mx > 0:
        return mx, False
    return int(now_ts) - int(bootstrap_s), False


def _parse_ts(s: str) -> int:
    """'YYYY-MM-DD HH:MM:SS' → epoch; 解析不了返回 0 (= 很久以前, 不节流)。"""
    t = str(s or "").strip()
    if not t:
        return 0
    try:
        return int(time.mktime(time.strptime(t[:19], "%Y-%m-%d %H:%M:%S")))
    except Exception:  # noqa: BLE001
        return 0


# ── 全量评论轮转腿 (2026-10-18 晚, owner: "修复要全量 sub 覆盖") ──────────────
# 为什么需要: tick 的评论腿 + refresh_stale_comments 的锚点只有 ~284 个
#   (product_sub_list ∪ sub_monitor active)。实测 7 天内:
#     帖面 15,686/41,837 sub 有入库 (37%)
#     评论面 **738/55,709 (1.3%)**
#   其余 5.4 万个 sub 的评论只在"低于分档帽"时被 P2 补一次, 补满即停 —— 那不是保鲜。
# 本腿: 拿「我们已有帖的 sub」当轮转名单(存进 comment_pull_state 本身), 每轮挑
#   `last_pull_at` 最老的 N 个, 用与新 tick 腿**同一套** asc + 内容时间水位拉一页。
# 预算: 25 个/5min = 300 请求/小时 ≈ 现有上游负载(~1,400/h) 的 +21%;
#   41,837 个 sub 一轮 ≈ 5.8 天。周期由 COMMENT_SWEEP_PER_RUN 调, 置 0 或
#   COMMENT_SWEEP_ENABLED=False 即整腿关闭。
COMMENT_SWEEP_ENABLED = True
COMMENT_SWEEP_PER_RUN = 25         # 每轮拉几个 sub (5 分钟一轮 → 300/h)
COMMENT_SWEEP_SEED_MIN = 1000      # comment_pull_state 行数低于此 → 认为没灌过名单
COMMENT_SWEEP_BOOTSTRAP_S = COMMENT_FETCH_OVERLAP_S   # 从未拉过 → 从 now-6h 起
COMMENT_SWEEP_RL_WINDOW = 600      # 上游近 10 分钟撞过 429 → 本轮让路
# seed 要在 228 万行的 post_store 上做一次 `DISTINCT lower(sub)` —— 生产实测 **11.7 秒**。
# 这个开销只该付一次: 灌成功后行数涨到 ~4 万, `COMMENT_SWEEP_SEED_MIN` 会挡住后续调用;
# 但**失败**时必须也别每 5 分钟重试(否则每轮卡 12 秒), 所以再加一个进程内一次性标记。
_SEED_TRIED = False


def comment_sweep_seed(force: bool = False) -> int:
    """把「有帖的 sub」灌进 `comment_pull_state` 当轮转名单 (幂等, 返回新增行数)。

    名单口径 = `post_store` 里出现过的 sub（= 我们真持有语料的社区）。不依赖
    sub_catalog.posts_90d 标记（那列会滞后），也不含"目录里有但没帖"的 sub
    （对它们拉评论没有意义）。

    为什么名单存在 comment_pull_state 本身而不是另开一张: 轮转键就是 `last_pull_at`,
    多一张表反而要多一次 join; 而"有名字 = 在轮转名单里"这个语义本身也够清楚。
    幂等: `NOT IN (SELECT sub FROM comment_pull_state)`, 重复跑只补缺的。
    """
    global _SEED_TRIED
    c = _conn()
    try:
        if not force:
            if _SEED_TRIED:
                return 0          # 本进程已试过(成功或失败) → 不再付那 12 秒
            n_have = int(c.execute(
                "SELECT count(*) FROM comment_pull_state").fetchone()[0] or 0)
            if n_have >= COMMENT_SWEEP_SEED_MIN:
                return 0
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        cur = c.execute(
            "INSERT INTO comment_pull_state (sub, last_max_utc, last_pull_at, created_at) "
            "SELECT s, 0, '', ? FROM (SELECT DISTINCT lower(sub) AS s FROM post_store "
            "                         WHERE sub IS NOT NULL AND sub <> '') t "
            "WHERE s NOT IN (SELECT lower(sub) FROM comment_pull_state)",
            (now_s,))
        c.commit()
        _SEED_TRIED = True
        return int(getattr(cur, "rowcount", 0) or 0)
    except Exception as e:  # noqa: BLE001 — 灌名单失败不该挡住整腿
        _SEED_TRIED = True        # 本进程别再试 (12s × 每轮太贵)
        print(f"[comment-sweep] ⚠️ seed 失败: {type(e).__name__}: {str(e)[:80]}")
        return 0
    finally:
        c.close()


def comment_sweep_pick(n: int = COMMENT_SWEEP_PER_RUN) -> list[str]:
    """按 `last_pull_at` 最久优先挑 n 个 sub（空串 = 从未拉过, 排最前）。"""
    if n <= 0:
        return []
    c = _conn()
    try:
        rows = c.execute(
            "SELECT sub FROM comment_pull_state ORDER BY last_pull_at ASC, sub ASC "
            "LIMIT ?", (int(n),)).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]
    except Exception:  # noqa: BLE001
        return []
    finally:
        c.close()


def _comment_state_one(sub: str) -> tuple[str, int]:
    c = _conn()
    try:
        r = c.execute("SELECT last_pull_at, COALESCE(last_max_utc, 0) "
                      "FROM comment_pull_state WHERE lower(sub)=lower(?)",
                      (sub,)).fetchone()
        return (str(r[0] or ""), int(r[1] or 0)) if r else ("", 0)
    except Exception:  # noqa: BLE001
        return ("", 0)
    finally:
        c.close()


def comment_sweep_tick(limit: int = COMMENT_SWEEP_PER_RUN, provider=None,
                       now_ts: int | None = None) -> dict:
    """全量评论轮转一轮：挑 N 个最久没拉的 sub，各拉一页（asc + 内容时间水位）。

    与 tick 评论腿共用同一套语义（`comment_after_and_skip` + `_save_comment_state`），
    区别只在**名单来源**与**节奏**：tick 腿是 284 个 active 高频, 本腿是全量低频。

    撞 429 → 立即收尾（不写状态，下轮同一批重试）；单 sub 异常不影响其余。
    """
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    from vibedollar_v2.pipeline import post_store
    t0 = time.time()
    now = int(now_ts or time.time())
    seeded = comment_sweep_seed()
    if limit <= 0:
        return {"skipped": "disabled", "seeded": seeded}
    # 让路: 限流期不抢请求
    try:
        if _asp.rate_limited_recently(COMMENT_SWEEP_RL_WINDOW):
            return {"skipped": "rate_limited", "seeded": seeded}
    except Exception:  # noqa: BLE001
        pass
    subs = comment_sweep_pick(limit)
    if not subs:
        return {"skipped": "empty_roster", "seeded": seeded}
    if provider is None:
        provider = _asp.ArcticShiftProvider()
    rl_at_start = float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0)
    swept, n_new, n_err, rl_hit = [], 0, 0, 0
    for sub in subs:
        if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl_at_start:
            rl_hit = 1
            break
        try:
            lp, mx = _comment_state_one(sub)
            after = (mx if mx > 0 else now - COMMENT_SWEEP_BOOTSTRAP_S)
            r = post_store.pull_comments_sub(sub, provider, limit=COMMENT_PAGE,
                                             days=post_store.SHALLOW_WINDOW_DAYS,
                                             after=after, order="asc")
            if r.get("err"):
                n_err += 1
                continue
            _save_comment_state(sub, int(r.get("max_utc") or 0), now)
            swept.append(sub)
            n_new += int(r.get("new") or 0)
        except Exception:  # noqa: BLE001 — 单 sub 失败不影响整轮
            n_err += 1
    return {"swept": len(swept), "new": n_new, "errs": n_err, "rl_hit": rl_hit,
            "seeded": seeded, "picked": len(subs),
            "t": round(time.time() - t0, 1)}


def _comment_tick_one(sub: str, provider, days: int, last_pull_at: str,
                      last_max_utc: int, rl_at_start: float):
    """单 sub 评论增量拉取 (P1-1)。返回 dict 或 None(= 本轮跳过该 sub)。

    水位 (2026-10-18 晚改): `(last_pull_at, last_max_utc)` 由调用方**批量预取**
    (见 `_comment_state`) —— 不在循环里每 sub 查一次库。
    拉取用 `order="asc"`（取窗口内**最老**的一批）+ 成功后 `_save_comment_state`
    单调推进水位 → 与帖腿同一套"连续覆盖"语义, 不再成片漏。
    撞 429 时返回 {"rl": True}, 由调用方结束整轮（与帖腿同策略），**不写水位**。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    after, skip = comment_after_and_skip(last_pull_at, last_max_utc, int(time.time()))
    if skip:
        return None
    r = post_store.pull_comments_sub(sub, provider, limit=COMMENT_PAGE,
                                     days=days, after=after, order="asc")
    if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl_at_start:
        return {"sub": sub, "rl": True, "err": r.get("err")}
    if not r.get("err"):
        # 只有成功才推进水位: 失败/429 时水位不动 → 下轮从同一处重试(幂等, 不会漏)
        _save_comment_state(sub, int(r.get("max_utc") or 0))
    return {"sub": sub, "new": int(r.get("new") or 0),
            "fetched": int(r.get("fetched") or 0), "t": r.get("t"),
            "after": after, "max_utc": int(r.get("max_utc") or 0), "err": r.get("err")}


def refresh_stale_comments(max_subs: int = REFRESH_COMMENTS_MAX_SUBS,
                           stale_days: int = REFRESH_COMMENTS_STALE_DAYS,
                           days: int = REFRESH_COMMENTS_DAYS,
                           cap: int = REFRESH_COMMENTS_CAP,
                           subs: list[str] | None = None,
                           dry_run: bool = False) -> dict:
    """按 sub 锚点刷新陈旧评论 (① 评论语料保活)。

    选锚 → 判陈旧 (该 sub comment_store 最新 fetched_at < now - stale_days) →
    **从未拉过的最优先, 其次最久未拉** → fetch_subreddit_comments_roll →
    post_store.upsert_comments (按 comment_id 幂等)。

    边界: 每轮 ≤max_subs; 撞 429 (provider._RATE_LIMITED 变化) 立即收尾;
    source_circuit open 直接停; 单 sub 异常不影响其余。
    新评论的订阅匹配由 30min 管线轮自然接管 (matched_at='' 水位)。
    返回 {anchors, stale, picked, refreshed, n_comments, skipped_fresh, errs, rl_hit}
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    all_subs = sorted({str(s).strip().lower()
                       for s in (subs if subs is not None else comment_anchor_subs()) if s})
    last = _comment_last_pull_map(all_subs)
    cutoff = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(time.time() - max(1, int(stale_days)) * 86400))
    stale = [s for s in all_subs if not last.get(s) or last[s] < cutoff]
    stale.sort(key=lambda s: (last.get(s) or "", s))   # 空串(从未拉)排最前 → 其次最久
    picked = stale[:max(0, int(max_subs))]
    res = {"anchors": len(all_subs), "stale": len(stale), "picked": len(picked),
           "refreshed": [], "n_comments": 0,
           "skipped_fresh": len(all_subs) - len(stale),
           "errs": [], "rl_hit": 0, "dry_run": bool(dry_run)}
    if dry_run or not picked:
        res["next"] = picked[:10]
        return res
    rl_at_start = float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0)
    provider = None
    for s in picked:
        # C3 同款守卫: 上一个 sub 撞 429 → 立即结束整轮 (不 mark failed)
        if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl_at_start:
            res["rl_hit"] = 1
            res["errs"].append({"sub": s, "err": "rate limited (429) — 本轮停止"})
            break
        try:
            from vibedollar_v2.pipeline.monitoring import circuit_state
            if circuit_state("arctic_shift")["skip"]:
                res["errs"].append({"sub": s, "err": "circuit open (skip)"})
                break
        except Exception:  # noqa: BLE001 — 健康模块不可用不阻塞刷新
            pass
        if provider is None:
            from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
                ArcticShiftProvider)
            provider = ArcticShiftProvider()
        try:
            cr = provider.fetch_subreddit_comments_roll(s, days=days, cap=cap)
            n = post_store.upsert_comments(cr.get("comments") or [])
            res["refreshed"].append(s)
            res["n_comments"] += int(n or 0)
        except Exception as e:  # noqa: BLE001 — 单 sub 失败不影响其余
            res["errs"].append({"sub": s, "err": str(e)[:100]})
    return res


def comment_refresh_due(tick_seq: int) -> bool:
    """该 tick 是否轮到刷评论 (纯函数, 便于单测)。"""
    return (REFRESH_COMMENTS_EVERY_TICKS > 0
            and tick_seq % REFRESH_COMMENTS_EVERY_TICKS == 0)


def _comment_step(rl_hit: int) -> dict:
    """① 评论锚点刷新的 **tick 内接续步** — 在 post 拉取之后、同一线程执行。

    2026-09-13 (owner 追问"C2 的 post 拉取和 comment 拉取是接续还是并行? 别按下
    葫芦起了瓢"): `scheduler_loop` 是**单线程 while 循环** (pull 60s / pipeline
    30min / reserve 8h / daily 24h **全部内联**) → 评论刷新**绝不能放 daily 跑长批**
    (60 个 sub 会把 post 拉取与 30min 管线一起卡住 30-60 分钟)。
    改为: 每 REFRESH_COMMENTS_EVERY_TICKS 轮刷 REFRESH_COMMENTS_PER_STEP 个陈旧
    sub —— 与 post 拉取**严格接续**(同轮内先 post 后 comment), 共用 429 退避信号;
    本轮撞过 429 (`rl_hit`) 则跳过 (让路给 post 拉取); 单次仅 1 个 sub (≈10-30s),
    不改变 tick 的 60s 节奏量级。CLI `--refresh-comments` 仍可一次性大批补跑
    (独立进程, 与调度互不阻塞)。
    """
    global _TICK_SEQ
    _TICK_SEQ += 1
    if rl_hit:
        return {"skipped": "rate_limited", "tick": _TICK_SEQ}
    if not comment_refresh_due(_TICK_SEQ):
        return {"skipped": "not_due", "tick": _TICK_SEQ}
    try:
        r = refresh_stale_comments(max_subs=REFRESH_COMMENTS_PER_STEP)
        return {"tick": _TICK_SEQ, "refreshed": r.get("refreshed") or [],
                "n_comments": r.get("n_comments", 0), "stale": r.get("stale", 0),
                "rl_hit": r.get("rl_hit", 0), "errs": len(r.get("errs") or [])}
    except Exception as e:  # noqa: BLE001 — 评论刷新失败绝不影响 post 拉取
        return {"tick": _TICK_SEQ, "err": str(e)[:100]}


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
            # 2026-09-16: 大小写安全 (原精确 sub=? 对小写状态名恒 NULL
            # → "7 天无新帖 → 判死"永不触发 → 真死的 sub 一直占额度)。
            from vibedollar_v2.pipeline import post_store
            max_utc = int(post_store.post_sub_utc_bound(c, sub, "max") or 0)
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

    2026-09-16 (大小写审计): 原实现是**精确** subreddit IN (清单), 且回填键用
    lead_pool 的原写法 → 两侧大小写不一致时整条关联直接丢失。实测 active 230 个
    sub 里 **24 个**查不到 lead_pool 行 (sub_monitor 的 saas/seo/sideproject vs
    lead_pool 的 SaaS/SEO/SideProject) → gap 恒 0 → **付费订阅点名要的 sub 失去
    承诺保护**: 在 capacity_evict 里按"无关联"优先被挤出、在 tick 里排到最后。
    现**两侧都按 lower() 关联** (SQL 两侧 + 归并键都是 lower)。
    返回值**仍以调用方传入的原写作为键** —— 契约不变, 所有 _gap.get(sub, …) 调用点
    无需改动, 也不会因为漏改某个调用点而**静默归零** (那比原来的 bug 更难发现)。
    查不到 lead_pool 的那 1 个 sub (230 → 229) 是真无入池记录, 不属于本 bug。
    """
    if not subs:
        return {}
    today = now_str[:10] or time.strftime("%Y-%m-%d")
    by_low: dict[str, list[str]] = {}
    for s in subs:
        by_low.setdefault(str(s or "").strip().lower(), []).append(s)
    low = [k for k in by_low if k]
    if not low:
        return {}
    gap = {s: 0 for s in subs}
    try:
        in_marks = ",".join("?" * len(low))
        rows = c.execute(
            "SELECT lower(subreddit), sub_id FROM lead_pool "
            "WHERE subreddit != '' AND sub_id > 0 "
            "AND lower(subreddit) IN (" + in_marks + ")", list(low)).fetchall()
        sub_to_sids: dict[str, set[int]] = {}
        for sr, sid in rows:
            s = norm_sub(sr).lower()
            if s in by_low:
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
                for _orig in by_low.get(s, ()):   # 回填原写键 (契约不变)
                    gap[_orig] = worst
    except Exception:  # noqa: BLE001 — 承诺映射失败降级全 0 (不影响拉取)
        pass
    return gap


def _value_tiers(c, subs: list[str], now_str: str) -> dict[str, int]:
    """C3 取货价值分层 (§3.6): hot=2 / warm=1 / tail=0。

    hot  = 被任一订阅清单引用 (`product_sub_list`) 或 近 7 天有交付 (`delivered`)
    warm = 近 30 天有候选入池 (`lead_pool.created_at`)
    tail = 其余
    目的 (§3.4): 修正"欠产订阅关联的 sub 被自适应降到低频 → 更欠产"的负反馈 ——
    分层由**业务价值**驱动, 不看重复率。全部小写比对 (`sub` 两侧写法不一)。
    """
    out: dict[str, int] = {}
    low = [str(s or "").lower() for s in subs]
    if not low:
        return out
    ph = ",".join("?" * len(low))
    d7 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
    d30 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
    try:
        for (s,) in c.execute(
                f"SELECT DISTINCT lower(sub) FROM product_sub_list "
                f"WHERE lower(sub) IN ({ph})", tuple(low)).fetchall():
            out[s] = 2
    except Exception:  # noqa: BLE001 — 清单表缺失/不可读 → 不影响调度
        pass
    try:
        for (s,) in c.execute(
                f"SELECT DISTINCT lower(subreddit) FROM lead_pool "
                f"WHERE status='delivered' AND delivered_at >= ? "
                f"AND lower(subreddit) IN ({ph})", tuple([d7] + low)).fetchall():
            out[s] = 2
    except Exception:  # noqa: BLE001
        pass
    try:
        for (s,) in c.execute(
                f"SELECT DISTINCT lower(subreddit) FROM lead_pool "
                f"WHERE created_at >= ? AND lower(subreddit) IN ({ph})",
                tuple([d30] + low)).fetchall():
            out.setdefault(s, 1)
    except Exception:  # noqa: BLE001
        pass
    return out


def _pool_size(c) -> int:
    """拉取池规模 (active) — 决定 TICK_BATCH (小池 40 / 大池 60)。"""
    try:
        r = c.execute("SELECT COUNT(1) FROM sub_monitor WHERE status='active'").fetchone()
        return int(r[0] or 0) if r else 0
    except Exception:  # noqa: BLE001
        return 0


def tick_once(provider=None, now_ts: int | None = None) -> dict:
    """单次调度 (§4.4c): JOIN sub_monitor status='active' 到期拉取。
    provider: 传入或延迟构造 ArcticShiftProvider。返回统计。

    V2 复兴阶段 2-A2: 承诺优先排序 — 同到期窗口内, 关联欠产订阅的
    sub 先拉 (gap_level DESC), 其余按到期先后; 不绕过到期条件 (防饿死)。

    C3 (2026-09-11): 三层排序 `hot(清单引用/近7天交付) > warm(近30天入池) >
    tail`, 再按欠产缺口, 再按到期先后; 撞 429 立即结束整轮并指数退避;
    非限流错误顺延该 sub 15 分钟 (排队尾)。
    """
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
    global _RL_STREAK, _RL_UNTIL
    now_ts = now_ts or int(time.time())
    now_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
    if now_ts < _RL_UNTIL:
        # 退避窗口内: 一个请求都不发 (把限流预算让给体量回填/词搜)
        return {"pulled": [], "paused": [], "errors": [], "retired": [],
                "ts": now_str, "prioritized": 0, "rate_limited": True,
                "rl_streak": _RL_STREAK,
                "next_tick_in": int(_RL_UNTIL - now_ts), "skipped": "rate_backoff"}
    pulled, paused, errors = [], [], []
    n_prioritized = 0
    n_rl_hit = 0
    _gap: dict[str, int] = {}
    # C3 价值分层 (变量名避开 `_tier` —— 循环内它是储备层字符串)
    _vtier: dict[str, int] = {}
    batch = TICK_BATCH

    c = _conn()
    try:
        if _pool_size(c) < POOL_SMALL:
            batch = TICK_BATCH_SMALL
        # TICK_BATCH (2026-09-07): 每轮到期 sub 上限 — ArcticShift 部分悬挂
        # (连接成功但不发响应头) 时, 每 sub 硬等 23s → 全量到期 sub (数百)
        # 单轮拖死调度 (心跳停摆实据 04:14-04:2x)。限 N/轮, 下轮继续 —
        # 悬挂 sub 最多拖慢 N×23s, 不瘫痪整链。正常期到期 sub 通常 <N,
        # LIMIT 不改变行为。
        #
        # C4 关键修复 (2026-09-12): **到期判定必须用 current_interval**。
        # 原查询只判 `last_pull_at <= now` —— 拉完写 now, 60s 后又"到期",
        # 于是每轮恒定拉 LIMIT 个, 且**没有 ORDER BY** → 长期反复拉同一批
        # (生产实证: 40 分钟里 distinct sub 只有 40 个, 每个被拉 4 次;
        #  231 个 active 里其余 ~190 个几乎轮不到)。后果: 自适应间隔 (AIMD)
        # 与 C4 分层频率**全部形同虚设**, 请求量恒定 ~1,100/小时烧限流窗口。
        # 现在: `上次拉取 + 该 sub 的间隔 <= 现在` 才算到期 (间隔生效),
        # LIMIT 回归本意 —— 只兜"一次到期过多"的突发, 不再决定节奏。
        # 时间戳是本地时间字符串 → 与 `now()::timestamp` 同口径比较 (免时区换算);
        # 脏/空值一律视为到期 (自愈), 免得脏数据把 sub 永久卡死。
        rows = c.execute(
            "SELECT s.sub, s.current_interval, s.last_pull_at, s.last_post_ids, "
            "       s.empty_streak, s.last_max_utc "
            "FROM sub_pull_state s JOIN sub_monitor m "
            "  ON m.sub = s.sub AND m.status='active' "
            "WHERE COALESCE(s.last_pull_at,'') = '' "
            "   OR s.last_pull_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "
            "   OR NULLIF(s.last_pull_at,'')::timestamp "
            "      + (COALESCE(s.current_interval, 3600) || ' seconds')::interval "
            "      <= now()::timestamp "
            "LIMIT ?",
            (batch,)).fetchall()
        if len(rows) > 1:
            _gap = _sub_commitment_map(c, [r[0] for r in rows], now_str)
            _vtier = _value_tiers(c, [r[0] for r in rows], now_str)
            # C3: 价值分层 → 欠产缺口 → 到期先后 (旧实现只有后两项)
            rows = sorted(rows, key=lambda r: (-_vtier.get(str(r[0]).lower(), 0),
                                               -_gap.get(r[0], 0), r[2] or ""))
    finally:
        c.close()

    rl_at_start = float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0)
    # ── P1-1 (2026-09-17): 评论腿的**批量**水位预取 (一次查询, 不在循环里逐 sub 查) ──
    _clast: dict[str, str] = {}
    if COMMENT_TICK_ENABLED and rows:
        try:
            _cst = _comment_state([str(r[0]) for r in rows])
        except Exception:  # noqa: BLE001 — 读不到水位 → 当引导 (重拉一段, 不会漏)
            _cst = {}
    n_comment_new, comments_pulled, _c_done = 0, [], 0
    for sub, interval, last_pull, last_ids_json, empty_streak, last_max_utc in rows:
        if _gap.get(sub, 0) > 0:
            n_prioritized += 1
        # C3: 上一个 sub 撞了 429 → 立即结束整轮 (不再打下一个)
        if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl_at_start:
            n_rl_hit += 1
            break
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
                # 窗的**单一真源** = post_store.retention_window_days —— 清理腿
                # (cleanup_expired/cleanup_comments) 与 C2 写入过滤调的是同一个函数;
                # 别在这里再写一遍三元式 (口径漂移 = 拉了又被删)。
                _days = post_store.retention_window_days(_tier)
            # 2026-10-18 晚 (漏帖修复): **order="asc" 是必须的, 不是优化**。
            #   原样是 desc = 取窗口内**最新**的 limit 条, 水位(`last_max_utc`)推进到
            #   "本批最新那条"。于是只要这轮取货延后过(429/调度延迟/重启/顺延),
            #   累积窗口里超过 limit 条时 → **只拿到最新那批, 水位直跳最新, 中间永久丢失**
            #   (after 已越过它们, 再也拉不到)。生产实测 r/sideproject 在 67-72h 前整段
            #   6 小时覆盖率 0-8%、12 小时窗口漏 60%(光 removed 只占 3.5%, 是真没入库)。
            #   asc = 取窗口内**最老**的 limit 条 → 水位只推进到"已连续覆盖的上界",
            #   单调前进、永不跳跃; 窗口里还剩多少, 下轮接着拉。
            #   limit 50→100: URL 上限就是 100, 原来只吃 50 条(循环 >=limit 截断),
            #   白白浪费一半额度 —— asc 模式下每一页都是"连续覆盖"的一段, 吃满更划算。
            res = post_store.pull_sub(sub, provider, days=_days, after=after_ts,
                                      order="asc", limit=100)
            # C3 (2026-09-11): **本 sub 撞了 429 → 立即结束整轮**, 且**不写**任何
            # 状态 (empty_streak / 间隔 / 判死) —— 那只是"没拿到数据"不是"没内容"。
            # 原实现把 429 走 err/空结果路径 → empty_streak+1 → 连续 3 次
            # pause_sub('dead_sub: 3 empty') 把活 sub 判死 (生产已误伤 1 个)。
            if float(getattr(_asp, "_RATE_LIMITED", 0.0) or 0.0) > rl_at_start:
                n_rl_hit += 1
                errors.append({"sub": sub, "err": "rate limited (429) — 整轮停止"})
                break
            # M6: 健康记录 + 熔断更新 (每次拉取后)
            ok = res.get("err") is None
            update_circuit(SRC, ok)
            record_source_stats(sub, {SRC: {"ok": ok, "n": res.get("fetched", 0),
                                            "t": res.get("t", 0)}})
            if not ok:
                # C3: **非限流错误 (422/超时/解析) 不是"空结果"** —— 原实现让它走
                # 空结果路径 (empty_streak+1 → 连续 3 次判死) 且保持"已到期" →
                # 下一轮又排队首反复失败。现在: 顺延 15 分钟排队尾, 不写空计数、
                # 不动自适应间隔 (间隔是"新鲜度"信号, 不该被网络错误污染)。
                errors.append({"sub": sub, "err": str(res.get("err"))[:80]})
                _defer_sub(sub, ERR_RETRY_DELAY)
                continue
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
            # C4: 层上限 (新鲜度保证) —— 自适应只按"内容变化"调频, 这里叠加
            # 业务价值上限: hot ≤1h / warm ≤6h / tail ≤24h (只收紧不放松)
            _tgt_iv = TIER_INTERVAL.get(int(_vtier.get(str(sub).lower(), 0)),
                                        TIER_INTERVAL[0])
            new_interval = max(MIN_INTERVAL, min(int(new_interval), int(_tgt_iv)))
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
            # ── P1-1 (2026-09-17 owner "同意"): 评论 tick 增量腿 ──
            #   与帖**同轮接续** (同线程、共用 429 信号), 只在帖成功之后跑;
            #   两个护栏: ① 同 sub 距上次评论拉取 < COMMENT_MIN_INTERVAL_S → 跳过;
            #             ② 单轮最多 COMMENT_TICK_MAX_PER_ROUND 个 sub。
            #   失败/限流**不影响帖腿**已写的状态 (评论是增量腿, 丢了下一轮再拉)。
            if COMMENT_TICK_ENABLED and _c_done < COMMENT_TICK_MAX_PER_ROUND:
                try:
                    _c_lp, _c_mx = _cst.get(str(sub).strip().lower(), ("", 0))
                    _cres = _comment_tick_one(
                        sub, provider, _days, _c_lp, _c_mx, rl_at_start)
                except Exception as _ce:  # noqa: BLE001
                    _cres = {"sub": sub, "err": "comment: " + str(_ce)[:60]}
                if _cres:
                    _c_done += 1
                    comments_pulled.append(_cres)
                    n_comment_new += int(_cres.get("new") or 0)
                    if _cres.get("rl"):
                        n_rl_hit += 1
                        errors.append({"sub": sub, "err": "comment 429 — 整轮停止"})
                        break
                    if _cres.get("err"):
                        errors.append({"sub": sub,
                                       "err": "comment: " + str(_cres["err"])[:60]})
            # 信号检查 → paused (方案 B: 不再传 repeat_full_streak)
            reason = _check_pause_signals(sub, new_empty)
            if reason:
                pause_sub(sub, reason)
                paused.append({"sub": sub, "reason": reason})
        except Exception as e:  # noqa: BLE001 — 单 sub 失败不阻塞
            errors.append({"sub": sub, "err": str(e)[:80]})
            # C3: 非限流错误 (422/超时) → 该 sub 顺延 15 分钟排队尾
            # (原实现让它保持"到期", 下一轮又排在队首 → 反复失败占满窗口)
            _defer_sub(sub, ERR_RETRY_DELAY)

    retired = _finalize_paused()
    # ── C3 限流退避 (撞 429 → 整轮结束 + 指数退避; 成功一轮则复位) ──
    if n_rl_hit:
        _RL_STREAK += 1
        back = min(RL_BACKOFF_BASE * (2 ** (_RL_STREAK - 1)), RL_BACKOFF_MAX)
        _RL_UNTIL = time.time() + back
        print(f"[sub-pull] ⚠️ 撞 429 → 退避 {back // 60} 分钟 "
              f"(连续 {_RL_STREAK} 轮限流; 本轮已拉 {len(pulled)} 个)"
              + ("  ← 已达告警阈值, 队列按退避暂停" if _RL_STREAK >= RL_WARN_STREAK else ""))
    elif pulled:
        _RL_STREAK = 0
        _RL_UNTIL = 0.0
    # ── ① 评论锚点刷新: 接续在 post 拉取之后 (同线程, 不同时) — 见 _comment_step ──
    _cref = _comment_step(n_rl_hit)
    # ── ② L1 sub 安全抽样 (触达助手 P1): 每 30 轮 1 个 sub, 错相到 15/45/75…
    #    (评论锚点是 20/40/60… 全为偶数, 本步全为奇数) → **同一轮不做两件外部请求**。
    #    429/失败一律让路, 绝不影响主链 — 见 sub_safety.step。
    try:
        from vibedollar_v2.pipeline import sub_safety as _ss
        _safe = _ss.step(n_rl_hit)
    except Exception as _e:  # noqa: BLE001
        _safe = {"err": str(_e)[:120]}
    return {"pulled": pulled, "paused": paused, "errors": errors,
            "retired": retired, "ts": now_str,
            "prioritized": n_prioritized, "batch": batch,
            "rate_limited": bool(n_rl_hit), "rl_streak": _RL_STREAK,
            "next_tick_in": int(max(0.0, _RL_UNTIL - time.time())),
            "rl_warn": _RL_STREAK >= RL_WARN_STREAK,
            "comment_refresh": _cref,
            # 2026-09-17 (P1-1): 评论 tick 增量腿的战果 (可观测 — 报告/日志看得到)
            "comments_pulled": comments_pulled,
            "comments_new": n_comment_new,
            "sub_safety": _safe,
            "tier_hot": sum(1 for r in rows if _vtier.get(str(r[0]).lower()) == 2),
            "tier_warm": sum(1 for r in rows if _vtier.get(str(r[0]).lower()) == 1),
            "tier_tail": sum(1 for r in rows if _vtier.get(str(r[0]).lower(), 0) == 0)}


def compute_tier_intervals(tiers: dict[str, int], current: dict[str, int], *,
                           hot_iv: int | None = None, warm_iv: int | None = None,
                           tail_iv: int | None = None,
                           budget_per_hour: int = PULL_BUDGET_PER_HOUR,
                           comment_min_iv: int = 0) -> dict[str, int]:
    """C4 稳态分层频率 (纯函数 — 无 DB, 便于单测)。

    tiers: sub → 2/1/0 (见 _value_tiers); current: sub → 现有自适应间隔。
    规则:
      1. 层上限是**新鲜度上限**: interval = min(现有, 层上限) (只收紧不放松);
      2. 预算守卫: 若 Σ(3600/interval) > budget, **hot 保底**, 缺口由 warm+tail
         等比例拉长; 若连 hot 都超预算, 则 hot 也按比例拉长 (并保持层内一致)。
      3. **2026-09-17 (P1-1)**: comment_min_iv > 0 时, 每个 sub 除了帖的 1 次请求,
         还要算上评论腿的 3600/max(interval, comment_min_iv) 次/小时 —— 否则评论腿
         上线后 tick 请求量翻倍, 守卫却按旧口径放行 → 挤掉 C2/P1/P2 的额度。
    返回 sub → 目标间隔 (秒)。
    """
    hot_iv = int(hot_iv or TIER_INTERVAL[2])
    warm_iv = int(warm_iv or TIER_INTERVAL[1])
    tail_iv = int(tail_iv or TIER_INTERVAL[0])
    tgt_of = {2: hot_iv, 1: warm_iv, 0: tail_iv}
    out: dict[str, int] = {}
    for sub, t in (tiers or {}).items():
        cur = int((current or {}).get(sub) or INIT_INTERVAL)
        out[sub] = max(MIN_INTERVAL, min(cur, tgt_of.get(int(t), tail_iv)))

    def _rate(d: dict[str, int]) -> float:
        r = 0.0
        for iv in d.values():
            iv = max(MIN_INTERVAL, int(iv))
            r += 3600.0 / iv                      # 帖腿: 每轮 1 次请求
            if comment_min_iv:                    # 评论腿 (P1-1): 受最小间隔约束
                r += 3600.0 / max(iv, int(comment_min_iv))
        return r

    if _rate(out) <= budget_per_hour:
        return out
    groups: dict[int, dict[str, int]] = {2: {}, 1: {}, 0: {}}
    for sub, iv in out.items():
        groups[int((tiers or {}).get(sub, 0))][sub] = iv
    hot_rate = _rate(groups[2])
    if hot_rate > budget_per_hour:
        k = budget_per_hour / hot_rate
        for sub in groups[2]:
            out[sub] = int(groups[2][sub] / k)
        return out
    rest = budget_per_hour - hot_rate
    rest_subs = dict(groups[1])
    rest_subs.update(groups[0])
    want = _rate(rest_subs)
    if want > rest and want > 0:
        k = rest / want
        for sub in rest_subs:
            out[sub] = int(out[sub] / k)
    return out


def apply_tier_intervals(budget_per_hour: int = PULL_BUDGET_PER_HOUR,
                         write: bool = True) -> dict:
    """把分层间隔应用到**全池** active sub (C4)。8h 巡检调用; `write=False` 只报不改。

    为什么需要全池一次性应用: tick 每轮只处理到期的 40-60 个, 一个当前间隔 10h 的
    hot sub 要等 10h 才轮到它被"收紧"; 这里一次把全池按层重算, 立即生效。
    """
    c = _conn()
    try:
        rows = c.execute(
            "SELECT s.sub, s.current_interval FROM sub_pull_state s "
            "JOIN sub_monitor m ON m.sub = s.sub AND m.status='active'").fetchall()
        subs = [str(r[0]) for r in rows]
        # 注意: 池里**同一 sub 的大小写变体是两行** (sub_pull_state.sub 是大小写敏感的
        # 主键 —— 生产实测 'ADHD' 与 'adhd' 并存)。所以:
        #   · 分层查询用小写归一 (同一 sub 的两行必然同层);
        #   · 但**更新必须逐变体做** (用一个小写键的 dict 会把变体塌陷, 只改到其中一个)。
        origs: dict[str, list[str]] = {}
        cur_by_orig: dict[str, int] = {}
        cur_low: dict[str, int] = {}
        for r in rows:
            _o, _iv = str(r[0]), int(r[1] or 0)
            origs.setdefault(_o.lower(), []).append(_o)
            cur_by_orig[_o] = _iv
            cur_low[_o.lower()] = _iv
        tiers = _value_tiers(c, subs, time.strftime("%Y-%m-%d %H:%M:%S"))
        # 2026-09-17 (P1-1): 预算里算上评论腿 (每 sub 一次帖 + 一次评论) —— 见 compute_tier_intervals
        target = compute_tier_intervals(
        tiers, cur_low, budget_per_hour=budget_per_hour,
        comment_min_iv=(COMMENT_MIN_INTERVAL_S if COMMENT_TICK_ENABLED else 0))
        changed = 0
        if write:
            for low, iv in target.items():
                for orig in origs.get(low, []):
                    if int(cur_by_orig.get(orig) or 0) != int(iv):
                        c.execute(
                            "UPDATE sub_pull_state SET current_interval=? WHERE sub=?",
                            (int(iv), orig))
                        changed += 1
            c.commit()
        cnt = {2: 0, 1: 0, 0: 0}
        for sub in subs:
            cnt[int(tiers.get(sub.lower(), 0))] += 1
        # 速率按**实际行**算 (含大小写变体), 与 tick 的真实请求量同口径
        rate = 0.0
        for low, iv in target.items():
            rate += len(origs.get(low, [])) * (3600.0 / max(MIN_INTERVAL, int(iv)))
        return {"subs": len(subs), "changed": changed,
                "hot": cnt[2], "warm": cnt[1], "tail": cnt[0],
                "rate_projected": round(rate, 1), "budget": budget_per_hour,
                "over_budget": rate > budget_per_hour}
    finally:
        c.close()


def pull_budget_report() -> dict:
    """C4 观测 (§3.7): 分层计数 + 预计请求/小时 + 到期积压与 ETA。只读。"""
    c = _conn()
    try:
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        rows = c.execute(
            "SELECT s.sub, s.current_interval FROM sub_pull_state s "
            "JOIN sub_monitor m ON m.sub = s.sub AND m.status='active'").fetchall()
        subs = [str(r[0]) for r in rows]
        cur = {str(r[0]): int(r[1] or 0) for r in rows}
        tiers = _value_tiers(c, subs, now_str)
        cnt = {2: 0, 1: 0, 0: 0}
        rate = 0.0
        for sub, iv in cur.items():
            # 分层键是小写 (见 apply_tier_intervals 注释) → 查询要 lower
            cnt[int(tiers.get(str(sub).lower(), 0))] += 1
            rate += 3600.0 / max(MIN_INTERVAL, iv or INIT_INTERVAL)
        # 到期口径必须与 tick 一致 (上次拉取 + 间隔 <= 现在)
        due = int(c.execute(
            "SELECT COUNT(1) FROM sub_pull_state s JOIN sub_monitor m "
            "ON m.sub = s.sub AND m.status='active' "
            "WHERE COALESCE(s.last_pull_at,'') = '' "
            "   OR s.last_pull_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "
            "   OR NULLIF(s.last_pull_at,'')::timestamp "
            "      + (COALESCE(s.current_interval, 3600) || ' seconds')::interval "
            "      <= now()::timestamp").fetchone()[0] or 0)
        return {"active": len(subs), "hot": cnt[2], "warm": cnt[1], "tail": cnt[0],
                "rate_per_hour": round(rate, 1), "budget": PULL_BUDGET_PER_HOUR,
                "due_now": due,
                "eta_min": (round(due / max(1.0, rate) * 60) if rate else None)}
    finally:
        c.close()


def _defer_sub(sub: str, delay_sec: int) -> None:
    """C3: 把该 sub 的下次拉取顺延 delay_sec (排队尾)。

    实现: `last_pull_at` 写**未来时间戳** —— 到期判定是 `last_pull_at <= now`,
    写未来即"现在不到期", 到期队列自然把它排到最后, 不需要新列/新状态。
    (原实现里失败 sub 保持"已到期", 下一轮仍排前面 → 反复失败占满请求窗口。)
    """
    try:
        c = _conn()
        try:
            c.execute("UPDATE sub_pull_state SET last_pull_at=? WHERE sub=?",
                      (time.strftime("%Y-%m-%d %H:%M:%S",
                                     time.localtime(time.time() + max(60, delay_sec))),
                       sub))
            c.commit()
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 顺延失败不影响主流程
        pass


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
    """v5.0 增量水位: 该 sub 已入库最高 created_utc (从 post_store 聚合)。

    2026-09-16 备注 (审计): 本函数**当前无任何调用者** (全仓 grep 只有定义与
    文档引用) —— 生产实际的水位是 sub_pull_state.last_max_utc: 由 tick_once
    从**拉取返回**的 max_utc 写入 (见本文件 "v5.0 水位推进"), 读侧是
    tick_once 的 after_ts。留此不删 (不主动删未确认死代码); 本次仅把谓词
    改成大小写安全, 与其余几处对齐 —— 若将来接线, 不会带进同一个坑。
    docs/core/02-data-model.md §4 曾把水位误记为"本函数", 已一并更正。
    """
    from vibedollar_v2.pipeline import post_store
    c = post_store._conn()
    try:
        v = post_store.post_sub_utc_bound(c, sub, "max")
    finally:
        c.close()
    return int(v) if v else None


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
                # 2026-09-16: 大小写安全 (原精确 sub=? 小写名恒 NULL
                # → "供给恢复 → 复活"永不触发 → 该复活的 paused sub 反被 retire)。
                from vibedollar_v2.pipeline import post_store
                max_utc = int(post_store.post_sub_utc_bound(c, sub, "max") or 0)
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
    _last_note = ""
    while True:
        try:
            r = tick_once()
            if r.get("skipped") == "rate_backoff":
                # C3: 退避窗口内静默 (只在进入退避时打印一次, 免刷日志)
                note = f"backoff-{r.get('rl_streak')}"
                if note != _last_note:
                    _last_note = note
                    print(f"[sub-pull] {r['ts']}: 429 退避中, "
                          f"{r.get('next_tick_in', 0) // 60} 分钟后重试")
            elif r["pulled"] or r["paused"] or r["retired"]:
                _last_note = ""
                print(f"[sub-pull] {r['ts']}: pulled={len(r['pulled'])} "
                      f"paused={len(r['paused'])} retired={len(r['retired'])} "
                      f"hot/warm/tail={r.get('tier_hot')}/{r.get('tier_warm')}/"
                      f"{r.get('tier_tail')} batch={r.get('batch')}")
        except Exception as e:  # noqa: BLE001
            print(f"[sub-pull] tick 异常: {e}")
        time.sleep(interval_sec)


if __name__ == "__main__":
    import sys
    if "--once" in sys.argv:
        print(json.dumps(tick_once(), ensure_ascii=False, indent=1))
    elif "--daemon" in sys.argv:
        scheduler_loop()
    elif "--refresh-comments" in sys.argv:
        # ① sub 锚点评论刷新: --max-subs N --stale-days N --days N --cap N --sub NAME --dry-run
        # (默认 = 新鲜度口径: 7 天窗 / cap 300 / 每轮 60 sub —— 见 REFRESH_COMMENTS_CAP 注释;
        #  定向深挖: --days 90 --cap 3000 显式放大, 但注意会遮蔽 relay P2 的深挖缺口)
        def _iarg(_name, _default):
            if _name in sys.argv:
                try:
                    return int(sys.argv[sys.argv.index(_name) + 1])
                except Exception:  # noqa: BLE001
                    return _default
            return _default

        _subs = None
        if "--sub" in sys.argv:
            try:
                _subs = [sys.argv[sys.argv.index("--sub") + 1]]
            except Exception:  # noqa: BLE001
                _subs = None
        _r = refresh_stale_comments(
            max_subs=_iarg("--max-subs", REFRESH_COMMENTS_MAX_SUBS),
            stale_days=_iarg("--stale-days", REFRESH_COMMENTS_STALE_DAYS),
            days=_iarg("--days", REFRESH_COMMENTS_DAYS),
            cap=_iarg("--cap", REFRESH_COMMENTS_CAP),
            subs=_subs, dry_run="--dry-run" in sys.argv)
        print(json.dumps(_r, ensure_ascii=False, indent=1))
    else:
        print("用法: --once 单次调度 / --daemon 常驻循环 / "
              "--refresh-comments [--max-subs N] [--stale-days N] [--days N] "
              "[--cap N] [--sub NAME] [--dry-run]")
