#!/usr/bin/env python3
"""Prowlo 搜索源 (v3.4, 2026-08-16 用户新增)。

Prowlo MCP (https://api.prowlo.com/mcp) 提供 Reddit 实时全文搜索:
  social_search(platform="reddit", query=关键词, limit=N, sort, subreddit=锚点)
  → 返回最多 N 条帖子 (实测 10 条/词, 3s 快, 质量高 — 召回是 AnySearch 的 5 倍)

用途: 解决 vibe_reddit 召回瓶颈 (之前源头只 1-2 帖 → prowlo 每词 10 条)。

鉴权: PROWLO_KEY 环境变量 (VPS .env, 不进仓库)。
失败语义: 返回 [] (由 collect_reddit 降级下一通道)。
"""

import hashlib
import json
import os
import urllib.parse
import urllib.request

from pipeline.providers import BaseProvider

PROWLO_ENDPOINT = "https://api.prowlo.com/mcp"
PROWLO_TIMEOUT = 20


def _mcp_call(method: str, params: dict, session_id: str | None = None,
              init: bool = False) -> tuple[dict | None, str | None]:
    """调用 Prowlo MCP (Streamable HTTP)。

    init=True 时先做 initialize (拿 Mcp-Session-Id), 再发目标请求。
    Returns: (result_json, session_id) — 失败返回 (None, None)。
    """
    key = os.getenv("PROWLO_KEY", "")
    if not key:
        return None, None
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {key}",
        # Cloudflare 拦截 urllib 默认 UA (Error 1010) — 浏览器 UA 伪装 (同 ArcticShift)
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    if init:
        # 先 initialize (MCP 握手, 拿 session)
        init_body = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "vibedollar", "version": "1.0"}},
        }).encode()
        init_req = urllib.request.Request(PROWLO_ENDPOINT, data=init_body, headers=headers,
                                          method="POST")
        try:
            with urllib.request.urlopen(init_req, timeout=PROWLO_TIMEOUT) as ir:
                ir_sid = ir.headers.get("Mcp-Session-Id")
                if ir_sid:
                    session_id = ir_sid
                    headers["Mcp-Session-Id"] = ir_sid
        except Exception:  # noqa: BLE001
            return None, None
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }).encode()
    req = urllib.request.Request(PROWLO_ENDPOINT, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=PROWLO_TIMEOUT) as r:
            raw = r.read().decode()
            new_sid = r.headers.get("Mcp-Session-Id") or session_id
            # 解析 SSE 格式 (data: {...})
            for line in raw.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    return json.loads(line[5:].strip()), new_sid
            return json.loads(raw), new_sid
    except Exception:  # noqa: BLE001 — 失败降级下一通道
        return None, None


class ProwloProvider(BaseProvider):
    name = "prowlo"

    def __init__(self):
        super().__init__()
        self._session_id = None

    def search_posts(self, keyword: str, limit: int = 10,
                     subreddit: str = "") -> list[dict]:
        """Prowlo social_search → 统一 dict 格式 (与 ArcticShift/AnySearch 兼容)。

        keyword: 搜索词
        limit: 返回条数 (实测 10 条/词 OK)
        subreddit: 锚点 (如 "lawncare") — 大幅提升相关性 (实测 r/selfhosted 等精准)
        """
        try:
            # 带 subreddit 锚点时把 query 简化为核心词 (prowlo 在 sub 内全文搜)
            params = {
                "platform": "reddit",
                "query": keyword,
                "limit": min(limit, 20),
                "sort": "relevance",
            }
            if subreddit:
                params["subreddit"] = subreddit.lstrip("r/")
            result, sid = _mcp_call("tools/call", {
                "name": "social_search",
                "arguments": params,
            }, self._session_id, init=True)  # init=True: 首次调用先握手拿 session
            if sid:
                self._session_id = sid
            if not result or "result" not in result:
                return self._fail(Exception(f"prowlo 无 result: {str(result)[:60]}"))
            content = result.get("result", {}).get("content", [])
            items = []
            for c in content:
                if c.get("type") == "text":
                    try:
                        data = json.loads(c["text"])
                        items = data.get("items", [])
                        break
                    except Exception:  # noqa: BLE001
                        continue
            out = []
            for p in items:
                url = ""
                if p.get("permalink"):
                    url = f"https://www.reddit.com{p['permalink']}"
                elif p.get("url"):
                    url = p["url"]
                source_id = hashlib.md5(
                    f"{p.get('redditId','')}:{url}:reddit".encode()).hexdigest()
                out.append({
                    "source_id": source_id,
                    # 2026-08-19: 与 arctic 对齐 — created_utc (post_store 时间戳)
                    "created_utc": int(p.get("createdUtc") or p.get("created_utc")
                                       or p.get("created") or 0),
                    "title": p.get("title") or "",
                    "body": p.get("body") or "",
                    "url": url,
                    "author": p.get("author") or "",
                    "platform": "reddit",
                    "search_keyword": keyword,
                    "subreddit": f"r/{p.get('subreddit')}" if p.get("subreddit") else "",
                    "score": p.get("score") or 0,
                    "comments_count": p.get("numComments") or p.get("comments") or 0,
                    "likes": 0,
                    "retweets": 0,
                    "replies": 0,
                })
            return self._ok(out)
        except Exception as e:  # noqa: BLE001 — 失败降级下一通道
            return self._fail(e)

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        return []
