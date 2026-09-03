#!/usr/bin/env python3
"""判真独立服务 lead_judge_sync — 营销侧唯一 MCP 领取/回传入口 (2026-09-02)。

设计 (docs/marketing/judge-sync-service-design-20260902.md — 审计 2.2 定调):
  判真 = 独立服务: 从 vibedollar 领取 → 评分 → 保存为营销管线正式数据层
  pipeline_leads 表 → 营销系统 (A1/A3) 消费本地管线表 — 不再每模块各自
  直接 MCP。

流程 (每订阅):
  ① vibe_leads 领取 (posts — 服务端已评相关候选 — 判真单点化 2026-09-01;
     pending — 上次领取未评分 — 先回传闭合防批次闸)
  ② 落库: 帖全文 + 服务端判定字段 (verdict/reason/intent/kw) 存 pipeline_leads
     (status=new — 幂等 — (sub_id, post_id) 查重 — 同帖不同订阅分属独立行)
  ③ 回传: 领取帖全量 submit_score (verdict=relevant — 状态闭合 — 防 sent
     堆积/批次闸锁定 — 同 A1 存活回传机制)
  ④ 复核采样 (2.2 缺口): 当日新帖抽 N 条落 audits/ 标注文件 (待人工补
     TRUE=relevant|irrelevant — 数据源 pipeline_leads — 不干扰生产领取)
  ⑤ 记录 metrics judge_sync_daily — mkt_check 消费 (领取>0 评分=0 → 告警)

用法 (VPS cron — 稳定前每日 — C1 06:00 后):
  python scripts/lead_judge_sync.py [--dry-run] [--sub N] [--limit 20] [--sample 3]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
# VPS 防遮蔽 (2026-08-31): scripts/inspect.py 遮蔽标准库 — 脚本目录后置
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# 营销账号 key — 与既有脚本同模式
MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
COMP_KEY = "vibedollar_comp_01_" + "m" * 24

AUDIT_DIR = os.path.join(os.path.dirname(_here), "data", "marketing", "audits")
if os.path.isdir("/opt/vibedollar"):
    AUDIT_DIR = "/opt/vibedollar/marketing/audits"


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _post_id_of(p: dict) -> str:
    """真实 Reddit id — 优先 url /comments/{id} — 无则空 (宁缺勿猜)。"""
    import re as _re
    u = str(p.get("url") or p.get("permalink") or "")
    m = _re.search(r"/comments/([a-z0-9]+)", u)
    return m.group(1) if m else str(p.get("post_id") or "")


def _intent_of(v) -> str:
    """intent 归一化 (P3 卫生 2026-09-03): 服务端返回 intent 可能是 dict
    ({'level': 'strong'} — 实证) — 原 str(dict)[:20] 落库成 dict-repr 截断
    → A1/A3 按 'strong' 等值判断失效。归一: dict→level/intent; 字符串
    strong/medium/weak 原样; 其他截断兜底。"""
    if isinstance(v, dict):
        return str(v.get("level") or v.get("intent") or "")[:20]
    s = str(v or "").strip()
    return s[:20]


def _track_of(key: str) -> str:
    if "comp_" in key:
        return "comp"
    if "mkt_09" in key or "mkt_10" in key:
        return "hot"
    return "cold"


def sync_sub(mc, key: str, sub_id: int, product: str,
             limit: int = 20, dry_run: bool = False) -> dict:
    """单订阅: 领取 → 落库 pipeline_leads → 闭合。返回统计。"""
    import marketing_db
    try:
        r = mc.claim_leads(sub_id, limit=limit, key=key, include_pending=True)
    except Exception as e:  # noqa: BLE001
        return {"sub_id": sub_id, "ok": False, "err": str(e)[:80]}
    posts = (r.get("posts") if isinstance(r, dict) else None) or []
    pending = (r.get("pending") if isinstance(r, dict) else []) or []
    leads = posts + pending
    if not leads:
        return {"sub_id": sub_id, "ok": True, "claimed": 0, "note": "候选 0"}
    if dry_run:
        return {"sub_id": sub_id, "ok": True, "claimed": len(leads),
                "dry": True, "note": "不落库不回传"}

    track = _track_of(key)
    mk = marketing_db.connect()
    try:
        stored = 0
        for p in leads:
            pid = _post_id_of(p)
            if not pid:
                continue  # 无真实 Reddit id — 不落库
            dup = mk.execute(
                "SELECT 1 FROM pipeline_leads WHERE sub_id=? AND post_id=?",
                (sub_id, pid)).fetchone()
            if dup:
                continue  # 幂等
            mk.execute(
                "INSERT INTO pipeline_leads (sub_id, api_key, track, product, "
                "post_id, url, title, author, subreddit, body, score, reason, "
                "intent, kw, verdict, judge_source, status, claimed_at, "
                "consumer, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'new','','',?,?)",
                (sub_id, key[:60], track, product[:300], pid,
                 str(p.get("url") or "")[:500],
                 str(p.get("title") or "")[:300],
                 str(p.get("author") or "")[:120],
                 str(p.get("subreddit") or "")[:120],
                 str(p.get("body") or "")[:4000],
                 int(p.get("score") or 0),
                 str(p.get("reason") or "")[:400],
                 _intent_of(p.get("intent")),
                 str(p.get("kw") or "")[:200],
                 "relevant",  # 服务端已判 (判真单点化)
                 "server", _now(), _now()))
            stored += 1
        mk.commit()
    finally:
        mk.close()

    # 闭合回传 (全量 relevant — 服务端已判候选确认 — 防 sent 堆积)
    closed = 0
    scores = [{"id": p.get("id") or p.get("post_id"),
               "verdict": "relevant", "score": 0,
               "reason": "judge_sync 领取闭合 (服务端已判)"}
              for p in leads if (p.get("id") or p.get("post_id"))]
    if scores:
        try:
            resp = mc.submit_score(scores, key=key)
            closed = len(scores)
        except Exception as e:  # noqa: BLE001
            return {"sub_id": sub_id, "ok": False,
                    "claimed": len(leads), "stored": stored,
                    "err": f"回传失败: {str(e)[:60]}"}
    return {"sub_id": sub_id, "ok": True, "claimed": len(leads),
            "stored": stored, "closed": closed}


def _sample_write(sub_id: int, product: str, n: int) -> str | None:
    """复核采样 (2.2): 从 pipeline_leads 抽 N 条 → audits/ 标注文件。
    人工补 TRUE=relevant|irrelevant 后 a1_judge_audit --score 统计误杀率。
    数据源 = 本地管线表 (不再现场 claim — 不干扰生产领取状态)。"""
    import marketing_db
    os.makedirs(AUDIT_DIR, exist_ok=True)
    mk = marketing_db.connect()
    try:
        # P3 (2026-09-02 rereview): 采样加当日窗口 — 原全史 top-N 高分帖
        # (FP 天然最低 — 假阳性率系统性低估 + 跨日重复标注) — 取今日落库
        # (created_at = lead_judge_sync 落库时间 — claimed_at 是 A1 领走空)
        rows = mk.execute(
            "SELECT post_id, subreddit, title, body, score FROM pipeline_leads "
            "WHERE sub_id=? AND verdict='relevant' AND created_at >= ? "
            "ORDER BY score DESC, id DESC LIMIT ?",
            (sub_id, time.strftime("%Y-%m-%d 00:00:00"), n)).fetchall()
    finally:
        mk.close()
    if not rows:
        return None
    fname = os.path.join(AUDIT_DIR, f"judge_{time.strftime('%Y%m%d')}_{sub_id}.md")
    lines = [f"# 判真复核标注表 (sub {sub_id} — {product[:30]} — "
             f"{time.strftime('%Y-%m-%d %H:%M')})",
             f"标注: 看 body 判帖主意图 — 找工具/求推荐/抱怨痛点 = relevant; "
             f"分享/故事/广告 = irrelevant。每行补 TRUE=relevant|irrelevant", ""]
    for r in rows:
        body = (r["body"] or "")[:200].replace("\n", " ")
        lines.append(f"- [post={r['post_id']}] r/{r['subreddit']} — \"{r['title']}\"")
        lines.append(f"  body: {body}")
        lines.append(f"  server=relevant (score {r['score']}) → TRUE=______")
        lines.append("")
    with open(fname, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return fname


def _prune_audits(retain_days: int = 45) -> int:
    """P3 卫生 (2026-09-03): audits/ 无清理策略 — 每日 27+ 文件累积 —
    删 >retain_days 的 judge_*.md (标注过期文件无保留价值)。返回删除数。"""
    import glob as _gl
    n = 0
    cutoff = time.time() - retain_days * 86400
    for f in _gl.glob(os.path.join(AUDIT_DIR, "judge_*.md")):
        try:
            if os.path.getmtime(f) < cutoff:
                os.remove(f)
                n += 1
        except Exception:  # noqa: BLE001
            pass
    if n:
        print(f"  audit 清理: 删 {n} 个过期标注文件 (> {retain_days} 天)")
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="判真独立服务 — 领取→落库→闭合→采样")
    ap.add_argument("--dry-run", action="store_true", help="只查看领取不落库")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id")
    ap.add_argument("--limit", type=int, default=20, help="每订阅领取上限")
    ap.add_argument("--sample", type=int, default=3,
                    help="每订阅复核采样 N 条 (0=不采样)")
    args = ap.parse_args()

    from case_sources.material.collector import MaterialCollector
    import marketing_db
    marketing_db.init_db()
    mc = MaterialCollector(api_keys=MKT_KEYS + [COMP_KEY])
    _prune_audits()  # P3 卫生: audits/ 过期标注清理 (45 天)

    all_results = []
    tot = {"claimed": 0, "stored": 0, "closed": 0, "err": 0}
    for key in MKT_KEYS + [COMP_KEY]:
        try:
            subs = mc.list_subscriptions(key)
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:18]}... 订阅列表失败: {str(e)[:60]}")
            continue
        for s in subs:
            if s.get("status") != "active":
                continue
            sub_id = s.get("id")
            if args.sub and sub_id != args.sub:
                continue
            product = s.get("product", "")
            r = sync_sub(mc, key, sub_id, product,
                         limit=args.limit, dry_run=args.dry_run)
            all_results.append(r)
            tot["claimed"] += r.get("claimed", 0)
            tot["stored"] += r.get("stored", 0)
            tot["closed"] += r.get("closed", 0)
            tot["err"] += 0 if r.get("ok") else 1
            flag = "✅" if r.get("ok") else "❌"
            note = (f"领 {r.get('claimed', 0)}"
                    + (f" 落 {r.get('stored', 0)}" if not args.dry_run else "")
                    + (f" 闭合 {r.get('closed', 0)}" if not args.dry_run else ""))
            print(f"  {flag} sub {sub_id} ({key[:14]}...) {product[:24]}: {note}"
                  + (f" — {r.get('err', '')}" if not r.get("ok") else ""))
            # 复核采样 (本地数据 — 不干扰生产)
            if not args.dry_run and args.sample > 0 and r.get("ok"):
                f = _sample_write(sub_id, product, args.sample)
                if f:
                    print(f"      📋 复核采样 → {f}")

    # 记录 metrics judge_sync_daily — mkt_check 消费
    if not args.dry_run:
        mk = marketing_db.connect()
        try:
            metric = {"claimed": tot["claimed"], "stored": tot["stored"],
                      "closed": tot["closed"], "err_subs": tot["err"],
                      "ts": _now()}
            mk.execute(
                "INSERT INTO metrics (date, key, value, created_at) "
                "VALUES (?,?,?,?) ON CONFLICT(date, key) "
                "DO UPDATE SET value=excluded.value",
                (time.strftime("%Y-%m-%d"), "judge_sync_daily",
                 json.dumps(metric, ensure_ascii=False), _now()))
            mk.commit()
        finally:
            mk.close()

    print(f"\n判真同步: 订阅 {len(all_results)} | 领取 {tot['claimed']} "
          f"| 落库 {tot['stored']} | 闭合 {tot['closed']} | 失败 {tot['err']}"
          + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
