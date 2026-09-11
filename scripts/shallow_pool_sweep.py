#!/usr/bin/env python3
"""C3 · P1「浅池达标」取货 (2026-09-11) —— **默认 dry-run**。

目标 (docs/sub-catalog-capacity-pull-plan-20260911.md §3.3 P1 / §2.2 封顶口径):
  把每个 sub 的**库内帖数**补到封顶口径目标, 让"27.5k sub 库内可搜"从
  "每个 sub 最新 100 帖"(C2 的 P0 体检) 升级为"按体量分层的浅池"。

  目标帖数 = min(posts_90d, cap(subscribers))
    subscribers ≥ 100k  → cap 800     (大 sub 噪音大, 少拉)
    subscribers ≥  20k  → cap 1,500
    其余                → cap `--small-cap` (默认 3000; 计划口径是"5k–20k 不封顶",
                          这里用一个防御上限免单个 sub 吃掉整个预算)
  缺口 = max(0, 目标 - post_store 现有帖数); 请求 ≈ ceil(缺口 / 100) (页大小 100)

排序 (§3.6 取货优先级, 与 tick 的价值分层一致):
  hot  被订阅清单引用 / 近 7 天有交付   → 先拉 (用户在等结果)
  warm 近 30 天有候选入池
  tail 其余, 按 posts_90d 降序 (体量大的先拉到"可搜")

预算护栏 (2026-09-11 实测教训):
  · ArcticShift 可持续 ~1,000–2,000 请求/小时, 而 **tick 拉取 + C2 体量回填**
    已经吃掉大半 → 本脚本 `--apply` 时若检测到 C2 回填在跑, 直接拒绝,
    除非显式 `--allow-concurrent`;
  · `--max-requests` 硬预算上限; `--min-interval` 塑形速率 (按页计);
  · 撞 429 → **停批退出 (exit 3)**, 重跑自动续 (缺口就是游标)。

用法 (服务器, /opt/vibedollar):
    # 看计划 (默认 dry-run, 不写库/不发请求):
    python -m scripts.shallow_pool_sweep
    python -m scripts.shallow_pool_sweep --tier hot --json
    # 真跑 (C2 结束后):
    python -m scripts.shallow_pool_sweep --apply --max-requests 3000 --min-interval 3.0
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from vibedollar_v2.pipeline.db import db_conn

DEFAULT_SMALL_CAP = 3000
PAGE = 100
HOT_SUB_CAP = 120        # 单 sub 单次运行的请求上限 (防大 sub 独占)


def _c2_running() -> bool:
    try:
        r = subprocess.run(["pgrep", "-f", "scripts.backfill_sub_catalog"],
                           capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except Exception:  # noqa: BLE001 — 检测失败不阻塞 (当作没在跑)
        return False


def _target(subscribers: int, posts_90d: int, small_cap: int) -> int:
    """封顶口径目标帖数 (§2.2)。"""
    p90 = max(0, int(posts_90d or 0))
    if p90 <= 0:
        return 0
    s = int(subscribers or 0)
    cap = 800 if s >= 100_000 else (1_500 if s >= 20_000 else small_cap)
    return min(p90, cap)


def plan(conn, *, small_cap: int = DEFAULT_SMALL_CAP, tier: str = "all",
         limit: int = 0) -> list[dict]:
    """算出"每个 sub 还差多少帖"的取货计划 (只读)。"""
    # post_store.sub 是归一化写法 (小写), sub_catalog.display_name 是原始名 →
    # 一律按 lower 比对 (列名也不同: `display_name`, 不是 `sub` —— 2026-09-11 实测)
    have = {str(r[0]).lower(): int(r[1]) for r in conn.execute(
        "SELECT sub, COUNT(1) FROM post_store GROUP BY sub").fetchall()}
    hot: set[str] = set()
    warm: set[str] = set()
    try:
        hot |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(sub) FROM product_sub_list").fetchall()}
    except Exception:  # noqa: BLE001
        pass
    try:
        d7 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
        hot |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(subreddit) FROM lead_pool "
            "WHERE status='delivered' AND delivered_at >= ?", (d7,)).fetchall()}
    except Exception:  # noqa: BLE001
        pass
    d30 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
    try:
        warm |= {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(subreddit) FROM lead_pool "
            "WHERE created_at >= ?", (d30,)).fetchall()}
    except Exception:  # noqa: BLE001
        pass
    rows = conn.execute(
        "SELECT display_name, COALESCE(subscribers,0), COALESCE(posts_90d,-1) "
        "FROM sub_catalog WHERE COALESCE(display_name,'') <> ''").fetchall()
    out = []
    for sub, subs_n, p90 in rows:
        key = str(sub or "").lower()
        tgt = _target(subs_n, p90, small_cap)
        if tgt <= 0:
            continue
        cur = have.get(key, 0)
        if cur >= tgt:
            continue
        t = 2 if key in hot else (1 if key in warm else 0)
        if tier == "hot" and t < 2:
            continue
        if tier == "warm" and t < 1:
            continue
        deficit = tgt - cur
        out.append({"sub": sub, "tier": t, "subscribers": int(subs_n or 0),
                    "posts_90d": int(p90), "target": tgt, "have": cur,
                    "deficit": deficit,
                    "requests": min(HOT_SUB_CAP, (deficit + PAGE - 1) // PAGE)})
    out.sort(key=lambda x: (-x["tier"], -x["posts_90d"], x["sub"]))
    return out[:limit] if limit else out


def main() -> int:
    ap = argparse.ArgumentParser(description="C3 P1 浅池达标 (默认 dry-run)")
    ap.add_argument("--apply", action="store_true", help="真跑 (不加=只出计划)")
    ap.add_argument("--tier", default="all", choices=["all", "hot", "warm"])
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个 sub (计划里)")
    ap.add_argument("--max-requests", type=int, default=3000, help="本次运行请求上限")
    ap.add_argument("--max-req-per-sub", type=int, default=HOT_SUB_CAP)
    ap.add_argument("--min-interval", type=float, default=3.0,
                    help="按页塑形速率 (秒/请求, 默认 3.0 ≈ 1200 请求/小时)")
    ap.add_argument("--small-cap", type=int, default=DEFAULT_SMALL_CAP)
    ap.add_argument("--allow-concurrent", action="store_true",
                    help="C2 回填在跑时也强跑 (会抢限流预算, 不建议)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    conn = db_conn()
    try:
        db = conn.execute("SELECT current_database()").fetchone()[0]
        if "vibedollar" not in str(db):
            print(f"REFUSE: 目标库 {db!r} 不是 vibedollar 库", file=sys.stderr)
            return 2
        pl = plan(conn, small_cap=a.small_cap, tier=a.tier, limit=a.limit)
    finally:
        conn.close()

    tot_req = sum(p["requests"] for p in pl)
    by_tier = {2: 0, 1: 0, 0: 0}
    for p in pl:
        by_tier[p["tier"]] += 1
    summary = {"subs": len(pl), "requests": tot_req,
               "hot": by_tier[2], "warm": by_tier[1], "tail": by_tier[0],
               "eta_hours_at_1200rph": round(tot_req / 1200.0, 1),
               "apply": a.apply, "c2_running": _c2_running()}
    if a.json:
        print(json.dumps({"summary": summary, "top": pl[:25]},
                         ensure_ascii=False, indent=2))
    else:
        print(f"[P1] 待补 sub={len(pl)} 请求≈{tot_req} "
              f"(hot={by_tier[2]} warm={by_tier[1]} tail={by_tier[0]}) "
              f"≈{summary['eta_hours_at_1200rph']}h @1200 请求/小时")
        for p in pl[:15]:
            print(f"   t{p['tier']} {p['sub'][:28]:<28} subs={p['subscribers']:>7} "
                  f"90d={p['posts_90d']:>6} 目标={p['target']:>5} 现有={p['have']:>5} "
                  f"缺={p['deficit']:>5} 请求≈{p['requests']}")
        if not a.apply:
            print("   (dry-run: 不发请求/不写库; 确认后加 --apply)")

    if not a.apply:
        return 0
    if summary["c2_running"] and not a.allow_concurrent:
        print("REFUSE: C2 体量回填在跑 (它在用同一份额度) —— 等它结束, "
              "或加 --allow-concurrent 强制 (不建议)", file=sys.stderr)
        return 3

    # ── 执行 ──
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as ASP
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    used = 0
    done = 0
    for p in pl:
        if used >= a.max_requests:
            break
        budget = min(a.max_req_per_sub, p["requests"], a.max_requests - used)
        if budget <= 0:
            continue
        t0 = time.time()
        try:
            r = prov.fetch_subreddit_posts_roll(p["sub"], days=90,
                                                cap=min(p["deficit"],
                                                        budget * PAGE))
        except Exception as e:  # noqa: BLE001
            print(f"   ✗ {p['sub']}: {str(e)[:70]}")
            if getattr(ASP, "_RATE_LIMITED", 0):
                print("[P1] 撞 429 → 停批 (重跑自动续)")
                return 3
            continue
        if getattr(ASP, "_RATE_LIMITED", 0):
            print("[P1] 撞 429 → 停批 (重跑自动续)")
            return 3
        n_new = post_store.upsert_posts(r.get("posts") or [])
        pages = max(1, (len(r.get("raw") or []) + PAGE - 1) // PAGE)
        used += pages
        done += 1
        print(f"   ✓ {p['sub'][:28]:<28} 拉 {len(r.get('posts') or [])} 入库 {n_new} "
              f"页≈{pages} 累计请求≈{used}")
        wait = pages * a.min_interval - (time.time() - t0)
        if wait > 0:
            time.sleep(wait)
    print(f"[P1] 完成 sub={done} 请求≈{used} (上限 {a.max_requests}); "
          f"重跑可继续 (缺口即游标)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
