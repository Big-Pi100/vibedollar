#!/usr/bin/env python3
"""V3 调度模块 (2026-08-19, V3 方案 §六里程碑 M7 后接入; review 修复: +词搜层)。

四层调度:
- 60s:   sub_pull.tick_once() — sub 自适应拉取 → post_store (含三态/熔断)
- 30min: product_match.run_product_pipeline — 全部 active 订阅匹配打分 → lead_pool
- 30min: run_word_searches — 词池排期搜索 (AnySearch → post_store, §4.2 承诺落地)
- 每日:  sub_system.optimize_sub_pool 换血 + 词优化 + 承诺检查报告

CLI: python -m vibedollar_v2.v3_scheduler --once / --pipeline / --words / --daily / --daemon
"""
import os
import sys
import time
from pathlib import Path

WORD_SEARCH_INTERVAL = 1800  # 词搜 30min
WORD_SEARCH_BUDGET = 10      # 每轮最多搜 10 词 (控制预算)
WORD_SEARCH_LIMIT = 10       # 每词最多 10 条入库

ROOT = Path(__file__).parent.parent  # vibedollar_v2/
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

from pipeline.config import Config

PIPELINE_INTERVAL = 1800     # 产品侧匹配打分 30min
DAILY_INTERVAL = 86400       # 换血/承诺 每日


def _cfg() -> Config:
    env = {}
    env_path = ROOT / ".env"  # .env 在仓库根 (vibedollar 根), 非上级
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                  prompt_dir=ROOT.parent / "prompts")


def run_pipelines(cfg) -> dict:
    """产品侧管线: 全部 active 订阅匹配打分 → lead_pool。"""
    from vibedollar_v2.pipeline import product_match, sub_pull
    c = sub_pull._conn()
    try:
        subs = c.execute(
            "SELECT id FROM product_subs WHERE status='active'").fetchall()
    finally:
        c.close()
    results = []
    for (sid,) in subs:
        try:
            r = product_match.run_product_pipeline(sid, cfg)
            results.append(r)
        except Exception as e:  # noqa: BLE001
            results.append({"sub_id": sid, "ok": False, "err": str(e)[:80]})
    pooled = sum(r.get("pooled", 0) for r in results if r.get("ok"))
    return {"subs": len(subs), "pooled": pooled, "detail": results}


def run_daily(cfg) -> dict:
    """每日: 回滚检查 + 专属词表优化 (M3.5) + sub 换血 + 承诺检查报告。"""
    from vibedollar_v2.pipeline import sub_system, sub_pull, word_optimizer
    c = sub_pull._conn()
    try:
        subs = c.execute(
            "SELECT id, product, api_key FROM product_subs WHERE status='active'").fetchall()
    finally:
        c.close()
    # -1. 回滚检查 (兜底阶梯第 2 层: 新词表现差 → 旧词回归)
    roll = {}
    try:
        roll = word_optimizer.rollback_pending()
        if roll.get("rolled_back"):
            print(f"[v3-scheduler] daily: 回滚 {roll['rolled_back']} 个新词")
    except Exception as e:  # noqa: BLE001
        roll = {"err": str(e)[:80]}
    # 0. 专属词表 LLM 优化 (M3.5): 缺口最大用户 → optimize_product (上限3次+冷却)
    word = {}
    try:
        word = word_optimizer.optimize_daily(cfg)
        print(f"[v3-scheduler] daily: 词优化 triggered={word.get('triggered')} "
              f"{word.get('reason', '')}")
    except Exception as e:  # noqa: BLE001
        word = {"err": str(e)[:80]}
    # 1. sub 换血 (各订阅产品) — review 修复: 每日每产品最多 1 次 (sub_optimize_log 冷却)
    blood = []
    today = time.strftime("%Y-%m-%d")
    c2 = sub_system._conn()
    try:
        done_products = {str(r[0]).strip().lower() for r in c2.execute(
            "SELECT product FROM sub_optimize_log WHERE date=?",
            (today,)).fetchall() if r[0]}
    finally:
        c2.close()
    for sid, product, api_key in subs:
        if (product or "").strip().lower() in done_products:
            blood.append({"sub_id": sid, "ok": False, "reason": "daily cap"})
            continue
        try:
            r = sub_system.optimize_sub_pool(product, cfg, api_key)
            blood.append({"sub_id": sid, **r})
        except Exception as e:  # noqa: BLE001
            blood.append({"sub_id": sid, "ok": False, "err": str(e)[:80]})
    # 2. 承诺检查报告 (v2 函数, 只报告不触发 v2 词优化)
    commit = []
    try:
        from vibedollar_v2.pipeline.optimizer import check_all_users_commitment
        commit = check_all_users_commitment()
    except Exception as e:  # noqa: BLE001
        commit = [{"err": str(e)[:80]}]
    return {"word": word, "blood": blood, "commitment": commit}


def run_word_searches() -> dict:
    """词池排期搜索 (§4.2 + §4.5 review 修复: '发现新 sub' 闭环)。

    pending + ref_count>0 + 当日未搜 → AnySearch 全站搜 → post_store 入库
    → 结果帖 subreddit 提取 → sub_pull.ensure_sub 入池 (新 sub 1h 起步)
      (§4.5: 词搜发现新 sub 候选入池 — 不再只依赖 M-sub 换血)
    → mark_searched (当日去重) / 失败 mark_failed (退避→超限 failed)
    """
    from vibedollar_v2.pipeline import word_pool, post_store, sub_pull
    from vibedollar_v2.pipeline.providers.anysearch_provider import AnySearchProvider
    today = time.strftime("%Y-%m-%d")
    c = word_pool._conn()
    try:
        kws = [r[0] for r in c.execute(
            "SELECT kw FROM word_queue WHERE ref_count>0 AND status='pending' "
            "AND (last_searched_date='' OR last_searched_date != ?) "
            "LIMIT ?", (today, WORD_SEARCH_BUDGET)).fetchall()]
    finally:
        c.close()
    if not kws:
        return {"searched": 0, "detail": []}
    prov = AnySearchProvider()
    detail, n_new_total, n_new_sub = [], 0, 0
    for kw in kws:
        try:
            posts = prov.search_posts(kw, limit=WORD_SEARCH_LIMIT)
            n = post_store.upsert_posts(posts)
            word_pool.mark_searched(kw)
            # §4.5: 结果帖 subreddit → sub 入池 (幂等; ensure_sub 已存在保留间隔)
            new_subs: list[str] = []
            for p in posts:
                sub = (p.get("subreddit") or "").lstrip("r/")
                if not sub:
                    continue
                r = sub_pull.ensure_sub(sub)
                if r.get("interval") == 3600:
                    new_subs.append(sub)  # 新增入池 (非已存在)
            detail.append({"kw": kw[:30], "fetched": len(posts), "new": n,
                           "new_subs": new_subs})
            n_new_total += n
            n_new_sub += len(new_subs)
        except Exception as e:  # noqa: BLE001
            word_pool.mark_failed(kw)
            detail.append({"kw": kw[:30], "err": str(e)[:60]})
    return {"searched": len(kws), "new_total": n_new_total,
            "new_subs": n_new_sub, "detail": detail}


def scheduler_loop():
    """常驻调度: 60s 拉取 + 30min 管线/词搜/守卫 + 每日。全部事件写 run_log。"""
    from vibedollar_v2.pipeline import run_log
    cfg = _cfg()
    print("[v3-scheduler] 启动 (pull 60s / pipeline 30min / words 30min / daily 24h)")
    last_pipeline = 0
    last_words = 0
    last_daily = 0
    while True:
        # 1. sub 拉取 (60s)
        try:
            from vibedollar_v2.pipeline import sub_pull
            r = sub_pull.tick_once()
            pulled = len(r.get("pulled", []))
            if pulled or r.get("paused") or r.get("retired"):
                run_log.log("pull", True,
                            f"pulled={pulled} paused={len(r.get('paused', []))} "
                            f"retired={len(r.get('retired', []))}")
        except Exception as e:  # noqa: BLE001
            run_log.log("pull", False, "tick_once", str(e)[:200])
        now = time.time()
        # 2. 词搜 (30min)
        if now - last_words >= WORD_SEARCH_INTERVAL:
            try:
                r = run_word_searches()
                run_log.log("words", True,
                            f"searched={r['searched']} new={r.get('new_total', 0)} "
                            f"new_subs={r.get('new_subs', 0)}")
            except Exception as e:  # noqa: BLE001
                run_log.log("words", False, "run_word_searches", str(e)[:200])
            last_words = now
        # 3. 管线 + 守卫 (30min)
        if now - last_pipeline >= PIPELINE_INTERVAL:
            try:
                r = run_pipelines(cfg)
                run_log.log("pipeline", True,
                            f"subs={r['subs']} pooled={r['pooled']}")
            except Exception as e:  # noqa: BLE001
                run_log.log("pipeline", False, "run_pipelines", str(e)[:200])
            try:
                from vibedollar_v2.pipeline import commitment_guard
                g = commitment_guard.guard(cfg)
                run_log.log("guard", True,
                            f"checked={g.get('checked', 0)} triggered={g.get('triggered', 0)}")
            except Exception as e:  # noqa: BLE001
                run_log.log("guard", False, "commitment_guard", str(e)[:200])
            last_pipeline = now
        # 4. 每日 (换血/词优化/回滚/承诺)
        if now - last_daily >= DAILY_INTERVAL:
            try:
                r = run_daily(cfg)
                run_log.log("daily", True,
                            f"blood={len(r['blood'])} commitment={len(r['commitment'])} "
                            f"word={r.get('word', {}).get('triggered')}")
            except Exception as e:  # noqa: BLE001
                run_log.log("daily", False, "run_daily", str(e)[:200])
            last_daily = now
        time.sleep(60)


if __name__ == "__main__":
    import json
    if "--once" in sys.argv:
        cfg = _cfg()
        r = {}
        from vibedollar_v2.pipeline import sub_pull
        r["pull"] = sub_pull.tick_once()
        print(json.dumps(r, ensure_ascii=False, indent=1)[:2000])
    elif "--pipeline" in sys.argv:
        print(json.dumps(run_pipelines(_cfg()), ensure_ascii=False, indent=1)[:2000])
    elif "--words" in sys.argv:
        print(json.dumps(run_word_searches(), ensure_ascii=False, indent=1)[:2000])
    elif "--daily" in sys.argv:
        print(json.dumps(run_daily(_cfg()), ensure_ascii=False, indent=1)[:2000])
    elif "--daemon" in sys.argv:
        scheduler_loop()
    else:
        print("用法: --once / --pipeline / --words / --daily / --daemon")
