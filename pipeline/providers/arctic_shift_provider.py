#!/usr/bin/env python3
"""Arctic Shift 采集通道 — 免费 (Pushshift 继任者, 无需认证, 已验证可用)

能力:
  - 按 subreddit 拉帖子 (带时间过滤/排序):  GET /api/posts/search?subreddit=X&limit=N
  - 按 post_id 拉评论 (完整评论树):          GET /api/comments/search?link_id=t3_XXX
  - 无全局关键词搜索 (只能 subreddit 内) → search_* 降级为按 sub 拉

数据: 2005 至今全量历史, ~120k 请求/小时, 免费无认证。
"""
import json
import time
import urllib.request

from pipeline.providers import BaseProvider

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"

# 2026-09-19 (429 死代码修复): 429 = **持久限流** → 打本标志 + **快速失败**(不重试),
#   供调用方 break 整轮 (scripts/expand_post_store.py 的 90 天滚动循环据此中断,
#   该窗口的帖留到下轮补拉 —— 不静默跨过)。
#   语义与 v2 树 vibedollar_v2/pipeline/providers/arctic_shift_provider.py 里的
#   `_RATE_LIMITED` (v4.5, "429 持久限流 — 快速失败 + 标记") **完全一致**。
#   为什么根树也必须有一份: 业务机上绝对包名 `pipeline.providers.arctic_shift_provider`
#   解析到**本文件** (根树), 而 expand_post_store 的实例正是从这里来的 —— 本文件此前
#   根本没有这个标志, 于是调用方无论怎么读都读到一个不存在的变量 ⇒ "429 中断"永不触发。
_RATE_LIMITED = 0.0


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
    v2.9.4 (2026-09-19, 429 死代码修复): 429 = **持久限流** → 置 _RATE_LIMITED 并
            **快速失败**(不重试) —— 与 v2 树 v4.5 的语义对齐 (重试 15s×N 纯浪费,
            且会让调用方误以为"只是慢")。422 仍按瞬时限流退避重试。
    """
    global _RATE_LIMITED
    req = urllib.request.Request(url, headers=_HEADERS)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _RATE_LIMITED = time.time()
                print(f"    ⚠️ ArcticShift HTTP 429 (限流中) — 快速失败并置 _RATE_LIMITED: {url[:80]}")
                return None
            if e.code == 422 and attempt < retries - 1:
                print(f"    ⚠️ ArcticShift HTTP 422 (瞬时限流), {wait_sec}s 后重试 {attempt + 1}/{retries}")
                time.sleep(wait_sec)
                continue
            print(f"    ⚠️ ArcticShift HTTP {e.code}: {url[:80]}")
            return None
        except Exception as e:  # noqa: BLE001 — 网络/解析失败统一降级
            if attempt < retries - 1:
                time.sleep(min(5, wait_sec))
                continue
            print(f"    ⚠️ ArcticShift 请求失败: {type(e).__name__}: {str(e)[:80]}")
            return None
    return None


class ArcticShiftProvider(BaseProvider):
    name = "arctic_shift"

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
                              before: int | None = None) -> list[dict]:
        """按 subreddit 拉帖子 (Arctic Shift 主能力) — 滚动时间窗口 + 过滤被删帖。

        v2.8.1 时间窗口滚动: before 参数控制窗口上界, 支持深采更老的高价值帖。
          - 窗口 [after, before]: after = now - days, before = 指定时间戳 (可选)
          - 例: 拉 30-60 天前 → before=now-30d, days=30
        limit 上限 100 (ArcticShift 单次最大), 充分利用单次请求。
        不按 title/关键词过滤 — 关键词可能在内容/评论里, 评论=线索核心资产。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        # 窗口语义: after=下界(较老), before=上界(较新), 取 [after, before] 区间
        # 无 before: after = now - days (近 days 天)
        # 有 before: before 是窗口上界(较新), after = before - days (往前滚 days 天)
        if before:
            after = before - days * 86400
        else:
            after = int(time.time()) - days * 86400
        url = f"{ENDPOINT}/posts/search?subreddit={q}&limit={min(limit * 3, 100)}&after={after}&sort=desc"
        if before:
            url += f"&before={before}"
        data = _get(url)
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
        kw = urllib.parse.quote(query)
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
            name = s.get("name") or ""
            if not name:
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
        返回评论 dict: {author, text, link_id, subreddit} — 评论作者=潜在客户。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        kw = urllib.parse.quote(body_kw)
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
            out.append({
                "author": c.get("author") or "",
                "text": body[:500],
                "link_id": c.get("link_id") or "",
                "subreddit": c.get("subreddit") or "",
            })
            if len(out) >= limit:
                break
        return self._ok(out)

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_post_comments(self, post_id: str, limit: int = 50,
                            timeout: int | None = None) -> list[dict]:
        """按 post_id 拉评论 (评论=线索资产)。v2.5: timeout 由 deadline 驱动"""
        link_id = post_id if post_id.startswith("t3_") else f"t3_{post_id}"
        url = f"{ENDPOINT}/comments/search?link_id={link_id}&limit={limit}"
        data = _get(url, timeout=timeout or 15)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty comments: {post_id}"))
        comments = [{
            "author": f"u/{c.get('author')}" if c.get("author") else "",
            "text": c.get("body") or "",
        } for c in data["data"][:limit]]
        return self._ok(comments)


def hashlib_md5(s: str) -> str:
    import hashlib
    return hashlib.md5(s.encode()).hexdigest()[:16]
