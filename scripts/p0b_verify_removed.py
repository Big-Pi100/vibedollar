#!/usr/bin/env python3
"""P0b PoC: 确认 removed 帖字段值 + 按 id 存活判定示例。"""
import json
import time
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


# 1. removed 帖的具体字段值
before = int(time.time()) - 30 * 86400
u = f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=SaaS&limit=100&before={before}"
data = get(u).get("data", [])
removed = [p for p in data if p.get("removed_by_category") or p.get("removed_by")]
print(f"=== 被删帖字段值 (样本 {len(removed)}/{len(data)}) ===")
from collections import Counter
cats = Counter(p.get("removed_by_category") for p in removed)
print("removed_by_category 分布:", dict(cats))
for p in removed[:3]:
    print(f"  id={p.get('id')} removed_by_category={p.get('removed_by_category')!r} "
          f"removed_by={p.get('removed_by')!r} author={p.get('author')!r} "
          f"title={str(p.get('title'))[:30]!r}")

# 2. 存活帖判定示例 (按 id)
alive = [p for p in data if not p.get("removed_by_category") and not p.get("removed_by")]
print(f"\n=== 存活帖示例 (按 id 判定) ===")
for p in alive[:3]:
    print(f"  id={p.get('id')} removed_by_category={p.get('removed_by_category')!r} "
          f"title={str(p.get('title'))[:30]!r} score={p.get('score')} comments={p.get('num_comments')}")

# 3. 模拟 A2 选材存活判定流程: posts/ids 批量查
ids = ",".join("t3_" + p.get("id") for p in removed[:3] + alive[:3])
u2 = f"https://arctic-shift.photon-reddit.com/api/posts/ids?ids={ids}"
d2 = get(u2).get("data", [])
print(f"\n=== posts/ids 批量查询 ({len(d2)}/{len(ids.split(','))} 条返回) ===")
for p in d2:
    status = "存活" if not p.get("removed_by_category") else f"被删({p.get('removed_by_category')})"
    print(f"  {status}: id={p.get('id')} title={str(p.get('title'))[:28]!r}")
