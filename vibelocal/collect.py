"""检索层 —— 只用 ArcticShift（免费、无需 key 的 Reddit 公开存档）。

复用仓库里那份踩过坑的实现（`pipeline/providers/arctic_shift_provider.py`），
它的约束是实测出来的，不是猜的：

  · `query` / `selftext` / `body` 参数 = 全表扫描，**必 422 超时**，代码里已禁用
  · `title` 必须**带 subreddit 锚点**，否则 API 直接 400
  · 大版块 + 大 limit + 无时间窗 → 必超时；实测只有「小版块 + limit≤5 + 时间窗」稳
  · 429 = 持久限流（要停手）；422 = 瞬时（退避重试）

因为「关键词 × 版块」的写法每个词都要一次请求、还很慢，本模块主路径改成
**按版块整轮扫**：一个版块一次请求拿一批近期帖子，相关性交给后面的 LLM 打分。
关键词定向搜索保留为补充路径，只在前几名版块上跑。

两次额外保护（对志愿者项目的基本礼貌）：
  1. 全局限速 220ms
  2. 整轮墙钟上限
"""
import threading
import time
import urllib.parse

from pipeline.providers import arctic_shift_provider as _arctic

ENDPOINT = _arctic.ENDPOINT

# 进程内全局节流
_MIN_INTERVAL = 0.22
_lock = threading.Lock()
_last_at = [0.0]


def _polite() -> None:
    with _lock:
        wait = _MIN_INTERVAL - (time.time() - _last_at[0])
        if wait > 0:
            time.sleep(wait)
        _last_at[0] = time.time()


def rate_limited() -> bool:
    """ArcticShift 回了 429 —— 本轮停手，下轮再来。"""
    return bool(_arctic._RATE_LIMITED)


def _sweep(provider, sub: str, limit: int, days: int) -> list[dict]:
    """拉一个版块近 N 天的帖子（1 次请求）。

    自己拼 URL 而不是调 provider.fetch_subreddit_posts，只是为了把重试成本
    压住（那边默认 3 次 × 15s，一个大版块能卡 45 秒）。
    """
    q = urllib.parse.quote(sub)
    after = int(time.time()) - days * 86400
    url = (f"{ENDPOINT}/posts/search?subreddit={q}"
           f"&limit={min(limit, 100)}&after={after}&sort=desc")
    data = _arctic._get(url, timeout=20, retries=2, wait_sec=5)
    if not data or not data.get("data"):
        return []
    out = []
    for p in data["data"]:
        title = p.get("title") or ""
        if title.startswith("[ Removed") or title.startswith("[ Deleted") or title == "[deleted]":
            continue
        if not p.get("author"):
            continue
        out.append(provider._post_to_dict(p, sub))
    return out


def collect(subreddits, keywords=None, deadline_sec=120.0,
            sweep_limit=60, sweep_days=14,
            max_subs=4, max_keywords=0, per_query=5) -> tuple[list[dict], dict]:
    """返回 (posts, meta)。posts 每条是 provider 的统一 dict（含 url/subreddit/author）。"""
    provider = _arctic.ArcticShiftProvider()
    posts: list[dict] = []
    seen_urls: set[str] = set()
    seen_sigs: set[str] = set()   # (作者, 标题) —— 同一人跨版转发只算一条
    meta = {"sweeps": 0, "kw_queries": 0, "empty": 0, "errors": 0,
            "stopped": "", "failed_subs": []}

    def _add(batch, tag=""):
        n = 0
        for p in batch:
            url = p.get("url") or ""
            if not url or url in seen_urls:
                continue
            sig = f"{p.get('author','')}|{(p.get('title') or '').strip().lower()[:80]}"
            if sig in seen_sigs:
                continue
            seen_urls.add(url)
            seen_sigs.add(sig)
            if tag:
                p["keyword"] = tag
            posts.append(p)
            n += 1
        return n

    subs = [s for s in (subreddits or []) if s][:max_subs]
    if not subs:
        meta["stopped"] = "no subreddits"
        return [], meta

    t_end = time.time() + deadline_sec
    errors_before = provider.errors

    # ── 主路径：逐版块整轮扫 ──
    for sub in subs:
        if time.time() > t_end:
            meta["stopped"] = "deadline"
            break
        if rate_limited():
            meta["stopped"] = "rate_limited"
            break
        _polite()
        batch = _sweep(provider, sub, sweep_limit, sweep_days)
        meta["sweeps"] += 1
        if not batch:
            meta["empty"] += 1
            meta["failed_subs"].append(sub)
            continue
        _add(batch)

    # ── 补充：前两名版块上跑关键词定向搜索 ──
    kws = [k for k in (keywords or []) if k][:max_keywords]
    if kws and not meta["stopped"]:
        for kw in kws:
            for sub in subs[:2]:
                if time.time() > t_end:
                    meta["stopped"] = "deadline"
                    break
                if rate_limited():
                    meta["stopped"] = "rate_limited"
                    break
                if sub in meta["failed_subs"]:
                    continue
                _polite()
                batch = provider.search_by_query(sub, kw, limit=per_query)
                meta["kw_queries"] += 1
                if batch:
                    _add(batch, tag=kw)
            if meta["stopped"]:
                break

    meta["errors"] = provider.errors - errors_before
    return posts, meta
