"""P6 压力测试 (2026-08-25): MCP 工具并发压测 (万人模拟)。

用法: python scripts/stress_mcp.py [--concurrency N] [--requests M]
测: vibe_leads 读并发 — 吞吐/延迟(p50/p95)/错误率
"""
import json, os, subprocess, sys, time, statistics, threading

BASE = "http://127.0.0.1:8769/mcp"
# 营销账号 (mkt_02 — sub 162 属于它)
KEY = "vibedollar_mkt_02_" + "m" * 24
SUB_ID = 162

def _call(payload, sess, key):
    cmd = ["curl", "-s", "-m", "30", "-X", "POST", BASE,
           "-H", "Content-Type: application/json",
           "-H", "Accept: application/json, text/event-stream",
           "-H", f"Authorization: Bearer {key}"]
    if sess:
        cmd += ["-H", f"Mcp-Session-Id: {sess}"]
    cmd += ["-d", json.dumps(payload)]
    return subprocess.run(cmd, capture_output=True, text=True).stdout

def new_session():
    hdr = f"/tmp/stress_hdr_{time.time_ns()}.txt"
    subprocess.run(["curl", "-s", "-m", "20", "-D", hdr, "-X", "POST", BASE,
                    "-H", "Content-Type: application/json",
                    "-H", "Accept: application/json, text/event-stream",
                    "-H", f"Authorization: Bearer {KEY}",
                    "-d", '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"stress","version":"1.0"}}}'],
                   capture_output=True, text=True, cwd="/tmp")
    sess = ""
    try:
        for line in open(hdr):
            if "mcp-session-id" in line.lower():
                sess = line.split(":", 1)[1].strip()
    except Exception:
        pass
    try:
        os.remove(hdr)
    except Exception:
        pass
    return sess

def worker(n_reqs, results, idx):
    sess = new_session()
    if not sess:
        results.extend([(0.0, False)] * n_reqs)
        return
    for i in range(n_reqs):
        t0 = time.time()
        r = _call({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                   "params": {"name": "vibe_leads",
                              "arguments": {"subscription_id": SUB_ID}}}, sess, KEY)
        dt = time.time() - t0
        ok = '"error"' not in r and r.strip() != ""
        results.append((dt, ok))

def run(concurrency=20, requests=60):
    n_per = max(1, requests // concurrency)
    results = []
    threads = [threading.Thread(target=worker, args=(n_per, results, i))
               for i in range(concurrency)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    dt = time.time() - t0
    total = len(results)
    ok = sum(1 for _, o in results if o)
    lats = sorted(r[0] for r in results)
    p50 = lats[len(lats)//2] if lats else 0
    p95 = lats[int(len(lats)*0.95)] if lats else 0
    print(f"并发 {concurrency} × {n_per} = {total} 请求 | {dt:.1f}s")
    print(f"吞吐: {total/dt:.1f} req/s")
    print(f"成功: {ok}/{total} ({ok/total*100:.0f}%)")
    print(f"延迟: p50 {p50*1000:.0f}ms | p95 {p95*1000:.0f}ms | max {max(lats)*1000:.0f}ms")

if __name__ == "__main__":
    args = sys.argv[1:]
    run(concurrency=int(args[args.index("--concurrency")+1]) if "--concurrency" in args else 20,
        requests=int(args[args.index("--requests")+1]) if "--requests" in args else 60)
