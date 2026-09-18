#!/usr/bin/env python3
"""post_store 扩池 — #597 (2026-09-02 实施 — 用户定调: 执行扩池)。

L1 sub 全量拉 (Arctic Shift fetch_subreddit_posts — 90 天窗口 — 无词过滤
— sub 全集) → post_store 幂等入库 (post_id INSERT OR IGNORE + tsv/FTS)。
池从"词交集"变"sub 全集" — 候选供给根治 (冷门 2 条 → 全集相关)。

复用: arctic_shift_provider.fetch_subreddit_posts (限流退避/滚动窗口)
     post_store.save_posts (幂等/双写) — 不重造。

分批: 限流 (L1 ≈2700 请求/全量 — 每轮 N sub) — --limit-sub 控制每轮。
用法 (VPS):
  python scripts/expand_post_store.py --subs 前5         # 每轮前 N sub (默认 5)
  python scripts/expand_post_store.py --list             # 显示 L1 清单
  python scripts/expand_post_store.py --all --rounds 6   # 全 L1 分 6 轮跑完
"""
import argparse
import json
import os
import sys
import time

# 2026-09-02 修: 强制生产 PG (v3-backend 生产模式=postgres — 默认 sqlite
# 会把扩池写入 SQLite 旧库 — 生产不生效 — 扩池必须写 PG)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# L1 核心 sub (2026-09-01 Arctic 实测 90 天密度 — 需求信号密集 — 27 可达)
L1_SUBS = [
    "SaaS", "smallbusiness", "buildinpublic", "DigitalMarketing",
    "webdev", "Startup_Ideas", "startups", "facebookads", "SEO", "sales",
    "NoCode", "Entrepreneur", "freelancing", "sidehustle", "B2BMarketing",
    "PPC", "ProductManagement", "marketing", "SaaSsales", "LeadGeneration",
    "growthmarketing", "marketresearch", "juststart", "indiehackers",
    "Emailmarketing", "SideProject", "startup",
]

DAYS = 90  # 90 天窗口 (设计定调不变)
LIMIT = 100  # Arctic 单次上限


class ProviderUnavailable(RuntimeError):
    """扩池必需的 arctic_shift 通道不可用 (按 get_providers() 显式返回值判定)。"""


def _registry():
    """get_providers() 的取用口 —— 显式返回值, 不靠异常兜底 (v2.9)。"""
    from vibedollar_v2.pipeline.providers import get_providers
    return get_providers()


def _provider(reg=None):
    """取 arctic_shift 通道 —— 按返回结构判定可用性 (v2.9)。

    原实现: 遍历 get_providers() 找不到 arctic_shift, 就 from ... import
    ArcticShiftProvider 另起一条路兜底 —— "撞不到就再撞一次" 的写法, 且
    get_providers() 遇到缺失模块会直接抛 ModuleNotFoundError。
    v2.9 起 get_providers() 不再抛 (缺失通道只跳过, 明细在 reg.skipped),
    所以这里改成**按显式返回值**判定: 缺就明确报错, 由 main() 早失败 ——
    不静默换一个实现顶上。
    """
    reg = _registry() if reg is None else reg
    prov = reg.get("arctic_shift")
    if prov is None:
        raise ProviderUnavailable(
            "arctic_shift 通道不可用 (扩池必需) — 跳过明细: %s; 可用: %s"
            % (reg.skipped, reg.available))
    return prov


def _save(posts: list[dict]) -> int:
    from vibedollar_v2.pipeline.post_store import upsert_posts
    return upsert_posts(posts)


def _register_sub(sub: str) -> dict:
    """扩池后注册进主程序 sub_pull 名单 (2026-09-02 审计 1.6 修复) —
    post_store 90 天 cleanup 每日删旧帖 (v3_scheduler daily cleanup_expired) —
    若 L1 sub 只在 expand 一次性直拉、不进 sub_pull_state, 主程序 60s tick
    不会持续增量拉新帖 → 回填帖 90 天后删光 → 池衰减回饿死水位。
    ensure_sub 幂等 (INSERT OR IGNORE — 已 active 保留自适应间隔) — 注册后
    主程序自动接管每日增量补给 (C1 stage_6 为保底兜底)。"""
    try:
        from vibedollar_v2.pipeline import sub_pull
        r = sub_pull.ensure_sub(sub)
        return {"registered": bool(r.get("created")), "interval": r.get("interval")}
    except Exception as e:  # noqa: BLE001 — 注册失败不阻断扩池
        return {"registered": False, "err": str(e)[:60]}


def _expand_one(sub: str, pause: float, scroll: bool) -> tuple:
    """单个 sub 滚动全量 (线程内串行按天 — 线程间并行) — 返回 (sub, stat)。"""
    prov = _provider()
    t0 = time.time()
    total = 0
    try:
        if not scroll:
            posts = prov.fetch_subreddit_posts(sub, limit=LIMIT, days=DAYS)
            total = _save(posts)
        else:
            for _day in range(90):
                _before = int(time.time()) - _day * 86400
                posts = prov.fetch_subreddit_posts(
                    sub, limit=LIMIT, days=1, before=_before)
                # P3 收口 (2026-09-03): scroll 429 限流中断 — 原空结果 continue
                # 静默跨过限流窗口 → 该窗口帖永久缺失 — 检测限流 flag break
                # (帖待下轮/补拉 — 不丢窗口)
                try:
                    from vibedollar_v2.pipeline.providers import (
                        arctic_shift_provider as _asp)
                    if _asp._RATE_LIMITED and \
                            time.time() - _asp._RATE_LIMITED < 300:
                        print(f"  ⚠️ {sub}: Arctic 429 限流 — 滚动中断 "
                              f"(窗口帖待续 — 下轮补拉)")
                        break
                except Exception:  # noqa: BLE001
                    pass
                if not posts:
                    continue
                total += _save(posts)
                time.sleep(pause)
        reg = _register_sub(sub)  # 审计 1.6: 注册主程序持续拉取名单
        return sub, {"new": total, "sec": round(time.time() - t0, 1),
                     "register": reg}
    except Exception as e:  # noqa: BLE001
        return sub, {"new": total, "sec": 0, "err": str(e)[:50]}


def expand(subs: list[str], pause: float = 3.0, scroll: bool = False,
           workers: int = 3) -> dict:
    """拉取指定 sub → 入库 — 2026-09-02 并行 (ThreadPoolExecutor — 每 sub
    独立线程 — 各自限流退避 — API 限流是请求级 — 并行 3-5 可加速)。
    串行保底 (workers=1) — 默认 3 并行。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(_expand_one, s, pause, scroll): s for s in subs}
        for f in as_completed(futs):
            sub, stat = f.result()
            out[sub] = stat
            print(f"  ✅ r/{sub}: 入 {stat['new']} 条 ({stat['sec']}s"
                  + (f" — 全量)" if not stat.get("err")
                     else f" — err: {stat['err']})"))
    return out
def main():
    # 模块级防遮蔽 (2026-09-02): scripts/inspect.py 遮蔽标准库 — providers
    # →dataclasses→inspect — 运行期移除脚本目录 (只用 ROOT 依赖)
    _here = os.path.dirname(os.path.abspath(__file__))
    if _here in sys.path:
        sys.path.remove(_here)
    ap = argparse.ArgumentParser()
    ap.add_argument("--subs", type=int, default=5, help="本轮处理前 N sub (默认 5)")
    ap.add_argument("--scroll", action="store_true",
                    help="滚动拉完 90 天全量 (默认单轮 100 验证)")
    ap.add_argument("--workers", type=int, default=3, help="并行 sub 数 (默认 3)")
    ap.add_argument("--skip-done", action="store_true",
                    help="跳过 log 中已完成的 sub (断点续跑)")
    ap.add_argument("--all", action="store_true", help="全 L1 (分轮 — --rounds)")
    ap.add_argument("--rounds", type=int, default=6, help="全量分几轮 (默认 6)")
    ap.add_argument("--register-only", action="store_true",
                    help="只注册 L1 sub 进主程序拉取名单 (不拉帖 — C1 stage_6 每日保底)")
    ap.add_argument("--list", action="store_true", help="显示 L1 清单")
    args = ap.parse_args()

    if args.list:
        print(f"L1 sub ({len(L1_SUBS)}):")
        for s in L1_SUBS:
            print(f"  {s}")
        return

    if args.register_only:
        # 2026-09-02 审计 1.6: 每日保底 — 确保 L1 sub 都在主程序 sub_pull 名单
        # (主程序 60s tick 自动增量拉新帖 — 防个别 sub 被 retire/pause 漏补给)
        # R-8 (2026-09-02 rereview): 失败>0 非零退出 — 原恒 exit 0 — stage_6
        # ok 恒真 — 补给守护连败静默 (metrics pool_replenish 现在被巡检消费)
        new = fail = 0
        errs = []
        for s in L1_SUBS:
            r = _register_sub(s)
            if r.get("registered"):
                new += 1
            elif r.get("err"):
                fail += 1
                errs.append(f"{s}:{r.get('err')}")
        print(f"L1 注册守护: {len(L1_SUBS)} sub — 新注册 {new} | "
              f"失败 {fail}" + (f" | {errs[:5]}" if errs else ""))
        if fail > 0:
            sys.exit(1)  # stage_6 ok=False — 巡检 18 号 🔴
        return

    # v2.9: 按显式返回值**早失败** —— arctic_shift 不可用就别起线程池各撞一次
    # (原写法靠 get_providers() 抛异常 + 二次 import 兜底, 现在明细在 reg.skipped)
    _reg = _registry()
    print(f"采集通道: 可用 {_reg.available}" + (
        f" | 跳过 {_reg.skipped}" if _reg.skipped else ""))
    try:
        _provider(_reg)
    except ProviderUnavailable as e:
        print(f"❌ {e}")
        sys.exit(2)

    _skip = set()
    if args.skip_done:
        _lf = "/opt/vibedollar/marketing/logs/expand_post_store.log"
        if os.path.exists(_lf):
            import re as _re
            for _l in open(_lf, errors="ignore"):
                _m = _re.search(r"\u2705 r/(\w+)", _l)
                if _m:
                    _skip.add(_m.group(1))
        print(f"跳过已完成 {len(_skip)} 个")

    def _todo(chunk):
        return [s for s in chunk if s not in _skip]

    if args.all:
        for i in range(args.rounds):
            chunk = _todo(L1_SUBS[i * args.subs:(i + 1) * args.subs])
            if not chunk:
                continue
            print(f"--- 轮 {i + 1}/{args.rounds}: {len(chunk)} sub (并行 {args.workers}) ---")
            expand(chunk, scroll=args.scroll, workers=args.workers)
        return

    expand(_todo(L1_SUBS[:args.subs]), scroll=args.scroll,
           workers=args.workers)


if __name__ == "__main__":
    main()