#!/usr/bin/env python3
"""sub_catalog — 数据驱动扩池 sub 目录工具 (2026-09-02 rereview B)。

背景: 原 L1 27 sub / 行业矩阵 = 知识驱动 (人工 + LLM 行业→sub) — 有盲猜
成分。Arctic Shift 实测 (rereview): /api/subreddits/search 支持
  ?min_subscribers=X&max_subscribers=Y&limit=N&sort_type=subscribers
  → 按订阅数区间枚举全量 sub 目录 (真实数据 — 非盲猜)。
本工具: 枚举 → 营销关键词过滤 → 落 sub_catalog 表 → (可选)试拉验证帖量。

用法 (VPS — 营销相关 mid 量级 5k-500k):
  python scripts/sub_catalog.py --min 5000 --max 500000 --scan   # 枚举+过滤入库
  python scripts/sub_catalog.py --verify                       # 试拉目录内未验证 sub 帖量
  python scripts/sub_catalog.py --top N                        # 看 top N 候选 (topic_score)
  python scripts/sub_catalog.py --list --kw saas,marketing     # 按词看
输出: sub_catalog 表 (marketing.db) — 后续手动/自动选入 expand_post_store L2。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
}

# 营销相关话题关键词 (sub 名命中 — 需求信号垂直社区)
# 对齐 L1/L2 扩池目标: SaaS/小企业/营销/增长/独立开发/垂直工具
TOPIC_KWS = (
    "saas", "smallbusiness", "small_business", "startup", "startups", "entrepreneur",
    "marketing", "digitalmarketing", "b2b", "growth", "sales", "seo", "ppc",
    "leadgen", "lead_generation", "indiehacker", "sideproject", "side_hustle",
    "freelanc", "webdev", "nocode", "no_code", "product", "crm", "emailmarket",
    "automation", "api", "ai", "chatbot", "ecommerce", "shopify", "saasmarketing",
    "contentmarket", "socialmedia", "affiliate", "onlinemarketing",
    "email", "coldemail", "outreach", "landingpage", "conversion",
)

# sub 名黑名单 (垃圾/NSFW/泛主题 — 宁缺勿猜)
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
    """sub 名 → (命中关键词, 命中数) — 小写规范化匹配。"""
    n = re.sub(r"[^a-z0-9]", "", name.lower())
    hits = [k for k in TOPIC_KWS if k in n]
    # 取最长命中作代表 (防 email 命中 emailmarket 噪音 — 宁缺勿猜)
    rep = max(hits, key=len) if hits else ""
    return rep, len(hits)


def scan(min_subs: int, max_subs: int, dry: bool = False) -> int:
    """按订阅数区间枚举 sub 目录 → 营销关键词过滤 → 入库 sub_catalog。

    翻页: sort_type=subscribers&sort=desc — 用每页最后一个 subscribers 做
    max 下界推进 (Arctic 无游标 — 分页用区间收缩)。"""
    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    added = skipped = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cur_max = max_subs
    page = 0
    try:
        while cur_max > min_subs and page < 200:  # 页数上限保护
            url = (f"{ENDPOINT}/subreddits/search?min_subscribers={min_subs}"
                   f"&max_subscribers={cur_max}&limit=100"
                   f"&sort_type=subscribers&sort=desc")
            d = _get(url)
            if not d or not d.get("data"):
                break
            rows = d["data"]
            if not rows:
                break
            # 本页最低 subscribers → 下轮 max (区间推进)
            page_low = min(int(r.get("subscribers") or 0) for r in rows)
            cur_max = page_low - 1 if page_low > min_subs else min_subs
            page += 1
            for r in rows:
                name = str(r.get("display_name") or "").strip()
                subs = int(r.get("subscribers") or 0)
                if not name or name.lower() in BLOCK_SUB or r.get("over18"):
                    skipped += 1
                    continue
                kw, score = _topic_hit(name)
                if score == 0:
                    skipped += 1  # 非营销话题 — 不入目录 (宁缺勿猜)
                    continue
                if dry:
                    print(f"  [dry] r/{name} subs={subs} kw={kw} score={score}")
                    added += 1
                    continue
                mk.execute(
                    "INSERT INTO sub_catalog (display_name, subscribers, "
                    "created_utc, over18, topic_kw, topic_score, fetched, "
                    "listed_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?) "
                    "ON CONFLICT(display_name) DO UPDATE SET subscribers="
                    "excluded.subscribers, topic_kw=excluded.topic_kw, "
                    "topic_score=excluded.topic_score, updated_at=excluded."
                    "updated_at",
                    (name, subs, int(r.get("created_utc") or 0),
                     1 if r.get("over18") else 0, kw, score, now, now))
                added += 1
            if dry:
                continue
            mk.commit()
            print(f"  页 {page}: 入库 {added} 累计 (本页低点 {cur_max})")
            time.sleep(1.2)  # 限流 (Arctic 免费 — 慢但稳)
    finally:
        if not dry:
            mk.commit()
        mk.close()
    print(f"\n目录扫描: 新增/更新 {added} | 跳过 {skipped}"
          + (" (dry-run)" if dry else "") + f" (区间 {min_subs}-{max_subs})")
    return added


def verify(limit: int = 200) -> int:
    """试拉目录内未验证 sub 的 90 天帖量 (fetch_subreddit_posts 复用 —
    帖量密度实证 — 防目录里有名无实)。"""
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    import marketing_db
    mk = marketing_db.connect()
    try:
        rows = mk.execute(
            "SELECT display_name FROM sub_catalog WHERE fetched=0 "
            "ORDER BY topic_score DESC, subscribers DESC LIMIT ?",
            (limit,)).fetchall()
    finally:
        mk.close()
    if not rows:
        print("无待验证 sub (全 fetched)")
        return 0
    n = 0
    for (name,) in rows:
        try:
            posts = prov.fetch_subreddit_posts(name, limit=100, days=90)
            cnt = len(posts or [])
            mk = marketing_db.connect()
            mk.execute(
                "UPDATE sub_catalog SET fetched=1, posts_90d=? WHERE "
                "display_name=?", (cnt, name))
            mk.commit()
            mk.close()
            print(f"  ✅ r/{name}: 90d 抽样 {cnt} 帖")
            n += 1
        except Exception as e:  # noqa: BLE001
            mk = marketing_db.connect()
            mk.execute(
                "UPDATE sub_catalog SET fetched=1, posts_90d=-2 WHERE "
                "display_name=?", (name,))
            mk.commit()
            mk.close()
            print(f"  ⚠️ r/{name} 拉取失败: {str(e)[:50]}")
        time.sleep(1.5)
    print(f"\n验证 {n} 个 sub")
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="sub_catalog — 数据驱动扩池目录")
    ap.add_argument("--scan", action="store_true", help="枚举+过滤入库")
    ap.add_argument("--min", type=int, default=5000, help="最小订阅数")
    ap.add_argument("--max", type=int, default=500000, help="最大订阅数")
    ap.add_argument("--dry-run", action="store_true", help="只看不写")
    ap.add_argument("--verify", action="store_true", help="试拉验证帖量")
    ap.add_argument("--top", type=int, default=0, help="看 top N 候选 (score)")
    ap.add_argument("--list", action="store_true", help="列目录")
    ap.add_argument("--kw", default="", help="按关键词过滤 (逗号)")
    args = ap.parse_args()

    if args.scan:
        scan(args.min, args.max, dry=args.dry_run)
        return
    if args.verify:
        verify()
        return
    import marketing_db
    marketing_db.init_db()
    mk = marketing_db.connect()
    try:
        if args.list or args.top:
            q = ("SELECT display_name, subscribers, topic_kw, topic_score, "
                 "fetched, posts_90d FROM sub_catalog")
            conds, params = [], []
            if args.kw:
                kws = [k.strip() for k in args.kw.split(",") if k.strip()]
                ph = ",".join("?" * len(kws))
                conds.append(f"topic_kw IN ({ph})")
                params.extend(kws)
            if conds:
                q += " WHERE " + " AND ".join(conds)
            q += " ORDER BY topic_score DESC, subscribers DESC"
            if args.top:
                q += f" LIMIT {int(args.top)}"
            for r in mk.execute(q, params).fetchall():
                print(f"  r/{r['display_name']:<28} subs={r['subscribers']:<9} "
                      f"kw={r['topic_kw'] or '-':<15} score={r['topic_score']} "
                      f"90d={r['posts_90d'] if r['fetched'] else '未验'}")
    finally:
        mk.close()


if __name__ == "__main__":
    main()
