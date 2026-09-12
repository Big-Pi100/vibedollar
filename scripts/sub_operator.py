#!/usr/bin/env python3
"""B4 订阅执行器 sub_operator — 自动订阅链 + 轨道感知退订链 (2026-08-31)。

设计 (主文档 B4 段 — 轨道感知判定器):
  自动订阅链: subscriptions (status=采集中 — A1 写入) → 竞品检查 →
     轨道内负载分配 (订阅最少 key) → vibe_subscribe (公网 MCP — 红线)
     → 回写 sub_id + status → mkt_keyword_seed 初词补种 (营销 key 自备 LLM
     — P3 回归修复: 服务端 word_initializer 停用后营销新订阅需自补词表)
  轨道感知退订 (三轨目的不同 — 不能一刀切):
     cold (mkt_01~08 敲门砖): emails 驱动 — replied 正面 → 转化退;
       sent 无 replied N 周 + 候选未消费 → 释放 (滚动替换)
     hot (mkt_09~10 SEO blog 素材): articles 已产 + 词表归零 N 周
       + lead_pool 无 new N 周才退 — 默认保留 (防断需求文滚动更新源)
     comp (comp_01 竞品监控): 永不自动退 (objection 知识库入料端永续
       — 仅人工关停 — 不纳入滚动)
  阈值 (N 周): creation_params (版本化 — D5 同表 — 默认兜底)
  防误退: delivered_log 有消费记录 → cold 不自动退 (有数据产品)
  额度保护: vibe_subscribe 上限错误 → 跳过 + 告警 (死锁防线 — 不静默)
  幂等: subscriptions.status 流转 (采集中→已订阅→已退订) — cron 重跑安全

用法 (cron 每日 06:20 — 2026-09-03 P3 错峰: 原 06:00 与 C1 stage_4 (B3
  replied 回写) 同窗竞态 — 提前释放 objection 回复产品 — 改为 C1 后跑):
  python sub_operator.py [--subscribe] [--unsubscribe] [--dry-run]
"""
import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
COLD_KEYS = MKT_KEYS[:8]     # mkt_01~08 — 敲门砖轨
HOT_KEYS = MKT_KEYS[8:]      # mkt_09~10 — SEO 内容轨
COMP_KEY = "vibedollar_comp_01_" + "m" * 24

# 阈值默认 (creation_params 覆盖)
DEF_NO_REPLY_WEEKS = 4       # cold: sent 无 replied N 周退
DEF_KW_ZERO_WEEKS = 3        # hot: 词表归零 N 周退


def _get_param(mk, key: str, default: int) -> int:
    try:
        r = mk.execute("SELECT pvalue FROM creation_params WHERE pkey=?",
                       (key,)).fetchone()
        return int(r["pvalue"]) if r else default
    except Exception:  # noqa: BLE001
        return default


def _track_of(api_key: str) -> str:
    if api_key.startswith("vibedollar_comp_"):
        return "comp"
    if api_key in COLD_KEYS or api_key[:21] in [k[:21] for k in COLD_KEYS]:
        return "cold"
    if api_key in HOT_KEYS or api_key[:21] in [k[:21] for k in HOT_KEYS]:
        return "hot"
    return "cold"  # 未知默认 cold (敲门砖轨)


def _subscribe_chain(mk, mc, dry_run: bool) -> int:
    """自动订阅链: subscriptions 采集中 → 竞品检查 → 负载分配 → subscribe。"""
    made = 0
    rows = mk.execute(
        "SELECT id, case_name, email, sub_id FROM subscriptions "
        "WHERE status='采集中' ORDER BY id").fetchall()
    for s in rows:
        if s["sub_id"] and s["sub_id"] > 0:
            # 已订阅过但状态未回写 — 幂等修正
            mk.execute("UPDATE subscriptions SET status='候选足' WHERE id=?",
                       (s["id"],))
            continue
        product = s["case_name"]
        # 竞品检查 (复用 merge_case_to_sub): blocked = 竞品拦截 (A5 — 不订阅
        # 敲门砖); warn(不在案例库)/'' = 正常冷门轨。2026-08-31 review:
        # 原实现把 blocked/warn 都路由 COMP_KEY — 错误 (blocked 应拒绝 —
        # warn 应正常敲门砖 — comp 监控由 comp_01 领域订阅承担非逐产品)
        import time as _t
        _t.sleep(13)  # 2026-09-02: free tier 限速 5 req/60s — 每次订阅间
                      # 隔 ≥12s (list_subs 已耗配额 — PoolError/超限根因)
        from merge_case_to_sub import _competitor_check
        flag, comp_name = _competitor_check(product)
        if flag == "blocked":
            print(f"  ⛔ {product[:30]} 竞品拦截 (A5) — 不订阅")
            mk.execute("UPDATE subscriptions SET status='已拦截' WHERE id=?",
                       (s["id"],))
            mk.commit()
            continue
        keys = COLD_KEYS  # warn/'' 均正常冷门轨 (敲门砖)
        if dry_run:
            print(f"  [dry-run] 订阅 {product[:30]} → {keys[0][:16]}...")
            made += 1
            continue
        # 轨道内负载分配 (active 最少 key)
        best_key, best_n = None, 10 ** 9
        for k in keys:
            try:
                subs = mc.list_subscriptions(k)
                n = len([x for x in subs if x.get("status") == "active"])
            except Exception:  # noqa: BLE001
                continue
            time.sleep(13)  # 2026-09-02: free tier 5 req/60s — list_subs
                            # 8 key 循环也限速 (批量超限根因)
            if n < best_n:
                best_key, best_n = k, n
        if not best_key:
            print(f"  ⚠️ 订阅 {product[:30]} 无可用 key — 跳过")
            continue
        try:
            sub_id = mc.subscribe(product, key=best_key)  # 返回 int (collector 封装)
            if not sub_id:
                msg = f"订阅返回空 sub_id"
                # P3 卫生 (2026-09-03): 原只 print — 额度上限/失败静默 (告警
                # 分支死代码: msg 恒 '空 sub_id' — '上限' 永不命中) — decisions
                # 留痕 (mkt_check/巡检可见 — 采集中滞留不再无监控)
                try:
                    mk.execute(
                        "INSERT INTO decisions (action, entity_id, source, "
                        "verdict, reason, created_at) VALUES (?,?,?,?,?,?)",
                        ("订阅", str(product)[:120], "sub_operator", "fail",
                         f"key={str(best_key)[:14]} {msg} — 采集中滞留待处理",
                         time.strftime("%Y-%m-%d %H:%M:%S")))
                    mk.commit()
                except Exception:  # noqa: BLE001
                    pass
                print(f"  ⚠️ 订阅失败 {product[:30]}: {msg} — decisions 留痕")
                continue
            mk.execute(
                "UPDATE subscriptions SET sub_id=?, status='候选足', "
                "updated_at=? WHERE id=?",
                (int(sub_id), time.strftime("%Y-%m-%d %H:%M:%S"), s["id"]))
            mk.commit()
            print(f"  ✅ 订阅 {product[:30]} → sub {sub_id} ({best_key[:16]}...)")
            # P3 回归修复 (2026-09-05): 营销订阅由无头舰队创建 — 无 Web 编排器
            # 补词; P3 停服务端 word_initializer 后新订阅词表空 → product_match
            # 空词跳过 → 0 候选 → 营销获客断。订阅成功后用营销自备 LLM (营销
            # key — 归属分治, 见 mkt_keyword_seed) 生成初词并批量 vibe_keyword_add
            # (source=auto)。product_id 在 vibe_subscribe 内同步已挂 — 立即可用。
            try:
                from mkt_keyword_seed import seed_keywords, _health
                # 2026-09-12 (owner 定调「营销端与客户端对齐」): 营销自建 agent 的
                # 初词动作走客户端同一条链 —— 先读 vibe_sub_health (同一判据输入),
                # 动作后由 seed_keywords 追加 vibe_opt_log 写客户端台账
                # (optimize_events) → 巡检/app 健康页/健康查询都能看到营销足迹。
                _h = _health(mc, int(sub_id), best_key)
                seed = seed_keywords(int(sub_id), product, key=best_key, mc=mc,
                                     origin="初词(sub_operator)", health=_h)
                _err_s = seed.get("err") or ""
                print(f"  🌱 补词 sub {sub_id}: +{seed.get('added', 0)} 词"
                      + (f" (err: {_err_s})" if _err_s else ""))
                if seed.get("log_err"):
                    print(f"     ⚠️ 台账未记 optimize_events: {seed['log_err']}")
            except Exception as se:  # noqa: BLE001 — 补词失败不影响订阅成功
                print(f"  ⚠️ 补词异常 sub {sub_id}: {str(se)[:60]}")
            time.sleep(4)  # 2026-09-01: 订阅间节流 — 防 20 req/60s 限流
                             # (13 条连续订阅被限 — 重建暴露)
            made += 1
        except Exception as e:  # noqa: BLE001
            try:
                mk.execute(
                    "INSERT INTO decisions (action, entity_id, source, "
                    "verdict, reason, created_at) VALUES (?,?,?,?,?,?)",
                    ("订阅", str(product)[:120], "sub_operator", "fail",
                     f"key={str(best_key)[:14]} 异常 {type(e).__name__}: "
                     f"{str(e)[:80]} — 采集中滞留待处理",
                     time.strftime("%Y-%m-%d %H:%M:%S")))
                mk.commit()
            except Exception:  # noqa: BLE001
                pass
            print(f"  ⚠️ 订阅异常 {product[:30]}: {str(e)[:60]} — decisions 留痕")
    return made


def _unsubscribe_chain(mk, mc, dry_run: bool) -> int:
    """轨道感知退订: cold (emails 驱动) / hot (词表归零) / comp (永退跳过)。"""
    from vibedollar_v2.pipeline.db import db_conn  # 与 followup_sender 同源
    # (2026-08-31 review — 原用 sub_backend._get_conn 私有 API — 脆弱)
    import datetime
    pg = db_conn()
    no_reply_w = _get_param(mk, "b4_cold_no_reply_weeks", DEF_NO_REPLY_WEEKS)
    kw_zero_w = _get_param(mk, "b4_hot_kw_zero_weeks", DEF_KW_ZERO_WEEKS)
    now = time.time()
    made = 0
    subs = pg.execute(
        "SELECT id, api_key, product FROM product_subs WHERE status='active'"
    ).fetchall()
    for s in subs:
        track = _track_of(str(s["api_key"]))
        if track == "comp":
            continue  # comp 永不自动退
        # 防误退: 候选已消费 (delivered_log 有记录) → 保留
        dl = pg.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE sub_id=?",
            (s["id"],)).fetchone()[0]
        if track == "cold":
            # emails 驱动: replied 正面 → 转化 (退); sent 无 replied N 周退
            # R-14 (2026-09-02 rereview): 查最新【已发送流】行 — 原取最新任意
            # 行 (A1 每轮新 draft 堆积 → 恒 draft/approved → else continue —
            # cold 释放被压制 — 额度不回收 — launcher 新订阅失败容量死锁)。
            # decision_log 用 json_extract 等值 (原 LIKE 子串 %123% 命中 1123)
            r_em = mk.execute(
                "SELECT status, updated_at FROM emails "
                "WHERE json_extract(decision_log, '$.sub_id') = ? "
                "AND status IN ('sent','replied','followed','closed') "
                "ORDER BY id DESC LIMIT 1", (s["id"],)).fetchone()
            # 无已发送流 (从未 sent) → 不释放 (等 launcher 新候选/人工)
            if not r_em:
                continue
            if r_em["status"] in ("replied", "followed"):
                print(f"  ✅ {s['product'][:30]} 转化 (replied/followed) — 退订释放")
            elif r_em["status"] in ("closed",):
                # closed: 需看原因 — 退信/拒绝关停 → 释放; 转化后 closed 也释放
                print(f"  🔄 {s['product'][:30]} 邮件 closed (退信/拒绝) — 退订释放")
            elif r_em["status"] == "sent" and dl == 0:
                # sent 后 N 周无 replied + 候选未消费 → 退
                try:
                    sent_ts = time.mktime(datetime.datetime.strptime(
                        str(r_em["updated_at"])[:10], "%Y-%m-%d").timetuple())
                    if now - sent_ts > no_reply_w * 7 * 86400:
                        print(f"  🔄 {s['product'][:30]} sent {no_reply_w}w 无回复"
                              f" + 候选未消费 — 退订释放")
                    else:
                        continue
                except Exception:  # noqa: BLE001
                    continue
            else:
                continue
        elif track == "hot":
            # articles 已产 + lead_pool 无 new 持续 N 周 → 退; 默认保留
            # (2026-08-31 review: 原实现无时间窗口 — 无 new 即退可能过早 —
            # 加 kw_zero_w 窗口 — 精确 hit_count 归零判定待 D5 数据)
            ar = mk.execute(
                "SELECT COUNT(*) FROM articles WHERE status='published' AND "
                "decision LIKE ?", (f'%{s["product"][:20]}%',)).fetchone()[0]
            lp_new_ts = pg.execute(
                "SELECT MAX(created_at) FROM lead_pool WHERE sub_id=? AND "
                "status='new'", (s["id"],)).fetchone()[0]
            lp_stale = True
            if lp_new_ts:
                try:
                    lp_ts = time.mktime(datetime.datetime.strptime(
                        str(lp_new_ts)[:10], "%Y-%m-%d").timetuple())
                    lp_stale = (now - lp_ts) > kw_zero_w * 7 * 86400
                except Exception:  # noqa: BLE001
                    lp_stale = False
            if ar and lp_stale and kw_zero_w > 0:
                print(f"  🔄 {s['product'][:30]} hot lead_pool 无 new "
                      f"{kw_zero_w}w — 退订 (轨道内滚动)")
            else:
                continue
        else:
            continue
        if dry_run:
            print(f"  [dry-run] 退订 sub {s['id']} ({s['product'][:30]})")
            made += 1
            continue
        try:
            mc.unsubscribe(s["id"], key=s["api_key"])
            mk.execute(
                "UPDATE subscriptions SET status='已退订', updated_at=? "
                "WHERE sub_id=?", (time.strftime("%Y-%m-%d %H:%M:%S"), s["id"]))
            mk.commit()
            print(f"  ✅ 已退订 sub {s['id']} ({s['product'][:30]})")
            made += 1
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ 退订失败 sub {s['id']}: {str(e)[:60]}")
    pg.close()
    return made


def main() -> None:
    ap = argparse.ArgumentParser(description="B4 订阅执行器 (轨道感知)")
    ap.add_argument("--subscribe", action="store_true", help="自动订阅链")
    ap.add_argument("--unsubscribe", action="store_true", help="轨道感知退订链")
    ap.add_argument("--dry-run", action="store_true", help="不写库/不调 API")
    args = ap.parse_args()
    if not args.subscribe and not args.unsubscribe:
        args.subscribe = args.unsubscribe = True

    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    from case_sources.material.collector import MaterialCollector
    mc = MaterialCollector(api_keys=MKT_KEYS + [COMP_KEY])

    if args.subscribe:
        n = _subscribe_chain(mk, mc, args.dry_run)
        print(f"订阅链: 处理 {n} 条")
    if args.unsubscribe:
        n = _unsubscribe_chain(mk, mc, args.dry_run)
        print(f"退订链: 处理 {n} 条")
    mk.close()


if __name__ == "__main__":
    main()
