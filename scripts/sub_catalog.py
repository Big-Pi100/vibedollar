#!/usr/bin/env python3
"""sub_catalog — 全量 sub 注册表枚举工具 (2026-09-02 rereview B → 2026-09-03
定稿迁移主库)。

背景: Arctic Shift /api/subreddits/search 游标翻页枚举全量 sub 目录 (真实
数据 — 非盲猜) → 全量入库 (去 NSFW/黑名单即可 — 关键词不预设不过滤 —
post-store-expansion §5.6.1)。

2026-09-03 (B1 迁主库 — 用户定稿): 注册表 = 主产品数据资产 (服务所有客户
— 消费者 reserve_sync 热度排名 / B3 订阅匹配 均在主侧) — 落主库
sub_catalog (post_store.init_tables 建表) — topic_kw 降级标注 (不挡入库)。
原 marketing.db 落点作废 (工具历史) — 本工具经 vibedollar_v2.pipeline.
post_store helpers 写主库 (与 expand_post_store 同模式 — 生产强制 PG)。

用法 (VPS — 生产 PG):
  python scripts/sub_catalog.py --min 5000 --scan            # 游标枚举入库
  python scripts/sub_catalog.py --after <utc> --pages N      # 断点续跑
  python scripts/sub_catalog.py --verify                     # 试拉验证帖量
  python scripts/sub_catalog.py --top N [--kw saas]          # 浏览目录
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request

# 2026-09-03: 强制生产 PG (注册表主库 — 默认 sqlite 会把目录写进本地 SQLite —
# 生产不生效 — 与 expand_post_store 同模式)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# 模块级防遮蔽 (2026-09-02): scripts/inspect.py 遮蔽标准库 — verify import
# providers → dataclasses → inspect 崩 — 运行期移除脚本目录 (只用 ROOT 依赖)
if _here in sys.path:
    sys.path.remove(_here)

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
}

# 营销相关话题关键词 (sub 名命中 — 标注用 — 2026-09-03 定稿: 不挡入库 —
# 仅 topic_kw/topic_score 标注列供人工浏览参考)
TOPIC_KWS = (
    "saas", "smallbusiness", "small_business", "startup", "startups", "entrepreneur",
    "marketing", "digitalmarketing", "b2b", "growth", "sales", "seo", "ppc",
    "leadgen", "lead_generation", "indiehacker", "sideproject", "side_hustle",
    "sidehustle", "freelanc", "webdev", "nocode", "no_code", "product", "crm",
    "emailmarket", "automation", "chatbot", "ecommerce", "shopify",
    "saasmarketing", "contentmarket", "socialmedia", "affiliate", "onlinemarketing",
    "email", "coldemail", "outreach", "landingpage", "conversion",
    "buildinpublic", "build_in_public", "facebookads", "marketresearch",
    "juststart", "just_start", "advertising", "digitalagency", "funnel",
    "copywriting", "coworking", "bootstrap", "growthhacking", "branding",
    "ux", "userexperience", "customersuccess", "salesforce", "hubspot",
    "marketingautomation", "contentcreation", "influencermarketing", "paidads",
    "googleads", "sem", "cpc", "roi", "analytics", "dataanalysis", "dropshipping",
    "smallbiz", "momandpop", "soloentrepreneur", "indiemaker", "microsaas",
    "mvp", "producthunt", "bettermarketing", "onlinebusiness", "ecom",
)

# sub 名黑名单 (垃圾/NSFW/泛主题 — 宁缺勿猜 — 入库排除)
BLOCK_SUB = {"announcements", "funny", "gaming", "askreddit", "pics", "aww",
             "worldnews", "todayilearned", "videos", "politics", "nsfw", "gonewild",
             "memes", "dankmemes", "cryptocurrency", "wallstreetbets",
             "relationship_advice", "amitheasshole", "tifu"}


def _get(url: str, timeout: int = 25) -> dict | None:
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ 请求失败 {url[:90]}: {str(e)[:60]}")
        if "422" in str(e):
            time.sleep(15)  # 2026-09-02: 422 限流退避 — 重试一次 (大区间
                            # 扫描常被 422 打断 — 不加退避必中断)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "vibedollar-subcat/1.0"})
                r = urllib.request.urlopen(req, timeout=20)
                return json.loads(r.read())
            except Exception as e2:  # noqa: BLE001
                print(f"  ⚠️ 422 重试失败: {str(e2)[:50]}")
        return None


def _topic_hit(name: str) -> tuple[str, int]:
    """sub 名 → (命中关键词, 命中数) — 标注用 (2026-09-02 实测修: 短词 ≤3
    字符需词边界 — 4+ 子串 — 特异性可接受)。"""
    n = name.lower()
    hits = set()
    for k in TOPIC_KWS:
        if len(k) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", n):
                hits.add(k)
        elif k in n:
            hits.add(k)
    if not hits:
        return "", 0
    rep = max(hits, key=len)
    return rep, len(hits)


def scan(min_subs: int, max_subs: int, dry: bool = False,
         page_limit: int = 100, max_pages: int = 2000,
         interval: float = 4.0, after_start: int = 0,
         cursor_file: str = "") -> int:
    """游标翻页枚举 sub 目录 → 全量入库 (2026-09-02 实测: sort_type=
    created_utc&sort=asc + after 游标 → 零 422 — 不传 max_subscribers
    (大区间触发 422) — min_subscribers=下限过滤)。

    2026-09-09 (C 组 — 月度纯数据刷新): 限流重试加强 (422/空 → 3 次退避
    20s 递增, 仍失败才停 — 月度大扫不再一次 422 就中断); 停时打印
    "--after <游标>" 供断点续跑 (或配 --after-latest 自动续)。

    2026-09-12 (C6 小 sub 区间补全): 新增 `cursor_file` —— 独立游标文件,
    每拉完一页即落盘。**不能对 500–5k 区间用 `--after-latest`**: 那个游标取自
    整表 MAX(created_utc) (≥5k 区间已扫到 2026-07), 会让本次枚举直接跳到最新、
    跳过整个区间。走到末尾时打印 "✅ 枚举到末尾" 供看守进程判完成。
    """
    from vibedollar_v2.pipeline import post_store
    added = skipped = 0
    after = after_start
    page = 0
    done = False
    if cursor_file and not after:
        try:
            with open(cursor_file, "r", encoding="utf-8") as f:
                after = int((f.read() or "0").strip() or 0)
            if after:
                print(f"  --cursor-file 续跑: 游标 {after}"
                      f" ({time.strftime('%Y-%m-%d', time.localtime(after))})")
        except Exception:  # noqa: BLE001 — 无文件/坏内容 → 从头
            after = 0
    try:
        while page < max_pages:
            url = (f"{ENDPOINT}/subreddits/search?min_subscribers={min_subs}"
                   f"&limit={page_limit}&sort_type=created_utc&sort=asc")
            if after > 0:
                url += f"&after={after}"
            if max_subs and max_subs < 10 ** 9:
                url += f"&max_subscribers={max_subs}"
            d = _get(url)
            if not d or not d.get("data"):
                # 2026-09-09: 3 次退避 (20/40/60s) — 仍失败才停 (可续跑)
                got = False
                for _attempt in (20, 40, 60):
                    print(f"  页 {page+1}: 限流/空 — sleep {_attempt}s 重试...")
                    time.sleep(_attempt)
                    d = _get(url)
                    if d and d.get("data"):
                        got = True
                        break
                if not got:
                    print(f"  页 {page+1}: 3 次重试仍失败 — 停 (已 {page} 页)"
                          f" — 续跑加 --after {after} 或 --after-latest")
                    break
            rows = d["data"]
            if not rows:
                done = True
                break  # 拉完
            after = int(rows[-1].get("created_utc") or 0)
            page += 1
            page_rows: list[dict] = []
            for r in rows:
                name = str(r.get("display_name") or "").strip()
                subs = int(r.get("subscribers") or 0)
                if not name or name.lower() in BLOCK_SUB or r.get("over18"):
                    skipped += 1
                    continue
                kw, score = _topic_hit(name)
                meta = r.get("_meta") or {}
                num_posts = int(meta.get("num_posts") or -1)
                pub_desc = str(r.get("public_description") or "")[:2000]
                act = r.get("active_user_count")
                act = int(act) if isinstance(act, int) else -1
                page_rows.append({
                    "display_name": name, "subscribers": subs,
                    "active_users": act, "num_posts": num_posts,
                    "public_description": pub_desc,
                    "created_utc": int(r.get("created_utc") or 0),
                    "over18": 1 if r.get("over18") else 0,
                    "topic_kw": kw, "topic_score": score,
                })
            if not dry:
                post_store.catalog_upsert(page_rows)
            added += len(page_rows)
            if cursor_file:
                # 每页落盘 (页级幂等 upsert — 崩了最多重做一页)
                try:
                    with open(cursor_file, "w", encoding="utf-8") as f:
                        f.write(str(after))
                except Exception:  # noqa: BLE001
                    pass
            if page % 25 == 0 or page == 1:
                print(f"  页 {page}: 本页 {len(page_rows)} 入库 — 累计 {added}"
                      f" (游标 {after} — {time.strftime('%H:%M:%S')})")
            time.sleep(interval)
    finally:
        pass
    print(f"\n目录扫描: 新增/更新 {added} | 跳过 {skipped}"
          + (" (dry-run)" if dry else "")
          + f" (游标 {page} 页 — subs {min_subs}-{max_subs})"
          + ("  ✅ 枚举到末尾" if done else f"  ⏸ 未到末尾, 续跑游标 {after}"))
    return added


def verify(limit: int = 200) -> int:
    """试拉目录内未验证 sub 的 90 天帖量 (fetch_subreddit_posts 复用 —
    帖量密度实证 — 防目录里有名无实)。"""
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    # 主库直读 (未验证 sub — 标注分降序)
    c = post_store._conn()
    try:
        rows = c.execute(
            "SELECT display_name FROM sub_catalog WHERE fetched=0 "
            "ORDER BY topic_score DESC, subscribers DESC LIMIT ?",
            (limit,)).fetchall()
    finally:
        c.close()
    if not rows:
        print("无待验证 sub (全 fetched)")
        return 0
    n = 0
    for (name,) in rows:
        try:
            posts = prov.fetch_subreddit_posts(name, limit=100, days=90)
            cnt = len(posts or [])
            post_store.catalog_mark_fetched(name, cnt)
            print(f"  ✅ r/{name}: 90d 抽样 {cnt} 帖")
            n += 1
        except Exception as e:  # noqa: BLE001
            post_store.catalog_mark_fetched(name, -2)
            print(f"  ⚠️ r/{name} 拉取失败: {str(e)[:50]}")
        time.sleep(1.5)
    print(f"\n验证 {n} 个 sub")
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="sub_catalog — 全量注册表枚举")
    ap.add_argument("--scan", action="store_true", help="枚举入库 (游标翻页)")
    ap.add_argument("--min", type=int, default=5000, help="最小订阅数")
    ap.add_argument("--max", type=int, default=0,
                    help="最大订阅数 (可选收窄 — 默认 0=不限制)")
    ap.add_argument("--after", type=int, default=0,
                    help="created_utc 游标起点 (断点续跑 — 默认 0 从头)")
    ap.add_argument("--after-latest", action="store_true",
                    help="2026-09-09: 自动从 sub_catalog MAX(created_utc) 续扫"
                         " (月度增量刷新 — 补新 sub + upsert 刷新已有行体量;"
                         " 幂等, 断点续跑天然支持)")
    ap.add_argument("--pages", type=int, default=2000, help="页数上限")
    ap.add_argument("--interval", type=float, default=4.0,
                    help="翻页间隔秒 (实测 4s 稳 — VPS 严可加大)")
    ap.add_argument("--cursor-file", default="",
                    help="C6 (2026-09-12): 独立游标文件 — 每页落盘, 断点续跑"
                         " (500–5k 区间**不要**用 --after-latest: 整表 MAX 会让它跳过整个区间)")
    ap.add_argument("--dry-run", action="store_true", help="只看不写")
    ap.add_argument("--verify", action="store_true", help="试拉验证帖量")
    ap.add_argument("--top", type=int, default=0, help="看 top N 候选 (score)")
    ap.add_argument("--list", action="store_true", help="列目录")
    ap.add_argument("--kw", default="", help="按标注关键词过滤 (单个)")
    args = ap.parse_args()

    if args.scan:
        after_start = args.after
        if args.after_latest:
            # 2026-09-09: 自动读水位续扫 (月度增量) — 从当前 MAX 起, 扫到最新
            from vibedollar_v2.pipeline import post_store
            _c = post_store._conn()
            try:
                _r = _c.execute("SELECT MAX(created_utc) FROM sub_catalog").fetchone()
                after_start = int(_r[0] or 0) if _r else 0
            finally:
                _c.close()
            print(f"  --after-latest: 游标起点 = {after_start}"
                  f" ({time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(after_start))})")
        scan(args.min, args.max, dry=args.dry_run,
             max_pages=args.pages, interval=args.interval,
             after_start=after_start, cursor_file=args.cursor_file)
        return
    if args.verify:
        verify()
        return
    from vibedollar_v2.pipeline import post_store
    if args.list or args.top:
        for r in post_store.catalog_list(kw=args.kw, top=args.top):
            print(f"  r/{r['display_name']:<28} subs={r['subscribers']:<9} "
                  f"kw={r['topic_kw'] or '-':<15} score={r['topic_score']} "
                  f"posts={r['num_posts']} "
                  f"90d={r['posts_90d'] if r['fetched'] else '未验'}")


if __name__ == "__main__":
    main()
