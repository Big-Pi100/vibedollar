#!/usr/bin/env python3
"""P0b PoC: 验证 Arctic Shift 帖查询 — 字段是否含 removed 状态 (存活判定可行性)。"""
import json
import urllib.request

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146.0.0.0 Safari/537.36",
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
    "meta-app": "download-tool",
}


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def probe(url, label):
    print(f"=== {label} ===")
    print(f"URL: {url[:110]}")
    try:
        d = get(url)
    except Exception as e:
        print(f"  请求失败: {type(e).__name__}: {e}")
        return
    data = d.get("data", [])
    print(f"  返回条数: {len(data)}")
    if not data:
        print(f"  原始: {str(d)[:200]}")
        return
    p = data[0]
    keys = sorted(p.keys())
    print(f"  字段数: {len(keys)}")
    print(f"  id={p.get('id')} title={str(p.get('title'))[:45]}")
    print(f"  author={p.get('author')} score={p.get('score')} num_comments={p.get('num_comments')}")
    removed = {k: p.get(k) for k in keys if "remov" in k or "delet" in k or k in ("author", "selftext", "title")}
    print(f"  removed/deleted 相关: {removed}")
    return p


if __name__ == "__main__":
    probe("https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=notebooklm&limit=3",
          "1. r/notebooklm 最新帖 (存活样本)")
    # 2-4. removed 过滤 — 验证被删帖字段 (区分度)
    for params in ("removed=true", "removed_by_category=moderator", "removed_by_category=author"):
        probe(f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=notebooklm&limit=3&{params}",
              f"2. removed 过滤: {params}")
    # 5. 按 id 查 (post 查询端点 — A2 选材按 id 判存活)
    probe("https://arctic-shift.photon-reddit.com/api/posts/ids?ids=t3_1w2klf1",
          "3. 按 id 查 (t3_1w2klf1)")
