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

# 模块级防遮蔽 (2026-09-02): scripts/inspect.py 遮蔽标准库 — verify import
# providers → dataclasses → inspect 崩 — 移除脚本目录 (只用 ROOT 依赖)
import os as _os_sc
_HERE_SC = _os_sc.path.dirname(_os_sc.path.abspath(__file__))
if _HERE_SC in sys.path:
    sys.path.remove(_HERE_SC)

def _load_marketing_db():
    """marketing_db 惰性加载 (防遮蔽后同目录 — importlib — 2026-09-02)。"""
    import importlib.util as _iu
    _spec = _iu.spec_from_file_location(
        "marketing_db", os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "marketing_db.py"))
    _m = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(_m)
    return _m


ENDPOINT = "https://arctic-shift.photon-reddit.com/api"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
}

# 营销相关话题关键词 (sub 名命中 — 需求信号垂直社区)
# 对齐 L1/L2 扩池目标: SaaS/小企业/营销/增长/独立开发/垂直工具
# 2026-09-02 实测补: 覆盖 L1 27 全部 (buildinpublic/facebookads/sidehustle/
# marketresearch/juststart 等) — 防漏扩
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
    """sub 名 → (命中关键词, 命中数) — 小写规范化匹配。

    2026-09-02 实测修: sub 名多为连写/驼峰 (SaaS/StartUpIndia/Emailmarketing)
    — 分词脆弱 (驼峰转换破坏 SaaS→sa_as)。简化: 直接小写原名子串匹配 —
    短词 (≤3 字符: ai/api/crm/b2b/ppc/seo) 需词边界 (前后非字母 — 独立词
    罕见 → 几乎不命中 — 防 ai 海啸 — 主 ai sub 由 L1/长词覆盖);
    4+ 字符词子串即可 (email/sales/startup/product 特异性可接受 —
    productivity 误命中 product 属轻微 — topic_score 排序可容忍)。
    返回 (代表词, 命中数) — 0 = 非营销 (宁缺勿猜 — 防噪音目录)。"""
    n = name.lower()
    hits = set()
    for k in TOPIC_KWS:
        if len(k) <= 3:
            # 超短词 (ai/api/...): 需独立词边界 — 防 Mains/Staiy 海啸
            if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", n):
                hits.add(k)
        elif k in n:
            # 4+ 字符: 子串 (SaaS 模式 sub 名 — 特异性可接受)
            hits.add(k)
    if not hits:
        return "", 0
    rep = max(hits, key=len)
    return rep, len(hits)


def scan(min_subs: int, max_subs: int, dry: bool = False,
         page_limit: int = 100, max_pages: int = 2000,
         interval: float = 4.0, after_start: int = 0) -> int:
    """游标翻页枚举 sub 目录 → 营销关键词过滤 → 入库 sub_catalog。

    2026-09-02 实测 (本地长程): subreddits/search 用
    【sort_type=created_utc&sort=asc + after 游标】(after=上页末 created_utc)
    → 每页只查游标后 sub — 请求轻量稳定 — 25 页 × 100 = 2500 sub 连续
    零 422 (4s 间隔)。原 min/max_subscribers 区间收缩大区间即 422 (免费层
    — 扫描成本随区间 — 脆弱)。sub 清单不需即时 — 慢速游标翻完 5000+
    订阅全量即可 (相对完整 — 一次拉取后续增量更新)。"""
    import importlib.util as _iu_md
    _spec_md = _iu_md.spec_from_file_location(
        "marketing_db", _os_sc.path.join(
            _os_sc.path.dirname(_os_sc.path.abspath(__file__)),
            "marketing_db.py"))
    _mdb = _iu_md.module_from_spec(_spec_md)
    _spec_md.loader.exec_module(_mdb)
    _mdb.init_db()
    mk = _md.connect()
    added = skipped = 0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    after = after_start  # created_utc asc 游标起点 (断点续跑用 --after)
    page = 0
    try:
        while page < max_pages:
            # 2026-09-02 实测: 游标方案【不传 max_subscribers】— created_utc
            # asc 每页只查游标后 sub (轻量) — max_subscribers 大区间 (如
            # 5k-50万) 触发 422 (免费层区间扫描成本) — 游标天然无区间。
            # min_subscribers=下限过滤 (≥5k 保质量); 可选 max 用户显式收窄。
            # after=0 无效 (Arctic 400) — 首轮不拼 after (从最早 sub 开始)
            url = (f"{ENDPOINT}/subreddits/search?min_subscribers={min_subs}"
                   f"&limit={page_limit}&sort_type=created_utc&sort=asc")
            if after > 0:
                url += f"&after={after}"
            if max_subs and max_subs < 10 ** 9:
                url += f"&max_subscribers={max_subs}"
            d = _get(url)
            if not d or not d.get("data"):
                # 422/空: sleep 15 重试一次 (免费层限流 — 实测游标方案少触发)
                print(f"  页 {page+1}: 限流/空 — sleep 15s 重试...")
                time.sleep(15)
                d = _get(url)
                if not d or not d.get("data"):
                    print(f"  页 {page+1}: 重试仍失败 — 停 (已 {page} 页)"
                          f" — 续跑加 --after {after}")
                    break
            rows = d["data"]
            if not rows:
                break  # 拉完
            after = int(rows[-1].get("created_utc") or 0)  # 游标推进
            page += 1
            page_added = 0
            for r in rows:
                name = str(r.get("display_name") or "").strip()
                subs = int(r.get("subscribers") or 0)
                if not name or name.lower() in BLOCK_SUB or r.get("over18"):
                    skipped += 1
                    continue
                # 2026-09-03 定稿: 去营销词过滤 — 全量入库 (注册表 — 客户
                # 各行业) — topic_kw 降级为标注 (仅供参考 — 不挡入库)
                kw, score = _topic_hit(name)
                meta = r.get("_meta") or {}
                num_posts = int(meta.get("num_posts") or -1)
                pub_desc = str(r.get("public_description") or "")[:2000]
                act = r.get("active_user_count")
                act = int(act) if isinstance(act, int) else -1
                if dry:
                    print(f"  [dry] r/{name} subs={subs} posts={num_posts} "
                          f"kw={kw or '-'}")
                    page_added += 1
                    continue
                mk.execute(
                    "INSERT INTO sub_catalog (display_name, subscribers, "
                    "active_users, num_posts, public_description, created_utc, "
                    "over18, topic_kw, topic_score, fetched, listed_at, "
                    "updated_at) VALUES (?,?,?,?,?,?,?,?,?,0,?,?) "
                    "ON CONFLICT(display_name) DO UPDATE SET subscribers="
                    "excluded.subscribers, active_users=excluded.active_users, "
                    "num_posts=excluded.num_posts, public_description=excluded."
                    "public_description, topic_kw=excluded.topic_kw, "
                    "topic_score=excluded.topic_score, updated_at=excluded."
                    "updated_at",
                    (name, subs, act, num_posts, pub_desc,
                     int(r.get("created_utc") or 0),
                     1 if r.get("over18") else 0, kw, score, now, now))
                page_added += 1
            added += page_added
            if not dry:
                mk.commit()
            if page % 25 == 0 or page == 1:
                print(f"  页 {page}: 本页 {page_added} 入库 — 累计 {added}"
                      f" (游标 {after} — {time.strftime('%H:%M:%S')})")
            time.sleep(interval)  # 限流间隔 (实测 4s 稳 — VPS 严可加大)
    finally:
        if not dry:
            mk.commit()
        mk.close()
    print(f"\n目录扫描: 新增/更新 {added} | 跳过 {skipped}"
          + (" (dry-run)" if dry else "")
          + f" (游标 {page} 页 — subs {min_subs}-{max_subs})")
    return added


def verify(limit: int = 200) -> int:
    """试拉目录内未验证 sub 的 90 天帖量 (fetch_subreddit_posts 复用 —
    帖量密度实证 — 防目录里有名无实)。"""
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    _md = _load_marketing_db()
    mk = _md.connect()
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
            mk = _md.connect()
            mk.execute(
                "UPDATE sub_catalog SET fetched=1, posts_90d=? WHERE "
                "display_name=?", (cnt, name))
            mk.commit()
            mk.close()
            print(f"  ✅ r/{name}: 90d 抽样 {cnt} 帖")
            n += 1
        except Exception as e:  # noqa: BLE001
            mk = _md.connect()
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
    ap.add_argument("--scan", action="store_true", help="枚举+过滤入库 (游标翻页)")
    ap.add_argument("--min", type=int, default=5000, help="最小订阅数")
    ap.add_argument("--max", type=int, default=0,
                    help="最大订阅数 (可选收窄 — 默认 0=不限制 — 游标天然翻完)")
    ap.add_argument("--after", type=int, default=0,
                    help="created_utc 游标起点 (断点续跑 — 默认 0 从头)")
    ap.add_argument("--pages", type=int, default=2000, help="页数上限")
    ap.add_argument("--interval", type=float, default=4.0,
                    help="翻页间隔秒 (实测 4s 稳 — VPS 严可加大)")
    ap.add_argument("--dry-run", action="store_true", help="只看不写")
    ap.add_argument("--verify", action="store_true", help="试拉验证帖量")
    ap.add_argument("--top", type=int, default=0, help="看 top N 候选 (score)")
    ap.add_argument("--list", action="store_true", help="列目录")
    ap.add_argument("--kw", default="", help="按关键词过滤 (逗号)")
    args = ap.parse_args()

    if args.scan:
        scan(args.min, args.max, dry=args.dry_run,
             max_pages=args.pages, interval=args.interval,
             after_start=args.after)
        return
    if args.verify:
        verify()
        return
    _md = _load_marketing_db()
    _md.init_db()
    mk = _md.connect()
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
