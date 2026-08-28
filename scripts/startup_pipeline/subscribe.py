"""订阅器: email_found 产品 → 营销账号轮转 → 本地 vibe_subscribe (2026-08-24 P2)。

用法: python subscribe.py [--limit N] [--dry-run]
调用: 本地 HTTP 127.0.0.1:8769 (MCP 协议, 严格产品路径, 不走公网)
限速: 1 订阅/秒 (防 _v3_immediate LLM 线程风暴)
账号: vibedollar_mkt_01..NN (starter 2 订阅/账号 — 轮转)
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import conn

BASE = "http://127.0.0.1:8769/mcp"
# M2 (2026-08-25): 环境变量注入 (MKT_KEYS="k1,k2" — 防硬编码弱密钥);
# 无 env 时保持默认 (mkt_01-08 真实 pro 营销账号)
MKT_KEYS = [k.strip() for k in os.environ.get("MKT_KEYS", "").split(",") if k.strip()] or \
    [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 9)]
# 账号上限见服务端校验 (营销账号 pro 10 — 判断 L91 用 10)# 2026-08-25 M3: 删残留定义 (原 starter 2 注释过时 — 账号全 pro)


def _mcp_call(payload, session=None, key=""):
    cmd = ["curl", "-s", "-m", "120", "-X", "POST", BASE,
           "-H", "Content-Type: application/json",
           "-H", "Accept: application/json, text/event-stream"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if session:
        cmd += ["-H", f"Mcp-Session-Id: {session}"]
    cmd += ["-d", json.dumps(payload)]
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def _session(key):
    """MCP initialize → session id (响应头)。"""
    hdr = "/tmp/mcp_hdr_sub.txt"
    subprocess.run(["curl", "-s", "-m", "40", "-D", hdr, "-X", "POST", BASE,
                    "-H", "Content-Type: application/json",
                    "-H", "Accept: application/json, text/event-stream",
                    "-H", f"Authorization: Bearer {key}",
                    "-d", '{"jsonrpc":"2.0","id":1,"method":"initialize",'
                          '"params":{"protocolVersion":"2025-03-26","capabilities":{},'
                          '"clientInfo":{"name":"vibedollar-mkt","version":"1.0"}}}'],
                   capture_output=True, text=True, cwd="/tmp")
    for line in open(hdr):
        if "mcp-session-id" in line.lower():
            return line.split(":", 1)[1].strip()
    return ""


def subscribe_one(key, product):
    """本地 MCP 订阅单个产品。返回 (ok, sub_id)。"""
    sess = _session(key)
    if not sess:
        return False, 0
    _mcp_call({"jsonrpc": "2.0", "method": "notifications/initialized",
               "params": {}}, sess, key)
    r = _mcp_call({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                   "params": {"name": "vibe_subscribe",
                              "arguments": {"product": product,
                                            "enable_competitor_kw": True}}}, sess, key)
    m = re.search(r'"subscription_id":(\d+)', r)
    if m:
        return True, int(m.group(1))
    print(f"    [err] 响应: {r[:150]}")
    return False, 0


def _active_subs(c, key):
    return c.execute("SELECT COUNT(*) FROM product_subs WHERE api_key=? AND status='active'",
                     (key,)).fetchone()[0]


def run(limit=10, dry_run=False):
    c = conn()
    rows = c.execute(
        "SELECT id, name, domain FROM startup_pipeline "
        "WHERE email_status='found' AND sub_status IN ('pending','failed') "
        "AND domain != '' LIMIT ?",
        (limit,)).fetchall()
    if not rows:
        print("无待订阅产品 (email_status=found 且未订阅)")
        c.close()
        return
    # 分配账号: 轮转找有空位的
    ok_n = fail_n = 0
    for sid, name, domain in rows:
        key = None
        for k in MKT_KEYS:
            if _active_subs(c, k) < 10:  # 营销账号 pro 上限 10 (2026-08-24 扩池)
                key = k
                break
        if not key:
            print(f"  ⏸ 账号池满 ({len(MKT_KEYS)}×pro {len(MKT_KEYS)*10} 订阅) — 停止")
            break
        product = name[:80]
        if dry_run:
            print(f"  [dry] {name[:30]} → {key[:20]}...")
            ok_n += 1
            continue
        ok, subid = subscribe_one(key, product)
        if ok:
            c.execute("UPDATE startup_pipeline SET sub_id=?, sub_status='subscribed' WHERE id=?",
                      (subid, sid))
            print(f"  ✅ {name[:28]}: sub{subid} ({key[:24]})")
            ok_n += 1
        else:
            c.execute("UPDATE startup_pipeline SET sub_status='failed' WHERE id=?", (sid,))
            print(f"  ❌ {name[:28]}: 订阅失败")
            fail_n += 1
        c.commit()
        time.sleep(1)  # 限速 1/s
    c.close()
    print(f"\n订阅完成: 成功 {ok_n} / 失败 {fail_n} / 待续 {len(rows)-ok_n-fail_n}")


if __name__ == "__main__":
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 10
    run(limit, dry_run="--dry-run" in args)
