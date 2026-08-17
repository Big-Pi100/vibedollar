#!/usr/bin/env python3
"""Product Hunt → MCP 找客户测试 (2026-08-17)

对 6 个真实 PH 项目调 vibe_reddit, 验证能否找到潜在客户。
"""
import json
import time
import httpx

BASE = "https://mcp.vibedollar.net/mcp"
KEY = open("data/ph_test_key.txt").read().strip()

PROJECTS = [
    {"name": "CostLogic", "product": "AI construction takeoff and cost estimation software for contractors"},
    {"name": "Vidaya", "product": "healthspan score app that tracks wearables, labs and DNA"},
    {"name": "Expeditione", "product": "interactive 3D encyclopedia for learning"},
    {"name": "Chert", "product": "AI video agents that work over FaceTime for iOS developers"},
    {"name": "Inferock Bench", "product": "independent receipt and audit log for every LLM API call"},
    {"name": "AirAlarm", "product": "smart alarm clock that wakes you at the end of your sleep cycle"},
]

results = []


def get_session():
    with httpx.Client(timeout=30) as c:
        r = c.post(BASE, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                               "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                          "clientInfo": {"name": "ph-test", "version": "1"}}},
                   headers={"Content-Type": "application/json",
                            "Accept": "application/json, text/event-stream"})
        return r.headers.get("mcp-session-id")


def call(sid, tool, args, to=120):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if sid:
        h["mcp-session-id"] = sid
    h["Authorization"] = f"Bearer {KEY}"
    with httpx.Client(timeout=to) as c:
        r = c.post(BASE, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": tool, "arguments": args}}, headers=h)
        for line in r.text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:])
                except Exception:
                    continue
                res = msg.get("result", {})
                content = res.get("content", [{}])
                if content and content[0].get("type") == "text":
                    try:
                        return json.loads(content[0]["text"])
                    except Exception:
                        return content[0]["text"]
    return None


def main():
    sid = get_session()
    for p in PROJECTS:
        name = p["name"]
        t0 = time.time()
        print(f"=== {name} ===", flush=True)
        print(f"  产品: {p['product']}", flush=True)
        try:
            r = call(sid, "vibe_reddit", {"product": p["product"], "max_results": 3})
            if isinstance(r, dict) and r.get("data"):
                d = r["data"]
                posts = d.get("posts", [])
                report = d.get("report") or {}
                verdict = report.get("verdict") or {}
                elapsed = round(time.time() - t0)
                print(f"  ✅ 找到 {len(posts)} 条线索 @ {elapsed}s", flush=True)
                for post in posts[:3]:
                    print(f"     [{post.get('score', 0)}] r/{post.get('subreddit', '?'):20} {post.get('title', '')[:55]}", flush=True)
                print(f"  verdict: {verdict.get('level')} | {verdict.get('conclusion', '')[:60]}", flush=True)
                results.append({"name": name, "ok": True, "n": len(posts),
                                "posts": posts, "verdict": verdict.get("level"),
                                "elapsed": elapsed, "product": p["product"]})
            elif isinstance(r, dict) and r.get("error"):
                print(f"  ❌ 错误: {r['error'][:100]}", flush=True)
                results.append({"name": name, "ok": False, "error": r["error"]})
            else:
                print(f"  ❌ 无结果: {str(r)[:100]}", flush=True)
                results.append({"name": name, "ok": False, "raw": str(r)[:100]})
        except Exception as e:
            print(f"  ❌ 异常: {str(e)[:100]}", flush=True)
            results.append({"name": name, "ok": False, "error": str(e)[:100]})
        print("", flush=True)
        time.sleep(2)  # 避免限流

    json.dump(results, open("data/ph_test_results.json", "w"), ensure_ascii=False, indent=2)
    print(f"\n结果已存 data/ph_test_results.json ({len(results)} 项目)")


if __name__ == "__main__":
    main()
