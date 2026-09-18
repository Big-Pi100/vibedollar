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
BACKEND_CHECK_INTERVAL = 3600       # 循环检查间隔 (1h)
SUB_RUN_INTERVAL = 20 * 3600        # 同一订阅最少间隔 (20h ≈ 每天一次)
BACKEND_SEARCH_DEADLINE = 90.0      # 搜索预算 (vs vibe_reddit 40s)
BACKEND_SCORE_TIMEOUT = 120         # 打分超时 (vs vibe_reddit 60s)
BACKEND_MAX_SCORE_BATCH = 40        # 打分截断上限 (vs vibe_reddit 30)
MIN_CANDIDATES_FOR_RETRY = 5        # 候选 < 此数则重试失败源


def _get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    # 幂等建表 (防后台线程先于 mcp_server 建表)
    conn.execute("""CREATE TABLE IF NOT EXISTS product_subs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL, product TEXT NOT NULL,
        status TEXT DEFAULT 'active', created_at TEXT,
        last_run_at TEXT DEFAULT '', last_run_n INTEGER DEFAULT 0,
        total_leads INTEGER DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS lead_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL, api_key TEXT NOT NULL, url TEXT NOT NULL,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        score INTEGER DEFAULT 0, reason TEXT DEFAULT '', intent TEXT DEFAULT '',
        status TEXT DEFAULT 'new', created_at TEXT, delivered_at TEXT DEFAULT '',
        UNIQUE(sub_id, url))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, api_key TEXT, url TEXT, ts TEXT,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        outcome TEXT DEFAULT '', marked_at TEXT DEFAULT '',
        revisit_count INT DEFAULT 0, last_revisit TEXT DEFAULT '')""")
    conn.commit()
    return conn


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
    from vibedollar_v2.pipeline.providers.anysearch_provider import AnySearchProvider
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

    # [0.5] 供需分析 (2026-08-17 用户方案: product 模式最开头)
    # product → 供给侧/需求侧/核心摩擦 → 指导 M3 角度 + 打分判定
    supply_demand = analyze_supply_demand(product, cfg)
    if supply_demand:
        print(f"[sub-backend] sub={sub_id} 供需: 供给[{supply_demand.get('supply_side','')[:30]}] "
              f"需求[{supply_demand.get('demand_side','')[:30]}]")
    else:
        print(f"[sub-backend] sub={sub_id} 供需分析失败 (跳过, 用旧路径)")

    # [1] M3 扩词 + M-sub 扩 sub (并行)
    # A/B 分流 (阶段 2.4): 按 sub_id 奇偶 — 偶 → B 版 (product_why_v2.md)
    prompt_version = "B" if sub_id % 2 == 0 else "A"
    print(f"[sub-backend] sub={sub_id} M3 版本={prompt_version}")

    def _m3():
        return generate_search_keywords_with_angles(
            product, cfg, prompt_version=prompt_version,
            supply_demand=supply_demand)

    def _msub():
        return expand_subreddits(product, None, cfg)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_m3 = ex.submit(_m3)
        f_msub = ex.submit(_msub)
        kw_angles = f_m3.result(timeout=120)
        subs = f_msub.result(timeout=120)
    keywords = [x["kw"] for x in kw_angles][:12]  # 后台可多取词 (vs vibe_reddit 10)
    print(f"[sub-backend] sub={sub_id} M3 {len(keywords)} 词 + M-sub {len(subs)} subs @ {time.time()-t0:.0f}s")

    # [2] 多源搜索
    providers = [ArcticShiftProvider(), AnySearchProvider()]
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
            if "anysearch" in failed:
                retry_providers.append(AnySearchProvider())
            if retry_providers:
                posts2, meta2 = collect_multi_source(
                    keywords[:6], retry_providers, max_results=15, sub_anchors=subs,
                    deadline=time.time() + 60)
                # 合并去重
                seen_ids = {p.url for p in posts}
                posts.extend(p for p in posts2 if p.url not in seen_ids)
                print(f"[sub-backend] sub={sub_id} 重试 +{len(posts2)} 候选, 总 {len(posts)} @ {time.time()-t0:.0f}s")

    # [2.5] 词/sub 反馈记录 (阶段 2: 每日管线即优化燃料 — 必须记录才有数据)
    try:
        from vibedollar_v2.pipeline.feedback import record_kw, record_sub
        pool_empty = len(posts) == 0
        kw_angle_map = {x["kw"]: x.get("angle", "") for x in kw_angles}
        for kw in keywords:
            record_kw(kw, kw_angle_map.get(kw, ""),
                      hit=len(posts) // max(1, len(keywords)), pool_empty=pool_empty)
        for s in subs:
            record_sub(s["sub"], hit=len(posts) // max(1, len(subs)), pool_empty=pool_empty)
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
            conn.execute(
                "INSERT OR IGNORE INTO lead_pool "
                "(sub_id, api_key, url, title, subreddit, score, reason, intent, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (sub_id, api_key, p.url, p.title, p.subreddit, sc,
                 s.get("reason", ""), intent, "new", now))
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=?", (sub_id,)).fetchone()[0]
        n_inserted = after - before
    finally:
        conn.close()

    _update_sub_stats(sub_id, n_inserted)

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


def backend_loop():
    """后台定时循环: 每小时检查 active 订阅, 到期则跑管线。"""
    # 统一 sys.path (backend_loop 可能被 mcp_server 直接 import 启动, 无路径上下文)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT.parent))
    print("[sub-backend] 循环启动")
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
                print(f"[sub-backend] 发现 {len(subs)} 个到期订阅")

            for sub_id, api_key, product in subs:
                try:
                    run_subscription_pipeline(sub_id, product, api_key)
                except Exception as e:
                    print(f"[sub-backend] sub {sub_id} 管线异常: {e}")
        except Exception as e:
            print(f"[sub-backend] 循环异常: {e}")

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

        time.sleep(BACKEND_CHECK_INTERVAL)


def start_backend():
    """启动后台线程 (非阻塞, daemon)"""
    t = threading.Thread(target=backend_loop, daemon=True, name="sub-backend")
    t.start()
    print("[sub-backend] 后台线程已启动")


def trigger_immediate(sub_id: int, product: str, api_key: str):
    """立即触发一次管线 (非阻塞, 用于 subscribe 时即时搜索)"""
    def _run():
        try:
            run_subscription_pipeline(sub_id, product, api_key)
        except Exception as e:
            print(f"[sub-backend] 即时触发 sub {sub_id} 异常: {e}")
    t = threading.Thread(target=_run, daemon=True, name=f"sub-{sub_id}")
    t.start()
