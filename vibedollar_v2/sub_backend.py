#!/usr/bin/env python3
"""订阅模式后台管线引擎 (v2.2, 2026-08-17)

后台定时遍历 active 订阅 → M3 扩词 → M-sub → 多源搜索 → LLM 打分 → 入 lead_pool
与 vibe_reddit 共用管线但:
  - 搜索预算 90s (vs 40s) — 后台有时间多搜
  - 打分超时 120s (vs 60s) — 后台有时间多打分
  - 打分截断 40 条 (vs 30) — 更多候选
  - 输出到 lead_pool (vs delivered_log) — 不直接扣配额
  - 失败源自动重试一次 (vibe_reddit 不重试)
  - 排除该用户所有已交付 + 该订阅已入池的 URL
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import sys
import time
import sqlite3
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
# 生产: VIBEDOLLAR_DB 环境变量覆盖 (与 mcp_server 共用 /opt/vibedollar/data/mcp_store.db)
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(DATA_DIR / "mcp_store.db")))

# ── 后台常量 ─────────────────────────────────────────
BACKEND_CHECK_INTERVAL = 3600       # 调度循环检查间隔 (1h)
SUB_RUN_INTERVAL = 20 * 3600        # 同一订阅最少间隔 (20h ≈ 每天一次)
BACKEND_SEARCH_DEADLINE = 90.0      # 搜索预算 (vs vibe_reddit 40s)
BACKEND_SCORE_TIMEOUT = 120         # 打分超时 (vs vibe_reddit 60s)
BACKEND_MAX_SCORE_BATCH = 40        # 打分截断上限 (vs vibe_reddit 30)
MIN_CANDIDATES_FOR_RETRY = 5        # 候选 < 此数则重试失败源

# ── 异步队列 (v5.0, 2026-08-18 用户方案 C: 队列排序+错误重试顺畅) ──
WORKER_COUNT = 2                    # worker 线程数 (串行 1 → 3 并发, 吞吐 ×3)
JOB_MAX_ATTEMPTS = 4                # 任务最大尝试 (1 次 + 3 次重试)
JOB_RETRY_BASE = 600                # 重试退避基数 (10min), 指数: 10/20/40min
QUEUE_POLL_SEC = 5                  # worker 空转轮询间隔


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str,
                        ddl: str) -> None:
    """幂等加列 (老库补新列不报错)。"""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    # 幂等建表 (防后台线程先于 mcp_server 建表)
    conn.execute("""CREATE TABLE IF NOT EXISTS product_subs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL, product TEXT NOT NULL,
        status TEXT DEFAULT 'active', created_at TEXT,
        last_run_at TEXT DEFAULT '', last_run_n INTEGER DEFAULT 0,
        total_leads INTEGER DEFAULT 0, sd_json TEXT DEFAULT '')""")
    # 2026-08-19 用户方案: 供需恒值合并进 product_subs (跑完即定, 无 TTL)
    _migrate_add_column(conn, "product_subs", "sd_json", "TEXT DEFAULT ''")
    conn.execute("""CREATE TABLE IF NOT EXISTS lead_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL, api_key TEXT NOT NULL, url TEXT NOT NULL,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        score INTEGER DEFAULT 0, reason TEXT DEFAULT '', intent TEXT DEFAULT '',
        status TEXT DEFAULT 'new', created_at TEXT, delivered_at TEXT DEFAULT '',
        kw TEXT DEFAULT '',   -- M0 (2026-08-18): 来源词 (取帖 search_keyword) — 回溯词产出 n_pooled
        UNIQUE(sub_id, url))""")
    # M0: 老库补列 (幂等)
    _migrate_add_column(conn, "lead_pool", "kw", "TEXT DEFAULT ''")
    conn.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, api_key TEXT, url TEXT, ts TEXT,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        outcome TEXT DEFAULT '', marked_at TEXT DEFAULT '',
        revisit_count INT DEFAULT 0, last_revisit TEXT DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS job_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL, api_key TEXT NOT NULL, product TEXT NOT NULL,
        priority INTEGER DEFAULT 2,        -- 1=Pro 2=Starter (低值先跑)
        status TEXT DEFAULT 'pending',     -- pending/running/success/failed
        attempts INTEGER DEFAULT 0,        -- 已尝试次数
        max_attempts INTEGER DEFAULT 4,    -- 最大尝试 (1 + 3 重试)
        next_run_at TEXT DEFAULT '',       -- 退避后下次执行时间
        last_error TEXT DEFAULT '',
        created_at TEXT, updated_at TEXT DEFAULT '')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_pick ON job_queue"
                 "(status, next_run_at, priority)")
    conn.commit()
    return conn


# 供需分析 (2026-08-19 用户方案): 恒值, 合并进 product_subs.sd_json
# 产品供需是静态属性 (供给侧/需求侧/核心摩擦), 非动态指标 → 跑一次永久有效, 无 TTL


def _get_supply_demand_cached(sub_id: int, product: str, cfg) -> dict | None:
    """供需分析 (2026-08-19 用户方案): 恒值, 合并进 product_subs.sd_json。

    产品供需 (供给侧/需求侧/核心摩擦/需求方痛点) 是产品静态属性, 非动态指标
    → 跑一次写 product_subs.sd_json, 永久有效 (无 TTL); 除非显式重跑(不设此路径)
    → 空则调 LLM 计算并写回; 失败返回 None (打分降级, 不阻塞管线)
    """
    try:
        from pipeline.modules.hypothesis_generator import analyze_supply_demand
        import json as _json
        cached = None
        conn = _get_conn()
        try:
            row = conn.execute(
                "SELECT sd_json FROM product_subs WHERE id=?", (sub_id,)).fetchone()
            raw = (row[0] if row else "") or ""
        finally:
            conn.close()
        # 恒值缓存: 仅当 4-key 完整 JSON 才直接复用 (scorer-context-fix
        # 2026-09-03): 字面引号污染 "''" (迁移事故 f34470b) 曾使 json.loads
        # 抛异常 → 永不生成; 旧 2-key ({"supply","demand"}) llm_scorer 读不到
        # (需 supply_side/demand_side/core_friction/demand_pain) → 均视为无效重生成
        if raw.strip() not in ("", "''", '"'):
            try:
                _d = _json.loads(raw)
                if isinstance(_d, dict) and {
                        "supply_side", "demand_side",
                        "core_friction", "demand_pain"} <= set(_d):
                    return _d  # 已算过, 直接返回 (恒值)
            except Exception:  # noqa: BLE001 — 非法 JSON → 走生成
                pass
        # 未算过/缓存无效 → 调 LLM
        sd = analyze_supply_demand(product, cfg)
        if sd:
            conn = _get_conn()
            try:
                conn.execute(
                    "UPDATE product_subs SET sd_json=? WHERE id=?",
                    (_json.dumps(sd, ensure_ascii=False), sub_id))
                conn.commit()
            finally:
                conn.close()
            print(f"[sub-backend] sub={sub_id} 供需写入 product_subs (恒值)")
        return sd
    except Exception as _e:  # noqa: BLE001 — 失败降级
        print(f"[sub-backend] 供需分析失败: {_e}")
        return None


def run_subscription_pipeline(sub_id: int, product: str, api_key: str) -> int:
    """后台跑一次完整管线, 产出入 lead_pool。返回入池条数。"""
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT.parent))

    from pipeline.config import Config
    from pipeline.llm_scorer import batch_score
    from vibedollar_v2.pipeline.modules.sub_expander import expand_subreddits
    from vibedollar_v2.pipeline.modules.reddit_collector import (
        collect_multi_source, exclude_delivered,
    )
    # 2026-08-22 清理: AnySearch 移除 (返回网页非 Reddit, 词搜已弃用 —
    # 订阅后台与词搜统一纯 ArcticShift 锚点式)
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from vibedollar_v2.pipeline.providers.prowlo_provider import ProwloProvider

    cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT.parent / "prompts")
    t0 = time.time()
    print(f"[sub-backend] sub={sub_id} 开始: product={product[:40]}")

    # [0] 中文产品翻译 (2026-08-17 23:10 用户方案: 中文描述 → 英文)
    # Reddit 英文平台, 搜索词必须英文 — 中文 product 先翻译, 后续全程英文
    from pipeline.modules.hypothesis_generator import (
        generate_search_keywords_with_angles, analyze_supply_demand,
        translate_product)
    product_en = translate_product(product, cfg)
    if product_en != product:
        print(f"[sub-backend] sub={sub_id} 中文描述 → 英文: {product[:30]}... → {product_en[:40]}...")
        product = product_en  # 全程用英文 (供需/M3/搜索/打分)

    # [0.5] 供需分析 (2026-08-19 用户方案): 恒值合并进 product_subs.sd_json
    # 供需也服务打分判定 (llm_scorer._score_one 注入四要素) → 跑一次永久有效, 无 TTL
    supply_demand = _get_supply_demand_cached(sub_id, product, cfg)

    # [1] M3 扩词 + M-sub 扩 sub (并行)
    # M4 (2026-08-18 方案 v4.1.1 §5 稳态): 有 keyword_monitor 池词 (source_products 含该产品)
    # → 用池词, 不调 M3 LLM (零扩词成本); 池空/不足 → 才跑 M3 生成
    pool_kws = []
    try:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT kw FROM keyword_monitor WHERE status='active' "
            "AND (source_products LIKE ? OR source_products LIKE ?)",
            (f"%{product}%", f"%{product[:30]}%")).fetchall()
        conn.close()
        pool_kws = [r[0] for r in rows][:12]
    except Exception:  # noqa: BLE001
        pool_kws = []

    if pool_kws:
        # 稳态: 用池词 (zero M3 LLM), kw_angles 结构兼容 (angle=来源池)
        kw_angles = [{"kw": k, "angle": "pool"} for k in pool_kws]
        print(f"[sub-backend] sub={sub_id} 稳态池词 {len(pool_kws)} (零扩词)")

    # A/B 分流 (阶段 2.4): 按 sub_id 奇偶 — 偶 → B 版 (product_why_v2.md)
    prompt_version = "B" if sub_id % 2 == 0 else "A"

    def _m3():
        return generate_search_keywords_with_angles(
            product, cfg, prompt_version=prompt_version,
            supply_demand=supply_demand)

    def _msub():
        return expand_subreddits(product, None, cfg)

    if not pool_kws:  # 池空 → M3 生成 (冷启动/优化后首轮)
        # 供需已在 [0.5] 统一走缓存 (v4.2 复评修正: 缓存命中不调 LLM)
        if supply_demand:
            print(f"[sub-backend] sub={sub_id} 供需: 供给[{supply_demand.get('supply_side','')[:30]}] "
                  f"需求[{supply_demand.get('demand_side','')[:30]}]")
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_m3 = ex.submit(_m3)
            f_msub = ex.submit(_msub)
            kw_angles = f_m3.result(timeout=120)
            subs = f_msub.result(timeout=120)
        keywords = [x["kw"] for x in kw_angles][:12]  # 后台可多取词 (vs vibe_reddit 10)
        print(f"[sub-backend] sub={sub_id} M3 {len(keywords)} 词 + M-sub {len(subs)} subs @ {time.time()-t0:.0f}s")
    else:
        # 稳态: 词来自池, sub 仍走 M-sub (sub 池不单独复用, 保持简单)
        subs = []
        try:
            conn = _get_conn()
            srows = conn.execute(
                "SELECT sub FROM sub_monitor WHERE status='active' LIMIT 8").fetchall()
            conn.close()
            subs = [{"sub": r[0], "size": 100} for r in srows]
        except Exception:  # noqa: BLE001
            subs = []
        if not subs:
            subs = expand_subreddits(product, None, cfg)
        keywords = [x["kw"] for x in kw_angles][:12]
        print(f"[sub-backend] sub={sub_id} 稳态: {len(keywords)} 词 + {len(subs)} subs")

    # [2] 多源搜索 (2026-08-22: AnySearch 移除 — 纯 ArcticShift 锚点式)
    providers = [ArcticShiftProvider()]
    if os.getenv("PROWLO_KEY"):
        providers.append(ProwloProvider())

    posts, meta = collect_multi_source(
        keywords, providers, max_results=20, sub_anchors=subs,
        deadline=time.time() + BACKEND_SEARCH_DEADLINE)
    print(f"[sub-backend] sub={sub_id} 搜索 {len(posts)} 候选 @ {time.time()-t0:.0f}s | {meta.get('source_stats')}")

    # [2.5] 候选不足 → 重试失败源一次 (后台优势: 有时间重试)
    if len(posts) < MIN_CANDIDATES_FOR_RETRY:
        failed = [s for s, v in (meta.get("source_stats") or {}).items()
                  if not v.get("ok") or v.get("n", 0) == 0]
        if failed:
            print(f"[sub-backend] sub={sub_id} 候选不足({len(posts)}), 重试失败源: {failed}")
            retry_providers = []
            if "arctic_shift" in failed:
                retry_providers.append(ArcticShiftProvider())
            if retry_providers:
                posts2, meta2 = collect_multi_source(
                    keywords[:6], retry_providers, max_results=15, sub_anchors=subs,
                    deadline=time.time() + 60)
                # 合并去重
                seen_ids = {p.url for p in posts}
                posts.extend(p for p in posts2 if p.url not in seen_ids)
                # M0: 重试的 hits 合并进 meta (重试补充候选的贡献也归因)
                for k, v in (meta2.get("kw_hits") or {}).items():
                    meta.setdefault("kw_hits", {})[k] = meta["kw_hits"].get(k, 0) + v
                for k, v in (meta2.get("sub_hits") or {}).items():
                    meta.setdefault("sub_hits", {})[k] = meta["sub_hits"].get(k, 0) + v
                print(f"[sub-backend] sub={sub_id} 重试 +{len(posts2)} 候选, 总 {len(posts)} @ {time.time()-t0:.0f}s")

    # [2.5] 词/sub 反馈记录 (M0: 真实每词/每sub命中, 废弃均分 len(posts)//len(kw))
    # 归因语义 (§4.6-1): kw_hits 只含搜索型源对 M3 词的贡献; sub_hits 只含锚点路径产出
    try:
        from vibedollar_v2.pipeline.feedback import record_kw, record_sub
        pool_empty = len(posts) == 0
        kw_angle_map = {x["kw"]: x.get("angle", "") for x in kw_angles}
        kw_hits = meta.get("kw_hits") or {}
        sub_hits = meta.get("sub_hits") or {}
        for kw in keywords:
            # A'' (2026-08-29): 传 product_id (产品实体 id — product_subs 桥接;
            # sub_id 是订阅 id — 误传写错行)
            _pid = None
            try:
                _row = _get_conn().execute(
                    "SELECT product_id FROM product_subs WHERE id=?",
                    (sub_id,)).fetchone()
                _pid = (_row and _row[0]) or 0
            except Exception:  # noqa: BLE001 — 查不到兜底 0 (旧路径)
                _pid = 0
            record_kw(kw, kw_angle_map.get(kw, ""),
                      hit=kw_hits.get(kw, 0), pool_empty=pool_empty,
                      product_id=_pid)
        for s in subs:
            record_sub(s["sub"].lstrip("r/"),  # r/ 归一 (坑1: 计数键已裸名, sub 参数可能带前缀)
                       hit=sub_hits.get(s["sub"].lstrip("r/"), 0), pool_empty=pool_empty)
    except Exception as _e:
        print(f"[sub-backend] sub={sub_id} 反馈记录跳过: {_e}")

    # [2.6] 排除已交付 + 已入池 (该用户全局)
    conn = _get_conn()
    try:
        delivered_rows = conn.execute(
            "SELECT url FROM delivered_log WHERE api_key=?", (api_key,)).fetchall()
        pool_rows = conn.execute(
            "SELECT url FROM lead_pool WHERE api_key=?", (api_key,)).fetchall()
        delivered = {r[0] for r in delivered_rows} | {r[0] for r in pool_rows}
    finally:
        conn.close()
    remaining = exclude_delivered(posts, delivered)

    if not remaining:
        print(f"[sub-backend] sub={sub_id} 排除后空, 0 入池 @ {time.time()-t0:.0f}s")
        _update_sub_stats(sub_id, 0)
        return 0

    # [3] LLM 打分 (后台预算更宽)
    # v3.6: items 带 comments — 打分同时分析评论区 (Feedback Friday 类聚合帖靠评论区判相关)
    if len(remaining) > BACKEND_MAX_SCORE_BATCH:
        remaining = sorted(
            remaining, key=lambda p: (p.score or 0) + (p.comments_count or 0), reverse=True
        )[:BACKEND_MAX_SCORE_BATCH]
    items = []
    for i, p in enumerate(remaining):
        cmts = getattr(p, "comments", None) or []
        cmt_text = " | ".join(
            str(c.get("text", ""))[:200] for c in cmts[:5] if isinstance(c, dict)
        )[:1500] or ""
        items.append({"id": i, "text": f"{p.title}\n{p.body}",
                      "comments": cmt_text})
    scores = batch_score(items, product, cfg, timeout=BACKEND_SCORE_TIMEOUT,
                         supply_demand=supply_demand) or {}
    print(f"[sub-backend] sub={sub_id} 打分 {len(scores)} 条 @ {time.time()-t0:.0f}s")

    # [3.5] eval_pool 蒸馏
    try:
        from vibedollar_v2.pipeline.monitoring import eval_add
        all_items = [{"id": i, "title": p.title, "url": p.url, "body": p.body}
                     for i, p in enumerate(remaining)]
        eval_add(product, all_items, scores)
    except Exception:
        pass

    # [4] 入 lead_pool (score >= 20)
    keep = [(i, s) for i, s in scores.items() if s.get("score", 0) >= 20]
    keep.sort(key=lambda x: -x[1]["score"])
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn = _get_conn()
    try:
        before = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=?", (sub_id,)).fetchone()[0]
        for i, s in keep:
            p = remaining[i]
            sc = s.get("score", 0)
            intent = "strong" if sc >= 60 else "medium" if sc >= 30 else "weak"
            kw_src = getattr(p, "search_keyword", "") or ""   # M0: 来源词 (回溯 n_pooled)
            conn.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, title, subreddit, score, reason, intent, status, created_at, kw) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (sub_id, api_key, p.url, p.title, p.subreddit, sc,
                 s.get("reason", ""), intent, "new", now, kw_src))
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=?", (sub_id,)).fetchone()[0]
        n_inserted = after - before
    finally:
        conn.close()

    _update_sub_stats(sub_id, n_inserted)

    # M1 (2026-08-18 方案 v4.1.1): 按 lead_pool.kw 统计每词入池数 → 回填 kw_feedback.n_pooled
    # 词维度表现 = 入池数 (n_pooled), 供 M2 承诺检查/M3 LLM 上下文 (v4 §4.0-C)
    if n_inserted > 0:
        try:
            from vibedollar_v2.pipeline.feedback import record_kw_pooled
            conn = _get_conn()
            try:
                for kw_src, cnt in conn.execute(
                        "SELECT kw, COUNT(*) FROM lead_pool "
                        "WHERE sub_id=? AND kw!='' GROUP BY kw", (sub_id,)).fetchall():
                    record_kw_pooled(kw_src, cnt)
            finally:
                conn.close()
        except Exception as _e:
            print(f"[sub-backend] sub={sub_id} n_pooled 回填跳过: {_e}")

    # [5] 阶段 2: 扩词优化 loop — 决策→monitor 池→挤出低价值 (每日管线即优化燃料)
    try:
        from vibedollar_v2.pipeline.monitor import run_optimize
        opt = run_optimize(product)
        d = opt["decision"]
        s = opt["sync"]
        pool = opt["pool"]
        print(f"[sub-backend] sub={sub_id} monitor: 词池 {pool['active']} (均{pool['avg_hit']})"
              f" sub池 {opt['sub_pool']['active']}"
              f" | 词 M{len(d['monitor'])}/R{len(d['retire'])}"
              f" sub M{len(opt['sub_decision']['monitor'])}/R{len(opt['sub_decision']['retire'])}")
    except Exception as _e:
        print(f"[sub-backend] sub={sub_id} monitor 优化跳过: {_e}")

    elapsed = time.time() - t0
    print(f"[sub-backend] sub={sub_id} 完成: {n_inserted} 入池 @ {elapsed:.0f}s")
    return n_inserted


def _update_sub_stats(sub_id: int, n_new: int):
    """更新订阅运行统计"""
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        total = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=?", (sub_id,)).fetchone()[0]
        conn.execute(
            "UPDATE product_subs SET last_run_at=?, last_run_n=?, total_leads=? WHERE id=?",
            (now, n_new, total, sub_id))
        conn.commit()
    finally:
        conn.close()


# ── 异步任务队列 (v5.0 用户方案 C) ─────────────────────
def _job_priority(api_key: str) -> int:
    """任务优先级: Pro=1, 其他=2 (低值先跑)。查 api_keys tier。"""
    try:
        conn = _get_conn()
        row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (api_key,)).fetchone()
        conn.close()
        return 1 if row and row[0] == "pro" else 2
    except Exception:  # noqa: BLE001
        return 2


def enqueue_sub(sub_id: int, product: str, api_key: str,
                force: bool = False) -> bool:
    """订阅入队 (幂等): 已有 pending/running 任务不重复入队。

    force=True (即时触发) 时忽略 pending 检查 (trigger_immediate 用)。
    """
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if not force:
            dup = conn.execute(
                "SELECT 1 FROM job_queue WHERE sub_id=? AND status IN ('pending','running')",
                (sub_id,)).fetchone()
            if dup:
                return False  # 已在队列/执行中, 不重复
        conn.execute(
            "INSERT INTO job_queue (sub_id, api_key, product, priority, status, "
            "created_at, updated_at) VALUES (?,?,?,?, 'pending', ?, ?)",
            (sub_id, api_key, product, _job_priority(api_key), now, now))
        conn.commit()
        return True
    finally:
        conn.close()


def _pick_job() -> tuple | None:
    """取一个可执行任务: 原子抢占 (防多 worker 重复取同一任务)。

    v5.0.1 (2026-08-18 生产日志发现): SELECT 后 UPDATE 非原子 → 2 worker
    同时读到同一 pending 任务 → 重复执行。改用单条原子 UPDATE 抢占:
    UPDATE ... SET status='running' WHERE id IN (SELECT ... LIMIT 1) RETURNING ...
    SQLite 单语句原子 → 只有一个 worker 拿到任务。
    """
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        row = conn.execute(
            "UPDATE job_queue SET status='running', updated_at=? "
            "WHERE id IN ("
            "  SELECT id FROM job_queue "
            "  WHERE status='pending' AND (next_run_at='' OR next_run_at <= ?) "
            "  ORDER BY priority ASC, id ASC LIMIT 1"
            ") RETURNING id, sub_id, api_key, product, attempts, max_attempts",
            (now, now)).fetchone()
        conn.commit()
        return row
    finally:
        conn.close()


def _finish_job(job_id: int, success: bool, error: str = "",
                attempts: int = 0, max_attempts: int = 4) -> None:
    """任务结束: 成功→success; 失败→attempts+1, 未超限→退避后 pending, 超限→failed。"""
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if success:
            conn.execute(
                "UPDATE job_queue SET status='success', last_error='', updated_at=? WHERE id=?",
                (now, job_id))
        else:
            # 失败: 计算下次尝试
            next_attempt = attempts + 1
            if next_attempt >= max_attempts:
                conn.execute(
                    "UPDATE job_queue SET status='failed', last_error=?, updated_at=? WHERE id=?",
                    (error[:300], now, job_id))
                print(f"[job] #{job_id} 超限失败 ({max_attempts} 次): {error[:80]}")
            else:
                backoff = JOB_RETRY_BASE * (2 ** (next_attempt - 1))  # 10/20/40min
                next_at = time.strftime("%Y-%m-%d %H:%M:%S",
                                        time.localtime(time.time() + backoff))
                conn.execute(
                    "UPDATE job_queue SET status='pending', attempts=?, next_run_at=?, "
                    "last_error=?, updated_at=? WHERE id=?",
                    (next_attempt, next_at, error[:300], now, job_id))
                print(f"[job] #{job_id} 失败重试 {next_attempt}/{max_attempts} "
                      f"@ {backoff//60}min: {error[:60]}")
        conn.commit()
    finally:
        conn.close()


def _worker(name: str):
    """worker 线程: 循环取任务执行, 失败入重试, 空转轮询。"""
    print(f"[worker-{name}] 启动")
    while True:
        try:
            job = _pick_job()
            if not job:
                time.sleep(QUEUE_POLL_SEC)
                continue
            job_id, sub_id, api_key, product, attempts, max_attempts = job
            print(f"[worker-{name}] #{job_id} 执行 sub={sub_id} {product[:30]}")
            try:
                n = run_subscription_pipeline(sub_id, product, api_key)
                _finish_job(job_id, True)
                print(f"[worker-{name}] #{job_id} 成功入池 {n}")
            except Exception as e:  # noqa: BLE001 — 任务失败走重试
                _finish_job(job_id, False, str(e), attempts, max_attempts)
        except Exception as e:  # noqa: BLE001 — worker 自身异常不崩
            print(f"[worker-{name}] 异常: {e}")
            time.sleep(QUEUE_POLL_SEC)


def scheduler_loop():
    """调度线程: 每 1h 扫到期订阅 → 入队 (幂等)。不再串行执行。"""
    # 统一 sys.path (可能被 mcp_server 直接 import 启动, 无路径上下文)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT.parent))
    print("[sub-backend] 调度循环启动")
    while True:
        try:
            conn = _get_conn()
            now = time.time()
            cutoff = time.strftime("%Y-%m-%d %H:%M:%S",
                                   time.localtime(now - SUB_RUN_INTERVAL))
            subs = conn.execute(
                "SELECT id, api_key, product FROM product_subs "
                "WHERE status='active' AND (last_run_at='' OR last_run_at < ?)",
                (cutoff,)).fetchall()
            conn.close()

            if subs:
                print(f"[sub-backend] 发现 {len(subs)} 个到期订阅 → 入队")
            n_enq = 0
            for sub_id, api_key, product in subs:
                if enqueue_sub(sub_id, product, api_key):
                    n_enq += 1
            if n_enq:
                print(f"[sub-backend] 入队 {n_enq} 个")
        except Exception as e:
            print(f"[sub-backend] 调度异常: {e}")

        # 阶段 3: 源健康告警 + eval_pool 规则蒸馏 (每小时循环顺带跑)
        try:
            from vibedollar_v2.pipeline.monitoring import check_alerts
            check_alerts(notify=True)  # degraded/熔断源 → 日志 + 邮件告警
        except Exception as e:
            print(f"[sub-backend] 告警检查跳过: {e}")
        try:
            from vibedollar_v2.pipeline.distill import distill
            d = distill(batch=500)
            if d["candidates"] > 0:
                print(f"[sub-backend] 蒸馏: +{d['candidates']} 候选规则"
                      f" (训练 {d['trained']} 条, top: {d['top'][:3]})")
        except Exception as e:
            print(f"[sub-backend] 蒸馏跳过: {e}")

        # M4 (2026-08-18 方案 v4.1.1): 自适应优化 — 承诺不兑现才触发 LLM (每日≤3次)
        # 2026-08-21 Review F1 修复: 移除 v2 优化调用 (maybe_optimize/rollback_check)
        # V3 由 v3-backend 接管 (word_optimizer/commitment_guard, 全局上限 6)
        # 残留调用会绕过 V3 词体系 + 写 v2 表 (keyword_monitor/kw_feedback) + 双上限
        # optimizer.py 三件套标注废弃, 不再从任何生产入口调用
        try:
            pass  # v2 优化已移除 (F1 修复, 2026-08-21)
        except Exception as e:
            print(f"[sub-backend] 优化调度跳过: {e}")

        time.sleep(BACKEND_CHECK_INTERVAL)


def start_backend():
    """启动后台: 1 调度线程 + N worker 线程 (全 daemon)。"""
    t = threading.Thread(target=scheduler_loop, daemon=True, name="sub-scheduler")
    t.start()
    for i in range(WORKER_COUNT):
        w = threading.Thread(target=_worker, daemon=True, name=f"worker-{i}",
                             args=(str(i),))
        w.start()
    print(f"[sub-backend] 后台已启动: 调度 + {WORKER_COUNT} worker")


def trigger_immediate(sub_id: int, product: str, api_key: str):
    """订阅时即时触发 — 入队 (force, 跳过 pending 检查), worker 尽快消费。"""
    enqueue_sub(sub_id, product, api_key, force=True)
