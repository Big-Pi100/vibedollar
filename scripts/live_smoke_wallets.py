"""线上 MCP 冒烟: 双钱包 + 结算币种 (2026-09-10 分币种)。

用法:
  set VIBE_API_KEY=vibedollar_xxx      (Windows: $env:VIBE_API_KEY="...")
  python scripts/live_smoke_wallets.py [subscription_id]

key 只从环境变量读 (不进仓库); subscription_id 默认 367 (dog 订阅,
额度 30,000/月 → 领取少量候选不产生费用)。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

ENDPOINT = "https://mcp.vibedollar.net/mcp"
KEY = os.environ.get("VIBE_API_KEY", "").strip()
if not KEY:
    sys.exit("请设置 VIBE_API_KEY 环境变量 (不要写进代码/仓库)")
SUB = int(sys.argv[1]) if len(sys.argv) > 1 else 367

_sid = {"v": None}


def _post(payload, notify=False):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(ENDPOINT, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    req.add_header("Authorization", f"Bearer {KEY}")
    if _sid["v"]:
        req.add_header("Mcp-Session-Id", _sid["v"])
    with urllib.request.urlopen(req, timeout=45) as resp:
        sid = resp.headers.get("Mcp-Session-Id")
        if sid:
            _sid["v"] = sid
        raw = resp.read().decode("utf-8", "replace")
    if notify:
        return None
    out = None
    for line in raw.splitlines():
        if line.startswith("data:"):
            try:
                obj = json.loads(line[5:].strip())
            except Exception:
                continue
            if "result" in obj or "error" in obj:
                out = obj
    if out is None:
        try:
            out = json.loads(raw)
        except Exception:
            out = {"raw": raw[:300]}
    return out


def call(name, args=None):
    r = _post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": args or {}}})
    res = (r or {}).get("result") or {}
    content = res.get("content") or []
    for c in content:
        if c.get("type") == "text":
            try:
                return json.loads(c["text"])
            except Exception:
                return {"text": c["text"][:400]}
    return r


def main():
    init = _post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2024-11-05",
                             "capabilities": {},
                             "clientInfo": {"name": "wallet-smoke", "version": "1"}}})
    print("session:", _sid["v"], "| server:", ((init or {}).get("result") or {}).get("serverInfo"))
    _post({"jsonrpc": "2.0", "method": "notifications/initialized"}, notify=True)

    print("\n=== 1. vibe_balance ===")
    b = call("vibe_balance")
    d = b.get("data") if isinstance(b, dict) and "data" in b else b
    for k in ("ok", "tier", "credit_usd", "credit_cny", "settlement_currency",
              "settlement_currency_source", "billing_model"):
        print(f"  {k} = {d.get(k)}")
    print("  wallets =", json.dumps(d.get("wallets"), ensure_ascii=False))
    print("  claim_quota =", json.dumps(d.get("claim_quota"), ensure_ascii=False))

    print("\n=== 2. vibe_set_currency('usd') ===")
    r = call("vibe_set_currency", {"currency": "usd"})
    rd = r.get("data") if isinstance(r, dict) and "data" in r else r
    print("  ->", json.dumps({k: rd.get(k) for k in
                              ("ok", "settlement_currency", "settlement_currency_source")},
                             ensure_ascii=False))

    print("\n=== 3. vibe_set_currency('cny') ===")
    r = call("vibe_set_currency", {"currency": "cny"})
    rd = r.get("data") if isinstance(r, dict) and "data" in r else r
    print("  ->", json.dumps({k: rd.get(k) for k in
                              ("ok", "settlement_currency", "settlement_currency_source")},
                             ensure_ascii=False))

    print("\n=== 4. 恢复自动 ('') ===")
    r = call("vibe_set_currency", {"currency": ""})
    rd = r.get("data") if isinstance(r, dict) and "data" in r else r
    print("  ->", json.dumps({k: rd.get(k) for k in
                              ("ok", "settlement_currency", "settlement_currency_source")},
                             ensure_ascii=False))

    print(f"\n=== 5. vibe_leads(subscription_id={SUB}, limit=2) — 看 billing 币种 ===")
    r = call("vibe_leads", {"subscription_id": SUB, "limit": 2})
    rd = r.get("data") if isinstance(r, dict) and "data" in r else r
    bl = (rd or {}).get("billing") or {}
    print("  count =", (rd or {}).get("count"), "| source_status =", (rd or {}).get("source_status"))
    print("  billing =", json.dumps(bl, ensure_ascii=False))
    print("  cost_usd =", (rd or {}).get("cost_usd"))

    print("\n=== 6. 无效币种应被拒 ===")
    r = call("vibe_set_currency", {"currency": "eur"})
    print("  ->", json.dumps(r, ensure_ascii=False)[:220])


if __name__ == "__main__":
    main()
