#!/usr/bin/env python3
"""Prowlo MCP 实测探针 — 与 vibedollar 的 vibe_reddit 做返回质量对比。

用法:
    python tools/probe_prowlo.py --key prowlo_xxxx [--query "small team wiki tool"] [--limit 5]
    python tools/probe_prowlo.py --key prowlo_xxxx --batch   # 跑默认 6 组对比查询词

输出:
    stdout JSON; 详细结果写 data/prowlo_probe_<ts>.json / .md

说明:
    - 通过 streamable HTTP 调用 https://api.prowlo.com/mcp (MCP 协议)
    - 60 req/min 限速, 每次调用间 sleep 2s
    - live 搜索 (social_search) 计费: 免费档 50 次/天, 付费 200 次/天
"""

import argparse
import json
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path

MCP_URL = "https://api.prowlo.com/mcp"
USER_AGENT = "vibedollar-probe/1.0"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

# 与 vibedollar 对比用的默认查询词 (均来自 vibedollar 实测记录)
DEFAULT_QUERIES = [
    "small team wiki tool",
    "dog grooming business",
    "crm for solo consultants",
    "self hosted note taking",
    "email marketing",
    "invoice generator",
]


class ProwloClient:
    def __init__(self, api_key: str = ""):
        self.api_key = api_key
        self.session_id = None
        self._req_id = 0

    def _headers(self, stream: bool = True) -> dict:
        h = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/event-stream" if stream else "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    def _post(self, payload: dict, timeout: int = 45) -> tuple:
        self._req_id += 1
        payload = {"jsonrpc": "2.0", "id": self._req_id, **payload}
        data = json.dumps(payload).encode()
        last_err = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(MCP_URL, data=data, headers=self._headers(), method="POST")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = resp.read().decode()
                    sid = resp.headers.get("Mcp-Session-Id")
                    return resp.status, body, sid
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode(errors="replace"), None
            except Exception as e:  # noqa: BLE001 — 连接重置/超时等, 重试
                last_err = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"request failed after 3 attempts: {last_err}")

    @staticmethod
    def _parse_sse(body: str) -> dict:
        """解析 text/event-stream 里的 data: JSON 行。"""
        for line in body.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                raw = line[5:].strip()
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    continue
        # 兜底: 直接尝试整体解析
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return {"raw": body}

    def initialize(self) -> dict:
        status, body, sid = self._post(
            {"method": "initialize", "params": {"protocolVersion": "2024-11-05",
                                               "capabilities": {}, "clientInfo": {"name": "vibedollar-probe", "version": "1.0"}}}
        )
        if sid:
            self.session_id = sid
        return {"status": status, "result": self._parse_sse(body)}

    def list_tools(self) -> dict:
        status, body, _ = self._post({"method": "tools/list", "params": {}})
        return {"status": status, "result": self._parse_sse(body)}

    def call(self, tool: str, arguments: dict) -> dict:
        t0 = time.time()
        status, body, _ = self._post({"method": "tools/call", "params": {"name": tool, "arguments": arguments}})
        parsed = self._parse_sse(body)
        elapsed = round(time.time() - t0, 2)
        return {"status": status, "elapsed_s": elapsed, "result": parsed}

    @staticmethod
    def extract_text(result: dict) -> str:
        """从 call() 返回结构里取出 MCP content 的所有 text 段并拼接。

        call() 返回 {status, elapsed_s, result: <JSON-RPC 响应>},
        content 位于 result.result.content (Prowlo 长响应会分段)。
        """
        try:
            rpc = result.get("result") or {}
            inner = rpc.get("result") if isinstance(rpc, dict) else None
            content = inner.get("content", []) if isinstance(inner, dict) else []
            parts = [c.get("text", "") for c in content if c.get("type") == "text"]
            if parts:
                return "".join(parts)
        except Exception:
            pass
        return json.dumps(result, ensure_ascii=False)[:2000]


def main():
    # Windows 控制台默认 GBK, 正文含 emoji 会崩 — 强制 UTF-8 输出
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="Prowlo MCP probe")
    ap.add_argument("--key", required=True, help="Prowlo API key (prowlo_xxx)")
    ap.add_argument("--query", help="单个查询词")
    ap.add_argument("--limit", type=int, default=5, help="每条查询返回上限 (social_search max 20)")
    ap.add_argument("--batch", action="store_true", help="跑默认 6 组对比查询词")
    ap.add_argument("--platform", default="reddit")
    args = ap.parse_args()

    client = ProwloClient(args.key)
    print(f"== initialize ==", flush=True)
    init = client.initialize()
    print(json.dumps(init.get("result", {}), ensure_ascii=False)[:600], flush=True)
    time.sleep(1)

    queries = DEFAULT_QUERIES if args.batch else ([args.query] if args.query else DEFAULT_QUERIES[:1])

    out = {"ts": datetime.now().astimezone().isoformat(), "queries": []}
    out_path = DATA_DIR / f"prowlo_probe_{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    DATA_DIR.mkdir(exist_ok=True)
    for q in queries:
        print(f"\n===== social_search: {q!r} (limit={args.limit}) =====", flush=True)
        entry = {"query": q, "http_status": None, "elapsed_s": None, "error": None, "response": None}
        try:
            res = client.call("social_search", {"platform": args.platform, "query": q, "limit": args.limit})
            text = client.extract_text(res)
            entry.update({"http_status": res["status"], "elapsed_s": res["elapsed_s"], "response": text})
            print(text[:2500], flush=True)
        except Exception as e:  # noqa: BLE001 — 单查询失败不阻塞后续
            entry["error"] = str(e)
            print(f"[query failed] {e}", flush=True)
        out["queries"].append(entry)
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")  # 增量保存
        time.sleep(2)

    print(f"\nSaved -> {out_path}")


if __name__ == "__main__":
    main()
