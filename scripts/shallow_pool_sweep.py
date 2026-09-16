#!/usr/bin/env python3
"""C3·P1 浅池达标 + C4·P2 深池 取货 (2026-09-11/12) —— **默认 dry-run**。

目标 (docs/sub-catalog-capacity-pull-plan-20260911.md §3.3):
  **P1 浅池达标**: 每个 sub 的库内帖数补到封顶口径目标 ——
      目标帖数 = min(posts_90d, cap(subscribers))
        subscribers ≥ 100k → cap 800 · ≥ 20k → 1,500 · 其余 → `--small-cap`(默认 3000)
  **P2 深池**: 清单引用 / 近 7 天交付命中的 **hot** sub 拉满 `--cap-hot`(默认 3000) 帖
      **+ 评论通道** (`--comments` / `--both`) —— §3.3 的 "30+30 请求/sub"。

排序 (§3.6 取货优先级, 与 tick 的价值分层一致):
  hot(清单引用 ∪ 近 7 天交付) > warm(近 30 天入池) > tail, 同层按 posts_90d 降序。

预算护栏 (2026-09-11 实测教训):
  · ArcticShift 可持续 ~1,800–2,000 请求/小时, 而 **tick 拉取 ~212/h + C2 体量回填 ~950/h**
    已占大半 → `--apply` 时若检测到 C2 回填在跑, 直接拒绝, 除非 `--allow-concurrent`;
  · `--max-requests` 硬预算; `--min-interval` 按页塑形; 撞 429 → 停批退出 (exit 3), 重跑自动续。

用法 (服务器, /opt/vibedollar; 未跑完时**缺口就是游标**, 反复调用即续跑):
    # 计划 (默认 dry-run):
    python -m scripts.shallow_pool_sweep                    # P1 全量
    python -m scripts.shallow_pool_sweep --tier hot --cap-hot 3000 --both --json   # P2
    # 执行:
    python -m scripts.shallow_pool_sweep --apply --max-requests 1500 --min-interval 2.5
    python -m scripts.shallow_pool_sweep --apply --tier hot --cap-hot 3000 --both \
        --max-requests 1500 --min-interval 2.5
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from vibedollar_v2.pipeline.db import db_conn

DEFAULT_SMALL_CAP = 3000
DEFAULT_HOT_CAP = 3000          # P2 深池目标 (帖) — §3.3
DEFAULT_COMMENT_CAP = 3000      # P2 评论通道目标
PAGE = 100
# 2026-09-13 (owner: "P2② 改成深度口径"): 深池评论通道按 **原始行** 取货 —
# 原实现 `cap = comment_deficit`(还差多少条) 会落在"已存最新 N 条"的重复窗内
# → upsert 新增 0 → 每轮重复、永不推进 (实测 bjj have=2953/c_def=47 →
# 只拉 47 原始行, 全是库内已有的)。改为按 **请求预算** 翻页, 且必须翻过已存前缀。
DEEP_COMMENT_PAGES = 40        # 深池每 sub 每轮原始行上限 (40 页 ≈ 4000 行)
SUB_REQ_CAP = 120               # 单 sub 单次运行请求上限 (防大 sub 独占预算)


def _c2_running() -> bool:
    try:
        r = subprocess.run(["pgrep", "-f", "scripts.backfill_sub_catalog"],
                           capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except Exception:  # noqa: BLE001 — 检测失败不阻塞 (当作没在跑)
        return False


def _target(subscribers: int, posts_90d: int, small_cap: int) -> int:
    """封顶口径目标帖数 (§2.2); posts_90d 未知 (=C2 未体检) → 0 (跳过)。"""
    p90 = max(0, int(posts_90d or 0))
    if p90 <= 0:
        return 0
    s = int(subscribers or 0)
    cap = 800 if s >= 100_000 else (1_500 if s >= 20_000 else small_cap)
    return min(p90, cap)


def plan(conn, *, small_cap: int = DEFAULT_SMALL_CAP, tier: str = "all",
         limit: int = 0, override_cap: int = 0,
         comment_cap: int = 0, days: int = 90) -> list[dict]:
    """算"每个 sub 还差多少"的取货计划 (只读)。

    override_cap > 0 → 忽略分档封顶, 一律按该值取目标 (P2 深池: `--cap-hot 3000`)。
    comment_cap > 0  → 追加评论通道缺口 (按 comment_store 现有条数)。
    """
    # 2026-09-16 (注释纠错): 原注释写"post_store.sub / comment_store.sub 都是归一化
    # 小写"—— **是错的**, 且误导过一次排查。事实: sub 入库取**上游回包**的
    # subreddit (norm_sub 只剥 r/ 前缀, 不小写), 线上 post_store 52.2% 行
    # sub <> lower(sub) (3,345,586/6,403,242), comment_store 67,166 行。
    # 这里**必须** lower() 归并: 同一个 sub 的两种写法是同一份货, 不归并会把
    # 已有语料当成"缺"→ 重复取货。sub_catalog.display_name 同样是原始名
    # (catalog 来源既有上游驼峰也有用户输入的小写)。
    have = {str(r[0]).lower(): int(r[1]) for r in conn.execute(
        "SELECT sub, COUNT(1) FROM post_store GROUP BY sub").fetchall()}
    have_c = {}
    if comment_cap > 0:
        try:
            have_c = {str(r[0]).lower(): int(r[1]) for r in conn.execute(
                "SELECT sub, COUNT(1) FROM comment_store GROUP BY sub").fetchall()}
        except Exception:  # noqa: BLE001 — 评论表缺失 → 评论通道视为全缺
            have_c = {}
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
    # 2026-09-13 深度口径: deep tier 的评论保留是 90 天 (无条数帽) → 值得深挖;
    # 非 deep (low/high) 的保留是"最新 comment_cap 条"→ 深挖出的更老评论会被
    # cleanup_comments 删掉 → 仍用条数口径 (与保留规则一致)。
    deep_subs: set[str] = set()
    try:
        deep_subs = {str(r[0]).lower() for r in conn.execute(
            "SELECT DISTINCT lower(sub) FROM sub_reserve WHERE tier='deep'").fetchall()}
    except Exception:  # noqa: BLE001
        pass
    oldest_utc: dict[str, int] = {}
    try:
        for r in conn.execute(
                "SELECT lower(sub) AS s, MIN(created_utc) FROM comment_store "
                "WHERE created_utc > 0 GROUP BY 1").fetchall():
            oldest_utc[str(r[0]).lower()] = int(r[1] or 0)
    except Exception:  # noqa: BLE001 — 老库无该列 → 视为全部未覆盖 (会重拉一次)
        oldest_utc = {}
    _now_ts = int(time.time())
    rows = conn.execute(
        "SELECT display_name, COALESCE(subscribers,0), COALESCE(posts_90d,-1) "
        "FROM sub_catalog WHERE COALESCE(display_name,'') <> ''").fetchall()
    out = []
    for sub, subs_n, p90 in rows:
        key = str(sub or "").lower()
        tgt = int(override_cap) if override_cap > 0 else _target(subs_n, p90, small_cap)
        if tgt <= 0:
            continue
        t = 2 if key in hot else (1 if key in warm else 0)
        if tier == "hot" and t < 2:
            continue
        if tier == "warm" and t < 1:
            continue
        cur = have.get(key, 0)
        p_def = max(0, tgt - cur)
        have_n = have_c.get(key, 0)
        c_def = 0        # 条数口径缺口 (非 deep 用; 也是报告口径)
        c_req = 0
        c_raw = 0        # **原始行** 取货上限 (0 = 不拉评论) — 见 DEEP_COMMENT_PAGES 注释
        c_mode = ""
        if comment_cap > 0:
            if key in deep_subs:
                # 深度口径 (2026-09-13 owner 定调): 覆盖到 now - days 才算够。
                # created_utc=0 (存量行/未落库) 一律视为"未覆盖" → 重拉一次建立深度。
                _cut = _now_ts - int(days) * 86400
                _old = int(oldest_utc.get(key) or 0)
                if have_n == 0 or _old == 0 or _old > _cut:
                    c_mode = "depth"
                    c_raw = DEEP_COMMENT_PAGES * PAGE
                    c_req = DEEP_COMMENT_PAGES
            else:
                # 非 deep (low/high): 保留规则 = 最新 comment_cap 条 → 条数口径。
                # **原始行 = 已存前缀 + 缺口**: 取货从最新往回翻, 只取"缺口"行会
                # 全落在已存前缀内 (bjj have=2953/缺 47 → 47 行全是 dupes →
                # 新增 0 永不推进); 必须翻过前缀才能拿到更老的那 47 条。
                c_def = max(0, int(comment_cap) - have_n)
                c_raw = (have_n + c_def) if c_def else 0
                c_req = min(SUB_REQ_CAP, (c_raw + PAGE - 1) // PAGE) if c_raw else 0
                c_mode = "count" if c_def else ""
        if p_def <= 0 and c_raw <= 0:
            continue
        p_req = min(SUB_REQ_CAP, (p_def + PAGE - 1) // PAGE) if p_def else 0
        out.append({"sub": sub, "tier": t, "subscribers": int(subs_n or 0),
                    "posts_90d": int(p90), "target": tgt, "have": cur,
                    "deficit": p_def, "requests": p_req,
                    "comment_target": int(comment_cap) if comment_cap > 0 else 0,
                    "comment_have": have_n, "comment_deficit": c_def,
                    "comment_requests": c_req, "comment_raw": c_raw,
                    "comment_mode": c_mode,
                    "requests_all": p_req + c_req})
    out.sort(key=lambda x: (-x["tier"], -x["posts_90d"], x["sub"]))
    return out[:limit] if limit else out


def main() -> int:
    ap = argparse.ArgumentParser(description="P1 浅池达标 / P2 深池 (默认 dry-run)")
    ap.add_argument("--apply", action="store_true", help="真跑 (不加=只出计划)")
    ap.add_argument("--tier", default="all", choices=["all", "hot", "warm"])
    ap.add_argument("--limit", type=int, default=0, help="只处理计划里的前 N 个 sub")
    ap.add_argument("--cap-hot", type=int, default=0,
                    help="P2 深池: 忽略分档封顶, 一律按该帖数取目标 (如 3000)")
    ap.add_argument("--comments", action="store_true",
                    help="只拉评论通道 (P2)")
    ap.add_argument("--both", action="store_true", help="帖 + 评论双通道 (P2)")
    ap.add_argument("--comment-cap", type=int, default=0,
                    help="评论目标条数 (0=不拉评论; --comments/--both 时默认 3000)")
    ap.add_argument("--days", type=int, default=90, help="取货窗口天数 (默认 90)")
    ap.add_argument("--max-requests", type=int, default=3000, help="本次运行请求上限")
    ap.add_argument("--max-req-per-sub", type=int, default=SUB_REQ_CAP)
    ap.add_argument("--min-interval", type=float, default=3.0,
                    help="按页塑形速率 (秒/请求, 默认 3.0 ≈ 1200 请求/小时)")
    ap.add_argument("--small-cap", type=int, default=DEFAULT_SMALL_CAP)
    ap.add_argument("--allow-concurrent", action="store_true",
                    help="C2 回填在跑时也强跑 (抢限流预算, 不建议)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    do_comments = bool(a.comments or a.both)
    do_posts = not a.comments            # --comments = 只评论
    ccap = int(a.comment_cap or (DEFAULT_COMMENT_CAP if do_comments else 0))
    over_cap = int(a.cap_hot or 0)
    if over_cap and not do_posts:
        over_cap = 0                     # 只评论时不需要帖目标

    conn = db_conn()
    try:
        db = conn.execute("SELECT current_database()").fetchone()[0]
        if "vibedollar" not in str(db):
            print(f"REFUSE: 目标库 {db!r} 不是 vibedollar 库", file=sys.stderr)
            return 2
        pl = plan(conn, small_cap=a.small_cap, tier=a.tier, limit=a.limit,
                  override_cap=over_cap, comment_cap=(ccap if do_comments else 0),
                  days=a.days)
    finally:
        conn.close()

    tot_req = sum(p["requests_all"] for p in pl)
    by_tier = {2: 0, 1: 0, 0: 0}
    for p in pl:
        by_tier[p["tier"]] += 1
    summary = {"subs": len(pl), "requests": tot_req,
               "posts_requests": sum(p["requests"] for p in pl),
               "comment_requests": sum(p["comment_requests"] for p in pl),
               "hot": by_tier[2], "warm": by_tier[1], "tail": by_tier[0],
               "posts": do_posts, "comments": do_comments,
               "eta_hours_at_1400rph": round(tot_req / 1400.0, 1),
               "apply": a.apply, "c2_running": _c2_running()}
    if a.json:
        print(json.dumps({"summary": summary, "top": pl[:25]},
                         ensure_ascii=False, indent=2))
    else:
        mode = ("帖+评" if (do_posts and do_comments) else
                ("仅评论" if do_comments else "仅帖"))
        print(f"[P] 模式={mode} 待补 sub={len(pl)} 请求≈{tot_req} "
              f"(帖 {summary['posts_requests']} / 评 {summary['comment_requests']}; "
              f"hot={by_tier[2]} warm={by_tier[1]} tail={by_tier[0]}) "
              f"≈{summary['eta_hours_at_1400rph']}h @1400 请求/小时")
        for p in pl[:15]:
            print(f"   t{p['tier']} {p['sub'][:26]:<26} subs={p['subscribers']:>7} "
                  f"90d={p['posts_90d']:>6} 帖目标={p['target']:>5} 现有={p['have']:>5} "
                  f"缺={p['deficit']:>5}(req {p['requests']:>2}) "
                  f"评论缺={p['comment_deficit']:>5}(req {p['comment_requests']:>2})"
                  + (f" [{p['comment_mode']} raw={p.get('comment_raw')}]"
                     if p.get("comment_mode") else ""))
        if not a.apply:
            print("   (dry-run: 不发请求/不写库; 确认后加 --apply)")

    if not a.apply:
        return 0
    if summary["c2_running"] and not a.allow_concurrent:
        print("REFUSE: C2 体量回填在跑 (同一份额度) —— 等它结束, "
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
        for kind in (["posts"] if do_posts else []) + \
                (["comments"] if do_comments else []):
            if used >= a.max_requests:
                break
            defi = p["deficit"] if kind == "posts" else p["comment_deficit"]
            need = p["requests"] if kind == "posts" else p["comment_requests"]
            if kind == "posts":
                raw = p["deficit"]
            else:
                raw = int(p.get("comment_raw") or p.get("comment_deficit") or 0)
            if raw <= 0:
                continue
            # 深池评论按原始行翻页 → 每 sub 请求上限用 DEEP_COMMENT_PAGES
            # (原用 max_req_per_sub 会把深挖切成 3 页, 永远翻不过已存前缀)
            _per_sub = (DEEP_COMMENT_PAGES if p.get("comment_mode") == "depth"
                        else a.max_req_per_sub)
            budget = min(_per_sub, need, a.max_requests - used)
            if budget <= 0:
                continue
            t0 = time.time()
            try:
                if kind == "posts":
                    r = prov.fetch_subreddit_posts_roll(p["sub"], days=a.days,
                                                        cap=min(raw, budget * PAGE))
                    n_new = post_store.upsert_posts(r.get("posts") or [])
                else:
                    r = prov.fetch_subreddit_comments_roll(p["sub"], days=a.days,
                                                           cap=min(raw, budget * PAGE))
                    n_new = post_store.upsert_comments(r.get("comments") or [])
                # 2026-09-15 修 (P1 帖子通道从未成功过):
                #   provider 契约是 `{"posts": [...], "raw": len(raw)}` —— **`raw 是 int(条数)`**
                #   (arctic_shift_provider.py:273 / :312)。原代码 `len(r.get("raw") or [])`
                #   对 int 取 len **必抛 TypeError** → [posts] 通道 **✗3,319 / ✓1**、主日志 0 条成功行;
                #   更糟的是异常发生在 `used += pages` 与节流 `sleep` **之前** → 被跳过:
                #     · `--max-requests` 预算永不生效 → 一轮跑完全部 16,383 个 sub(≈50.8h)、
                #       `run_until_done` 的 400 轮上限形同虚设 → **P2 实际不可达**;
                #     · `--min-interval` 塑形失效 → 与 C2/C6 **无协调**地抢上游额度;
                #     · 成功日志一行都不出 → 外面完全看不见。
                #   两条通道统一按契约取 int(原始条数) —— `raw` 本身就是 len, 不能再套 len。
                n_raw = int(r.get("raw") or 0)
            except Exception as e:  # noqa: BLE001
                print(f"   ✗ {p['sub']} [{kind}]: {str(e)[:70]}")
                if getattr(ASP, "_RATE_LIMITED", 0):
                    print("[P] 撞 429 → 停批 (重跑自动续)")
                    return 3
                continue
            if getattr(ASP, "_RATE_LIMITED", 0):
                print("[P] 撞 429 → 停批 (重跑自动续)")
                return 3
            pages = max(1, (n_raw + PAGE - 1) // PAGE)
            used += pages
            print(f"   ✓ {p['sub'][:26]:<26} [{kind}] 拉 {n_raw} 入库 {n_new} "
                  f"页≈{pages} 累计请求≈{used}")
            wait = pages * a.min_interval - (time.time() - t0)
            if wait > 0:
                time.sleep(wait)
        done += 1
    print(f"[P] 完成 sub={done} 请求≈{used} (上限 {a.max_requests}); "
          f"重跑可继续 (缺口即游标)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
