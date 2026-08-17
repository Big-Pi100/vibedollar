#!/usr/bin/env python3
"""Kevsosmooth arctic-shift-mcp provider (v2 新增, 方案 3.2)。

背靠 Kevsosmooth/arctic-shift-mcp (npx github:...):
- search_reddit(query, subreddit, author) — 关键词+锚点搜索
- 零配置零 key (npx 拉取运行)
- 该 MCP 自带 422 timeout 重试 (成功率 70%→10/10, 社区实测)

本 provider 额外防御 (review #1):
- 重试带退避 (0.5s → 1s → 2s) + 总上限 (3 次)
- 失败降级 (返回 []) 不阻塞主流程
"""

import json
import subprocess
import time

from pipeline.providers import BaseProvider

NPM_PKG = "github:Kevsosmooth/arctic-shift-mcp"
CMD_TIMEOUT = 20
MAX_RETRIES = 3
BACKOFF = [0.5, 1.0, 2.0]


class KevsosmoothProvider(BaseProvider):
    name = "kevsosmooth"
    requires_anchor = True  # search_reddit 的 keyword 需要 subreddit 锚点 (API 强制)

    def _mcp_call(self, tool: str, args: dict, retries: int = MAX_RETRIES) -> dict | None:
        """MCP stdio 调用 (单次 tools/call)。失败返回 None。"""
        import tempfile
        script = f"""
import json, sys
from mcp.client.stdio import stdio_client, StdioServerParameters
import anyio

async def main():
    params = StdioServerParameters(
        command="npx",
        args=["-y", {json.dumps(NPM_PKG)}],
    )
    async with stdio_client(params) as (r, w):
        from mcp import ClientSession
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool({json.dumps(tool)}, {json.dumps(args)})
            for c in res.content:
                if c.type == "text":
                    print(c.text)
                    break
            else:
                print(json.dumps({{"items": []}}))

anyio.run(main)
"""
        for attempt in range(retries):
            t0 = time.time()
            try:
                with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
                    f.write(script)
                    sp = f.name
                out = subprocess.run(
                    ["python3", sp], capture_output=True, text=True, timeout=CMD_TIMEOUT,
                )
                if out.returncode == 0 and out.stdout.strip():
                    try:
                        return json.loads(out.stdout.strip().splitlines()[-1])
                    except Exception:
                        return None
                # 失败 → 退避重试
                time.sleep(BACKOFF[attempt] if attempt < len(BACKOFF) else 2.0)
            except Exception:  # noqa: BLE001
                time.sleep(BACKOFF[attempt] if attempt < len(BACKOFF) else 2.0)
            finally:
                try:
                    import os
                    os.unlink(sp)
                except Exception:
                    pass
        return None

    def search_posts(self, keyword: str, limit: int = 5, subreddit: str = "") -> list[dict]:
        """search_reddit(query=keyword, subreddit=subreddit) → 统一 dict 格式。"""
        try:
            result = self._mcp_call("search_reddit", {
                "query": keyword, "subreddit": subreddit or None,
            })
            if not result:
                return self._fail(Exception("kevsosmooth 无结果"))
            items = result.get("items", result.get("posts", [])) if isinstance(result, dict) else []
            out = []
            for p in items[:limit]:
                url = p.get("url") or f"https://www.reddit.com{p.get('permalink','')}"
                out.append({
                    "source_id": p.get("id", ""),
                    "title": p.get("title", ""),
                    "body": p.get("selftext", p.get("body", "")),
                    "url": url,
                    "author": p.get("author", ""),
                    "platform": "reddit",
                    "search_keyword": keyword,
                    "subreddit": f"r/{p.get('subreddit')}" if p.get("subreddit") else "",
                    "score": p.get("score", 0),
                    "comments_count": p.get("num_comments", 0),
                })
            return self._ok(out)
        except Exception as e:  # noqa: BLE001 — 失败降级
            return self._fail(e)

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        return []

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        return []
