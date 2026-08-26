#!/usr/bin/env python3
"""vibedollar MCP 官方客户端示例 (2026-08-26 P1 — 消解缺口 ①②③)。

用法:
  python mcp_client_example.py                    # 示例流程 (list_subs + balance)
  python mcp_client_example.py leads <sub_id> <n> # 领取候选 (素材拉取)

关键点 (dogfooding 踩坑总结):
  ① 必须双 Accept: "application/json, text/event-stream" (缺 → 406)
  ② 响应是 SSE: 取 "data:" 行 JSON (非纯 JSON)
  ③ 参数名以 tools/list 为准: vibe_leads(subscription_id, limit)
     (不是 sub_id/fetch_n)
"""
import argparse
import json
import sys
import uuid

import httpx

URL = "https://mcp.vibedollar.net/mcp"
HDRS_BASE = {"Content-Type": "application/json",
             "Accept": "application/json, text/event-stream"}


def parse_sse(resp: httpx.Response) -> dict:
    """SSE body → JSON (取 data: 行——缺口 ②)。"""
    for line in resp.text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return {}


class MCPClient:
    def __init__(self, api_key: str):
        self.key = api_key
        self.session_id = self._init()

    def _init(self) -> str:
        r = httpx.post(URL, json={"jsonrpc": "2.0", "id": "1", "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "example", "version": "1.0"}}},
            timeout=30, headers=HDRS_BASE)
        sid = r.headers.get("mcp-session-id")
        if not sid:
            raise RuntimeError(f"initialize 失败: {r.status_code}")
        return sid

    def call(self, tool: str, args: dict) -> dict:
        payload = {"jsonrpc": "2.0", "id": str(uuid.uuid4()),
                   "method": "tools/call",
                   "params": {"name": tool, "arguments": args}}
        r = httpx.post(URL, json=payload, timeout=30,
                       headers={**HDRS_BASE, "Authorization": f"Bearer {self.key}",
                                "Mcp-Session-Id": self.session_id})
        return parse_sse(r)

    def text(self, resp: dict) -> str:
        return resp.get("result", {}).get("content", [{}])[0].get("text", "{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", nargs="?", default="demo", help="demo | leads")
    ap.add_argument("sub_id", nargs="?", type=int, default=0)
    ap.add_argument("limit", nargs="?", type=int, default=5)
    ap.add_argument("--key", default="")
    a = ap.parse_args()
    key = a.key or input("API key: ").strip()
    mc = MCPClient(key)

    if a.action == "leads":
        resp = mc.call("vibe_leads", {"subscription_id": a.sub_id, "limit": a.limit})
        data = json.loads(mc.text(resp))
        leads = data.get("data", {}).get("posts", [])
        print(f"领取 {len(leads)} 条 (source_status={data.get('data',{}).get('source_status')}):")
        for l in leads:
            print(f"  [{l.get('score')}分] {(l.get('title') or '')[:60]}")
        return

    # demo: list_subs 候选量 + balance
    resp = mc.call("vibe_list_subs", {})
    subs = json.loads(mc.text(resp)).get("data", {}).get("subscriptions", [])
    print(f"订阅 {len(subs)} 个 (top 3 候选):")
    for s in sorted(subs, key=lambda x: -(x.get("new_leads") or 0))[:3]:
        print(f"  sub{s['id']} {s.get('product','')[:28]:30} 候选 {s.get('new_leads', 0)}")
    resp2 = mc.call("vibe_balance", {})
    print("balance:", mc.text(resp2)[:120])


if __name__ == "__main__":
    sys.exit(main())
