#!/usr/bin/env python3
"""P0b PoC: 找被删帖样本 — 验证 Arctic Shift removed_by_category 区分度。"""
import json
import urllib.request

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146.0.0.0 Safari/537.36",
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
    "meta-app": "download-tool",
}


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


for sub in ["SaaS", "SaaSMarketing", "sideprojects", "notebooklm"]:
    u = (f"https://arctic-shift.photon-reddit.com/api/posts/search"
         f"?subreddit={sub}&limit=100&sort=desc&sort_type=score")
    try:
        data = get(u).get("data", [])
        removed = [p for p in data if p.get("removed_by_category") or p.get("removed_by")]
        print(f"[{sub}] 共{len(data)}条, removed 标记: {len(removed)} 条")
        for p in removed[:2]:
            t = str(p.get("title") or "")[:30]
            print(f"   id={p.get('id')} removed_by_category={p.get('removed_by_category')} "
                  f"removed_by={p.get('removed_by')} title={t!r} author={p.get('author')}")
    except Exception as e:
        print(f"[{sub}] 失败: {type(e).__name__}: {str(e)[:100]}")
