#!/usr/bin/env python3
"""sub 目录体量回填 + 语料一次性入池（C2/C3）。

设计文档: docs/sub-catalog-capacity-pull-plan-20260911.md §3、§4
运行环境: 服务器上以 /opt/vibedollar 为 cwd（PYTHONPATH=/opt/vibedollar），
          DB 走 .env 的 VIBEDOLLAR_PG_DSN + VIBEDOLLAR_DB_MODE=postgres。

用法:
  python3 scripts/backfill_sub_catalog.py --dry-run            # 只选目标 + 估算，不联网不写库
  python3 scripts/backfill_sub_catalog.py --bucket a --max-requests 400
  python3 scripts/backfill_sub_catalog.py --resume             # 语义等同默认（选择条件即进度）

设计要点:
  1. **每 sub 只发 1 次请求**（limit<=100, days=90）—— 目录体检的单位成本。
  1b. **写入侧按该 sub 的保留窗过滤**（2026-09-19 owner 批"改"）: 请求**不变**
      （days=90 是量纲 posts_90d 的样本，省不掉），只在 upsert_posts **之前**丢掉
      内容年龄超出该 sub 保留窗的帖 —— deep 90 天 / 非 deep 30 天，窗口天数取
      **单一真源** post_store.retention_window_days（与清理腿同一个函数；静态守卫
      tests/test_write_retention_window.py 断言两处都调它）。
      **量纲 estimate_dimensions() 仍吃未过滤的全样本**，四个量纲口径不变。
      实测收益: 少写 ~23 万行/天（≈当日写入 21%），清理删除量同步下降；**不省请求**。
  2. **体量估算**：返回满 100 条时，用窗口内最新→最老的跨度外推 90 天;
     返回不足 100 条说明窗口内已取全 → 直接取条数。
  3. **默认不入活跃拉取池**：只把语料写进 post_store + 回填体量。
     2.7 万 sub 若按自适应 1h 起步会抢爆 ArcticShift 限流; 静默语料已能被 FTS
     立即搜到（"可立即搜"取决于库内有没有帖，而非有没有在刷）。需要显式提升时用
     `--register-in-pool --pool-interval 86400`（tail 层 24h）。
  4. **预算自保**：`--max-requests` + `--min-interval` 塑形请求速率；
     撞 429（provider 的 _RATE_LIMITED）立即停批，退出码 3，下次重跑自动续。
  5. **断点续跑**：选择条件本身就是进度（fetched=0 / posts_90d<0），无需额外状态文件。
"""
from __future__ import annotations

import argparse
import json
import sys
import time

sys.path.insert(0, ".")

from vibedollar_v2.pipeline import post_store  # noqa: E402
from vibedollar_v2.pipeline.providers.arctic_shift_provider import (  # noqa: E402
    ArcticShiftProvider)
from vibedollar_v2.pipeline.providers import arctic_shift_provider as asp  # noqa: E402
from vibedollar_v2.pipeline.providers.arctic_shift_provider import (  # noqa: E402
    arctic_max_inflight)

# 订阅数分桶（容量规划的封顶口径按此分层）
BUCKETS = {
    "a": "subscribers < 20000",
    "b": "subscribers >= 20000 AND subscribers < 100000",
    "c": "subscribers >= 100000 AND subscribers < 500000",
    "d": "subscribers >= 500000",
}
BUCKET_ORDER = ["a", "b", "c", "d"]

# 待回填 = 未试拉过 或 体量为空/哨兵值(-1)
# 2026-09-17 (P0-3): **追加 comments_90d < 0** —— 存量里已经量过体的行 (posts_90d >= 0)
#   当时没有评论量纲列 (新列默认 -1), 不重跑一次它们**永远是 -1** → P1-2"评论目标按量纲"
#   对这批 sub 用不上。代价 = 一次性再量一遍 (每 sub 仍是那 1 次请求, 同一份回包顺手出四列),
#   实测约 5 万级请求 → 按当前速率 ~2 天; 之后 comments_90d >= 0 → 不再 pending。
PENDING = ("(fetched IS NULL OR fetched = 0 OR posts_90d IS NULL OR posts_90d < 0 "
           " OR comments_90d IS NULL OR comments_90d < 0)")
# 2026-09-13 (owner 定调 ①): 纳入 num_posts<0 (未知) 的行 —— 写穿登记
# (post_store.catalog_ensure) 插入的新行正是 num_posts=-1, 而原谓词 num_posts>=50
# 会把它们全挡掉 → 在用 sub 的体量永远补不上 (注册了却等于没注册)。
USABLE = "over18 = 0 AND (num_posts >= 50 OR num_posts < 0)"

# ── 在用 sub 口径 (2026-09-17 修: 选目标**在用优先**) ────────────────────
# 与接力看守 _pool_phase_supervisor.plan_left (阶段1 门控) 和
# post_store.catalog_register_used **同一个口径**: 拉取池 ∪ 订阅清单 ∪ 评论语料 ∪ 出过线索。
#
# 为什么必须优先它们 (实测, 2026-09-17 —— 这条不是优化, 是修"门控不可达"):
#   阶段1 的完成条件 = **在用 sub 的 fetched=0 计数 == 0** (看守 plan_left)。但原选择顺序
#   只有"桶 a→d + subscribers ASC" → 几万个**没被任何产品用**的极小尾巴排在最前。
#   实测门控只剩 **2** 个在用 sub (DAEX_Blockchain 5,923 订户 / UkraineOSINT 5,950),
#   它们前面压着 **52,709** 个更小的 fetched=0 行; 每批 1,000 请求 × 预算 48 轮 (≈45 小时)
#   **结构上永远轮不到** → 阶段1 每个循环都吃满预算, C6/C2'/P1/P2 被推迟 ~2 天
#   (实测: P1 上次推进 865 分钟前 / P2 647 分钟前, 而修前 comment 面只有 448 个 sub)。
#   而这 2 个 sub **一次请求就能取到** (手动各 1 请求: 3 帖 / 1 帖, 0 错) → 纯粹是顺序问题。
# → 两遍选取: 先在用 (组内仍 桶序 + subscribers ASC), 再尾巴。尾巴照旧排队, 只是不再插队挡门控。
IN_USE_CTE = ("WITH u AS (SELECT DISTINCT lower(sub) AS s FROM sub_monitor "
              "UNION SELECT DISTINCT lower(sub) FROM product_sub_list "
              "UNION SELECT DISTINCT lower(sub) FROM comment_store "
              "UNION SELECT DISTINCT lower(subreddit) FROM lead_pool) ")


def _conn():
    return post_store._conn()


def pending_counts(bucket: str = "all") -> dict:
    """各桶待回填数量（用于估算与 ETA）。"""
    c = _conn()
    try:
        out = {}
        for b in BUCKET_ORDER:
            if bucket not in ("all", b):
                continue
            n = c.execute(
                f"SELECT count(*) FROM sub_catalog WHERE {USABLE} AND {PENDING} "
                f"AND {BUCKETS[b]}").fetchone()[0]
            out[b] = int(n or 0)
        out["total"] = sum(out.values())
        return out
    finally:
        c.close()


def select_targets(bucket: str, limit: int, conn=None) -> list[dict]:
    """选本批目标：**在用 sub 优先**, 其次桶顺序, 桶内按订阅数升序（先做便宜且高相关的）。

    2026-09-17 修 (见上面 IN_USE_CTE 注释): 原实现只按"桶 + 订阅数", 会让阶段1 门控所需的
    在用 sub 被几万个尾巴行挡住 (实测 52,709 个) → 门控**结构上不可达**, 接力每轮白耗 45 小时。
    conn 可注入 (默认自建) —— 便于用 sqlite 做纯测试。
    """
    c = conn if conn is not None else _conn()
    try:
        order = BUCKET_ORDER if bucket == "all" else [bucket]
        rows: list[dict] = []
        for flag in (1, 0):                  # 两遍: ① 在用 ② 尾巴
            if len(rows) >= limit:
                break
            for b in order:
                if len(rows) >= limit:
                    break
                need = limit - len(rows)
                got = c.execute(
                    IN_USE_CTE +
                    "SELECT sc.display_name, sc.subscribers, sc.num_posts "
                    "FROM sub_catalog sc LEFT JOIN u ON u.s = lower(sc.display_name) "
                    f"WHERE {USABLE} AND {PENDING} AND {BUCKETS[b]} "
                    "AND (CASE WHEN u.s IS NOT NULL THEN 1 ELSE 0 END) = ? "
                    "ORDER BY sc.subscribers ASC LIMIT ?", (flag, need)).fetchall()
                for r in got:
                    rows.append({"sub": str(r[0]), "subscribers": int(r[1] or 0),
                                 "num_posts": int(r[2] or 0), "bucket": b,
                                 "in_use": bool(flag)})
        return rows
    finally:
        if conn is None:
            c.close()


def estimate_dimensions(posts: list[dict], days: int, now_utc: int,
                        page: int = 100) -> dict:
    """**一次请求出四个量纲** (P0-3, 2026-09-17 owner "直接做 P0-3")。

    为什么零成本: C2 那一次 fetch_subreddit_posts(limit<=100, days=90) 返回的每帖
    本来就带 num_comments (provider 已映射为 comments_count) —— 求和即得评论量纲,
    **不需要任何额外请求**。

    口径 (与既有 estimate_90d **同一套公式**, 只是对 4 个窗口各算一遍):
      · span = (窗口内最新 - 窗口内最老)/86400, **下限 0.5 天**
        —— 这条下限就是"18,000 天花板"的来源: 100 帖挤在 <=12 小时内 → x180。
      · **窗口内已取全** → 直接取实际计数, 不外推。判定 = 样本没触页上限, 或
        样本里还有**比该窗更老**的帖 (说明该窗的内容全在样本里了)。
      · 否则 est = round(count x 窗口天数 / span), 且不小于 count。
      · comments_* = 窗口内各帖 comments_count 之和, 按**同一比例**外推。
        ⚠️ 口径是"**这 100 帖带来的评论量**"的窗口外推, 不是"该 sub 的全部评论"
        (doc §7 未决第 4 条: 不外推会低估触页上限的 sub, 外推则有 18,000 式上偏;
         这里选"与 posts 同一套公式"的一致性 —— 并把 covered_* 一并返回, 便于日后校准)。

    返回 {posts_7d, posts_90d, comments_7d, comments_90d, truncated, span_days,
          covered_7d, covered_90d}
    """
    cu = [(int(p.get("created_utc") or 0), int(p.get("comments_count") or 0))
          for p in posts]
    oldest_all = min((t for t, _ in cu), default=0)
    truncated = len(posts) >= page

    def _dim(window_days: int):
        lo_w = now_utc - window_days * 86400
        sel = [(t, nc) for t, nc in cu if t >= lo_w]
        if not sel:
            return 0, 0, 0.0, True
        ts = [t for t, _ in sel]
        newest, oldest = max(ts), max(min(ts), lo_w)
        span = max((newest - oldest) / 86400.0, 0.5)
        # 该窗内容是否已全部落入样本: 没触页上限, 或样本里有更老的帖
        covered = (not truncated) or (oldest_all <= lo_w) or span >= window_days
        k = 1.0 if covered else (window_days / span)
        n_posts = len(sel)
        n_comments = sum(nc for _, nc in sel)
        return (max(int(round(n_posts * k)), n_posts),
                max(int(round(n_comments * k)), n_comments), span, covered)

    p7, c7, _s7, cov7 = _dim(7)
    p90, c90, s90, cov90 = _dim(days)
    return {"posts_7d": p7, "posts_90d": p90,
            "comments_7d": c7, "comments_90d": c90,
            "truncated": truncated, "span_days": round(s90, 2),
            "covered_7d": cov7, "covered_90d": cov90}


def estimate_90d(posts: list[dict], days: int, now_utc: int) -> tuple[int, bool]:
    """(估算 90 天帖量, 是否被单页截断) —— 见模块 docstring 设计要点 2。

    2026-09-17 (P0-3): 保留这个**签名与返回值不变**的薄壳 (sub_catalog.py 等调用方
    仍在用), 内部走 estimate_dimensions —— 四个量纲一次算完, 两条路径口径不会漂移。
    """
    d = estimate_dimensions(posts, days, now_utc)
    return d["posts_90d"], d["truncated"]


def filter_by_retention(posts: list[dict], window_days: int, now_utc: int) -> tuple:
    """**写入侧窗口感知过滤** (2026-09-19 owner 批"改"): 只留下内容年龄在**该 sub 保留窗**
    内的帖 —— 回包照旧整页参与量纲计算, 但写库只写活得下来的那部分。

    为什么: 非 deep 的保留窗只有 30 天, 而 C2 的请求是 days=90 (量纲 posts_90d 必须
    要 90 天样本) → 30–90 天的行"写进来就注定被次日清理删掉"。实测 (2026-09-19):
    待删行 88.6% 入库 <24h、窗口腿占删除量 91%、≈23 万行/天 churn。

    ⚠️ 判据与 cleanup_expired 的窗口腿**逐字同形**: `created_utc < now - 窗 * 86400`
      (**严格小于** —— 恰在边界的行两边都留, 不会"这边写那边删")。
    ⚠️ 缺 created_utc 的帖按 upsert_posts 的**同款兜底取 now** (→ 必在窗内):
      要预测"upsert 会写成什么", 不能拿 0 当真值 —— 否则会把本来留得下的行丢掉。
    ⚠️ **量纲绝不能用返回值算**: 调用处必须先 estimate_dimensions(全样本), 再拿本函数
      的 kept 去 upsert (静态守卫断言这个顺序)。

    返回 (kept, dropped)。
    """
    cutoff = int(now_utc) - int(window_days) * 86400
    kept: list[dict] = []
    dropped = 0
    for p in posts:
        try:
            t = int(p.get("created_utc") or 0)
        except (TypeError, ValueError):
            t = 0
        if t <= 0:                      # 未知时间 → 与 upsert_posts 同款兜底 (写成 now)
            t = int(now_utc)
        if t < cutoff:
            dropped += 1
        else:
            kept.append(p)
    return kept, dropped


def register_in_pool(sub: str, interval: int) -> None:
    """把 sub 提升为活跃拉取（默认不用）。interval 默认 86400 = tail 24h。

    ensure_sub 对新 sub 用 1h 起步 → 这里立刻改成目标间隔并回填 last_pull_at，
    免得 tick 下一轮就把它当到期拉一次（刚取过的语料没必要立刻重拉）。
    """
    from vibedollar_v2.pipeline import sub_pull
    sub_pull.ensure_sub(sub)
    c = sub_pull._conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        c.execute("UPDATE sub_pull_state SET current_interval=?, last_pull_at=? "
                  "WHERE sub=?", (int(interval), now, sub))
        c.commit()
    finally:
        c.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="sub catalog 体量回填 + 语料入池 (C2/C3)")
    ap.add_argument("--bucket", default="all", choices=["all"] + BUCKET_ORDER,
                    help="按订阅数桶选择目标 (默认 all, 处理顺序 a→b→c→d)")
    ap.add_argument("--max-requests", type=int, default=400,
                    help="本次最多发多少次请求 (默认 400)")
    ap.add_argument("--min-interval", type=float, default=2.0,
                    help="请求最小间隔秒 (默认 2.0 → 上限 ~1800 请求/小时)")
    ap.add_argument("--days", type=int, default=post_store.POST_WINDOW_DAYS,
                    help=f"窗口天数 (默认 {post_store.POST_WINDOW_DAYS})")
    ap.add_argument("--posts-cap", type=int, default=100,
                    help="每 sub 最多入库帖数 (默认 100; 0 = 只量体量不入库)")
    ap.add_argument("--register-in-pool", action="store_true",
                    help="同时把 sub 提升为活跃拉取 (默认关: 只入语料)")
    ap.add_argument("--pool-interval", type=int, default=86400,
                    help="入池后的起始间隔秒 (默认 86400 = 24h)")
    ap.add_argument("--dry-run", action="store_true", help="只选目标 + 估算, 不联网不写库")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--resume", action="store_true",
                    help="续跑 (语义等同默认: 选择条件就是进度)")
    args = ap.parse_args()

    t0 = time.time()
    counts = pending_counts(args.bucket)
    if not args.json:
        print(f"[C2] 待回填: 总计 {counts['total']} "
              + " ".join(f"{k}={counts[k]}" for k in BUCKET_ORDER if k in counts))
        print(f"[C2] 本批预算: 请求 <= {args.max_requests}, 间隔 >= {args.min_interval}s "
              f"(<= {int(3600 / max(args.min_interval, 0.01))} 请求/小时), "
              f"窗口 {args.days} 天, 每 sub 入库 <= {args.posts_cap} 帖, "
              f"入池={'是' if args.register_in_pool else '否'}")

    targets = select_targets(args.bucket, args.max_requests)
    n_in = sum(1 for t in targets if t.get("in_use"))
    if args.dry_run:
        est_sec = len(targets) * max(args.min_interval, 0.1)
        payload = {"dry_run": True, "pending": counts, "selected": len(targets),
                   "in_use": n_in, "tail": len(targets) - n_in,
                   "first5": [t["sub"] for t in targets[:5]],
                   "est_minutes": round(est_sec / 60, 1),
                   "note": "1 请求/sub; 全量预计 = 待回填数 × 单请求耗时"}
        print(json.dumps(payload, ensure_ascii=False, indent=1) if args.json else
              f"[C2] dry-run: 选中 {len(targets)} 个 (在用 {n_in} / 尾巴 "
              f"{len(targets) - n_in}), 前 5 个 {payload['first5']}, "
              f"预计耗时 {payload['est_minutes']} 分钟")
        return 0

    prov = ArcticShiftProvider()
    now_utc = int(time.time())
    done = stored = measured = failed = requests = 0
    filtered = fetched_n = 0          # 写入侧过滤掉的帖 / 回包帖总数 (证据用)
    rate_limited = False
    # deep 名单**预取一次** (1000 个 sub 只查一次库) —— tier 判定与大小写口径在
    # post_store.retention_window_days_for_sub 里 (与清理腿同一个真源)。
    _deep = post_store.deep_subs()

    # A3-b (2026-09-17, owner "开始"): **预先发起下一个 sub 的请求**。
    #   为什么: A3 把 provider 的在途数放开到 2, 但本循环是"取一个、等它回来、再取下一个"
    #   (串行), 所以放开信号量**零收益** —— 实测同形对照: 串行 10 请求 2,561/h vs
    #   2 线程 4,674/h (+83%)。这里只重叠 **HTTP 阶段**, DB 写仍在主线程串行 (单写入者不变)。
    #   在途数上限 = provider 的 ARCTIC_MAX_INFLIGHT (默认 1 = 完全退回老行为)。
    _inh = 1
    try:
        _inh = arctic_max_inflight()
    except Exception:  # noqa: BLE001
        pass
    _ex = None
    _fut = {}
    if _inh > 1:
        from concurrent.futures import ThreadPoolExecutor
        _ex = ThreadPoolExecutor(max_workers=max(1, min(2, _inh)))

    def _launch(k: int) -> None:
        """给第 k 个 target (0-based) 预发一次抓取 —— 只做 HTTP, 不碰 DB。"""
        if _ex is None or k >= len(targets):
            return
        _fut[k] = _ex.submit(prov.fetch_subreddit_posts, targets[k]["sub"],
                             limit=min(max(args.posts_cap, 1), 100), days=args.days)

    _launch(0)
    for i, t in enumerate(targets, 1):
        if asp._RATE_LIMITED and time.time() - asp._RATE_LIMITED < 300:
            rate_limited = True
            if not args.json:
                print(f"[C2] 撞 429 限流，停批（已完成 {done} 个；重跑本脚本自动续）")
            break
        sub = t["sub"]
        _fu = _fut.pop(i - 1, None)
        _launch(i)                      # 先给下一个 sub 起请求 (在途 <= 2)
        try:
            if _fu is not None:
                posts = _fu.result()
            else:
                posts = prov.fetch_subreddit_posts(
                    sub, limit=min(max(args.posts_cap, 1), 100), days=args.days)
        except Exception as e:  # noqa: BLE001
            posts = None
            if not args.json:
                print(f"  ! {sub}: {type(e).__name__}: {str(e)[:60]}")
        requests += 1
        if posts is None:
            failed += 1
        else:
            # 2026-09-17 (P0-3): 一次请求出**四个量纲** (帖/评 x 7/90 天) —— 零额外请求。
            # ⚠️ 顺序不可换: 量纲**必须**吃未过滤的全样本 (下一段才按保留窗裁剪入库)。
            dims = estimate_dimensions(posts, args.days, now_utc)
            est, truncated = dims["posts_90d"], dims["truncated"]
            fetched_n += len(posts)
            kept, dropped = [], 0
            if args.posts_cap > 0 and posts:
                # 写入侧窗口感知过滤 (2026-09-19): 请求参数**不变** (仍 days=90/limit<=100),
                # 只把"该 sub 保留窗内"的帖交给 upsert —— 少写那些注定被清理删掉的行。
                _win = post_store.retention_window_days_for_sub(sub, deep_set=_deep)
                kept, dropped = filter_by_retention(posts, _win, now_utc)
                filtered += dropped
                if kept:
                    stored += post_store.upsert_posts(kept)
            try:
                post_store.catalog_mark_fetched(
                    sub, est, posts_7d=dims["posts_7d"],
                    comments_7d=dims["comments_7d"],
                    comments_90d=dims["comments_90d"])
                measured += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                if not args.json:
                    print(f"  ! {sub} 回填失败: {type(e).__name__}: {str(e)[:60]}")
            if args.register_in_pool:
                try:
                    register_in_pool(sub, args.pool_interval)
                except Exception:  # noqa: BLE001
                    pass
            done += 1
            if not args.json and (i % 25 == 0 or i == len(targets)):
                rate = done / max(time.time() - t0, 1) * 3600
                print(f"  [{i}/{len(targets)}] {sub}: 拉取 {len(posts)} / 入库 {len(kept)}"
                      + (f" (按保留窗过滤 {dropped})" if dropped else "") + ", "
                      f"体量≈{est}帖/{dims['comments_90d']}评"
                      f"(7天 {dims['posts_7d']}帖/{dims['comments_7d']}评)"
                      f"{'(截断外推)' if truncated else ''}, "
                      f"速率 {rate:.0f}/小时")
        time.sleep(max(args.min_interval, 0))
        # 预算闸口: 请求数到顶就停（下一批由下一次调用继续）
        if requests >= args.max_requests:
            break

    if _ex is not None:
        _ex.shutdown(wait=False)      # A3-b: 收尾 (不让残留线程拖住进程退出)
    elapsed = time.time() - t0
    left = pending_counts(args.bucket)
    rate_h = done / max(elapsed, 1) * 3600
    eta_h = (left["total"] / rate_h) if rate_h > 0 else float("inf")
    summary = {
        "requests": requests, "subs_done": done, "in_use": n_in,
        "posts_fetched": fetched_n,
        "posts_stored": stored,
        "posts_filtered": filtered,          # 按该 sub 保留窗丢弃 (少写的行 = 少删的行)
        "volume_measured": measured, "failed": failed, "rate_limited": rate_limited,
        "elapsed_sec": round(elapsed, 1), "requests_per_hour": round(rate_h),
        "pending_left": left, "eta_hours": (round(eta_h, 1) if eta_h != float("inf") else None),
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    else:
        print(f"[C2] 本批: 请求 {requests} / 完成 {done} / 拉取帖 {fetched_n} / "
              f"入库 {stored}（按保留窗过滤 {filtered}）/ 回填体量 {measured} "
              f"/ 失败 {failed} / 用时 {elapsed / 60:.1f} 分钟 ({rate_h:.0f} 请求/小时) "
              f"/ 在用 {n_in} 个 (门控口径)")
        print(f"[C2] 剩余待回填 {left['total']} "
              + " ".join(f"{k}={left[k]}" for k in BUCKET_ORDER if k in left)
              + (f" | 预计还需 {eta_h:.1f} 小时" if eta_h != float("inf") else ""))
    return 3 if rate_limited else 0


if __name__ == "__main__":
    sys.exit(main())
