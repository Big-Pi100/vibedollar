#!/usr/bin/env python3
"""**养号帖匹配** (归一化深度 2, 2026-09-24 owner 批"同意建议" = 先 1 后 2)。

与需求侧匹配 (product_match.match_posts) 的区别 —— 养号**不看关键词**:
  · 需求侧: 订阅词表 (product_keywords) → post_store FTS → 候选 (要"命中需求");
  · 养号侧: 订阅社区清单 (product_sub_list) → **有流量的新帖** → 候选 (要"有人看、好拿赞")。
选帖口径 (= warmup.threads 那套的入库版, 同一份纪律):
  · 社区: 该订阅的 product_sub_list (来自 WARMUP_SEED, 实测低移除率、评论不受限);
  · 新鲜: created_utc 在 WARMUP_MATCH_DAYS 天内 (刚发的帖最容易拿到赞);
  · 有流量: score > 0 或 num_comments > 0 (没人看的帖子评论也攒不到 karma);
  · 去重: ① lead_pool 唯一键 (sub_id, url_hash); ② 该账号已存草稿/已记账的帖不再入池;
  · 单轮上限 WARMUP_MATCH_MAX (防一次灌满池子)。

写入的候选进 **lead_pool** (track_type='warmup') —— 于是养号与需求走**同一套领取/轮转/新鲜层**:
  · 领取: vibe_leads(subscription_id=<养号订阅 id>) (回执带 track_type='warmup', 走不同形状);
  · 计费: **领取不计费**, 发出评论时 vibe_warmup_log 记 1 条 leads_used (见 warmup_sub.charge);
  · 排序: lead_order 的"sub 内新鲜优先"对养号同样有效 (刚发的帖先领到)。
"""
from __future__ import annotations

import time

WARMUP_MATCH_DAYS = 3        # 只看最近 3 天的帖 (更老的帖没人看, 评论攒不到 karma)
WARMUP_MATCH_MAX = 20        # 单轮入池上限 (防一次灌满)
WARMUP_MATCH_MIN_HEAT = 1    # 至少 score>0 或 num_comments>0 (没人看的不值得评论)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def run(sub_id: int, t0: float | None = None) -> dict:
    """养号订阅的一轮匹配: 社区清单 → 有流量的新帖 → lead_pool(track_type='warmup')。

    返回与 run_product_pipeline 同形的统计 {ok, matched, pooled, ...} (调用方/日志无需特判)。
    """
    from vibedollar_v2.pipeline import warmup_sub as ws
    t0 = t0 or time.time()
    c = _conn()
    pooled, matched, note = 0, 0, ""
    try:
        row = c.execute("SELECT api_key, status, product FROM product_subs WHERE id=?",
                        (int(sub_id),)).fetchone()
        if not row:
            return {"ok": False, "err": "sub not found", "sub_id": sub_id}
        d = dict(row)
        if str(d.get("status") or "") != "active":
            return {"ok": False, "err": "sub not active", "sub_id": sub_id,
                    "paused": True, "elapsed": round(time.time() - t0, 2)}
        api_key = str(d.get("api_key") or "")
        subs = [str(dict(r).get("sub")) for r in
                c.execute("SELECT sub FROM product_sub_list WHERE sub_id=?", (int(sub_id),))]
        if not subs:
            return {"ok": False, "err": "no_sub_list", "sub_id": sub_id,
                    "matched": 0, "pooled": 0, "elapsed": round(time.time() - t0, 2)}
        # 已存草稿 / 已记账的帖 (该账号维度) —— 不再入池
        _seen = set()
        try:
            for r in c.execute("SELECT post_id FROM warmup_draft WHERE api_key=?", (api_key,)):
                _seen.add(str(dict(r).get("post_id") or ""))
            for r in c.execute("SELECT post_id FROM warmup_log WHERE api_key=?", (api_key,)):
                _seen.add(str(dict(r).get("post_id") or ""))
        except Exception:  # noqa: BLE001
            pass
        since = int(time.time()) - WARMUP_MATCH_DAYS * 86400
        ph = ",".join("?" * len(subs))
        rows = c.execute(
            # 列名以 post_store 实际 schema 为准: comments_count (不是 num_comments —— 2026-09-24 踩过:
            #   想当然写 num_comments → 整腿 InvalidColumn, 池子里 0 条养号候选)
            "SELECT post_id, sub, title, COALESCE(body,'') AS body, COALESCE(score,0) AS score, "
            "       COALESCE(comments_count,0) AS nc, COALESCE(created_utc,0) AS cu, COALESCE(url,'') AS url "
            "FROM post_store WHERE lower(sub) IN (" + ph + ") AND COALESCE(created_utc,0) >= ? "
            "  AND (COALESCE(score,0) > 0 OR COALESCE(comments_count,0) > 0) "
            "ORDER BY (COALESCE(score,0) + 2 * COALESCE(comments_count,0)) DESC, created_utc DESC "
            "LIMIT ?",
            tuple([s.lower() for s in subs] + [since, int(WARMUP_MATCH_MAX) * 3])).fetchall()
        now = _now()
        for r in rows:
            x = dict(r)
            pid = str(x.get("post_id") or "")
            url = str(x.get("url") or "")
            if not pid or not url or pid in _seen:
                continue
            matched += 1
            cur = c.execute(
                "INSERT OR IGNORE INTO lead_pool (sub_id, api_key, url, url_hash, title, body, "
                "subreddit, score, reason, intent, status, created_at, kw, kw_type, comment_id, "
                "delivered_at, sent_at, post_utc, track_type) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (int(sub_id), api_key, url,
                 __import__("vibedollar_v2.pipeline.db", fromlist=["url_hash"]).url_hash(url),
                 str(x.get("title") or "")[:200], "",
                 str(x.get("sub") or ""), 0,
                 "养号帖 (karma) · 热度 %s赞/%s评" % (int(x.get("score") or 0), int(x.get("nc") or 0)),
                 "", "new", now, "", "warmup", "", "", "",
                 int(x.get("cu") or 0), "warmup"))
            if getattr(cur, "rowcount", 0):
                pooled += 1
            if pooled >= WARMUP_MATCH_MAX:
                break
        c.commit()
        note = ("养号帖入池 %d 条 (社区 %d 个, 只看最近 %d 天有流量的帖; 领取不计费, "
                "发出评论时记 1 条配额)" % (pooled, len(subs), WARMUP_MATCH_DAYS))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "err": str(e)[:160], "sub_id": sub_id,
                "matched": matched, "pooled": pooled, "elapsed": round(time.time() - t0, 2)}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "sub_id": int(sub_id), "matched": matched, "pooled": pooled,
            "note": note, "elapsed": round(time.time() - t0, 2)}
