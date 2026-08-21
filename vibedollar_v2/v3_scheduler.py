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
# 2026-08-21 评论级线索: 帖子结果 sub 锚点数 / 每 sub 评论数 / 时间窗
COMMENT_ANCHOR_SUBS = 3
COMMENT_SEARCH_LIMIT = 5
COMMENT_SEARCH_DAYS = 30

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
    # 2026-08-20 修复: last_run_at 死字段 — 回写 (消除"调度停滞"误判源,
    # 测试报告 6.3: last_run 冻结 08-19 但管线在跑 = 字段没人更新)
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        c = sub_pull._conn()
        try:
            for (sid,) in subs:
                c.execute("UPDATE product_subs SET last_run_at=? WHERE id=?",
                          (now_str, sid))
            c.commit()
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        pass
    pooled = sum(r.get("pooled", 0) for r in results if r.get("ok"))
    return {"subs": len(subs), "pooled": pooled, "detail": results}


# ── 候选积压邮件通知 (2026-08-20 用户定稿 v2) ──────────
NOTIFY_MIN_LEADS = 100     # 候选 ≥ 100 才通知 (10 太低 → 100, 用户定稿)
NOTIFY_COOLDOWN_DAYS = 1   # 每订阅每天最多 1 封 (7 天 → 1 天, 用户定稿)


def check_lead_notifications() -> dict:
    """每日检查: active 订阅候选积压 ≥ 阈值 + 当天未发 + 用户开启 → 发邮件。

    - notification_log 去重 (api_key+sub_id+date, 每天最多 1 封)
    - api_keys.notify_leads=0 跳过 (用户关闭)
    - cancelled 订阅不通知
    """
    from vibedollar_v2.pipeline import sub_pull
    c = sub_pull._conn()
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key TEXT NOT NULL,
            sub_id INTEGER NOT NULL,
            n_leads INTEGER DEFAULT 0,
            week TEXT DEFAULT '',
            sent_at TEXT DEFAULT '',
            UNIQUE(api_key, sub_id, week))""")
        day = time.strftime("%Y-%m-%d")  # week 列语义 = 日期 (每天去重)
        sent, skipped, failed = 0, 0, 0
        subs = c.execute(
            "SELECT s.id, s.product, s.api_key, u.email, COALESCE(u.notify_leads,1) "
            "FROM product_subs s JOIN api_keys u ON u.api_key = s.api_key "
            "WHERE s.status='active'").fetchall()
        for sid, product, api_key, email, notify_on in subs:
            if not notify_on:
                skipped += 1
                continue
            if not email:
                continue
            # 候选数 (未领取 new)
            n_new = c.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? AND status='new'",
                (sid, api_key)).fetchone()[0]
            if n_new < NOTIFY_MIN_LEADS:
                continue
            # 冷却检查 (当天已发 → 跳过; 每天最多 1 封)
            recent = c.execute(
                "SELECT 1 FROM notification_log WHERE api_key=? AND sub_id=? "
                "AND week=? LIMIT 1",
                (api_key, sid, day)).fetchone()
            if recent:
                skipped += 1
                continue
            # 发信
            try:
                from mailer import send_lead_notification
                ok = send_lead_notification(email, product, n_new)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                c.execute(
                    "INSERT OR IGNORE INTO notification_log (api_key, sub_id, n_leads, sent_at, week) "
                    "VALUES (?,?,?,?,?)",
                    (api_key, sid, n_new, time.strftime("%Y-%m-%d %H:%M:%S"), day))
                sent += 1
            else:
                failed += 1
        c.commit()
        return {"sent": sent, "skipped": skipped, "failed": failed}
    finally:
        c.close()


def run_daily(cfg) -> dict:
    """每日: 邮件通知 + 回灌消费 + 回滚检查 + 专属词表优化 (M3.5) + sub 换血 + 承诺检查报告。"""
    from vibedollar_v2.pipeline import sub_system, sub_pull, word_optimizer
    # 2026-08-21 Review K1 修复: run_daily 内 run_log import
    # (audit 可观测化加的调用, 原顶部未导入 → NameError → daily 链断裂)
    from vibedollar_v2.pipeline import run_log
    c = sub_pull._conn()
    try:
        subs = c.execute(
            "SELECT id, product, api_key FROM product_subs WHERE status='active'").fetchall()
    finally:
        c.close()
    # -3. 候选积压邮件通知 (用户定稿: "有 N 个新客户正在等你")
    try:
        notif = check_lead_notifications()
        if notif.get("sent"):
            print(f"[v3-scheduler] daily: 邮件通知 {notif['sent']} 封")
    except Exception as e:  # noqa: BLE001
        notif = {"err": str(e)[:80]}
    # -3.5. FTS 每日重建 (2026-08-20 Review E2: 覆盖崩溃窗口 FTS 缺行)
    try:
        from vibedollar_v2.pipeline import post_store
        n = post_store.rebuild_fts_daily()
        print(f"[v3-scheduler] daily: FTS 重建 {n} 帖")
    except Exception as e:  # noqa: BLE001
        pass
    # -2. 回灌消费 (用户评分 irrelevant → kw 降权; sent 过期清理)
    fb = {}
    try:
        fb = word_optimizer.consume_feedback()
        if fb.get("penalized") or fb.get("expired"):
            print(f"[v3-scheduler] daily: 回灌 {fb['penalized']} kw 降权, "
                  f"{fb['expired']} sent 过期")
    except Exception as e:  # noqa: BLE001
        fb = {"err": str(e)[:80]}
    # -2.5. 词池维护 (2026-08-21 Review R6: failed 词永不恢复 → 每日恢复)
    try:
        from vibedollar_v2.pipeline import word_pool
        r = word_pool.sync_ref_counts()          # 幂等防漂移 + failed→pending 重置
        n_retry = 0
        with word_pool._conn() as cq:
            n_retry = cq.execute(
                "UPDATE word_queue SET status='pending', attempts=0, last_error='' "
                "WHERE status='failed' AND ref_count > 0").rowcount
            cq.commit()
        if r.get("updated") or n_retry:
            print(f"[v3-scheduler] daily: 词池 sync={r.get('updated',0)} "
                  f"failed 恢复 {n_retry}")
    except Exception as e:  # noqa: BLE001
        pass
    # -1.5. 抽检 15% + 一致率护栏 (用户评审: 防作弊防线不空转)
    try:
        au = word_optimizer.audit_sample(cfg)
        n_downgraded = len(au.get("trust_downgraded") or [])  # B3 修复后是 list
        if au.get("sampled"):
            print(f"[v3-scheduler] daily: 抽检 {au['sampled']} 条, "
                  f"一致率降权 {n_downgraded} 用户")
        # 2026-08-20 用户建议: run_log 记录降权用户数 (可观测, 不只 print)
        run_log.log("audit", True,
                    f"sampled={au.get('sampled', 0)} downgraded={n_downgraded}")
    except Exception as e:  # noqa: BLE001
        run_log.log("audit", False, "audit_sample", str(e)[:200])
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
    return {"word": word, "blood": blood, "commitment": commit, "roll": roll}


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
                # 2026-08-20 Review D3 修复: 用 created 判新增 (原 interval==3600
                # 误报已存在且间隔恰为 1h 的 sub; 刚复活也误报)
                if r.get("created"):
                    new_subs.append(sub)  # 新增入池 (非已存在)
            detail.append({"kw": kw[:30], "fetched": len(posts), "new": n,
                           "new_subs": new_subs})
            n_new_total += n
            n_new_sub += len(new_subs)
            # 2026-08-21 评论级线索 (C1: 帖子搜结果 sub 锚点):
            # 结果帖 sub → 评论搜 (body 含词) → comment_store (订阅匹配再打分)
            try:
                from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
                    ArcticShiftProvider)
                c_subs = [s.lstrip("r/") for p in posts
                          if (s := (p.get("subreddit") or "").lstrip("r/"))]
                c_subs = list(dict.fromkeys(c_subs))[:COMMENT_ANCHOR_SUBS]
                if c_subs:
                    arctic = ArcticShiftProvider()
                    n_comm = 0
                    for csub in c_subs:
                        rc = arctic.search_comments_by_body(
                            csub, kw, limit=COMMENT_SEARCH_LIMIT, days=COMMENT_SEARCH_DAYS)
                        for cm in (rc.get("data") or []):
                            cm["kw"] = kw
                        n_comm += post_store.upsert_comments(rc.get("data") or [])
                    if n_comm:
                        detail[-1]["comments"] = n_comm
                        n_new_total += 0  # 评论不计入帖子 new 口径
            except Exception:  # noqa: BLE001 — 评论层失败不影响词搜主流程
                pass
        except Exception as e:  # noqa: BLE001
            word_pool.mark_failed(kw)
            detail.append({"kw": kw[:30], "err": str(e)[:60]})
    return {"searched": len(kws), "new_total": n_new_total,
            "new_subs": n_new_sub, "detail": detail}


def scheduler_loop():
    """常驻调度: 60s 拉取 + 30min 管线/词搜/守卫 + 每日。全闭环明细打点。"""
    from vibedollar_v2.pipeline import run_log
    cfg = _cfg()
    print("[v3-scheduler] 启动 (pull 60s / pipeline 30min / words 30min / daily 24h)")
    last_pipeline = 0
    last_words = 0
    last_daily = 0
    while True:
        # 1. sub 拉取 (60s) — 汇总 + 每 sub 明细
        try:
            from vibedollar_v2.pipeline import sub_pull
            r = sub_pull.tick_once()
            pulled = r.get("pulled", [])
            run_log.log("pull", True, f"pulled={len(pulled)} "
                        f"paused={len(r.get('paused', []))} "
                        f"retired={len(r.get('retired', []))}")
            for p in pulled:
                run_log.log("pull_sub", True, product=p.get("sub", ""),
                            detail=f"new={p.get('new', 0)} fetched={p.get('fetched', 0)} "
                                   f"interval={p.get('interval', 0)}")
            for s in r.get("paused", []):
                run_log.log("pull_sub", False, product=s,
                            detail="paused", err="signal")
            for s in r.get("retired", []):
                run_log.log("pull_sub", False, product=s,
                            detail="retired", err="7d observe")
        except Exception as e:  # noqa: BLE001
            run_log.log("pull", False, "tick_once", str(e)[:200])
        now = time.time()
        # 2. 词搜 (30min) — 汇总 + 每词明细
        if now - last_words >= WORD_SEARCH_INTERVAL:
            try:
                r = run_word_searches()
                run_log.log("words", True,
                            f"searched={r['searched']} new={r.get('new_total', 0)} "
                            f"new_subs={r.get('new_subs', 0)}")
                for d in r.get("detail", []):
                    run_log.log("word_kw", True, product=d.get("kw", ""),
                                detail=f"fetched={d.get('fetched', 0)} new={d.get('new', 0)} "
                                       f"new_subs={d.get('new_subs', [])}")
            except Exception as e:  # noqa: BLE001
                run_log.log("words", False, "run_word_searches", str(e)[:200])
            last_words = now
        # 3. 管线 (30min) — 汇总 + 每订阅明细 (候选/打分/入池)
        if now - last_pipeline >= PIPELINE_INTERVAL:
            try:
                r = run_pipelines(cfg)
                run_log.log("pipeline", True, f"subs={r['subs']} pooled={r['pooled']}")
                for d in r.get("detail", []):
                    run_log.log("pipeline_sub", d.get("ok", True),
                                product=f"sub{d.get('sub_id', '')}",
                                detail=f"kws={d.get('kws', 0)} matched={d.get('matched', 0)} "
                                       f"scored={d.get('scored', 0)} pooled={d.get('pooled', 0)}",
                                err=str(d.get("err", ""))[:200])
            except Exception as e:  # noqa: BLE001
                run_log.log("pipeline", False, "run_pipelines", str(e)[:200])
            # 守卫 (30min) — 汇总 + 每账号明细 (触发/结果/缺口原因)
            try:
                from vibedollar_v2.pipeline import commitment_guard
                g = commitment_guard.guard(cfg)
                run_log.log("guard", True,
                            f"checked={g.get('checked', 0)} triggered={g.get('triggered', 0)}")
                for d in g.get("detail", []):
                    run_log.log("guard_account", True,
                                product=str(d.get("api_key", ""))[:12],
                                detail=f"line={d.get('line')} today={d.get('today')} "
                                       f"ok={d.get('ok')} triggered={d.get('triggered')} "
                                       f"reason={d.get('reason', '')}")
            except Exception as e:  # noqa: BLE001
                run_log.log("guard", False, "commitment_guard", str(e)[:200])
            last_pipeline = now
        # 4. 每日 (24h) — 回滚/换血/优化/承诺 明细
        if now - last_daily >= DAILY_INTERVAL:
            try:
                r = run_daily(cfg)
                run_log.log("daily", True,
                            f"blood={len(r['blood'])} commitment={len(r['commitment'])}")
                for b in r.get("blood", []):
                    run_log.log("blood_sub", b.get("ok", True),
                                product=f"sub{b.get('sub_id', '')}",
                                detail=f"new={b.get('new_sub', b.get('n_new_sub', 0))} "
                                       f"replaced={b.get('n_replaced_sub', b.get('replaced', 0))}",
                                err=str(b.get("err", ""))[:200])
                rb = r.get("roll", {})
                for x in rb.get("detail", []):
                    run_log.log("rollback_kw", True, product=x.get("product", ""),
                                detail=f"old={x.get('old')} new={x.get('new')}")
                w = r.get("word", {})
                # 修复1 (2026-08-20): 冷却/观测不足等"跳过"不是失败 → ok=True
                skip_reasons = {"cooldown", "no observation", "no product",
                                "llm empty", "daily cap reached"}
                w_ok = w.get("ok", False) or w.get("reason") in skip_reasons
                run_log.log("optimize_product", w_ok,
                            product=w.get("product", ""),
                            detail=f"n_new={w.get('n_new', 0)} "
                                   f"replaced={w.get('n_replaced', 0)} "
                                   f"added={w.get('n_added', 0)} "
                                   f"reason={w.get('reason', '')}",
                            err=str(w.get("err", ""))[:200])
                for cm in r.get("commitment", []):
                    run_log.log("commit_account", True,
                                product=str(cm.get("api_key", ""))[:12],
                                detail=f"projected={cm.get('projected')} quota={cm.get('quota')} "
                                       f"can_fulfill={cm.get('can_fulfill')} active={cm.get('is_active')}")
            except Exception as e:  # noqa: BLE001
                run_log.log("daily", False, "run_daily", str(e)[:200])
            last_daily = now
        # 保留清理 (每天一次)
        try:
            run_log.cleanup()
        except Exception:  # noqa: BLE001
            pass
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
