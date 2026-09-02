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


def _provider():
    from vibedollar_v2.pipeline.providers import get_providers
    for p in get_providers():
        if getattr(p, "name", "") == "arctic_shift" or \
                p.__class__.__name__ == "ArcticShiftProvider":
            return p
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    return ArcticShiftProvider()


def _save(posts: list[dict]) -> int:
    from vibedollar_v2.pipeline.post_store import upsert_posts
    return upsert_posts(posts)


def expand(subs: list[str], pause: float = 3.0, scroll: bool = False) -> dict:
    """拉取指定 sub → 入库 — scroll=True 滚动拉完 90 天全量 (每 sub 多轮)。
    滚动: fetch before 参数滚窗口 (before=最早帖) — 拉完整个 90 天 —
    幂等 (INSERT OR IGNORE — 已存在跳过) — 限流 (每轮退避 + pause)。"""
    prov = _provider()
    out = {}
    for sub in subs:
        t0 = time.time()
        total = 0
        try:
            before = None
            while True:
                if not scroll:
                    # 单轮验证: 拉最新 100
                    posts = prov.fetch_subreddit_posts(
                        sub, limit=LIMIT, days=DAYS)
                    new = _save(posts)
                    total += new
                    break
                # 滚动: 按天窗口推进 (after=now-(i+1)天, days=1 — 90 轮/
                # sub — 不依赖 before 滚动语义 — 2026-09-02 修: before 未滚
                # 动入 0 — 改按天推进)
                for _day in range(90):
                    # VPS 兼容: 用 before (旧 provider 无 after_override) —
                    # 窗口 [before-1d, before] — before 每天推进 (按天滚动)
                    _before = int(time.time()) - _day * 86400
                    posts = prov.fetch_subreddit_posts(
                        sub, limit=LIMIT, days=1, before=_before)
                    if not posts:
                        continue
                    new = _save(posts)
                    total += new
                    time.sleep(pause)
                break
            out[sub] = {"new": total, "sec": round(time.time() - t0, 1)}
            _tag = "全量" if scroll else "单轮100"
            print(f"  ✅ r/{sub}: 入 {total} 条 ({out[sub]['sec']}s — {_tag})")
        except Exception as e:  # noqa: BLE001
            out[sub] = {"new": total, "sec": 0, "err": str(e)[:50]}
            print(f"  ⚠️ r/{sub}: {str(e)[:50]}")
        time.sleep(pause)  # 限流间隔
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
    ap.add_argument("--all", action="store_true", help="全 L1 (分轮 — --rounds)")
    ap.add_argument("--rounds", type=int, default=6, help="全量分几轮 (默认 6)")
    ap.add_argument("--list", action="store_true", help="显示 L1 清单")
    args = ap.parse_args()

    if args.list:
        print(f"L1 sub ({len(L1_SUBS)}):")
        for s in L1_SUBS:
            print(f"  {s}")
        return

    if args.all:
        # 全 L1 分轮 — 每轮 pause 间隔 — 覆盖全部
        for i in range(args.rounds):
            chunk = L1_SUBS[i * args.subs:(i + 1) * args.subs]
            if not chunk:
                break
            print(f"--- 轮 {i + 1}/{args.rounds}: {len(chunk)} sub ---")
            expand(chunk, scroll=args.scroll)
            if i < args.rounds - 1:
                time.sleep(20)  # 轮间限流窗口
        return

    # 默认: 前 N sub
    expand(L1_SUBS[:args.subs], scroll=args.scroll)


if __name__ == "__main__":
    main()
