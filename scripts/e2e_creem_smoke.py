#!/usr/bin/env python3
"""vibedollar Creem 端到端冒烟 (等 test key 联调用; 未配置时明确退出并给出指引)。

覆盖: healthz → 创建测试 checkout → 模拟 webhook (验签+置 tier) → 查 tier。

用法 (境外 VPS, 需先完成 deploy_creem.sh):
  export CREEM_API_KEY=creem_test_xxx
  export CREEM_WEBHOOK_SECRET=xxx
  export CREEM_VARIANT_STARTER_ID=variant_xxx
  export CREEM_VARIANT_PRO_ID=variant_xxx
  export VIBEDOLLAR_INTERNAL_TOKEN=xxx
  export VIBEDOLLAR_DB_PATH=/opt/vibedollar/data/mcp_store.db
  .venv/bin/python scripts/e2e_creem_smoke.py --api-key vibedollar_e2e0000000000 --plan pro

退出码: 0=全通过; 1=未配置/失败; 2=缺少必填参数。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

BASE_URL = "http://127.0.0.1:8780"
INTERNAL_BASE = "http://127.0.0.1:8771"


def _fail(msg: str, code: int = 1) -> None:
    print(f"[FAIL] {msg}", file=sys.stderr)
    sys.exit(code)


def _sign(secret: str, raw: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def _post(url: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return e.code, {}


def _get(url: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Creem e2e 冒烟")
    parser.add_argument("--api-key", required=True, help="测试 api_key (vibedollar_ 前缀)")
    parser.add_argument("--plan", default="starter", choices=["starter", "pro"])
    parser.add_argument("--base", default=BASE_URL, help="creem_payment 服务地址")
    parser.add_argument("--db", default="", help="mcp_store.db (默认读 VIBEDOLLAR_DB_PATH 或 data/mcp_store.db)")
    args = parser.parse_args()

    import os

    secret = os.environ.get("CREEM_WEBHOOK_SECRET", "").strip()
    db_path = args.db or os.environ.get("VIBEDOLLAR_DB_PATH", "").strip()
    if not secret or not db_path:
        _fail(
            "缺少 CREEM_WEBHOOK_SECRET / VIBEDOLLAR_DB_PATH 环境变量。"
            "该脚本需在配置好 .env 的境外 VPS 上运行 (等 test key 联调)。"
        )

    # 1) healthz
    code, body = _get(f"{args.base}/healthz")
    assert body.get("ok") is True, f"healthz 异常: {code} {body}"
    print("[OK] healthz")

    # 2) 创建 checkout (POST, api_key 在 body, 不落 URL)
    code, body = _post(
        f"{args.base}/creem/checkout",
        {"plan": args.plan, "api_key": args.api_key, "email": "e2e@vibedollar.test"},
    )
    if code != 200 or not body.get("url"):
        _fail(f"checkout 创建失败: {code} {body}")
    print(f"[OK] checkout 创建: {body['url'][:60]}...")

    # 3) 模拟 Creem webhook (subscription.paid → 置 tier)
    #    验签基于原始字节, 必须原样 POST raw body
    payload = {
        "id": "evt_e2e_smoke",
        "type": "subscription.paid",
        "data": {
            "object": {
                "id": "sub_e2e_smoke",
                "status": "active",
                "metadata": {"api_key": args.api_key, "plan": args.plan},
                "current_period_end": "2099-01-01T00:00:00Z",
            }
        },
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        f"{args.base}/creem/webhook",
        data=raw,
        headers={"creem-signature": _sign(secret, raw), "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            code, body = resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        code = e.code
        body = {}
    if code != 200 or body.get("summary") != "tier_set":
        _fail(f"webhook 置 tier 失败: {code} {body}")
    print(f"[OK] webhook 置 tier: {body}")

    # 4) 查 tier (直连 mcp_store.db)
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?", (args.api_key,)).fetchone()
    finally:
        conn.close()
    if row is None or row[0] != args.plan:
        _fail(f"api_keys.tier 未生效: {row}")
    print(f"[OK] api_keys.tier = {row[0]} (provider='creem' 置 tier 生效)")

    print("\n[e2e PASS] healthz → checkout → webhook → tier 全链路通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
