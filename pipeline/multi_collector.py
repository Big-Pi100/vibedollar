# DEPRECATED (2026-08-28): v1 旧采集管线 — 已被 v3 词搜+sub_pull 取代; 保留作后备通道, 无调度
#!/usr/bin/env python3
"""多渠道并行采集调度器 (v2.8)

核心: 多通道并行 → 去重合并 → 交叉验证

采集流程 (每关键词):
  1. 全局搜索: AnySearch + Xpoz + RedditApis (有全局搜索能力的通道) 并行搜帖子/评论
  2. Sub 深采: ArcticShift 按 sub 拉帖子 (无全局搜索的通道)
  3. 评论深采: 对入库帖子用 ArcticShift 拉评论 (评论=线索资产)
  4. 去重合并: source_id/url 去重, 多通道交叉验证 (同帖多源 → 取字段最全的)
  5. 写库: 复用 collector.save_results_to_db

交叉验证逻辑:
  - 同帖多通道命中 → 标记 source=multi (可信度高)
  - 单通道命中 → source=单通道名
"""
import time
import sqlite3
from pathlib import Path

from pipeline.providers import get_providers, BaseProvider

# 高频需求 subreddit (ArcticShift 深采用, 从采集词/常见需求话题归纳)
HIGH_SIGNAL_SUBREDDITS = [
    "ExperiencedDevs", "startups", "SaaS", "Entrepreneur", "smallbusiness",
    "productivity", "digitalnomad", "freelance", "webdev", "programming",
    "remotework", "cscareerquestions", "marketing", "content_marketing",
    "indiehackers", "selfhosted", "Notion", "ObsidianMD", "Evernote",
    "Procrastination", "adhd_anxiety", "mentalhealth",
]


def cross_validate(items: list[dict]) -> list[dict]:
    """多通道交叉验证: 同 url 多源命中 → 合并 (取字段最全), 标记 source。

    Args:
        items: 各通道返回的帖子 dict 列表 (含 provider 来源标记)
    Returns:
        去重+合并后的帖子列表
    """
    merged: dict[str, dict] = {}
    for it in items:
        url = it.get("url") or it.get("source_id", "")
        if not url:
            continue
        if url in merged:
            # 多源命中: 合并字段 (取非空), 标记 multi
            exist = merged[url]
            for k, v in it.items():
                if v and not exist.get(k):
                    exist[k] = v
            exist["_multi_source"] = True
        else:
            it["_multi_source"] = False
            merged[url] = it
    return list(merged.values())


def run_multi_channel(keyword: str, limit: int = 10,
                      providers: list[BaseProvider] = None,
                      include_sub_deep: bool = True) -> list[dict]:
    """单关键词多渠道并行采集。

    Args:
        keyword: 搜索关键词
        limit: 每通道返回上限
        providers: 启用通道列表 (默认全部)
        include_sub_deep: 是否用 ArcticShift 深采 high-signal subs
    Returns:
        去重合并后的帖子 dict 列表 (含 _multi_source 标记)
    """
    providers = providers or get_providers()
    all_items: list[dict] = []

    # 1. 全局搜索通道并行 (AnySearch + Xpoz + RedditApis)
    for p in providers:
        if not p.enabled:
            continue
        try:
            posts = p.search_posts(keyword, limit)
            for x in posts:
                x["_provider"] = p.name
            all_items.extend(posts)
            time.sleep(0.3)  # 限流缓冲
        except Exception:  # noqa: BLE001 — 单通道失败不影响其他
            pass

    # 2. Sub 深采 (ArcticShift: 按 sub 拉帖子, 无全局搜索)
    if include_sub_deep:
        for p in providers:
            if not p.enabled or p.name != "arctic_shift":
                continue
            # 只深采与该关键词相关的 sub (简化: 从关键词里找 sub 名)
            sub = _extract_subreddit(keyword)
            if sub:
                try:
                    posts = p.fetch_subreddit_posts(sub, limit)
                    for x in posts:
                        x["_provider"] = p.name
                    all_items.extend(posts)
                    time.sleep(0.3)
                except Exception:  # noqa: BLE001
                    pass
            break

    # 3. 去重 + 交叉验证
    return cross_validate(all_items)


def _extract_subreddit(keyword: str) -> str:
    """从关键词提取 subreddit 名 (r/xxx 格式), 无则用 HIGH_SIGNAL 匹配"""
    k = keyword.strip()
    if k.startswith("r/") or k.startswith("r\\"):
        return k.split("/")[1] if "/" in k else k[2:]
    # 关键词命中 high-signal sub 名
    k_lower = k.lower()
    for sub in HIGH_SIGNAL_SUBREDDITS:
        if sub.lower() in k_lower:
            return sub
    return ""


def collect_round(keywords: list[str] = None, limit: int = 5) -> dict:
    """多通道采集一轮 (多关键词)。

    Args:
        keywords: 关键词列表 (默认 load_keywords)
        limit: 每通道每词上限
    Returns:
        {total, new, providers: {name: {hits, errors}}}
    """
    from pipeline.collector import load_keywords, save_results_to_db
    kws = keywords or load_keywords()
    providers = get_providers()
    enabled = [p for p in providers if p.enabled]
    print(f"启用通道: {[p.name for p in enabled]}")

    total_new = 0
    for kw in kws:
        items = run_multi_channel(kw, limit=limit, providers=enabled)
        if items:
            n = save_results_to_db(items)
            if n:
                total_new += n
                print(f"  [{kw}] 新增 {n}")
        time.sleep(0.5)

    stats = {p.name: {"hits": p.hits, "errors": p.errors} for p in enabled}
    print(f"✅ 本轮新增 {total_new}, 通道统计: {stats}")
    return {"total_new": total_new, "providers": stats}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="多渠道并行采集")
    parser.add_argument("--limit", type=int, default=5, help="每通道每词上限")
    parser.add_argument("--keywords", type=str, default="", help="逗号分隔关键词 (默认全量)")
    args = parser.parse_args()
    kws = [k.strip() for k in args.keywords.split(",") if k.strip()] if args.keywords else None
    collect_round(keywords=kws, limit=args.limit)
