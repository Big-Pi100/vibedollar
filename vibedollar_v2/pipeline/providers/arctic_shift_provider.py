#!/usr/bin/env python3
"""Arctic Shift 采集通道 — 免费 (Pushshift 继任者, 无需认证, 已验证可用)

能力:
  - 按 subreddit 拉帖子 (带时间过滤/排序):  GET /api/posts/search?subreddit=X&limit=N
  - 按 post_id 拉评论 (完整评论树):          GET /api/comments/search?link_id=t3_XXX
  - 无全局关键词搜索 (只能 subreddit 内) → search_* 降级为按 sub 拉

数据: 2005 至今全量历史, ~120k 请求/小时, 免费无认证。
"""
import json
import os
import threading
import time
import urllib.request

from pipeline.providers import BaseProvider

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"

# v4.4 (2026-08-18 队列并发测试): ArcticShift 免费服务对并发极敏感 —
# 2+ worker 同时请求 → 422 风暴 (每个重试 3 次 5s/15s/45s 仍超时)。
# 全局信号量: 全进程最多 N 个 arctic 请求在途 → 串行化 arctic, 杜绝风暴。
#
# 2026-09-17 (A3, owner "开始"; 依据 docs/fetch-throughput-efficiency-20260917.md §3):
#   这个 N 从常量变成**可配置** `ARCTIC_MAX_INFLIGHT` (默认 1 = 老行为)。
#   为什么敢动"有伤疤"的并发: ① 实测生产 IP 2 在途 ×22 + 3 在途 ×15 **全 200、零 429/422**;
#   ② A2 (0.5s 塑形) 连续 3 小时 **429=0 / 422=0**; ③ 串行时的实际瓶颈是"fetch ~1.1s + sleep",
#      2 在途能把利用率翻倍 (预期 2,230 → ~4,000+/小时)。
#   ⚠️ 上限硬夹在 4 —— 再多就是当年那场 422 风暴的形态了; 出问题把环境变量改回 1 即可
#      (需要重启进程, 因为信号量在 import 时创建)。
def arctic_max_inflight() -> int:
    """本进程允许的 arctic 请求在途数 (环境变量 `ARCTIC_MAX_INFLIGHT`, 默认 1, 夹在 1..4)。"""
    try:
        _n = int(os.environ.get("ARCTIC_MAX_INFLIGHT", "1") or 1)
    except Exception:  # noqa: BLE001 — 脏值退回最保守的串行
        _n = 1
    return max(1, min(_n, 4))


_ARCTIC_LOCK = threading.Semaphore(arctic_max_inflight())
_RATE_LIMITED = 0.0  # 最近 429 时间戳 (v4.5 B 修复 — 调用方 break 整轮用)


# v2.9.2: 浏览器 UA + meta-app (社区实践: 伪装官方下载工具, 降低被限流识别概率)
# 参考: gunbark.dev download-tool 实现; BAScraper 库的限流管理
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
    "meta-app": "download-tool",
}


def _body_snippet(resp, n: int = 200) -> str:
    """2026-09-15: 打印上游**响应正文** —— 只打状态码会误判。

    实证 (sub-catalog 冻结 2 天): 上游返回 422, 但 body 是
    {"data":null,"error":"Timeout. Maybe slow down a bit"} —— 这是**上游超时**,
    不是"深翻页硬上限"; 只看状态码时被误判成"参数契约变了", 白查很久。
    scripts/sub_catalog.py 已修, 本 provider 是其余所有采集路径的共用入口, 一并补上。
    单行化 + 截断, 免把多行 JSON 打散到日志。
    """
    try:
        t = (resp.text or "").strip().replace("\n", " ").replace("\r", " ")
        return t[:n] if t else "(empty)"
    except Exception:  # noqa: BLE001 — 日志绝不影响主流程
        return "(unreadable)"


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
        # v4.7 (2026-09-07 调度死锁复现修复): urllib urlopen timeout 只覆盖
        # 连接+首字节, 不覆盖 read() 读 body; r.fp.raw._sock.settimeout 在
        # urllib HTTPS (fp=SSLObject) 下拿不到底层 socket → read 无限阻塞
        # (py-spy 两次实证卡 ssl.read 60min+)。换 requests —
        # timeout=(connect, read) 显式覆盖 read 阶段, 悬挂 body ≤read 超时
        # 即抛 → 走通用 except 重试。
        import requests  # 延迟 import (对齐 llm_scorer 模式)
        for attempt in range(retries):
            try:
                resp = requests.get(url, headers=_HEADERS,
                                    timeout=(timeout, timeout))
                if resp.status_code == 429:
                    # 429 持久限流 — 快速失败 + 标记 (调用方 break 整轮)
                    _RATE_LIMITED = time.time()
                    # 2026-09-15: URL 不再截断 —— 旧的 url[:70] 恰好截在 &limit=100 之前,
                    # 看起来像"少了参数", 是那次误判的成因之一。
                    print(f"    ⚠️ ArcticShift HTTP 429 (限流中) — 快速失败: {url}")
                    print(f"       上游 body: {_body_snippet(resp)}")
                    return None
                if resp.status_code == 422 and attempt < retries - 1:
                    backoff = 5 * (3 ** attempt)  # 5 → 15 → 30 (瞬时限流可重试)
                    print(f"    ⚠️ ArcticShift HTTP 422 (瞬时), {backoff}s 后重试 {attempt + 1}/{retries}"
                          f" | 上游 body: {_body_snippet(resp)}")
                    time.sleep(backoff)
                    continue
                if resp.status_code != 200:
                    print(f"    ⚠️ ArcticShift HTTP {resp.status_code}: {url}")
                    print(f"       上游 body: {_body_snippet(resp)}")
                    return None
                return resp.json()
            except Exception as e:  # noqa: BLE001 — 网络/解析失败统一降级
                if attempt < retries - 1:
                    backoff = 5 * (3 ** attempt)
                    time.sleep(min(backoff, wait_sec))
                    continue
                print(f"    ⚠️ ArcticShift 请求失败: {type(e).__name__}: {str(e)[:80]}")
                return None
    return None


def rate_limited_recently(within: int = 600) -> bool:
    """最近 within 秒内是否撞过 429 (2026-10-18): 热度刷新腿是**可选增益**,
    限流期主动让路给取货腿, 不抢请求 (见 pipeline/heat_refresh.py)。"""
    return bool(_RATE_LIMITED) and (time.time() - _RATE_LIMITED) < max(1, int(within))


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
            # 2026-09-14 (§13.5 补历史缺列 P1): 档案本就返回 link_flair_text
            # → 顺手带出, post_store.flair 落库; 否则日后要算 flair 使用率
            # 得回捞 266 万行。
            "flair": (p.get("link_flair_text") or "").strip(),
            "likes": 0,
            "retweets": 0,
            "replies": 0,
            "views": 0,
            "bookmarks": 0,
            "comments": [],  # 评论单独拉
        }

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 50, days: int = 30,
                              before: int | None = None,
                              after_override: int | None = None,
                              order: str = "desc") -> list[dict]:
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

        ## order (2026-10-18 晚, 漏帖修复): `asc` = 取窗口内**最老**的 limit 条

        **为什么必须给增量水位用 asc**（这是成片空洞的根因）：
        `desc` 取窗口内**最新**的 limit 条。上游一次最多 100 条，而增量调用方的水位
        (`last_max_utc`) 会推进到"本批最新那条"。于是只要取货延后过（429/调度延迟/重启）,
        累积的窗口里超过 100 条时, **只拿到最新 100 条, 水位跳到最新, 中间全部永久丢失**
        （`after` 已越过它们, 再也拉不到）。实测 r/sideproject 在 67-72h 前整段 6 小时
        覆盖率 0-8%, 12 小时窗口漏 60%。

        `asc` 取窗口内最老的 limit 条 → 水位只推进到"这批里最新的那个",
        即**已连续覆盖的上界**, 单调前进且永不跳跃。窗口里还剩多少, 下轮接着拉。
        代价: 冷启动(水位=0)会从窗口最老端开始追, 新 sub 看到最新帖会晚几轮 ——
        这是刻意取舍(正确性优先); 深度回填本来就归 P2 那条 roll 腿, 不靠这里。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        _order = "asc" if str(order or "").strip().lower() == "asc" else "desc"
        # 窗口语义: after=下界(较老), before=上界(较新), 取 [after, before] 区间
        # 无 before: after = now - days (近 days 天)
        # 有 before: before 是窗口上界(较新), after = before - days (往前滚 days 天)
        if after_override:
            after = after_override  # 增量水位 (v5.0): 只拉水位之后的新帖
        elif before:
            after = before - days * 86400
        else:
            after = int(time.time()) - days * 86400
        url = (f"{ENDPOINT}/posts/search?subreddit={q}"
               f"&limit={min(limit * 2, 100)}&after={after}&sort={_order}")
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

    def fetch_posts_by_ids(self, ids: list[str], chunk: int = 300) -> dict:
        """按 post_id 批量回捞**当前**赞数/评论数 (2026-10-18 B: 热度刷新)。

        为什么需要: `post_store.score` 是**首次入库快照** (`INSERT OR IGNORE`,
        之后永不更新) —— 新帖抓到时 2 赞、涨到 500 赞, 库里仍是 2。热帖榜/线索热度
        因此偏低。本方法只取 score/num_comments (不重写正文/标题), 供 heat_refresh
        腿周期性回写。

        返回: `{post_id: {"score": int, "comments_count": int, "removed": bool}}`。
        档案里查不到的 id (`/posts/ids` 对已归档外的帖返回空) **不出现**在结果里 ——
        调用方据此对"缺失"也计一次刷新, 否则这些行会被每轮重复选中。

        批量上限 (2026-10-19 实测改为 300): 一次 350 个 id **单请求 2.08s 全返**,
        而 chunk=50 要发 7 个串行请求共 14.66s —— 有效吞吐差 7 倍 (23.9 vs 168.1 ids/s)。
        **422 是按请求频率算的、不是按 payload 大小**: 测试里 422 恰好出现在 chunk=50
        那组(7 连发), chunk=350 一次都没撞。所以"批次调大→422 变多"是反的:
        批次越小、请求越多、越容易触发限流与重试退避。
        300 是留了余量的值 (URL ≈2.4KB, 单次失败影响面可控且有重试)。
        限流: retries=2 + 快退避 —— 这条腿是**可选增益**, 不能像取货腿那样长等。
        """
        out: dict[str, dict] = {}
        ids = [str(i).strip() for i in (ids or []) if i and str(i).strip()]
        for i in range(0, len(ids), max(1, int(chunk))):
            part = ids[i:i + max(1, int(chunk))]
            url = f"{ENDPOINT}/posts/ids?ids=" + ",".join(part)
            data = _get(url, timeout=15, retries=2, wait_sec=5)
            if not data:
                continue
            for p in (data.get("data") or []):
                pid = str(p.get("id") or "")
                if not pid:
                    continue
                out[pid] = {
                    "score": int(p.get("score") or 0),
                    "comments_count": int(p.get("num_comments") or 0),
                    "removed": bool((p.get("_meta") or {}).get("removal_type")),
                }
        return out

    # ── v2.2 双通道取货滚动 (2026-09-09 — docs/sub-anchor-search-redesign) ──
    # 池外 sub 首次取货: 帖+评各自滚动拉满 max(7d 窗口, 最近 N 条)。
    # 复用 _get (全局 _ARCTIC_LOCK 串行 + 422 退避) — 不破坏 fetch_* 单页
    # 语义 (sub_pull tick 增量仍用单页)。

    def _roll(self, kind: str, subreddit: str, days: int = 7,
              cap: int = 3000, max_pages: int = 200,
              after: int | None = None, before: int | None = None,
              split: bool = False) -> list[dict]:
        """滚动拉取核心 (kind: 'posts' / 'comments') — before 游标往前翻。

        窗口: after = now - days (或显式水位); 逐页 limit=100 sort=desc,
        每页取本页最老 created_utc - 1 作下页 before; 到窗口边界/拉空/cap 停。
        429/连续失败: 停 (返回已拉; 上层记录游标可续)。
        返回原始行 (未过滤) — 调用方按 kind 过滤/映射。

        2026-09-17 (B2-a, ownner "开始"): 新增 **before 起点** —— 传了就从这个上界开始
        往前翻, 而不是从"现在/最新"开始。用途: 取货方已经存了最新 N 行, 缺的是**更老那一段**,
        于是传 before = 自己已存的最老时间 → 一页都不重复 (详见 shallow_pool_sweep.fetch_window)。
        """
        # ── A3-c (2026-09-17, owner "继续"): 窗对半拆 + 2 线程 ──────────────────
        # 为什么: 页与页**不能**并行 (下一页游标依赖上一页最老时间), 但**半窗与半窗可以**。
        #   画像证据: 一次 40 请求的小段里 SSL read 79.15s vs DB execute 2.62s —— 全卡在取货 I/O,
        #   而"跨 sub 预取"只能重叠每通道第一页 (+30%)。
        # 语义 (必须**调用方显式**要, 默认 False = 老行为):
        #   split=False → 从最新往回, ≤cap 行 ("最新 cap 行" 契约; tick 不拆);
        #   split=True  → [after, up) 拆两个互不依赖的半窗各取一半 → 结果是**整窗内 ≤cap 行**
        #                 (老半窗取的是窗口中段那批) —— 正是"补更老缺口"要的 (sweep 传 True)。
        #   ⚠️ 每半窗 cap = cap//2 **不加 1**: 加 1 会让新半窗多翻一页把配额塞满, 老半窗被 [:cap] 截掉。
        import urllib.parse
        now = int(time.time())
        after = after or (now - days * 86400)
        if split and cap >= 4 and arctic_max_inflight() >= 2:
            _up = int(before) if before else now
            if _up - int(after) >= 2 * 86400:
                _mid = int(after) + (_up - int(after)) // 2
                _hc = max(1, cap // 2)
                _hp = max(1, max_pages // 2)
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=2) as _ex:
                    _f1 = _ex.submit(self._roll, kind, subreddit, days, _hc, _hp, _mid, _up, False)
                    _f2 = _ex.submit(self._roll, kind, subreddit, days, _hc, _hp, int(after), _mid, False)
                    _rows = (_f1.result() or []) + (_f2.result() or [])
                _seen: set = set()
                _uniq: list[dict] = []
                for _r in _rows:
                    _k = str(_r.get("id") or _r.get("name") or "")
                    if _k:
                        if _k in _seen:
                            continue
                        _seen.add(_k)
                    _uniq.append(_r)
                return _uniq[:cap]
        q = urllib.parse.quote(subreddit)
        # None = 从最新开始 (老行为); 传值 = 从该上界往前翻 (B2-a)
        before = int(before) if before else None
        out: list[dict] = []
        stall = 0
        for page in range(max_pages):
            if len(out) >= cap:
                break
            url = (f"{ENDPOINT}/{kind}/search?subreddit={q}&limit=100"
                   f"&after={after}&sort=desc")
            if before:
                url += f"&before={before}"
            data = _get(url, timeout=25, retries=3, wait_sec=10)
            if not data or not data.get("data"):
                if _RATE_LIMITED:  # 429 — 持久限流, 停 (上层可续)
                    break
                stall += 1
                if stall >= 3:
                    break
                continue
            stall = 0
            rows = data["data"]
            if not rows:
                break
            out.extend(rows)
            try:
                oldest = min(int(r.get("created_utc") or 0) for r in rows)
            except Exception:  # noqa: BLE001
                oldest = 0
            if not oldest or oldest <= after:
                break  # 已到窗口下界
            nb = oldest - 1
            if before and nb >= before:
                break  # 游标不前进 (异常防死循环)
            before = nb
        return out

    def fetch_subreddit_posts_roll(self, subreddit: str, days: int = 7,
                                   cap: int = 3000,
                                   after: int | None = None,
                                   before: int | None = None,
                                   split: bool = False) -> dict:
        """v2.2: 帖滚动取货 → upsert_posts 兼容 dict 列表。

        返回 {posts: [...], raw: n} — 已滤 [Removed]/[Deleted]/无作者。
        before (2026-09-17, B2-a): 起点上界 —— 取货方传"我已存的最老时间", 只拉更老的缺口。
        """
        raw = self._roll("posts", subreddit, days=days, cap=cap, after=after,
                         before=before, split=split)
        posts = []
        for p in raw:
            title = p.get("title") or ""
            if title.startswith("[ Removed") or title.startswith("[ Deleted") \
                    or title == "[deleted]":
                continue
            if not p.get("author"):
                continue
            posts.append(self._post_to_dict(p, subreddit))
        return {"posts": posts, "raw": len(raw), "cap": cap, "days": days}

    def _comment_to_dict(self, c: dict) -> dict | None:
        """评论原始行 → upsert_comments 兼容 dict (roll 与单页共用同一条映射)。

        返回 None = 该行应丢弃 (deleted/removed/无作者/无正文)。
        2026-09-17 (P1-1): 从 fetch_subreddit_comments_roll 里抽出来 —— 新增的
        **单页** fetch_subreddit_comments 必须与 roll 用**同一套映射**, 否则两条腿
        入库的字段会漂移。
        """
        body = c.get("body") or ""
        if not body or body in ("[deleted]", "[removed]"):
            return None
        if not c.get("author"):
            return None
        cid = str(c.get("id") or "").strip()
        permalink = c.get("permalink") or ""
        sub = c.get("subreddit") or ""
        if not permalink and cid:
            link = c.get("link_id") or ""
            pid = (link[3:] if link.startswith("t3_") else link)
            permalink = (f"https://www.reddit.com/r/{sub}/comments/"
                         f"{pid}/comment/{cid}/")
        return {
            "comment_id": cid,
            "body": body,
            "link_id": c.get("link_id") or "",
            "subreddit": sub,
            "author": c.get("author") or "",
            "permalink": permalink,
            "score": int(c.get("score") or 0),
            "created_utc": int(c.get("created_utc") or c.get("created") or 0),
            # 2026-09-14 (§13.5 P1): 档案本就返回 parent_id —— 它区分
            # "顶层评论(t3_) vs 回复评论(t1_)", 是 L2 判重与"谁回了谁"的依据。
            "parent_id": (c.get("parent_id") or "").strip(),
        }

    def fetch_subreddit_comments(self, subreddit: str, limit: int = 50, days: int = 30,
                                 after_override: int | None = None,
                                 order: str = "desc") -> list[dict]:
        """**单页**评论拉取 (2026-09-17 P1-1: 评论 tick 增量腿) — 与 fetch_subreddit_posts 同构。

        - 冷启动: after_override=None → after = now - days (近 days 天)
        - 增量: after_override=上次水位 → 只拉该时刻之后的评论
        limit 上限 100 (ArcticShift 单次最大); 已滤 deleted/removed/无作者 (与 roll 同一映射)。

        为什么需要它: tick 的增量腿必须是**一页**, 不能复用 *_roll —— roll 会按 cap
        翻很多页 (那是"取货"语义), 每轮对每个到期 sub 跑 roll 会直接把上游额度打爆。

        order (2026-10-18 晚, 与帖腿同一个漏帖修复): 增量调用方**必须传 `asc`**。
        `desc` 取窗口内最新的 limit 条 + 水位前进 = 窗口超过 limit 时中间成片永久丢失。
        `asc` 取最老的 limit 条 → 水位只推进到"已连续覆盖的上界", 单调前进不跳跃。
        """
        import urllib.parse
        q = urllib.parse.quote(subreddit)
        _order = "asc" if str(order or "").strip().lower() == "asc" else "desc"
        after = (int(after_override) if after_override
                 else int(time.time()) - int(days) * 86400)
        url = (f"{ENDPOINT}/comments/search?subreddit={q}"
               f"&limit={min(limit * 2, 100)}&after={after}&sort={_order}")
        data = _get(url, timeout=20, retries=4, wait_sec=8)
        if not data or not data.get("data"):
            return self._fail(Exception(f"empty: {subreddit} comments"))
        out = []
        for c in data["data"]:
            d = self._comment_to_dict(c)
            if d is None:
                continue
            out.append(d)
            if len(out) >= limit:
                break
        return self._ok(out)

    def fetch_subreddit_comments_roll(self, subreddit: str, days: int = 7,
                                      cap: int = 3000,
                                      after: int | None = None,
                                      before: int | None = None,
                                      split: bool = False) -> dict:
        """v2.2: 评论滚动取货 → upsert_comments 兼容 dict 列表 (sub 级, 非按帖)。

        返回 {comments: [...], raw: n} — 字段: comment_id(id)/body/link_id/
        subreddit/author/permalink/score/created_utc; 已滤 deleted/removed/无作者。
        before (2026-09-17, B2-a): 起点上界 (取货方已存的最老时间) —— 别再重复翻已存前缀。
        """
        raw = self._roll("comments", subreddit, days=days, cap=cap, after=after,
                         before=before, split=split)
        comments = [d for d in (self._comment_to_dict(c) for c in raw) if d is not None]
        return {"comments": comments, "raw": len(raw), "cap": cap, "days": days}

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
