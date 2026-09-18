"""M1: RedditCollector — keywords → structured Reddit posts"""

import re
from pathlib import Path

from pipeline.config import Config
from pipeline.search import anysearch, parse_search_results
from pipeline.models import RedditPost

# v2.3 (9.8 诊断建议③): 最近一次搜索源状态 — 区分「搜索源失败」与「确实无结果」
#   "ok"            正常返回结果
#   "source_failed" ArcticShift+AnySearch 全部失败 (限流/宕机)
#   "empty"         搜索源正常但无匹配结果 (真实无结果)
last_status: dict = {"status": "ok", "detail": ""}


def _set_status(status: str, detail: str = "") -> None:
    last_status["status"] = status
    last_status["detail"] = detail


def collect_reddit(
    keywords: str | list[str],
    config: Config | None = None,
    max_results: int = 10,
    reddit_only: bool = True,
    deadline: float | None = None,
) -> list[RedditPost]:
    """按关键词搜索 Reddit，返回结构化帖子列表。

    v2.9 (A+B 修复): 优先 ArcticShift 联网搜索 (免费无限, 无配额瓶颈),
    失败/空结果才 fallback 到 AnySearch (配额受限, 但有全局关键词搜索能力)。

    v2.5: deadline 参数 — 透传给 _collect_via_arctic_shift (总耗时上限,
    9.10 问题③: 防止单轮 29-38s 慢查询拖挂用户)。

    Args:
        keywords: 搜索关键词。字符串时直接搜索；列表时取前3个用 OR 合并
        config: 配置（为None时自动创建）
        max_results: 每搜索返回的最大结果数
        reddit_only: 是否只搜 Reddit

    Returns:
        解析后的 RedditPost 列表
    """
    # ── v3.4: Prowlo 优先 (MCP 实时全文搜索, 每词 10 条, 3s 快 — 解决召回瓶颈) ──
    # 无锚点搜 (relevance 排序能命中; 混入的无关帖由后续 LLM 打分过滤,
    # 且 returned 帖自带 subreddit 字段 — 比 match_subreddits 的泛锚点更准)
    try:
        import os as _os
        if _os.getenv("PROWLO_KEY"):
            from pipeline.providers.prowlo_provider import ProwloProvider
            _prowlo = ProwloProvider()
            kw_list = [kw.strip() for kw in
                       (keywords if isinstance(keywords, list) else [keywords]) if kw.strip()]
            _all = []
            for kw in kw_list:
                _r = _prowlo.search_posts(kw, max_results, "")
                if _r:
                    _all.extend(_r)
            if _all:
                # 去重 (多词可能命中同帖)
                _seen: set[str] = set()
                _dedup: list = []
                for _p in _all:
                    _u = _p.get("url", "")
                    if _u and _u in _seen:
                        continue
                    if _u:
                        _seen.add(_u)
                    _dedup.append(_p)
                _set_status("ok", f"prowlo {len(_dedup)} 帖")
                return [RedditPost(
                    title=p.get("title", ""), url=p.get("url", ""),
                    subreddit=p.get("subreddit", ""), author=p.get("author", ""),
                    score=p.get("score", 0), comments_count=p.get("comments_count", 0),
                    body=p.get("body", ""), comments=p.get("comments", []),
                ) for p in _dedup][:max_results]
            _set_status("empty", "prowlo 0 命中, 降级 ArcticShift")
    except Exception as e:  # noqa: BLE001 — prowlo 失败降级 ArcticShift
        _set_status("source_failed", f"prowlo 异常: {e}")

    # ── v2.9: ArcticShift 优先路径 (免费无限, 采集主力通道) ──
    try:
        arctic_posts = _collect_via_arctic_shift(keywords, max_results, deadline=deadline)
        if arctic_posts:
            _set_status("ok", f"arctic_shift {len(arctic_posts)} 帖")
            return arctic_posts[:max_results]
        # ArcticShift 返回空 → 可能限流或确实无结果, 降级 AnySearch 前先标记
        _set_status("empty", "arctic_shift 0 命中, 降级 AnySearch")
    except Exception as e:  # noqa: BLE001 — ArcticShift 失败降级 AnySearch
        _set_status("source_failed", f"arctic_shift 异常: {e}")
        print(f"    ⚠️ ArcticShift 采集失败, 降级 AnySearch: {e}")

    if config is None:
        import os
        work_dir = Path(__file__).parent.parent.parent
        key = os.getenv("DEEPSEEK_API_KEY", "")
        config = Config(deepseek_key=key, prompt_dir=work_dir / "prompts")

    # 合并关键词
    # v1.6 修复: list 模式改为「逐关键词独立搜索」再合并去重。
    # 旧实现把前 3 个词用 `"kw1" OR "kw2"` 拼成单 query 传给 AnySearch ——
    # AnySearch 把它当单一查询处理, 长 OR 串匹配率极低 (product 扩展实测 1 帖 vs 手写 19 帖)。
    # 独立搜索让每个词各自命中 (不同 subreddit/不同表达), 合并后覆盖更大。
    if isinstance(keywords, list):
        kw_list = [kw for kw in (k.strip() for k in keywords) if kw][:5]  # v3.4: 2→5 词 (prowlo 快, 多词多召回; 之前 2 词源头少)
        old_search_results = config.search_results
        # 每词分额: 总量=max_results, 词越少每词额度越大; 至少每词 1 帖
        config.search_results = max(1, max_results // max(1, len(kw_list)))
        try:
            all_sr = ""
            for kw in kw_list:
                all_sr += anysearch(kw, config, reddit_only=reddit_only) or ""
            parsed = parse_search_results(all_sr)
        finally:
            config.search_results = old_search_results
        # 按 url 去重 (不同关键词可能命中同一帖子)
        seen: set[str] = set()
        deduped: list[dict] = []
        for p in parsed:
            u = p.get("url", "")
            if u and u in seen:
                continue
            if u:
                seen.add(u)
            deduped.append(p)
        parsed = deduped
    else:
        merged = keywords
        # 备份并覆盖 search_results
        old_search_results = config.search_results
        config.search_results = max_results
        try:
            sr = anysearch(merged, config, reddit_only=reddit_only) or ""
            parsed = parse_search_results(sr)
        finally:
            config.search_results = old_search_results

    # 转换为 RedditPost 列表
    results: list[RedditPost] = []
    for p in parsed:
        results.append(RedditPost(
            title=p.get("title", ""),
            url=p.get("url", ""),
            subreddit=p.get("subreddit", ""),
            author=p.get("author", ""),
            score=p.get("score", 0),
            comments_count=p.get("comments_count", 0),
            body=p.get("body", ""),
            comments=p.get("comments", []),
        ))
    # 修复 anysearch 双搜索双倍返回 (reddit_only=True 对 reddit_post + reddit_comment
    # 各搜一次, 合并去重后最多接近 2×max_results 条): 返回前按 max_results 截断。
    # 额度内/超量两模式都受益 —— 单次返回量 ≤ max_results, 且不改变调用方契约。
    if results:
        _set_status("ok", f"anysearch {len(results)} 帖")
    else:
        _set_status("source_failed", "anysearch 0 命中 (配额耗尽或搜索源失败)")
    return results[:max_results]


def _collect_via_arctic_shift(keywords: str | list[str], max_results: int,
                              deadline: float | None = None) -> list[RedditPost]:
    """v2.0: 用 ArcticShift query 全文搜索 (title+selftext)。

    ArcticShift 的 query 参数 (title+selftext 全文搜索) 需要 subreddit 锚点:
      subreddit=X + query=关键词 → 真实关键词命中 (sub 只是搜索范围锚点, 非数据来源)
    用领域 sub 库 (DOMAIN_SUBS) 匹配候选锚点, 对每个锚点做 query 搜索, 合并去重。

    v2.5: deadline 参数 — 总耗时上限 (默认 20s), 超时截断返回已有结果
    (9.10 问题③: 单轮 29-38s 偏慢, 防止慢查询拖挂用户)。
    """
    from pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    from pipeline.domain_subs import match_subreddits

    p = ArcticShiftProvider()
    kw_list = [kw.strip() for kw in (keywords if isinstance(keywords, list) else [keywords]) if kw.strip()]
    if not kw_list:
        return []

    # v2.5: deadline 截止时间 (绝对时间戳); 默认 20s
    import time as _time
    if deadline is None:
        deadline = _time.time() + 20.0

    # 候选锚点: 领域库匹配 + r/ 显式提取
    candidates = match_subreddits(kw_list, top_n=8)
    # r/xxx 显式提取补充
    for kw in kw_list[:5]:
        m = re.search(r"r/([A-Za-z0-9_]+)", kw)
        if m and m.group(1).lower() not in {c.lower() for c in candidates}:
            candidates.append(m.group(1))
    # v2.5b: 领域库未命中时, 用关键词首词做 subreddit_prefix 搜索发现锚点
    # (roofing/meal prep 等垂直词领域库覆盖不到 — 之前直接 fallback AnySearch 16s+)
    if not candidates and kw_list:
        from pipeline.providers.arctic_shift_provider import ArcticShiftProvider as _ASP
        try:
            first_word = kw_list[0].split()[0][:20]  # 首词 (dog/roofing/meal...)
            discovered = _ASP().search_subreddits_by_prefix(first_word, limit=5)
            candidates = [d for d in discovered if d.lower() != "all"][:3]
        except Exception:  # noqa: BLE001 — 发现失败继续走 fallback
            candidates = []
    if not candidates:
        return []  # 领域库+前缀发现均未命中 → 不兜底 (诚实空结果, 由上层走 AnySearch)

    posts_out: list[RedditPost] = []
    seen_urls: set[str] = set()
    # 每个关键词对每个候选锚点做 query 全文搜索 (title+selftext)
    # v2.0: 只搜第 1 个关键词 × 前 3 锚点 (控制耗时); 命中立即返回
    for kw in kw_list[:1]:  # 只搜第 1 个关键词 (最高优先级)
        for sub in candidates[:3]:  # 最多 3 个锚点
            # v2.5: 总耗时上限检查 (超时截断, 返回已有结果)
            if _time.time() > deadline:
                return posts_out
            _time.sleep(1.0)  # 限速
            try:
                posts = p.search_by_query(sub, kw, limit=9,
                                          timeout=max(2, int(deadline - _time.time())))
            except Exception:  # noqa: BLE001 — 429/422 跳过该锚点
                continue
            for d in posts:
                url = d.get("url", "")
                if not url or url in seen_urls:
                    continue
                # v2.7 (9.12根因4): 多词查询按"命中词数"过滤弱匹配 — ArcticShift query
                # 是宽 OR 匹配, "crm for solo consultants" 会命中大量 solo 帖; 只保留
                # 命中 ≥2 个词 (crm+solo / solo+consultants) 的真实相关帖
                # v2.7b: 词边界匹配 (\\btool\\b 不匹配 tools; product 不匹配 productivity)
                # + 过滤停用词 (for/and/with 等无区分度)
                if len(kw.split()) >= 3:
                    _title_body = f"{d.get('title', '')} {d.get('selftext', '')}".lower()
                    _STOP = {"for", "and", "the", "with", "your", "you", "how", "what", "why", "are", "not", "get", "use", "new"}
                    _words = [w for w in kw.lower().split()
                              if len(w) >= 3 and w not in _STOP]
                    _hits = sum(1 for w in _words
                                if re.search(rf"\b{re.escape(w)}", _title_body))
                    if _hits < 2:
                        continue
                seen_urls.add(url)
                # 拉评论 (评论=线索) — v2.5: 只对前 max_results 帖拉 (评论拉取是主要耗时,
                # 9 帖×2s=18s; 前 N 帖×5评论=15 线索已够, 加快返回)
                comments = []
                if d.get("comments_count") and len(posts_out) < max_results:
                    pid = url.split("/comments/")[1].split("/")[0] if "/comments/" in url else ""
                    if pid:
                        if _time.time() > deadline:
                            break  # 超时: 跳过剩余评论拉取
                        _time.sleep(0.5)  # 评论请求限速
                        try:
                            comments = [{"author": c["author"], "text": c["text"]}
                                        for c in p.fetch_post_comments(
                                            pid, limit=5,
                                            timeout=max(2, int(deadline - _time.time())))]
                        except Exception:  # noqa: BLE001
                            comments = []
                posts_out.append(RedditPost(
                    title=d.get("title", ""),
                    url=url,
                    subreddit=d.get("subreddit", ""),
                    author=d.get("author", "").lstrip("u/"),
                    score=d.get("score", 0),
                    comments_count=d.get("comments_count", 0),
                    body=d.get("body", ""),
                    comments=comments,
                ))
                if len(posts_out) >= max_results:
                    return posts_out
    return posts_out
