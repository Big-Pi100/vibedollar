#!/usr/bin/env python3
"""巡检: 采集 / 养号 健康 (业务机侧, **单行 JSON** —— 与 ops_check.py 同契约)。

owner 2026-09-23: "做成巡检" —— 把今晚踩到的坑 (档案间歇 ReadTimeout、复查被写成 unknown、
达人覆盖) 变成每小时报告里的一节, 不靠人肉发现。

检查项:
  · archive        现场探一次档案 (/comments/ids, 用台账里真实 comment_id) → 成功/失败 + 耗时
  · collect        最近 1h / 24h comment_store 新增行数 (采集是否在动)
  · warmup_effect  养号台账: 已发/存活/被删/累计赞 + 最近一次复查时间
  · talent         达人覆盖: 养号社区里能选出**自家**达人的比例 (兜底社区数)
  · corpus         养号社区评论存量 top8
用法: python3 /opt/vibedollar/ops/monitor_check.py   (inspect.py 调, 人工也可直接跑)
"""
import json
import os
import sys
import time

sys.path.insert(0, "/opt/vibedollar")
os.environ.setdefault("VIBEDOLLAR_HOME", "/opt/vibedollar")

SQL_EFFECT = """
SELECT COUNT(*) n,
       SUM(CASE WHEN comment_id IS NOT NULL AND comment_id <> '' THEN 1 ELSE 0 END) wid,
       SUM(CASE WHEN state='alive' THEN 1 ELSE 0 END) alive,
       SUM(CASE WHEN state='removed' THEN 1 ELSE 0 END) removed,
       SUM(CASE WHEN state='unknown' THEN 1 ELSE 0 END) unknown,
       SUM(COALESCE(score,0)) score_sum,
       MAX(checked_at) last_check
FROM warmup_log
"""


def main() -> int:
    out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "status": "✅", "issues": []}
    try:
        from vibedollar_v2.pipeline.metrics import _conn
        c = _conn()
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"monitor": {"status": "🔴", "err": "DB 不可用: %s" % str(e)[:80]}},
                         ensure_ascii=False))
        return 1
    try:
        # ── 采集 ───────────────────────────────────────────────────────────────
        collect = {}
        for label, hours in (("1h", 1), ("24h", 24)):
            sql = ("SELECT COUNT(*) FROM comment_store WHERE "
                   "fetched_at::timestamptz >= now() - interval '%d hours'" % hours)
            collect[label] = int(tuple(c.execute(sql).fetchone())[0])
        out["collect"] = collect
        if collect["24h"] == 0:
            out["status"] = "🔴"
            out["issues"].append(["🔴", "采集停滞: 24h 内 comment_store 没有新增"])
        elif collect["1h"] == 0:
            out["issues"].append(["🟡", "最近 1h 没有新评论入库 (可能只是还没到采集点)"])

        # ── 档案探针 (现场 1 个请求) ────────────────────────────────────────────
        cid = ""
        try:
            r = c.execute("SELECT comment_id FROM warmup_log "
                          "WHERE COALESCE(comment_id,'') <> '' ORDER BY id DESC LIMIT 1").fetchone()
            cid = str(tuple(r)[0]) if r else ""
        except Exception:  # noqa: BLE001
            cid = ""
        if cid:
            t0 = time.time()
            try:
                from vibedollar_v2.pipeline import outreach_monitor as om
                got = om.fetch_ids([cid], retries=2, wait_sec=4)
                sec = round(time.time() - t0, 1)
                out["archive"] = {"probe_id": cid, "ok": bool(got), "rows": len(got), "sec": sec}
                if not got:
                    out["status"] = "🔴" if out["status"] == "🔴" else "🟡"
                    out["issues"].append(["🟡", "档案探针失败 (%ss) —— 采集与复查都会受影响" % sec])
                elif sec > 10:
                    # 2026-09-23 实测: 跑完大批补采之后档案会变慢 (单次 20s+), 复查与采集都跟着慢
                    out["issues"].append(["🟡", "档案探针偏慢 (%.1fs) —— 采集/复查会跟着慢" % sec])
            except Exception as e:  # noqa: BLE001
                out["archive"] = {"probe_id": cid, "ok": False, "err": str(e)[:80],
                                  "sec": round(time.time() - t0, 1)}
                out["issues"].append(["🟡", "档案探针异常: %s" % str(e)[:60]])

        # ── 养号效果 ───────────────────────────────────────────────────────────
        try:
            d = dict(c.execute(SQL_EFFECT).fetchone())
            eff = {"logged": int(d.get("n") or 0), "with_id": int(d.get("wid") or 0),
                   "alive": int(d.get("alive") or 0), "removed": int(d.get("removed") or 0),
                   "unknown": int(d.get("unknown") or 0),
                   "score_sum": int(d.get("score_sum") or 0),
                   "last_check": str(d.get("last_check") or "")[:16]}
            out["warmup_effect"] = eff
            if eff["with_id"] and eff["unknown"] >= max(1, eff["with_id"] // 2):
                out["issues"].append(["🟡", "养号复查半数以上 unknown —— 多半是档案取数失败 (见档案探针)"])
        except Exception as e:  # noqa: BLE001
            out["issues"].append(["🟡", "养号效果读取失败: %s" % str(e)[:60]])

        # ── 达人覆盖 + 语料 ────────────────────────────────────────────────────
        try:
            from vibedollar_v2.pipeline import outreach_advice as oa, warmup as wu
            subs = [x["sub"] for x in wu.WARMUP_SEED if x.get("role") == "comment"]
            self_ok = fb_ok = none_ok = 0
            detail = []
            for s in subs:
                sc = oa.style_corpus(s, picks=3, total=10, fallback_subs=wu.same_kind_subs(s, limit=6))
                tp = int(sc.get("target_sub_picks") or 0)
                fb = len(sc.get("fallback_used") or [])
                if tp >= 2:
                    self_ok += 1
                    detail.append("%s:self%d" % (s, tp))
                elif fb:
                    fb_ok += 1
                    detail.append("%s:fb%d" % (s, fb))
                else:
                    none_ok += 1
                    detail.append("%s:none" % s)
            out["talent"] = {"subs": len(subs), "self": self_ok, "fallback": fb_ok,
                             "none": none_ok, "detail": detail[:12]}
            if self_ok == 0:
                out["issues"].append(["🟡", "养号社区一个都选不出自家达人 (全靠兜底) —— 该补语料了"])
            ph = ",".join(["?"] * len(subs))
            rows = c.execute("SELECT sub, COUNT(*) n FROM comment_store WHERE lower(sub) IN ("
                             + ph + ") GROUP BY sub ORDER BY n DESC LIMIT 8",
                             tuple(x.lower() for x in subs)).fetchall()
            out["corpus"] = [{"sub": dict(r)["sub"], "n": int(dict(r)["n"])} for r in rows]
        except Exception as e:  # noqa: BLE001
            out["issues"].append(["🟡", "达人覆盖检查失败: %s" % str(e)[:60]])

        # ── 触达建议索引 (2026-09-24 §3.31: 缺一条 = 一次建议退化到 25–44s, 静默回归) ──
        try:
            # §3.42: 除建议路径两条, 再盯**水位/命中**三条 —— 它们一旦被删, 巡检自己会先炸
            #   (MAX(fetched_at) 14–32s / matched_at 16.5s, 240s 预算直接被吃光 → 报告整段变红)。
            names = ("idx_comment_author_sub", "idx_comment_parent_id",
                     "idx_comment_fetched_at", "idx_post_fetched_at", "idx_comment_matched_at")
            ph = ",".join(["?"] * len(names))
            rows = c.execute("SELECT i.relname AS nm, ix.indisvalid AS ok FROM pg_index ix "
                             "JOIN pg_class i ON i.oid = ix.indexrelid "
                             "WHERE i.relname IN (" + ph + ")", names).fetchall()
            have = {}
            for r in rows:
                d = dict(r)
                have[str(d.get("nm"))] = bool(d.get("ok"))
            miss = [n for n in names if not have.get(n)]
            out["advice_idx"] = {"ok": not miss, "missing": miss, "have": sorted(have.keys())}
            if miss:
                out["status"] = "🔴" if out["status"] == "🔴" else "🟡"
                out["issues"].append(["🟡", "查询路径索引缺失/失效: %s —— 建议会退化到 25–44s、"
                                      "巡检水位聚合会退化到 14–32s (240s 预算吃光); "
                                      "修: python scripts/pg_add_comment_lookup_indexes.py --apply"
                                      % ", ".join(miss)])
        except Exception as e:  # noqa: BLE001
            out["issues"].append(["🟡", "建议索引检查失败: %s" % str(e)[:60]])

        # ── 新鲜层 (2026-09-24 owner: "互动最关键的是帖子发出后 10 分钟内") ──────────
        # 盯三件事: ① 池里有没有"新鲜候选"(发帖 ≤2h 且未领) ② 实际交付的线索有多新鲜
        #            ③ **交付发生时**那个订阅到底有没有 ≤10 分钟的新帖可领 (判别式, 见下)。
        # ⚠️ 2026-09-24 二次修正 (实测第一版是假红): 原来写的是"有新鲜候选 + 交付都老 = 没生效",
        #   实测踩中: 12 次交付全在 06:00–09:30, 而池里那些新鲜候选 13:41 之后才入池 ——
        #   交付时刻该 sub **一条 ≤10 分钟的新帖都没有**, 不是排序没生效, 是那时压根没有新鲜货。
        #   真正的判别: 交付那一刻, 同 sub 有没有"已入池 (created_at < 交付时刻) 且发帖 ≤10 分钟"的未领行。
        try:
            import time as _t
            _cut = int(_t.time()) - 7200
            _since24 = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(_t.time() - 86400))
            fc = dict(c.execute(
                "SELECT COUNT(*) FILTER (WHERE COALESCE(post_utc,0) >= ?) AS fresh, "
                "       COUNT(*) AS tot FROM lead_pool WHERE status='new'", (_cut,)).fetchone())
            dd = dict(c.execute(
                "SELECT COUNT(*) AS n, "
                "  COUNT(*) FILTER (WHERE age_min <= 60) AS a1h, "
                "  percentile_cont(0.5) WITHIN GROUP (ORDER BY age_min) AS p50 "
                "FROM (SELECT EXTRACT(EPOCH FROM (d.ts::timestamptz - to_timestamp(p.created_utc)))/60.0 AS age_min "
                "      FROM delivered_log d JOIN post_store p ON p.post_id = d.post_id "
                "      WHERE d.ts >= ? AND COALESCE(p.created_utc,0) > 0) t", (_since24,)).fetchone())
            ms = dict(c.execute(
                "SELECT COUNT(*) AS n FROM delivered_log d WHERE d.ts >= ? "
                "  AND EXISTS (SELECT 1 FROM lead_pool lp WHERE lp.sub_id = d.sub_id "
                "                AND lp.created_at < d.ts "
                "                AND COALESCE(lp.post_utc,0) >= EXTRACT(EPOCH FROM d.ts::timestamptz) - 600)",
                (_since24,)).fetchone())
            _fp, _ft = int(fc.get("fresh") or 0), int(fc.get("tot") or 0)
            _dn, _d1 = int(dd.get("n") or 0), int(dd.get("a1h") or 0)
            _dp = float(dd.get("p50") or 0)
            _ms = int(ms.get("n") or 0)
            out["fresh"] = {"pool_fresh": _fp, "pool_new": _ft, "delivered_24h": _dn,
                            "delivered_1h": _d1, "delivered_age_p50_h": round(_dp / 60.0, 1),
                            "missed_fresh": _ms}
            if _ms > 0:
                out["issues"].append(["🟡", "24h 内有 %d 次交付发生时, 该订阅**明明有 ≤10 分钟的新帖可领** "
                                           "—— 新鲜层没生效 (或被老帖 FIFO 压住)" % _ms])
            # 只作数据展示, 不报警: 池里有新鲜候选但一直没人来领 = 客户节奏, 不是我们的故障。
        except Exception as e:  # noqa: BLE001
            out["issues"].append(["🟡", "新鲜层检查失败: %s" % str(e)[:60]])

        # ── Karma 观测 (2026-09-24 §3.38: 账号页那条"观测到的赞"曲线有没有在动) ──────
        # 口径: 只盯 source='observed' 的机器快照 (self 是用户自报, 他不来保存就不动, 不算故障)。
        # 为什么必须盯: 曲线是**每日**腿写的 —— 腿一旦静默失败, 界面照样画平线, 谁也看不出来。
        try:
            ks = dict(c.execute(
                "SELECT (SELECT COUNT(DISTINCT api_key) FROM ("
                "          SELECT api_key FROM warmup_log WHERE COALESCE(comment_id,'')<>'' "
                "          UNION SELECT api_key FROM delivered_log WHERE COALESCE(outreach_comment_id,'')<>'') t"
                "       ) AS acct, "
                "  (SELECT COUNT(DISTINCT api_key) FROM account_karma_log "
                "     WHERE COALESCE(source,'self')='observed' "
                "       AND ts >= to_char(now() - interval '24 hours','YYYY-MM-DD HH24:MI:SS')) AS snap_24h, "
                "  (SELECT COUNT(DISTINCT api_key) FROM account_karma_log "
                "     WHERE COALESCE(source,'self')='observed') AS snap_any, "
                "  (SELECT MAX(ts) FROM account_karma_log "
                "     WHERE COALESCE(source,'self')='observed') AS last_snap").fetchone())
            _acct = int(ks.get("acct") or 0)
            _s24 = int(ks.get("snap_24h") or 0)
            _sany = int(ks.get("snap_any") or 0)
            _ls = str(ks.get("last_snap") or "")[:16]
            out["karma_obs"] = {"accounts": _acct, "snapped_24h": _s24,
                                "snapped_any": _sany, "last_snap": _ls}
            if _acct and not _sany:
                out["issues"].append(["🟡", "%d 个账号有评论证据, 但 karma 观测快照**一条都没有** "
                                           "—— 每日腿没跑 (界面曲线会一直是空的)" % _acct])
            elif _sany and _s24 == 0:
                out["issues"].append(["🟡", "karma 观测快照最近 24h 没新增 (最后 %s) —— 每日腿可能失败" % (_ls or "?")])
        except Exception as e:  # noqa: BLE001
            out["issues"].append(["🟡", "karma 观测检查失败: %s" % str(e)[:60]])


    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    print(json.dumps({"monitor": out}, ensure_ascii=False))
    return 0 if out.get("status") != "🔴" else 1


if __name__ == "__main__":
    sys.exit(main())
