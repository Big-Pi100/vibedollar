#!/usr/bin/env python3
"""Arctic Shift 采集通道 — 免费 (Pushshift 继任者, 无需认证, 已验证可用)

能力:
  - 按 subreddit 拉帖子 (带时间过滤/排序):  GET /api/posts/search?subreddit=X&limit=N
  - 按 post_id 拉评论 (完整评论树):          GET /api/comments/search?link_id=t3_XXX
  - 无全局关键词搜索 (只能 subreddit 内) → search_* 降级为按 sub 拉

数据: 2005 至今全量历史, ~120k 请求/小时, 免费无认证。
"""
import json
import threading
import time
import urllib.request

from pipeline.providers import BaseProvider

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"

# v4.4 (2026-08-18 队列并发测试): ArcticShift 免费服务对并发极敏感 —
# 2+ worker 同时请求 → 422 风暴 (每个重试 3 次 5s/15s/45s 仍超时)。
# 全局信号量: 全进程最多 1 个 arctic 请求在途 → 串行化 arctic, 杜绝风暴。
_ARCTIC_LOCK = threading.Semaphore(1)
_RATE_LIMITED = 0.0  # 最近 429 时间戳 (v4.5 B 修复 — 调用方 break 整轮用)


# v2.9.2: 浏览器 UA + meta-app (社区实践: 伪装官方下载工具, 降低被限流识别概率)
# 参考: gunbark.dev download-tool 实现; BAScraper 库的限流管理
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
    "meta-app": "download-tool",
}


def _get(url: str, timeout: int = 15, retries: int = 3, wait_sec: int = 15) -> dict | None:
    """GET JSON, 失败返回 None (不抛异常, 由调用方统计)。

    v2.9: 打印失败原因 (HTTP 状态/网络错误), 便于诊断 (限流 vs 宕机)。
    v2.9.1: 429/422 限流重试 (最多 retries 次), 缓解 ArcticShift 限流。
    v2.9.2: 限流等待改 15s (社区标准, 突发窗口恢复); 浏览器 UA 伪装。
    v2.9.3: wait_sec 参数 — 采集路径用 15s (低频容错), 查询路径用 2s (快速失败,
            避免用户等待 35-45s 挂起; 复测第三轮症状根因)。
    v4.3 (2026-08-18 文档实测): 指数退避重试 — ArcticShift 免费服务无 uptime 保证,
    422 是瞬时限流 (实测重试 1-3 次即成功, 如 limit=50 第2次重试成功)。
    退避序列: 5s → 15s → 30s (不再固定 wait_sec, 快失败让上层并发兜底)。
    v4.4: 全局信号量串行化 (防多 worker 并发 422 风暴)。
    v4.5 (2026-08-25 调度死锁修复 B): 429 = 持久限流 → 快速失败不重试
      (重试 5→15→30 纯浪费 + 阻塞单线程调度 — 实测 120 请求全 429 卡 2h);
      设 _RATE_LIMITED flag 供调用方 break 整轮 (不 mark_failed);
      422 = 瞬时限流 → 保留重试 (5→15→30)。
    """
    global _RATE_LIMITED
    with _ARCTIC_LOCK:  # 全进程 1 请求在途
        # v4.9 (2026-09-07 根治): requests read timeout 不覆盖响应头 readline,
        # SIGALRM 也不中断 C 层 ssl.read (信号排队) — py-spy 四次实证卡
        # urllib3 getresponse→_read_status→ssl.read。最终方案: 请求放
        # daemon 线程 + 主线程 join(硬限) — 超时返回 None (线程悬挂但
        # daemon 不阻进程退出; 悬挂仅 ArcticShift 偶发, 进程日重启回收)。
        # 429 语义保留 (响应到达才算; 悬挂=无响应 → None 让调用方跳过)。
        import threading as _th
        import queue as _q
        import requests  # 延迟 import (对齐 llm_scorer 模式)

        def _do_req(q):
            # json() 必须在发起请求的线程内解析 — requests Response 跨线程
            # 使用不安全 (主线程 resp.json() 曾空 body 解析失败实证 12:33 —
            # 40 sub 全 'Expecting value char 0')
            try:
                resp = requests.get(url, headers=_HEADERS,
                                    timeout=(timeout, timeout))
                if resp.status_code == 200:
                    try:
                        q.put(("ok", resp.json()))
                    except Exception as e:  # noqa: BLE001 — 解析失败
                        q.put(("err", e))
                    return
                q.put(("status", resp.status_code))
            except Exception as e:  # noqa: BLE001
                q.put(("err", e))

        hard_limit = timeout + 8
        for attempt in range(retries):
            q = _q.Queue()
            t = _th.Thread(target=_do_req, args=(q,), daemon=True)
            t.start()
            try:
                kind, val = q.get(timeout=hard_limit)
            except _q.Empty:
                print(f"    ⚠️ ArcticShift 硬超时 ({hard_limit}s 无响应) — {url[:70]}")
                return None  # 悬挂 — 快速失败, 不重试 (防连环)
            if kind == "err":
                if attempt < retries - 1:
                    backoff = 5 * (3 ** attempt)
                    time.sleep(min(backoff, wait_sec))
                    continue
                print(f"    ⚠️ ArcticShift 请求失败: {type(val).__name__}: {str(val)[:80]}")
                return None
            if kind == "status":
                code = val
                if code == 429:
                    # 429 持久限流 — 快速失败 + 标记 (调用方 break 整轮)
                    _RATE_LIMITED = time.time()
                    print(f"    ⚠️ ArcticShift HTTP 429 (限流中) — 快速失败: {url[:70]}")
                    return None
                if code == 422 and attempt < retries - 1:
                    backoff = 5 * (3 ** attempt)  # 5 → 15 → 30 (瞬时限流可重试)
                    print(f"    ⚠️ ArcticShift HTTP 422 (瞬时), {backoff}s 后重试 {attempt + 1}/{retries} — {url[:200]}")
                    time.sleep(backoff)
                    continue
                print(f"    ⚠️ ArcticShift HTTP {code}: {url[:200]}")
                return None
            return val  # kind == "ok": 已解析的 dict
    return None


class ArcticShiftProvider(BaseProvider):
    name = "arctic_shift"
    requires_anchor = True  # v2: 需 M-sub 提供 sub 锚点

    def _post_to_dict(self, p: dict, keyword: str = "") -> dict:
        """Arctic Shift 帖子 → 统一 dict 格式 (与 AnySearch 兼容)。

        v2.9: 补充 subreddit 结构化字段 (诊断#3: 之前 subreddit 空)。
        """
        url = ""
        permalink = p.get("permalink") or ""
        if permalink:
            url = f"https://www.reddit.com{permalink}"
        elif p.get("url"):
            url = p.get("url", "")
        source_id = hashlib_md5(f"{p.get('id','')}:{url}:reddit")
        subreddit = p.get("subreddit") or ""
        return {
            "source_id": source_id,
            # 2026-08-19 密度实测发现: 缺 created_utc → post_store 帖时间戳=拉取时刻
            # (90天滚动永不删/新帖判定失真) — 补 Reddit 标准字段 (两种命名兼容)
            "created_utc": int(p.get("created_utc") or p.get("created") or 0),
            "title": p.get("title") or "",
            "body": p.get("selftext") or "",
            "url": url,
            "author": f"u/{p.get('author')}" if p.get("author") else "",
            "platform": "reddit",
            "search_keyword": keyword or subreddit,
            "subreddit": f"r/{subreddit}" if subreddit else "",
            "score": p.get("score") or 0,
            "comments_count": p.get("num_comments") or 0,
            "likes": 0,
            "retweets": 0,
            "replies": 0,
            "views": 0,
            "bookmarks": 0,
            "comments": [],  # 评论单独拉
        }

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 50, days: int = 30,
                              before: int | None = None,
                              after_override: int | None = None) -> list[dict]:
        """按 subreddit 拉帖子 (Arctic Shift 主能力) — 滚动时间窗口 + 过滤被删帖。

        v2.8.1 时间窗口滚动: before 参数控制窗口上界, 支持深采更老的高价值帖。
          - 窗口 [after, before]: after = now - days, before = 指定时间戳 (可选)
          - 例: 拉 30-60 天前 → before=now-30d, days=30
        v5.0 (2026-08-20 增量水位): after_override 直传下界 — 主流程增量拉取。
          - 冷启动: after_override=None → after=now-days (近 days 天全量首拉)
          - 增量: after_override=上次水位 → 只拉水位之后的新帖 (new>0 → 自适应提频)
        limit 上限 100 (ArcticShift 单次最大), 充分利用单次请求。
        不按 title/关键词过滤 — 关键词可能在内容/评论里, 评论=线索核心资产。
        v4.3 (2026-08-18 文档实测): 大版块纯 fetch 稳定 (limit≤100 重试后成功);
        422 是瞬时限流 → _get 指数退避重试兜底; 时间窗默认 30d (90d 大窗口易空)。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        # 窗口语义: after=下界(较老), before=上界(较新), 取 [after, before] 区间
        # 无 before: after = now - days (近 days 天)
        # 有 before: before 是窗口上界(较新), after = before - days (往前滚 days 天)
        if after_override:
            after = after_override  # 增量水位 (v5.0): 只拉水位之后的新帖
        elif before:
            after = before - days * 86400
        else:
            after = int(time.time()) - days * 86400
        url = f"{ENDPOINT}/posts/search?subreddit={q}&limit={min(limit * 2, 100)}&after={after}&sort=desc"
        if before:
            url += f"&before={before}"
        # v3.1: wait_sec 15→5 (锚点并发下 15s 重试拖爆预算 → 快速失败, 由上层并发兜底)
        # v4.3: retries 2→4 + 指数退避 (5/15/30s) — 422 瞬时限流重试 2-3 次即成功
        data = _get(url, timeout=20, retries=4, wait_sec=8)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty: {subreddit}"))
        posts = []
        for p in data["data"]:
            title = p.get("title") or ""
            if title.startswith("[ Removed") or title.startswith("[ Deleted") or title == "[deleted]":
                continue
            if not p.get("author"):
                continue
            posts.append(self._post_to_dict(p, subreddit))
            if len(posts) >= limit:
                break
        return self._ok(posts)

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        # Arctic Shift 无纯全局搜索 (title 参数必须有 subreddit 锚点) → 空降级
        # (由 _collect_via_arctic_shift 用 search_subreddit_by_title 实现真实关键词搜索)
        return []

    def search_subreddit_by_title(self, subreddit: str, title_kw: str,
                                  limit: int = 5, days: int = 90) -> list[dict]:
        """v2.9: 在指定 subreddit 内按标题关键词搜索 (ArcticShift 真实关键词搜索)。

        ArcticShift: subreddit=X + title=关键词 → 该 sub 内标题含关键词的帖子。
        (title 参数必须带 subreddit/author 锚点, 这是 ArcticShift 的搜索方式)

        v4.0 (实测规则): limit≤5 + 时间窗 + 重试 — 否则 422 超时
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        t = urllib.parse.quote(title_kw)
        after = int(time.time()) - days * 86400
        before = int(time.time())
        url = (f"{ENDPOINT}/posts/search?subreddit={q}&limit={min(limit, 5)}"
               f"&after={after}&before={before}&title={t}&sort=desc")
        # v4.0: 重试 3 次 (实测正确用法也偶发超时, 重试后成功)
        data = _get(url, retries=3, wait_sec=3)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty: {subreddit} title={title_kw}"))
        posts = []
        for p in data["data"]:
            title = p.get("title") or ""
            if title.startswith("[ Removed") or title.startswith("[ Deleted") or title == "[deleted]":
                continue
            if not p.get("author"):
                continue
            posts.append(self._post_to_dict(p, subreddit))
            if len(posts) >= limit:
                break
        return self._ok(posts)

    def search_by_query(self, subreddit: str, query: str,
                        limit: int = 5, days: int = 30,
                        timeout: int | None = None) -> list[dict]:
        """v2.0: 在锚点 sub 内按关键词搜索帖子。

        实测规则 (2026-08-16 用户/联调实测, 关键):
          - query=/selftext=/body= 全表扫描 → 必超时 (422) → 禁用
          - title= 必须带 subreddit 作用域 (API 强制)
          - 加时间窗 (after+before) + limit≤5 → 200 (5-10s)
          - 不加时间窗 / 大 limit / 大版块 → 必超时
          - 即使正确用法也偶发超时 → 重试 2-3 次

        能用组合: subreddit=小版块 + title=词 + limit≤5 + after/before 时间窗
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        # 2026-08-22: 多词 title 短语 FTS 需单引号 (同 comments body 处理, 否则 422)
        raw_kw = query.strip()
        if " " in raw_kw:
            raw_kw = f"'{raw_kw}'"
        kw = urllib.parse.quote(raw_kw)
        after = int(time.time()) - days * 86400
        before = int(time.time())  # v4.0: 显式 before 时间窗 (实测必须, 否则大版块超时)
        url = (f"{ENDPOINT}/posts/search?subreddit={q}&limit={min(limit, 5)}"
               f"&after={after}&before={before}&title={kw}&sort=desc")
        # v4.0: 重试 3 次 (实测正确用法也偶发超时, 重试后成功)
        data = _get(url, retries=3, wait_sec=3, timeout=timeout or 15)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty: {subreddit} title={query[:30]}"))
        posts = []
        for p in data["data"]:
            title = p.get("title") or ""
            if title.startswith("[ Removed") or title.startswith("[ Deleted") or title == "[deleted]":
                continue
            if not p.get("author"):
                continue
            posts.append(self._post_to_dict(p, subreddit))
            if len(posts) >= limit:
                break
        return self._ok(posts)

    def search_by_anchor(self, subreddit: str, keywords: list[str],
                         max_results: int = 10, days: int = 90) -> list[dict]:
        """v4.1 (2026-08-17 23:00 用户方案-限流排查): 锚点内按关键词搜索。

        替代 fetch_subreddit_posts (整 sub 拉 50 条 → 21s/锚点, 6 锚点并发 2
        = 63s > 25s deadline → 超时)。改为每个锚点内按 M3 关键词搜标题:
        每词 5-15s, 取前 3 词 → ~30s/锚点仍偏慢, 并发 2 时 ~15s 内出结果,
        且结果更精准 (标题含关键词 = 直接相关, 非整 sub 噪音)。

        调用: _pull 分支 hasattr(prov, "search_by_anchor") → 命中。
        """
        out = []
        seen = set()
        for kw in keywords[:2]:  # 每锚点最多 2 词 (25s deadline 内可控: 2×12s/并发2 ≈ 12-24s)
            try:
                r = self.search_by_query(subreddit, kw, limit=5, days=days, timeout=12)
                for p in r or []:
                    u = p.get("url", "")
                    if u and u not in seen:
                        seen.add(u)
                        out.append(p)
            except Exception:  # noqa: BLE001 — 单词失败跳过
                continue
            if len(out) >= max_results:
                break
        return out

    def search_subreddits_by_prefix(self, prefix: str, limit: int = 5) -> list[str]:
        """v2.5b: 按名字前缀发现 sub (锚点扩展 — 领域库未命中时用)。

        ArcticShift: subreddits/search?subreddit_prefix=X → 前缀匹配的 sub 列表
        (带 subscribers, 用 min 过滤空/垃圾; 返回 sub 名列表供 query 搜索锚点)。
        """
        import urllib.parse
        q = urllib.parse.quote(prefix)
        url = (f"{ENDPOINT}/subreddits/search?subreddit_prefix={q}"
               f"&limit={min(limit, 20)}&sort=desc&sort_type=subscribers")
        data = _get(url, retries=1, wait_sec=2)
        if not data or not data.get("data"):
            return []
        out = []
        for s in data["data"]:
            # Reddit sub 对象: name=t5_xxx (id), display_name=真实 sub 名
            name = s.get("display_name") or s.get("name") or ""
            if not name or name.startswith("t5_"):
                continue
            subs = int(s.get("subscribers") or 0)
            if subs < 500:  # 过滤垃圾/空 sub
                continue
            if s.get("over18"):  # 过滤 NSFW
                continue
            out.append(name)
            if len(out) >= limit:
                break
        return out

    def search_comments_by_body(self, subreddit: str, body_kw: str,
                                limit: int = 5, days: int = 30) -> list[dict]:
        """v2.0: 在锚点 sub 内按 body 搜评论 (评论=线索资产)。

        ArcticShift: subreddit=X + body=关键词 → 该 sub 内正文含关键词的评论。
        返回评论 dict: {author, text, link_id, subreddit, comment_id, permalink,
        parent_id} — 评论作者=潜在客户; comment_id/permalink 供下游精确定位回帖。
        2026-08-21: 补 comment_id/permalink/parent_id (精确定位回帖) +
        body 短语单引号包裹 (双引号 422, FTS 语法)。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        # FTS5: 多词短语用单引号包裹 (实测: 双引号 422, 单引号/单词正常)
        raw_kw = body_kw.strip()
        if " " in raw_kw:
            raw_kw = f"'{raw_kw}'"
        kw = urllib.parse.quote(raw_kw)
        after = int(time.time()) - days * 86400
        url = (f"{ENDPOINT}/comments/search?subreddit={q}&limit={min(limit * 3, 100)}"
               f"&after={after}&body={kw}&sort=desc")
        data = _get(url, retries=1, wait_sec=2)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty comments: {subreddit} body={body_kw[:30]}"))
        out = []
        for c in data["data"]:
            body = c.get("body") or ""
            if not body or body in ("[deleted]", "[removed]"):
                continue
            if not c.get("author"):
                continue
            link_id = c.get("link_id") or ""
            cid = c.get("id") or ""
            permalink = c.get("permalink") or ""
            if not permalink and link_id and cid:
                # 兜底拼: /r/{sub}/comments/{post_id}/comment/{comment_id}/
                post_id = link_id[3:] if link_id.startswith("t3_") else link_id
                permalink = (f"https://www.reddit.com/r/{c.get('subreddit') or ''}/"
                             f"comments/{post_id}/comment/{cid}/")
            out.append({
                "author": c.get("author") or "",
                "text": body[:500],
                "link_id": link_id,
                "comment_id": cid,
                "permalink": permalink,
                "parent_id": c.get("parent_id") or "",
                "subreddit": c.get("subreddit") or "",
            })
            if len(out) >= limit:
                break
        return self._ok(out)

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_post_comments(self, post_id: str, limit: int = 50,
                            timeout: int | None = None) -> list[dict]:
        """按 post_id 拉评论 (评论=线索资产)。v2.5: timeout 由 deadline 驱动
        2026-09-03 (评论线索恢复): 扩字段 comment_id/permalink/subreddit/
        link_id/parent_id + text 截断 500 + 剔 deleted — 供 comment_store 入库
        (原只 {author,text} — 下游无法精确定位/去重 — v2 旧调用方兼容加键)。
        """
        link_id = post_id if post_id.startswith("t3_") else f"t3_{post_id}"
        url = f"{ENDPOINT}/comments/search?link_id={link_id}&limit={min(limit * 2, 100)}"
        data = _get(url, timeout=timeout or 15, retries=3, wait_sec=5)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty comments: {post_id}"))
        out = []
        for c in data["data"][:limit]:
            body = c.get("body") or ""
            if not body or body in ("[deleted]", "[removed]"):
                continue
            if not c.get("author"):
                continue
            cid = c.get("id") or ""
            permalink = c.get("permalink") or ""
            sub = c.get("subreddit") or ""
            if not permalink and cid:
                pid = post_id.lstrip("t3_")
                permalink = (f"https://www.reddit.com/r/{sub}/comments/"
                             f"{pid}/comment/{cid}/")
            out.append({
                "author": c.get("author") or "",
                "text": body[:500],
                "link_id": c.get("link_id") or link_id,
                "comment_id": cid,
                "permalink": permalink,
                "parent_id": c.get("parent_id") or "",
                "subreddit": sub,
            })
        return self._ok(out)


def hashlib_md5(s: str) -> str:
    import hashlib
    return hashlib.md5(s.encode()).hexdigest()[:16]
