#!/usr/bin/env python3
"""v2 多源搜索收集器 (方案 3.1/3.2 定稿)。

核心修复 (对比 v1):
1. 多源合并而非"第一个有结果就 return" (v1 bug: prowlo 有结果排挤 anysearch)
2. 排除前移: 搜索 → 排除已交付 → 剩余非空才打分 (B2)
3. 够量提前终止: 排除后凑够 max_results_eff → 停后续词 (P1-2)
4. 按 post id 去重 (C3)

用法 (v2 内):
    from pipeline.modules.reddit_collector import collect_multi_source
    posts = collect_multi_source(keywords, delivered_urls, max_results=10, deadline=...)
"""
import time
from typing import Callable

from pipeline.models import RedditPost

PER_PROVIDER_TIMEOUT = 25.0  # 单 provider 硬上限 (v2: 防单源拖死全流程, 实测 prowlo 可 43s+)
DEFAULT_DEADLINE = 45.0      # 全流程上限 (M3 30s 后留给搜索的余量)
MAX_ANCHORS = 6              # v3.1: 锚点数 3→6 (多锚点多候选, 兑现订阅承诺)
PULL_MULTIPLIER = 3          # v3.1: 拉帖量 max_results×3 (arctic 3条→更多候选)
ANCHOR_PULL_LIMIT = 50       # v3.1: 锚点拉帖 limit 固定 50 (实测稳定上限: 100 无收益)
ANCHOR_CONCURRENCY = 2       # v3.1: 锚点并发 2 (6 并发 → ArcticShift 422 风暴)

# ── 词级搜索缓存 (2026-08-18 用户方案: 共享词跨产品复用搜索) ──
# 多个产品共用一个 keyword 时, 每个订阅管线独立搜索 = 重复请求
# → 词 → 结果缓存 (24h TTL, 覆盖 SUB_RUN_INTERVAL=20h), 命中直接复用
# 数据是公开 Reddit 帖 (无跨用户隔离问题); 帖保留 search_keyword 字段 (归因不丢)
SEARCH_CACHE_TTL = 24 * 3600
SEARCH_CACHE_DB = None  # 延迟初始化 (与 sub_backend 同库)


def _cache_db():
    """词级搜索缓存 DB (2026-08-25 Y2 修复: db_conn 双后端 + 线程本地连接)。

    切 PG 后原 sqlite3.connect 写 SQLite 旧库 (数据分裂) — 改 db_conn()。
    PG 连接非线程安全 (词级并行 worker 线程调用) — 每线程独立连接 (threading.local)。

    2026-08-25 R9 修复 (连接泄漏): PG 模式【不缓存】— tls 缓存永不
    close = 池 getconn 不归还 → 多轮词搜池耗尽 (max 20) 全链路阻塞。
    PG: 每次 db_conn() + 调用方用完 close (归还池); SQLite: 保持 tls 缓存。
    """
    import threading
    global SEARCH_CACHE_DB
    from vibedollar_v2.pipeline.db import db_conn, is_pg
    if is_pg():
        return db_conn()  # 连接池 — 用完归还 (见 get/set 的 close)
    tls = getattr(_cache_db, "_tls", None)
    if tls is None:
        tls = threading.local()
        _cache_db._tls = tls
    conn = getattr(tls, "conn", None)
    if conn is not None:
        return conn
    conn = db_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS search_cache (
        keyword TEXT PRIMARY KEY, results_json TEXT, ts TEXT)""")
    conn.commit()
    tls.conn = conn
    return conn


def _get_search_cache(keyword: str) -> list | None:
    """读词缓存 (命中且 < TTL → 返回 dict 列表; 否则 None)。"""
    try:
        import json as _json
        from vibedollar_v2.pipeline.db import is_pg as _is_pg
        conn = _cache_db()
        try:
            row = conn.execute("SELECT results_json, ts FROM search_cache WHERE keyword=?",
                               (keyword,)).fetchone()
            if not row or not row[0]:
                return None
            try:
                ts = time.mktime(time.strptime(row[1], "%Y-%m-%d %H:%M:%S"))
                if time.time() - ts < SEARCH_CACHE_TTL:
                    data = _json.loads(row[0])
                    return data if isinstance(data, list) else None
            except (ValueError, _json.JSONDecodeError):
                pass
            return None
        finally:
            if _is_pg():
                conn.close()  # R9: PG 归还池 (tls 不缓存 — 防泄漏)
        try:
            ts = time.mktime(time.strptime(row[1], "%Y-%m-%d %H:%M:%S"))
            if time.time() - ts < SEARCH_CACHE_TTL:
                data = _json.loads(row[0])
                return data if isinstance(data, list) else None
        except (ValueError, _json.JSONDecodeError):
            pass
        return None
    except Exception:  # noqa: BLE001 — 缓存故障降级为真实搜索
        return None


def _set_search_cache(keyword: str, results: list) -> None:
    """写词缓存 (JSON 序列化 provider 原始 dict 列表, 含 search_keyword)。"""
    try:
        import json as _json
        if not results:
            return  # 空结果不缓存 (下次重搜, 防词永远命中空)
        from vibedollar_v2.pipeline.db import is_pg as _is_pg
        conn = _cache_db()
        try:
            # 2026-08-25 Y2 修复: OR REPLACE (SQLite 删旧插新) → IGNORE+UPDATE
            # 组合 (双后端 REPLACE 语义一致 — PG 兼容桥 OR REPLACE→DO NOTHING 会缓存死)
            conn.execute(
                "INSERT OR IGNORE INTO search_cache (keyword, results_json, ts) VALUES (?,?,?)",
                (keyword, _json.dumps(results, ensure_ascii=False),
                 time.strftime("%Y-%m-%d %H:%M:%S")))
            conn.execute(
                "UPDATE search_cache SET results_json=?, ts=? WHERE keyword=?",
                (_json.dumps(results, ensure_ascii=False),
                 time.strftime("%Y-%m-%d %H:%M:%S"), keyword))
            conn.commit()
        finally:
            if _is_pg():
                conn.close()  # R9: PG 归还池 (tls 不缓存 — 防泄漏)
    except Exception:  # noqa: BLE001
        pass


def _norm_post_id(url: str) -> str:
    """URL/permalink → Reddit post id (统一去重键, C3)。"""
    import re
    m = re.search(r"(?:reddit\.com/r/\w+/comments/|reddit:)([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else (url or "")


def _to_posts(items) -> list[RedditPost]:
    """provider 返回 (RedditPost 或 dict) 统一为 RedditPost (v2: 兼容两形态)。"""
    out = []
    for x in items:
        if isinstance(x, RedditPost):
            out.append(x)
        elif isinstance(x, dict):
            out.append(RedditPost(
                title=x.get("title", ""),
                url=x.get("url", ""),
                subreddit=x.get("subreddit", ""),
                author=x.get("author", ""),
                score=x.get("score", 0),
                comments_count=x.get("comments_count", 0),
                body=x.get("body", ""),
                comments=x.get("comments", []),
                search_keyword=x.get("search_keyword", ""),  # M0: per-帖归因
            ))
    return out


def _filter_by_keywords(items, keywords: list[str]) -> list:
    """本地关键词过滤 (v1 逻辑保留): title+body 含任一 kw 核心词才保留 (防垃圾进池)。

    v3.1: 精简 stop words — 去掉 software/app/small/team 等需求词 (用户词
    "wiki software" 的 software 被停用 → 只剩 wiki 匹配面窄的 bug 修复)。
    只保留真无区分度的功能词 (for/and/the/your/how 等)。
    """
    import re
    _STOP = {"for", "and", "the", "with", "your", "you", "how", "what", "why",
             "are", "not", "get", "use", "new"}
    out = []
    for x in items:
        if isinstance(x, dict):
            text = f"{x.get('title', '')} {x.get('body', '')}".lower()
        else:
            text = f"{x.title or ''} {x.body or ''}".lower()
        matched = False
        for kw in keywords:
            words = [w for w in kw.lower().split() if len(w) >= 3 and w not in _STOP]
            if any(re.search(rf"\b{re.escape(w)}", text) for w in words):
                matched = True
                break
        if matched:
            out.append(x)
    return out


def _dedup(posts: list[RedditPost]) -> list[RedditPost]:
    seen: set[str] = set()
    out = []
    for p in posts:
        pid = _norm_post_id(p.url)
        if pid and pid in seen:
            continue
        if pid:
            seen.add(pid)
        out.append(p)
    return out


def collect_multi_source(
    keywords: list[str],
    providers: list,
    max_results: int = 10,
    deadline: float | None = None,
    sub_anchors: list[dict] | None = None,
    on_progress: Callable[[str, list], None] | None = None,
) -> tuple[list[RedditPost], dict]:
    """多源并行搜索 → 合并去重 → 候选池。

    Args:
        keywords: M3/M-sub 产物
        providers: 已实例化的 provider 列表 (可插拔, 配置驱动)
        max_results: 目标交付量 (max_results_eff = min(套餐剩余, 此参数))
        deadline: 总耗时上限
        sub_anchors: M-sub 输出 ([{"sub":..., "size":...}]) — 供需要锚点的 provider
        on_progress: 每源完成后回调 (源名, 该源结果)

    Returns:
        (候选池, {source_status: {...}, source_stats: {...}})
    """
    if deadline is None:
        deadline = time.time() + 30.0

    all_posts: list[RedditPost] = []
    stats: dict = {}
    anchors = [a["sub"] for a in (sub_anchors or [])]

    # v3.1 (23:30): provider 并行 — 各源独立 25s 预算, 结果合并.
    # 之前串行: arctic 40s 独占预算 → anysearch/prowlo 没机会跑 → 候选 0-3 条
    # (根因: 串行 + 预算耗尽, 不是 anysearch 本身坏 — 本地模拟进程内调用 CLI 正常)
    from concurrent.futures import ThreadPoolExecutor

    def _run_provider(prov) -> tuple[str, list, dict]:
        # v3.1 熔断器: degraded 源跳过, 到探测时间允许最小探测
        try:
            from vibedollar_v2.pipeline.monitoring import circuit_state
            cst = circuit_state(prov.name)
            if cst["skip"]:
                return prov.name, [], {"ok": False, "err": "circuit open", "t": 0.0}
            probe_mode = cst["probe"]
        except Exception:
            probe_mode = False
        t0 = time.time()
        prov_deadline = t0 + (3.0 if probe_mode else PER_PROVIDER_TIMEOUT)
        try:
            if hasattr(prov, "search_posts") and not getattr(prov, "requires_anchor", False):
                src_posts = []
                kws = keywords[:1] if probe_mode else keywords

                def _search_kw(kw: str) -> list:
                    if time.time() > prov_deadline:
                        return []
                    # 词级缓存 (2026-08-18): 共享词跨产品复用搜索结果
                    cached = _get_search_cache(kw)
                    if cached:
                        return cached
                    try:
                        r = prov.search_posts(kw, max(1, max_results // max(1, len(keywords))))
                        _set_search_cache(kw, r)
                        return r
                    except Exception:  # noqa: BLE001 — 单词失败跳过
                        return []

                # v3.3 (2026-08-17 用户方案): 词级并行 — 之前串行 10 词×2s=20s
                # 并发限 3 (防 ArcticShift 422 风暴; 锚点已验证 2 并发安全, 词级 3 保守)
                from concurrent.futures import ThreadPoolExecutor as _TPE
                with _TPE(max_workers=min(3, len(kws))) as _ex:
                    _res = list(_ex.map(_search_kw, kws))
                for r in _res:
                    src_posts.extend(r)
            elif getattr(prov, "requires_anchor", False) and anchors:
                # v3.1: 锚点级并行 — 多锚点同时拉, 总耗时 ≈ 单个锚点 (之前串行 6×7s=42s)
                src_posts = []
                subs = anchors[:1] if probe_mode else anchors[:MAX_ANCHORS]

                def _pull(sub: str) -> list:
                    if time.time() > prov_deadline or time.time() > deadline:
                        return []
                    # v4.1: arctic 的 search_by_anchor (title 搜索) 在大版块必 422 限流
                    # → 跳过, 走 fetch (可靠); 其他 provider 有 search_by_anchor 才用
                    if (hasattr(prov, "search_by_anchor")
                            and getattr(prov, "name", "") != "arctic_shift"):
                        return prov.search_by_anchor(sub, keywords, max_results)
                    if hasattr(prov, "fetch_subreddit_posts"):
                        # v4.3 (2026-08-18 文档实测): arctic 422 是瞬时限流 (重试即成功),
                        # 恢复 limit 50 — 文档实测 100 也 OK, 50 平衡耗时/召回
                        pull_limit = (ANCHOR_PULL_LIMIT
                                      if getattr(prov, "name", "") != "arctic_shift"
                                      else 50)
                        r = prov.fetch_subreddit_posts(sub, limit=pull_limit, days=90)
                        return _filter_by_keywords(r, keywords)
                    return prov.search_posts(keywords[0] if keywords else "", max_results, sub)

                from concurrent.futures import ThreadPoolExecutor as _TPE
                # v3.1: 锚点并发限 2 (6 并发打挂 ArcticShift → 422 风暴 → 重试超时)
                with _TPE(max_workers=min(ANCHOR_CONCURRENCY, len(subs))) as _ex:
                    results = list(_ex.map(_pull, subs))
                for r in results:
                    src_posts.extend(r)
            else:
                src_posts = []
            return prov.name, src_posts, {"ok": True, "n": len(src_posts),
                                          "t": round(time.time() - t0, 1)}
        except Exception as e:  # noqa: BLE001 — 单源失败降级
            return prov.name, [], {"ok": False, "err": str(e)[:40],
                                   "t": round(time.time() - t0, 1)}

    with ThreadPoolExecutor(max_workers=max(2, len(providers))) as ex:
        futures = {ex.submit(_run_provider, p): p for p in providers}
        for f, prov in futures.items():
            try:
                name, src_posts, stat = f.result(timeout=PER_PROVIDER_TIMEOUT + 5)
            except Exception as _e:  # 单源超时/异常 → 标记, 不阻塞其他源
                stats[prov.name] = {"ok": False, "err": f"timeout/err: {str(_e)[:30]}", "t": 30.0}
                continue
            stats[name] = stat
            all_posts.extend(_to_posts(src_posts))
            if on_progress:
                on_progress(name, src_posts)

    # 合并去重 (post id)
    merged = _dedup(all_posts)

    # M0 (2026-08-18 方案 v4.1): per-词/per-sub 真实命中数回传 (废弃均分假数据)
    # 归因语义 (§4.6-1): 搜索型源帖 search_keyword = M3 词 → 归 kw_hits;
    #                   锚点路径帖 (arctic) search_keyword = 锚点 sub 名 (裸名, 无 r/) → 归 sub_hits
    # 判定: sk 是锚点 sub 名 (或带 r/ 前缀的 sub) → sub; 否则 → kw (坑1 r/ 归一, 坑2 归因, 坑3 去重后口径)
    anchor_names = set()
    for a in (sub_anchors or []):
        s = a.get("sub", "").lstrip("r/")
        if s:
            anchor_names.add(s)
    kw_hits: dict[str, int] = {}
    sub_hits: dict[str, int] = {}
    for p in merged:
        sk = getattr(p, "search_keyword", "") or ""  # RedditPost 属性 (M0)
        if not sk:
            continue
        bare = sk[2:] if sk.startswith("r/") else sk
        if bare in anchor_names:
            sub_hits[bare] = sub_hits.get(bare, 0) + 1
        else:
            kw_hits[bare] = kw_hits.get(bare, 0) + 1
    return merged, {"source_stats": stats, "kw_hits": kw_hits, "sub_hits": sub_hits}


def exclude_delivered(posts: list[RedditPost], delivered_urls: set[str]) -> list[RedditPost]:
    """排除已交付 (B2 前移: 在打分前)。"""
    return [p for p in posts if _norm_post_id(p.url) not in delivered_urls]
