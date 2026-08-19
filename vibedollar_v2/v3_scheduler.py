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
    """常驻调度: 60s 拉取 + 30min 管线 + 30min 词搜 + 每日换血/优化/承诺。"""
    cfg = _cfg()
    print("[v3-scheduler] 启动 (pull 60s / pipeline 30min / words 30min / daily 24h)")
    last_pipeline = 0
    last_words = 0
    last_daily = 0
    while True:
        try:
            from vibedollar_v2.pipeline import sub_pull
            r = sub_pull.tick_once()
            if r.get("pulled") or r.get("paused") or r.get("retired"):
                print(f"[v3-scheduler] pull: {r['ts']} pulled={len(r['pulled'])} "
                      f"paused={len(r['paused'])} retired={len(r['retired'])}")
        except Exception as e:  # noqa: BLE001
            print(f"[v3-scheduler] pull 异常: {e}")
        now = time.time()
        if now - last_words >= WORD_SEARCH_INTERVAL:
            try:
                r = run_word_searches()
                print(f"[v3-scheduler] words: searched={r['searched']} new={r.get('new_total', 0)}")
            except Exception as e:  # noqa: BLE001
                print(f"[v3-scheduler] words 异常: {e}")
            last_words = now
        if now - last_pipeline >= PIPELINE_INTERVAL:
            try:
                r = run_pipelines(cfg)
                print(f"[v3-scheduler] pipeline: subs={r['subs']} pooled={r['pooled']}")
            except Exception as e:  # noqa: BLE001
                print(f"[v3-scheduler] pipeline 异常: {e}")
            # 日线守卫 (2026-08-19 用户定稿): 当日产出 < 配额/30 → 触发优化
            try:
                from vibedollar_v2.pipeline import commitment_guard
                g = commitment_guard.guard(cfg)
                if g.get("triggered"):
                    print(f"[v3-scheduler] guard: 触发 {g['triggered']} 个缺口账号优化")
            except Exception as e:  # noqa: BLE001
                print(f"[v3-scheduler] guard 异常: {e}")
            last_pipeline = now
            try:
                r = run_daily(cfg)
                print(f"[v3-scheduler] daily: blood={len(r['blood'])} "
                      f"commitment={len(r['commitment'])}")
            except Exception as e:  # noqa: BLE001
                print(f"[v3-scheduler] daily 异常: {e}")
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
