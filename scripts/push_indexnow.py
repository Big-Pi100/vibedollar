#!/usr/bin/env python3
"""R30 (2026-08-26 冷启动 W1): IndexNow 推送 — 新文章发布后主动通知
Bing/Yandex/Seznam (比等爬快).

用法:
  python push_indexnow.py                          # 推送 sitemap 全量
  python push_indexnow.py https://vibedollar.net/blog/xxx/   # 单 URL
Key: env INDEXNOW_KEY 优先; 否则读 site 根 key 文件 (自动发现
     {key}.txt — key 本身不进 git)
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOST = "vibedollar.net"
SITE_DIR = Path(os.environ.get("VIBEDOLLAR_SITE_DIR", "/opt/vibedollar/site"))


def _key() -> str:
    k = os.environ.get("INDEXNOW_KEY", "").strip()
    if k:
        return k
    # 自动发现 site 根 {key}.txt
    if SITE_DIR.is_dir():
        for f in SITE_DIR.glob("*.txt"):
            if f.name[:8].isalnum() and len(f.stem) >= 16:
                return f.stem
    return ""


def push(urls: list[str], key: str) -> dict:
    payload = {
        "host": HOST,
        "key": key,
        "keyLocation": f"https://{HOST}/{key}.txt",
        "urlList": urls,
    }
    req = urllib.request.Request(
        "https://api.indexnow.org/indexnow",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return {"status": r.status, "msg": r.read().decode()[:80]}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "msg": e.read().decode()[:80]}
    except Exception as e:  # noqa: BLE001
        return {"status": 0, "msg": str(e)[:80]}


def all_urls() -> list[str]:
    try:
        with urllib.request.urlopen(f"https://{HOST}/sitemap.xml", timeout=20) as r:
            xml = r.read().decode()
        return re.findall(r"<loc>(.*?)</loc>", xml)
    except Exception:  # noqa: BLE001
        return [f"https://{HOST}/"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="*", help="要推送的 URL (缺省 = sitemap 全量)")
    a = ap.parse_args()
    key = _key()
    if not key:
        print("IndexNow key 未找到 (设 INDEXNOW_KEY 或 site 根有 {key}.txt)")
        sys.exit(1)
    urls = a.urls or all_urls()
    r = push(urls, key)
    print(f"推送 {len(urls)} urls → {r}")
    sys.exit(0 if r.get("status") == 202 else 1)
