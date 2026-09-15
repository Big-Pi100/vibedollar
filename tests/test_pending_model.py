"""§13 跨端 pending 模型验收测试 (2026-09-11) —— PG 集成测试 (真库真表)。

契约 (owner 定调「agent 优先 + 人工为准」):
  1. 首领即计费 — 条目**首次被领取**时计费 (usage_log.leads_used);
     另一端领回 (takeover) **不再计费**。
  2. 闸门只数 agent 领的未评条目 —— web 领了没评**不锁** agent。
  3. source='web' 时, 本端有未判条目 → **原样回吐** (不放新货, 不计费)。
  4. 免费档额度用尽 → agent 仍可**免费领回** web 未判条目 (only_web 路径)。
  5. override=True 时人工判定**覆盖**另一端已判结果, 含交付账翻转
     (relevant→irrelevant 删 delivered_log; irrelevant→relevant 补写)。
  6. web 未判条目**不过期**; agent 未判条目 7 天仍过期。
  7. peek=True **纯只读** — 回吐该订阅全部 pending (含 agent 领的, 带 claimed_by),
     不领取新货、不计费、不改归属、不动 last_active_at; 无 pending 就返回空
     (2026-09-12: app「待评分」找回, 修"昨天领的帖子不显示")。

运行 (必须在临时库上跑 — 库里没有 "test" 字样会拒绝执行):
    # 1) 准备临时库 (生产 schema, 无数据):
    #    sudo -u postgres pg_dump -d vibedollar --schema-only --no-owner \\
    #      --no-privileges --no-comments -f /tmp/vd_schema.sql
    #    sudo -u postgres createdb -O vibedollar vibedollar_test
    #    psql "$VIBEDOLLAR_PG_DSN" -f /tmp/vd_schema.sql
    # 2) 跑:
    export VIBEDOLLAR_PG_DSN="<临时库 DSN — 库名须含 test>"
    cd /opt/vibedollar/_stg && /opt/vibedollar/venv/bin/python tests/test_pending_model.py

未设 VIBEDOLLAR_PG_DSN → 跳过 (本地无 PG 时不会误连生产)。
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "")
KEY_PRO = "vibedollar_t_pro_0001"
KEY_FREE = "vibedollar_t_free_0001"
SUB_PRO = 990001
SUB_FREE = 990002
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
OLD = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 30 * 86400))

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    if not DSN:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置 (本地无 PG / 不误连生产)")
        return 0
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print(f"REFUSE: 目标库名不含 'test' → 拒绝在非临时库上跑 ({DSN.rsplit('/',1)[-1]})")
        return 2
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    import vibedollar_v2.mcp_server as S
    from vibedollar_v2.pipeline import word_optimizer as WO

    conn = S._init_db()
    HDR_PRO = {"authorization": "Bearer " + KEY_PRO}
    HDR_FREE = {"authorization": "Bearer " + KEY_FREE}

    # ── 工具封装 (清限流桶, 免测试被自己的 QPS 挡住) ──
    def leads(sub, limit, source, key="pro"):
        S._RATE_HIST.clear()
        return S.vibe_leads(subscription_id=sub, limit=limit, source=source,
                            headers=HDR_PRO if key == "pro" else HDR_FREE)

    def submit(scores, override=False, key="pro"):
        S._RATE_HIST.clear()
        return S.vibe_submit_score(scores=scores, override=override,
                                   headers=HDR_PRO if key == "pro" else HDR_FREE)

    def used(key):
        return int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads'", (key,)).fetchone()[0] or 0)

    def q1(sql, args=()):
        r = conn.execute(sql, args).fetchone()
        return r[0] if r else None

    # ── 清场 (只动本测试的账号与测试体) ──
    for k in (KEY_PRO, KEY_FREE):
        conn.execute("DELETE FROM lead_pool WHERE api_key=?", (k,))
        conn.execute("DELETE FROM delivered_log WHERE api_key=?", (k,))
        conn.execute("DELETE FROM scoring_feedback WHERE api_key=?", (k,))
        conn.execute("DELETE FROM usage_log WHERE api_key=?", (k,))
        conn.execute("DELETE FROM product_subs WHERE api_key=?", (k,))
        conn.execute("DELETE FROM api_keys WHERE api_key=?", (k,))
    # 测试造的池数据 (post_id/comment_id 形如 t9000xx — 本测试专用前缀), 免重跑撞主键
    conn.execute("DELETE FROM post_store WHERE post_id LIKE 't9000%'")
    conn.execute("DELETE FROM comment_store WHERE comment_id LIKE 't9000%' "
                 "OR post_id LIKE 't9000%'")
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, "
        "billing_currency, created_at, status, tier, account_kind, is_marketing) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY_PRO, "t_pro@test.local", 0.0, 0.0, "usd", NOW, "active", "pro",
         "test", 0))
    conn.execute(
        "INSERT INTO api_keys (api_key, email, credit_usd, credit_cny, "
        "billing_currency, created_at, status, tier, account_kind, is_marketing) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KEY_FREE, "t_free@test.local", 0.0, 0.0, "usd", NOW, "active", "free",
         "test", 0))
    for sid, k in ((SUB_PRO, KEY_PRO), (SUB_FREE, KEY_FREE)):
        conn.execute(
            "INSERT INTO product_subs (id, api_key, product, status, created_at, "
            "track_type, enable_competitor_kw, signal_min_weight, domain) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, k, "test-product-%d" % sid, "active", NOW, "outreach", 1, 25, ""))
    S._RATE_TIER_CACHE.clear()

    _n = [0]

    def seed(sub, n, *, score=100, status="new", claimed_by="", sent_at="",
             fca=0.0, body=None, created=None, kw_type="tail", comment_id=""):
        """插 n 条候选 (url 唯一 — 走 UNIQUE(sub_id,url))。返回 id 列表。

        body=None → 用 'body <id>' (老行样式); body="" → C5 后的 new 行 (不存正文)。
        """
        ids = []
        for _ in range(n):
            _n[0] += 1
            lid = 900000 + _n[0]
            k = KEY_PRO if sub == SUB_PRO else KEY_FREE
            _url = f"https://reddit.com/r/test/comments/t{lid}/x/"
            conn.execute(
                "INSERT INTO lead_pool (id, sub_id, api_key, url, url_hash, title, "
                "subreddit, score, reason, intent, status, created_at, "
                "delivered_at, kw, sent_at, comment_id, kw_type, body, "
                "claimed_by, first_claimed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (lid, sub, k, _url, hashlib.md5(_url.encode()).hexdigest(),
                 f"title {lid}", "testsub", score, "reason", "high", status,
                 created or NOW, "", "kw1", sent_at, comment_id, kw_type,
                 (f"body {lid}" if body is None else body),
                 claimed_by, NOW if fca else ""))
            ids.append(lid)
        conn.commit()
        return ids

    print("== T1 首领即计费 (agent 领 3 条) ==")
    ids = seed(SUB_PRO, 3)
    r = leads(SUB_PRO, 3, "agent")
    d = r.get("data") or {}
    check("T1.1 ok=true", r.get("ok") is True, str(r.get("error", ""))[:120])
    check("T1.2 领到 3 条", len(d.get("posts") or []) == 3, f"got {len(d.get('posts') or [])}")
    check("T1.3 计费 3 条 (usage_log.leads_used=3)", used(KEY_PRO) == 3, f"used={used(KEY_PRO)}")
    check("T1.4 billable_items=3", (d.get("billing") or {}).get("billable_items") == 3,
          str(d.get("billing")))
    check("T1.5 claimed_by='agent'", q1(
        "SELECT count(1) FROM lead_pool WHERE id=? AND claimed_by='agent'",
        (ids[0],)) == 1)
    check("T1.6 first_claimed_at 已写", bool(q1(
        "SELECT first_claimed_at FROM lead_pool WHERE id=?", (ids[0],))))

    print("== T2 web 领取 → agent 领回免费 (takeover) ==")
    web_ids = seed(SUB_PRO, 2, score=5)
    rw = leads(SUB_PRO, 2, "web")
    dw = rw.get("data") or {}
    check("T2.1 web 领到 2 条", len(dw.get("posts") or []) == 2, str(rw.get("error", ""))[:120])
    check("T2.2 web 领取也计费 (首领)", used(KEY_PRO) == 5, f"used={used(KEY_PRO)}")
    check("T2.3 claimed_by='web'", q1(
        "SELECT count(1) FROM lead_pool WHERE id IN (?,?) AND claimed_by='web'",
        (web_ids[0], web_ids[1])) == 2)
    rw = leads(SUB_PRO, 2, "web")
    dw = rw.get("data") or {}
    check("T2.4 web 再领 → 原样回吐 pending (不放新货)",
          len(dw.get("pending") or []) == 2 and not (dw.get("posts") or []),
          f"pending={len(dw.get('pending') or [])} posts={len(dw.get('posts') or [])}")
    check("T2.5 回吐不计费", used(KEY_PRO) == 5, f"used={used(KEY_PRO)}")
    u_before = used(KEY_PRO)
    ra = leads(SUB_PRO, 2, "agent")
    da = ra.get("data") or {}
    got = {p["id"] for p in (da.get("posts") or [])}
    check("T2.6 agent 领回 web 未判 2 条", got == set(web_ids), f"got={sorted(got)}")
    check("T2.7 领回免费 (usage 不变)", used(KEY_PRO) == u_before, f"used={used(KEY_PRO)}")
    check("T2.8 takeover_items=2 且 billable=0",
          (da.get("billing") or {}).get("takeover_items") == 2
          and (da.get("billing") or {}).get("billable_items") == 0,
          str(da.get("billing")))
    check("T2.9 归属改判 agent", q1(
        "SELECT count(1) FROM lead_pool WHERE id IN (?,?) AND claimed_by='agent'",
        (web_ids[0], web_ids[1])) == 2)
    check("T2.10 first_claimed_at 未被覆盖 (不重复计费)",
          q1("SELECT first_claimed_at FROM lead_pool WHERE id=?", (web_ids[0],)) != NOW)

    print("== T3 闸门只数 agent 的未评条目 ==")
    seed(SUB_PRO, 60, score=1, status="sent", claimed_by="web", sent_at=NOW, fca=1)
    hi = seed(SUB_PRO, 4, score=900)
    r3 = leads(SUB_PRO, 4, "agent")
    d3 = r3.get("data") or {}
    g3 = {p["id"] for p in (d3.get("posts") or [])}
    check("T3.1 web 待判 60 条不锁 agent (仍发新货)", g3 == set(hi),
          f"got={len(g3)} pending={len(d3.get('pending') or [])}")
    check("T3.2 无 pending-lock 错误", r3.get("ok") is True, str(r3.get("error", ""))[:80])

    print("== T4 免费档额度用尽 → only_web 领回 ==")
    f_ids = seed(SUB_FREE, 2, score=50, status="sent", claimed_by="web",
                 sent_at=NOW, fca=1)
    seed(SUB_FREE, 2, score=999)
    conn.execute(
        "INSERT INTO usage_log (api_key, tool, cost_usd, ts, leads_used) "
        "VALUES (?,?,?,?,?)",
        (KEY_FREE, "vibe_leads", 0.0, NOW, 1000))  # 用满 free 月含额度
    conn.commit()
    r4 = leads(SUB_FREE, 5, "agent", key="free")
    d4 = r4.get("data") or {}
    g4 = {p["id"] for p in (d4.get("posts") or [])}
    check("T4.1 额度用尽仍领回 web 未判 2 条", g4 == set(f_ids), f"got={sorted(g4)}")
    check("T4.2 未发新货 (new 行未被领)", q1(
        "SELECT count(1) FROM lead_pool WHERE sub_id=? AND status='new'",
        (SUB_FREE,)) == 2)
    check("T4.3 领回不计费", used(KEY_FREE) == 1000, f"used={used(KEY_FREE)}")

    print("== T5 人工覆盖 (override) ==")
    o_ids = seed(SUB_PRO, 2, score=300)
    leads(SUB_PRO, 2, "agent")
    r5 = submit([{"id": o_ids[0], "verdict": "relevant", "score": 90,
                  "reason": "agent ok"}])
    check("T5.1 relevant → delivered", q1(
        "SELECT status FROM lead_pool WHERE id=?", (o_ids[0],)) == "delivered")
    check("T5.2 交付账写入 delivered_log", q1(
        "SELECT count(1) FROM delivered_log WHERE api_key=? AND url LIKE ?",
        (KEY_PRO, f"%t{o_ids[0]}/%")) == 1)
    check("T5.3 overridden=0", r5.get("overridden") == 0, str(r5))
    r5b = submit([{"id": o_ids[0], "verdict": "irrelevant", "score": 10,
                   "reason": "no override"}])
    check("T5.4 不带 override 仍拒绝重复评分",
          (not r5b.get("errors")) is False and "已评分" in str(r5b["errors"][0]["err"]),
          str(r5b.get("errors"))[:120])
    check("T5.5 判定未被改动", q1(
        "SELECT status FROM lead_pool WHERE id=?", (o_ids[0],)) == "delivered")
    r5c = submit([{"id": o_ids[0], "verdict": "irrelevant", "score": 10,
                   "reason": "human overrides"}], override=True)
    check("T5.6 override → rejected", q1(
        "SELECT status FROM lead_pool WHERE id=?", (o_ids[0],)) == "rejected")
    check("T5.7 override 撤回交付账 (delivered_log 删除)", q1(
        "SELECT count(1) FROM delivered_log WHERE api_key=? AND url LIKE ?",
        (KEY_PRO, f"%t{o_ids[0]}/%")) == 0)
    check("T5.8 overridden=1 / rejected=1",
          r5c.get("overridden") == 1 and r5c.get("rejected") == 1, str(r5c)[:160])
    r5d = submit([{"id": o_ids[0], "verdict": "relevant", "score": 88,
                   "reason": "human flips back"}], override=True)
    check("T5.9 override → delivered (回滚后再补写)",
          q1("SELECT status FROM lead_pool WHERE id=?", (o_ids[0],)) == "delivered"
          and q1("SELECT count(1) FROM delivered_log WHERE api_key=? AND url LIKE ?",
                 (KEY_PRO, f"%t{o_ids[0]}/%")) == 1)
    check("T5.10 overridden=1 / passed=1",
          r5d.get("overridden") == 1 and r5d.get("passed") == 1, str(r5d)[:160])
    r5e = submit([{"id": o_ids[0], "verdict": "relevant", "score": 88,
                   "reason": "same verdict again"}], override=True)
    check("T5.11 同判定重放: 受理但 overridden=0 (幂等)",
          r5e.get("overridden") == 0 and r5e.get("passed") == 1, str(r5e)[:160])
    exp_ids = seed(SUB_PRO, 1, score=1, status="expired", claimed_by="agent",
                   sent_at=OLD, fca=1)
    r5f = submit([{"id": exp_ids[0], "verdict": "relevant", "score": 90,
                   "reason": "x"}], override=True)
    check("T5.12 expired 不复活 (override 也不受理)",
          bool(r5f.get("errors")) and "过期" in str(r5f["errors"][0]["err"]),
          str(r5f.get("errors"))[:120])
    new_ids = seed(SUB_PRO, 1, score=1)
    r5g = submit([{"id": new_ids[0], "verdict": "relevant", "score": 90,
                   "reason": "x"}])
    check("T5.13 未领取的 new 行不受理",
          bool(r5g.get("errors")) and "尚未领取" in str(r5g["errors"][0]["err"]),
          str(r5g.get("errors"))[:120])
    # 2026-09-12: 提交响应必须回传**交付行 id** —— app 端判完后本地插入"相关线索"
    #   行, 详情取正文 (vibe_get_delivered) 与标记 (vibe_mark_leads) 都按
    #   delivered_log.id 定位。回传 lead_pool.id 会让弹窗正文永远空 +
    #   标记静默 updated=0 (线上事故: "Related 弹窗 body 都是空")。
    _dl_id = q1("SELECT id FROM delivered_log WHERE api_key=? AND url LIKE ?",
                (KEY_PRO, f"%t{o_ids[0]}/%"))
    _it = [x for x in (r5d.get("items") or []) if x.get("id") == o_ids[0]]
    check("T5.14 items 回传交付行 id (等于 delivered_log.id, 不是 lead id)",
          bool(_it) and _it[0].get("delivered_id") == _dl_id and _dl_id != o_ids[0],
          f"items={_it} dl_id={_dl_id} lead_id={o_ids[0]}")
    _it_irr = [x for x in (r5c.get("items") or []) if x.get("id") == o_ids[0]]
    check("T5.15 irrelevant → delivered_id 为 None (无交付行)",
          bool(_it_irr) and _it_irr[0].get("delivered_id") is None
          and _it_irr[0].get("id") == o_ids[0],
          f"items={_it_irr}")

    # ── 2026-09-12 (owner 定调 A→B→C): 交付物正文的三条防线 ──
    #   B: 交付时写快照 (交付台账自带副本, 不依赖临时表)
    #   A: 详情取正文多源回退 (快照 → lead_pool → post_store → comment_store)
    #   C: 已交付帖子豁免语料滚存清理
    print("== T5b 交付物正文: 快照 / 多源回退 / 清理豁免 ==")
    _snap = q1("SELECT COALESCE(body,'') FROM delivered_log WHERE api_key=? AND url LIKE ?",
               (KEY_PRO, f"%t{o_ids[0]}/%"))
    check("T5b.1 交付时写正文快照 (交付台账自带副本, 不依赖临时表)",
          _snap == f"body {o_ids[0]}", f"snapshot={_snap!r}")
    check("T5b.2 交付时写 post_id (供 post_store 回退 + 清理豁免)",
          q1("SELECT COALESCE(post_id,'') FROM delivered_log WHERE api_key=? AND url LIKE ?",
             (KEY_PRO, f"%t{o_ids[0]}/%")) == f"t{o_ids[0]}")

    from vibedollar_v2.pipeline import metrics as M
    from vibedollar_v2.pipeline import post_store as PS
    fb = seed(SUB_PRO, 1, score=200, status="sent", claimed_by="agent",
              sent_at=NOW, fca=1, body="LEAD POOL BODY")
    submit([{"id": fb[0], "verdict": "relevant", "score": 80, "reason": "fb"}])
    fb_dl = q1("SELECT id FROM delivered_log WHERE api_key=? AND url LIKE ?",
               (KEY_PRO, f"%t{fb[0]}/%"))
    _fburl = f"https://reddit.com/r/test/comments/t{fb[0]}/x/"
    # 造"老行": 快照空 + lead_pool 副本已被清理 → 只剩语料可退
    conn.execute("UPDATE delivered_log SET body='' WHERE id=?", (fb_dl,))
    conn.execute("DELETE FROM lead_pool WHERE id=?", (fb[0],))
    conn.execute(
        "INSERT INTO post_store (post_id, sub, title, body, author, score, "
        "comments_count, created_utc, fetched_at, url) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (f"t{fb[0]}", "testsub", "t", "POST STORE BODY", "a", 1, 0,
         int(time.time()), NOW, _fburl))
    conn.commit()
    det = M.get_delivered_detail(KEY_PRO, int(fb_dl))
    check("T5b.3 快照空 + lead_pool 无 → 回退 post_store (按 post id, 不按 url)",
          bool(det) and det.get("body") == "POST STORE BODY"
          and det.get("body_src") == "post_store",
          f"src={(det or {}).get('body_src')} body={str((det or {}).get('body'))[:24]!r}")

    conn.execute("DELETE FROM post_store WHERE post_id=?", (f"t{fb[0]}",))
    conn.execute(
        "INSERT INTO comment_store (comment_id, post_id, sub, author, body, url, "
        "score, fetched_at) VALUES (?,?,?,?,?,?,?,?)",
        (f"t{fb[0]}c", f"t{fb[0]}", "testsub", "a", "COMMENT BODY", _fburl,
         1, NOW))
    conn.commit()
    det2 = M.get_delivered_detail(KEY_PRO, int(fb_dl))
    check("T5b.4 再退 comment_store (严格 post_id + url 匹配)",
          bool(det2) and det2.get("body") == "COMMENT BODY"
          and det2.get("body_src") == "comment_store",
          f"src={(det2 or {}).get('body_src')} body={str((det2 or {}).get('body'))[:24]!r}")

    old_ts = int(time.time()) - 100 * 86400
    conn.execute("INSERT OR REPLACE INTO sub_reserve (sub, tier, updated_at) "
                 "VALUES (?,?,?)", ("keep_sub", "deep", NOW))
    for _pid, _label in ((f"t{fb[0]}", "已交付"), ("t9000zzz", "未交付")):
        conn.execute(
            "INSERT INTO post_store (post_id, sub, title, body, author, score, "
            "comments_count, created_utc, fetched_at, url) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_pid, "keep_sub", _label, f"{_label} BODY", "a", 1, 0, old_ts, NOW,
             f"https://reddit.com/r/test/comments/{_pid}/x/"))
    conn.commit()
    _n_pruned = PS.cleanup_expired()
    check("T5b.5 已交付帖子豁免滚存清理 (deep 档 >90 天仍保留)",
          q1("SELECT count(1) FROM post_store WHERE post_id=?", (f"t{fb[0]}",)) == 1,
          f"pruned={_n_pruned}")
    check("T5b.6 同 sub 未交付的老帖照常清理 (豁免不是全表停摆)",
          q1("SELECT count(1) FROM post_store WHERE post_id=?", ("t9000zzz",)) == 0,
          f"pruned={_n_pruned}")
    conn.execute("DELETE FROM sub_reserve WHERE sub=?", ("keep_sub",))
    conn.commit()

    print("== T6 web 未判不过期 / agent 未判 7 天过期 ==")
    keep = seed(SUB_PRO, 1, score=1, status="sent", claimed_by="web",
                sent_at=OLD, fca=1)
    gone = seed(SUB_PRO, 1, score=1, status="sent", claimed_by="agent",
                sent_at=OLD, fca=1)
    WO.consume_feedback()
    check("T6.1 web 未判 → 仍 sent (不过期)",
          q1("SELECT status FROM lead_pool WHERE id=?", (keep[0],)) == "sent",
          str(q1("SELECT status FROM lead_pool WHERE id=?", (keep[0],))))
    check("T6.2 agent 未判 → expired (7 天)",
          q1("SELECT status FROM lead_pool WHERE id=?", (gone[0],)) == "expired",
          str(q1("SELECT status FROM lead_pool WHERE id=?", (gone[0],))))

    print("== T7 恢复 rejected 也要补归属 (闸门不外逃) ==")
    legacy = seed(SUB_PRO, 1, score=1, status="rejected", claimed_by="")
    web_rej = seed(SUB_PRO, 1, score=1, status="rejected", claimed_by="web")

    def recover(ids):
        S._RATE_HIST.clear()
        return S.vibe_recover_lead(lead_ids=ids, headers=HDR_PRO)

    r7 = recover([legacy[0], web_rej[0]])
    check("T7.1 两条均已恢复", len(r7.get("recovered") or []) == 2, str(r7)[:160])
    check("T7.2 空归属 → 补 'agent' (进闸门)",
          q1("SELECT claimed_by FROM lead_pool WHERE id=?", (legacy[0],)) == "agent")
    check("T7.3 web 归属保持 'web' (人工待判语义)",
          q1("SELECT claimed_by FROM lead_pool WHERE id=?", (web_rej[0],)) == "web")
    check("T7.4 状态回到 sent",
          q1("SELECT status FROM lead_pool WHERE id=?", (legacy[0],)) == "sent")

    print("== T8 C5 正文领取时附着 (new 不存正文 → 领取时从池取) ==")
    with_body = seed(SUB_PRO, 1, score=500, body="")
    pid = "t%d" % with_body[0]
    conn.execute(
        "INSERT INTO post_store (post_id, sub, title, body, author, score, "
        "comments_count, created_utc, fetched_at, url) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (pid, "testsub", "post title", "POST BODY FROM STORE", "u1", 10, 3,
         int(time.time()), NOW,
         "https://reddit.com/r/test/comments/%s/x/" % pid))
    conn.commit()
    r8 = leads(SUB_PRO, 1, "agent")
    d8 = r8.get("data") or {}
    p8 = (d8.get("posts") or [{}])[0]
    check("T8.1 领取时附着了池中正文",
          p8.get("body") == "POST BODY FROM STORE", str(p8.get("body"))[:40])
    check("T8.2 正文写回 lead_pool (sent 行可判定)",
          q1("SELECT body FROM lead_pool WHERE id=?", (with_body[0],)) == "POST BODY FROM STORE")
    check("T8.3 首领计费照常 (本次计费 1 条)",
          (d8.get("billing") or {}).get("billable_items") == 1, str(d8.get("billing"))[:120])

    print("== T9 C5 池中已无正文 → 不交付/不计费/删行清出池 ==")
    bodyless = seed(SUB_PRO, 1, score=490, body="")   # 池里没有对应帖子
    u9 = used(KEY_PRO)
    r9 = leads(SUB_PRO, 1, "agent")
    d9 = r9.get("data") or {}
    check("T9.1 不作为候选交付", not (d9.get("posts") or []),
          str(d9.get("posts"))[:80])
    check("T9.2 上报 skipped_no_body=1", d9.get("skipped_no_body") == 1,
          str(d9.get("skipped_no_body")))
    check("T9.3 该行被删出池 (owner 定调: 删行而非 closed — 留位会永久作废该 URL)",
          q1("SELECT count(1) FROM lead_pool WHERE id=?", (bodyless[0],)) == 0,
          f"rows={q1('SELECT count(1) FROM lead_pool WHERE id=?', (bodyless[0],))}")
    check("T9.4 不计费 (usage 不变)", used(KEY_PRO) == u9, f"used={used(KEY_PRO)}")

    print("== T10 C5 每日治理: 单订阅上限 + new 超 30 天 ==")
    _cap_save, _run_save, _stale_save = (WO.SUB_CAND_CAP, WO.CAND_CAP_PER_RUN,
                                         WO.STALE_NEW_PER_RUN)
    WO.SUB_CAND_CAP = 5
    WO.CAND_CAP_PER_RUN = 100
    WO.STALE_NEW_PER_RUN = 100
    try:
        seed(SUB_FREE, 10, score=7)                       # 加上 T4 剩的 2 条 → 超 5
        old30 = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() - 31 * 86400))
        seed(SUB_FREE, 1, score=7, created=old30)         # 31 天前未领
        n_before = q1("SELECT count(1) FROM lead_pool WHERE sub_id=?", (SUB_FREE,))
        r10 = WO.consume_feedback()
        n_after = q1("SELECT count(1) FROM lead_pool WHERE sub_id=?", (SUB_FREE,))
        check("T10.1 超龄 new 被清理 (stale_new>=1)", r10.get("stale_new", 0) >= 1,
              str(r10.get("stale_new")))
        check("T10.2 超上限被裁尾 (capped>=5)", r10.get("capped", 0) >= 5,
              str(r10.get("capped")))
        check("T10.3 行数确实下降", n_after < n_before, f"{n_before} -> {n_after}")
        check("T10.4 保留数不超过上限",
              q1("SELECT count(1) FROM lead_pool WHERE sub_id=? AND status='new'",
                 (SUB_FREE,)) <= 5,
              str(q1("SELECT count(1) FROM lead_pool WHERE sub_id=? AND status='new'",
                     (SUB_FREE,))))
        check("T10.5 sent 行未被治理触碰",
              q1("SELECT count(1) FROM lead_pool WHERE sub_id=? AND status='sent'",
                 (SUB_PRO,)) >= 1)
    finally:
        WO.SUB_CAND_CAP, WO.CAND_CAP_PER_RUN, WO.STALE_NEW_PER_RUN = (
            _cap_save, _run_save, _stale_save)

    print("== T11 url 索引换 hash 后的关联回归 (delivered_log.url_hash) ==")
    # 已交付的那条 (T5.9 判 relevant) 应能从 delivered_log 关联回 lead_pool 取正文
    _dl = conn.execute(
        "SELECT id, url, COALESCE(url_hash,'') FROM delivered_log "
        "WHERE api_key=? AND url LIKE ?", (KEY_PRO, f"%t{o_ids[0]}/%")).fetchone()
    check("T11.1 delivered_log 已写 url_hash",
          bool(_dl) and _dl[2] == hashlib.md5((_dl[1] or "").encode()).hexdigest(),
          str(_dl))
    from vibedollar_v2.pipeline import metrics as M
    det = M.get_delivered_detail(KEY_PRO, int(_dl[0])) if _dl else None
    check("T11.2 详情关联拿得到正文 (走 sub_id+url_hash 索引)",
          bool(det) and det.get("body", "").strip() != "",
          str((det or {}).get("body"))[:40])
    # 计划断言: 必须**选取一个 lead_pool 列**, 否则优化器会把 LEFT JOIN 整个剪掉
    # (第一版写 SELECT dl.id → 计划里根本没有 lead_pool 节点, 断言等于没测)。
    # 测试库只有几十行, 优化器默认选 Seq Scan → 关掉 seqscan 强制走索引, 证明
    # 索引**能**服务该关联 (生产 10 万行实测走索引)。
    conn.commit()   # 释放读事务, 免 SET 与后续 DDL 互相阻塞
    _plan = ""
    try:
        conn.execute("SET enable_seqscan=off")
        _exp = conn.execute(
            "EXPLAIN SELECT dl.id, lp.kw FROM delivered_log dl LEFT JOIN lead_pool lp "
            "ON lp.sub_id = dl.sub_id AND lp.url_hash = dl.url_hash "
            "AND lp.api_key = dl.api_key WHERE dl.api_key=? AND dl.id=?",
            (KEY_PRO, 1)).fetchall()
        _plan = " ".join(str(r[0]) for r in _exp)
    finally:
        try:
            conn.execute("SET enable_seqscan=on")
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
    check("T11.3 关联可用 (sub_id,url_hash) 索引 (禁 seqscan 强制验证)",
          "uq_lead_pool_sub_urlhash" in _plan, _plan[:220])

    print("== T12 C5 跳过与迁移不变式 ==")
    # C-1 (owner 2026-09-11): 取不到正文 → **删行**; 再领一次不会被这条永久挡住
    bl = seed(SUB_PRO, 1, score=99999, body="")
    S._RATE_HIST.clear()
    leads(SUB_PRO, 1, "agent")
    check("T12.1 无正文候选被删 (不是 closed 占位)",
          q1("SELECT count(1) FROM lead_pool WHERE id=?", (bl[0],)) == 0)
    # closed 行的不变式: 启动回填不得给它补 first_claimed_at
    # (C-1 之后 closed 只可能来自"已被另一端计费过"的防御分支或存量老行)
    cl = seed(SUB_PRO, 1, score=1, status="closed", claimed_by="agent", fca=0)
    conn.commit()                        # 释放本连接锁, 否则迁移 DDL 会等它
    S._INIT_DONE = False                 # 模拟服务重启 → 迁移重跑 (幂等)
    S._init_db().close()
    check("T12.2 迁移重跑后 closed 行未被标首领 (status 排除 closed)",
          not (q1("SELECT first_claimed_at FROM lead_pool WHERE id=?",
                  (cl[0],)) or ""),
          str(q1("SELECT first_claimed_at FROM lead_pool WHERE id=?", (cl[0],))))
    check("T12.3 迁移重跑后索引仍是唯一索引 (无 WHERE 部分索引)",
          "WHERE" not in str(q1(
              "SELECT indexdef FROM pg_indexes "
              "WHERE indexname='uq_lead_pool_sub_urlhash'") or "WHERE"),
          str(q1("SELECT indexdef FROM pg_indexes "
                 "WHERE indexname='uq_lead_pool_sub_urlhash'"))[:120])
    _r12 = submit([{"id": cl[0], "verdict": "relevant", "score": 90, "reason": "x"}],
                  override=True)
    check("T12.4 closed 行给出明确提示 (不是'尚未领取')",
          bool(_r12.get("errors")) and "已清理" in str(_r12["errors"][0]["err"]),
          str(_r12.get("errors"))[:120])

    print("== T13 C-3 收尾: 闸门只约束 agent, web 端对称解锁 ==")
    # 造满闸门: 50 条 agent 未评 (PENDING_LOCK=50)
    seed(SUB_PRO, 50, score=1, status="sent", claimed_by="agent", sent_at=NOW, fca=1)
    fresh = seed(SUB_PRO, 3, score=900)          # 新高分货 — 若闸门误挡 web 会拿不到
    r13a = leads(SUB_PRO, 3, "agent")
    d13a = r13a.get("data") or {}
    check("T13.1 agent 仍被闸门挡住 (拿不到新货)",
          not (d13a.get("posts") or []), f"posts={len(d13a.get('posts') or [])}")
    check("T13.2 闸门文案说清原因 (不再是'暂无可领取')",
          "未评分" in str(d13a.get("message") or ""),
          str(d13a.get("message"))[:100])
    check("T13.3 agent 闸门满时 source_status=locked",
          d13a.get("source_status") == "locked", str(d13a.get("source_status")))
    u13 = used(KEY_PRO)
    # 前置: 先清掉更早测试遗留的 web 待判 (T3 造过 60 条) —— 否则 web 端按设计
    # 「有未判就回吐」而不是放新货, 测的就不是 C-3 这件事了 (第一次写就踩了)
    conn.execute("UPDATE lead_pool SET status='rejected' WHERE sub_id=? AND api_key=? "
                 "AND status='sent' AND claimed_by='web'", (SUB_PRO, KEY_PRO))
    conn.commit()
    r13b = leads(SUB_PRO, 3, "web")
    d13b = r13b.get("data") or {}
    got13 = {p["id"] for p in (d13b.get("posts") or [])}
    check("T13.4 web 端不受 agent 闸门约束 (能领到新货)", got13 == set(fresh),
          f"got={sorted(got13)} status={d13b.get('source_status')}")
    check("T13.5 web 领取照常计费 (首领)", used(KEY_PRO) == u13 + 3,
          f"used={used(KEY_PRO)}")

    print("== T14 peek: 只读找回「共享待评分队列」(2026-09-12 app 待评分不显示修复) ==")
    # 背景: app 的待评分清单原先只来自本标签页草稿 (sessionStorage) + 点「领取一批」
    # (计费动作) 才可能拿到 pending, 而那条路只回吐 claimed_by='web' 的行 → agent
    # 领的条目人永远看不到 (线上 129 条 sent 全是 agent 领的, 徽标"待评分 1"列表空)。
    # peek 是纯只读通道: 不领取 / 不计费 / 不改归属 / 不动 last_active_at。
    # 清场: 把之前测试遗留的 sent 全部落定, 只留 T14 造的条目
    conn.execute("UPDATE lead_pool SET status='rejected' WHERE sub_id=? AND api_key=? "
                 "AND status='sent'", (SUB_PRO, KEY_PRO))
    conn.commit()
    p_agent = seed(SUB_PRO, 2, score=1, status="sent", claimed_by="agent",
                   sent_at=NOW, fca=1, body="agent claimed body")
    p_web = seed(SUB_PRO, 1, score=1, status="sent", claimed_by="web",
                 sent_at=NOW, fca=1, body="web claimed body")
    u_before = used(KEY_PRO)
    conn.execute("UPDATE api_keys SET last_active_at='2000-01-01 00:00:00' WHERE api_key=?",
                 (KEY_PRO,))
    conn.commit()
    S._RATE_HIST.clear()
    r14 = S.vibe_leads(subscription_id=SUB_PRO, limit=10, source="web", peek=True,
                       headers=HDR_PRO)
    d14 = r14.get("data") or {}
    pend14 = d14.get("pending") or []
    got14 = {p["id"] for p in pend14}
    check("T14.1 peek 一次看到**两端**领的待评分 (人能看到 agent 领的)",
          got14 == set(p_agent) | set(p_web),
          f"got={sorted(got14)} agent={sorted(p_agent)} web={sorted(p_web)}")
    check("T14.2 peek 标注归属 pending_by",
          (d14.get("pending_by") or {}) == {"agent": 2, "web": 1},
          str(d14.get("pending_by")))
    check("T14.3 peek 带正文与 sent_at (判定与过期倒计时都要)",
          all((p.get("body") or "").strip() for p in pend14)
          and all(p.get("sent_at") for p in pend14),
          f"bodies={[len(p.get('body') or '') for p in pend14]}")
    check("T14.4 peek 不领取新货 (posts 为空, source_status=pending)",
          not (d14.get("posts") or []) and d14.get("source_status") == "pending",
          f"posts={len(d14.get('posts') or [])} status={d14.get('source_status')}")
    check("T14.5 peek 不计费", used(KEY_PRO) == u_before,
          f"used={used(KEY_PRO)} before={u_before}")
    check("T14.6 peek 不改归属/不改状态",
          q1("SELECT COUNT(*) FROM lead_pool WHERE id=? AND status='sent' "
             "AND claimed_by='agent'", (p_agent[0],)) == 1
          and q1("SELECT COUNT(*) FROM lead_pool WHERE id=? AND status='sent' "
                 "AND claimed_by='web'", (p_web[0],)) == 1)
    check("T14.7 peek 不更新 last_active_at (看一眼 ≠ 领取)",
          q1("SELECT last_active_at FROM api_keys WHERE api_key=?", (KEY_PRO,))
          == "2000-01-01 00:00:00",
          str(q1("SELECT last_active_at FROM api_keys WHERE api_key=?", (KEY_PRO,))))

    # 最危险的失败模式: "看" 变成 "领" (无 pending 时顺手领一批新的 → 静默计费)
    conn.execute("UPDATE lead_pool SET status='rejected' WHERE sub_id=? AND api_key=? "
                 "AND status='sent'", (SUB_PRO, KEY_PRO))
    conn.commit()
    seed(SUB_PRO, 3, score=900)                 # 池里有 new 货 (足以被领取)
    n_new = q1("SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? AND status='new'",
               (SUB_PRO, KEY_PRO))
    u2 = used(KEY_PRO)
    r14b = S.vibe_leads(subscription_id=SUB_PRO, limit=10, source="web", peek=True,
                        headers=HDR_PRO)
    d14b = r14b.get("data") or {}
    check("T14.8 无 pending 时 peek 返回空 (不顺手领取)",
          not (d14b.get("pending") or []) and not (d14b.get("posts") or []),
          f"pending={len(d14b.get('pending') or [])} posts={len(d14b.get('posts') or [])}")
    check("T14.9 无 pending 时 peek 不动 new 行、不计费",
          q1("SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? AND status='new'",
             (SUB_PRO, KEY_PRO)) == n_new and used(KEY_PRO) == u2,
          f"new={n_new} used={u2}")

    # 闸门满 (55 条 agent 未评) 时 peek 仍可用 —— 它不领取, 不该被闸门挡
    seed(SUB_PRO, 55, score=1, status="sent", claimed_by="agent", sent_at=NOW, fca=1)
    r14c = S.vibe_leads(subscription_id=SUB_PRO, limit=100, source="agent", peek=True,
                        headers=HDR_PRO)
    d14c = r14c.get("data") or {}
    check("T14.10 闸门满时 peek 照常可用 (只读不被闸门挡)",
          len(d14c.get("pending") or []) >= 55,
          f"n={len(d14c.get('pending') or [])} status={d14c.get('source_status')}")

    # ── 2026-09-15: 结果标记并入评分调用 (scores[].outcome 可选字段) ──
    #   动机: 评分是强制的(不解锁下一批), 而结果标记原先要另打一次
    #   vibe_mark_leads, 属可选 → 实测真实客户 618 行交付只被标记过 5 条,
    #   outcome 常年为空 → 词级 valid/invalid/contacted 面板全零、
    #   词降权(F1)闭环不触发。这里让客户端在**已经要打的那次调用**里顺手标记。
    _dl2 = q1("SELECT id FROM delivered_log WHERE api_key=? AND url LIKE ?",
              (KEY_PRO, f"%t{o_ids[0]}/%"))
    check("T15.0 前置: 该候选存在交付行 (outcome 测试的靶子)", bool(_dl2),
          f"dl_id={_dl2} lead_id={o_ids[0]}")
    r15a = submit([{"id": o_ids[0], "verdict": "relevant", "score": 88,
                    "reason": "mark valid", "outcome": "valid"}], override=True)
    check("T15.1 outcome 随评分一并标记 (marked=1 且落库 valid)",
          r15a.get("marked") == 1
          and q1("SELECT outcome FROM delivered_log WHERE id=?", (_dl2,)) == "valid",
          f"marked={r15a.get('marked')} "
          f"db={q1('SELECT outcome FROM delivered_log WHERE id=?', (_dl2,))}")
    r15b = submit([{"id": o_ids[0], "verdict": "relevant", "score": 88,
                    "reason": "no outcome"}], override=True)
    check("T15.2 不传 outcome → marked=0 且原标记不变 (纯增量, 老客户端不受影响)",
          r15b.get("marked") == 0
          and q1("SELECT outcome FROM delivered_log WHERE id=?", (_dl2,)) == "valid",
          f"marked={r15b.get('marked')} "
          f"db={q1('SELECT outcome FROM delivered_log WHERE id=?', (_dl2,))}")
    r15c = submit([{"id": o_ids[0], "verdict": "relevant", "score": 88,
                    "reason": "bad outcome", "outcome": "hacked"}], override=True)
    check("T15.3 非法 outcome 被忽略: 不报错、不写库、不影响本次评分",
          not r15c.get("errors") and r15c.get("marked") == 0
          and r15c.get("passed") == 1
          and q1("SELECT outcome FROM delivered_log WHERE id=?", (_dl2,)) == "valid",
          f"errors={r15c.get('errors')} marked={r15c.get('marked')}")
    check("T15.4 unmarked_delivered 随响应回传 (客户端可见自己还有多少条没标记)",
          isinstance(r15c.get("unmarked_delivered"), int)
          and r15c["unmarked_delivered"] >= 0,
          f"unmarked={r15c.get('unmarked_delivered')}")
    # 标记后未被标记数应下降 (该账号已无空 outcome 行时为 0)
    _unm = q1("SELECT COUNT(*) FROM delivered_log WHERE api_key=? "
              "AND (outcome IS NULL OR outcome='')", (KEY_PRO,))
    check("T15.5 unmarked_delivered 与库中空 outcome 行数一致",
          r15c.get("unmarked_delivered") == _unm,
          f"resp={r15c.get('unmarked_delivered')} db={_unm}")

    conn.close()
    fails = [r for r in _RESULTS if not r[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, name, detail in fails:
        print(f"FAILED: {name} {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
