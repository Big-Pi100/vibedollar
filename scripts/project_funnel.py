#!/usr/bin/env python3
"""逐环节漏斗 (只读, 纯确定性): 每个订阅在 sd/sub/词/库存新鲜度/判定 各环节的证据。
   用来定位"到底哪个环节有问题" —— 判分只是最后一环。"""
import os, sys, json, collections, datetime
sys.path.insert(0, "/opt/vibedollar")
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
from vibedollar_v2.pipeline.metrics import _conn
c = _conn()
SUBS = [int(x) for x in (sys.argv[1].split(",") if len(sys.argv) > 1 else
                         ["355", "400", "342", "352", "359", "343", "286", "289"])]
now = datetime.datetime.now()
for sid in SUBS:
    row = c.execute("SELECT COALESCE(s.product,''), COALESCE(s.sd_json,'{}'), COALESCE(a.tier,'?'), COALESCE(a.is_marketing,-1) FROM product_subs s LEFT JOIN api_keys a ON a.api_key=s.api_key WHERE s.id=?", (sid,)).fetchone()
    if not row:
        print("sub %s: 不存在" % sid); continue
    prod, sd, tier, mkt = row
    try:
        d = json.loads(sd or "{}")
    except Exception:
        d = {}
    print("=" * 78)
    print("sub %-4d [%s%s] %s" % (sid, tier, " · 营销机队" if mkt == 1 else "",           (prod or "")[:76].replace(chr(10), " ")))
    print("  [1] sd: demand_side=%d 字  demand_pain=%d 字  %s" % (
        len(d.get("demand_side") or ""), len(d.get("demand_pain") or ""),
        "OK" if (d.get("demand_side") and d.get("demand_pain")) else "** 缺 **"))
    lst = [r[0] for r in c.execute("SELECT sub FROM product_sub_list WHERE sub_id=?", (sid,)).fetchall()]
    kw = c.execute("SELECT kw, status, COALESCE(hit_count,0), COALESCE(n_pooled,0) "
                   "FROM product_keywords WHERE product_id=(SELECT product_id FROM product_subs WHERE id=?)",
                   (sid,)).fetchall()
    act = [x for x in kw if x[1] in ("active", "monitor")]
    zero = [x for x in act if (x[2] or 0) == 0]
    print("  [2] sub 清单: %d 个 | [3] 词: 全 %d / 在役 %d / 在役里 0 命中 %d (%.0f%%)" % (
        len(lst), len(kw), len(act), len(zero), 100.0*len(zero)/max(1, len(act))))
    st = collections.Counter()
    for r in c.execute("SELECT status, COUNT(*) FROM lead_pool WHERE sub_id=? GROUP BY 1", (sid,)).fetchall():
        st[r[0]] = r[1]
    j = (st.get("delivered", 0) + st.get("rejected", 0))
    print("  [4] 池: new=%-6d delivered=%-6d rejected=%-6d 交付率=%s" % (
        st.get("new", 0), st.get("delivered", 0), st.get("rejected", 0),
        ("%.0f%%" % (100.0*st.get("delivered", 0)/j)) if j else "-"))
    # [5] 待领库存新鲜度 + 是否还来自在役词/sub
    rows = c.execute("SELECT created_at, COALESCE(kw,''), COALESCE(subreddit,''), status FROM lead_pool "
                     "WHERE sub_id=? AND status='new'", (sid,)).fetchall()
    age = collections.Counter()
    stale_kw = stale_sub = 0
    active_kw = {str(x[0]).lower() for x in act}
    inlist = {str(s).lower() for s in lst}
    for ca, k2, sb, _s in rows:
        try:
            t = datetime.datetime.strptime(str(ca)[:19], "%Y-%m-%d %H:%M:%S")
            h = (now - t).total_seconds() / 3600.0
            age["<24h" if h < 24 else "1-3d" if h < 72 else "3-7d" if h < 168 else ">7d"] += 1
        except Exception:
            age["未知"] += 1
        if k2 and k2.lower() not in active_kw:
            stale_kw += 1
        if sb and sb.lower() not in inlist:
            stale_sub += 1
    print("  [5] 待领 %d 条的年龄: %s" % (len(rows), dict(age)))
    print("      其中来自**已不在役的词**: %d (%.0f%%) | 来自**已移出清单的 sub**: %d (%.0f%%)" % (
        stale_kw, 100.0*stale_kw/max(1, len(rows)), stale_sub, 100.0*stale_sub/max(1, len(rows))))
    print("  [6] 各 sub 产出 (前 4): %s" % ", ".join(
        "%s:%d/%d" % (r[0], r[1], r[2]) for r in c.execute(
            "SELECT subreddit, SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END), COUNT(*) "
            "FROM lead_pool WHERE sub_id=? AND status<>'new' GROUP BY 1 ORDER BY 2 DESC LIMIT 4",
            (sid,)).fetchall()))
    print("  [7] 各词产出 (前 4): %s" % ", ".join(
        "%s:%d/%d" % (r[0], r[1], r[2]) for r in c.execute(
            "SELECT kw, SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END), COUNT(*) "
            "FROM lead_pool WHERE sub_id=? AND status<>'new' GROUP BY 1 ORDER BY 2 DESC LIMIT 4",
            (sid,)).fetchall()))
    # [8] 清单外流失率 (2026-09-22 加): 词在**全语料**的命中 vs 在本订阅清单内的命中。
    #   为什么需要: 400 的七环节体检看着都"正常"(sd 有/词在役/池不空), 只有交付率低;
    #   实测它的 4 个在役词在全语料命中 288+842+…, 而清单内只有 12 条 —— **搜索面被
    #   清单饿死**, 这不是判分能看出来的。指标 = 1 - 清单内命中/全语料命中。
    try:
        from vibedollar_v2.pipeline import post_store as _PS
        inkw = [x[0] for x in act]
        tot = inl = 0
        leak_subs = collections.Counter()
        for _kw in inkw:
            try:
                allh = _PS.fts_match(_kw, limit=None)
            except Exception:
                continue
            if not allh:
                continue
            _in = {h.get("post_id") for h in _PS.fts_match(_kw, subs=lst, limit=None)}
            tot += len(allh)
            inl += len(_in)
            for h in allh:
                s2 = (h.get("sub") or "").lower()
                if s2 and s2 not in {x.lower() for x in lst}:
                    leak_subs[s2] += 1
        if tot:
            print("  [8] 清单外流失率: %.0f%% (在役词全语料命中 %d / 清单内 %d) — 清单外命中最多的 sub: %s"
                  % (100.0*(tot-inl)/tot, tot, inl, leak_subs.most_common(3)))
            print("      含义: 清单外命中越多, 说明候选面被清单卡住 —— 先扩清单, 再谈判分")
    except Exception as _e:  # noqa: BLE001 — 体检项失败不影响其它环节
        print("  [8] 清单外流失率: 计算失败 (%s)" % str(_e)[:60])
c.close()
