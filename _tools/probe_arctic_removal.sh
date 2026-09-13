#!/bin/bash
# 2026-09-13 P0 调查: Arctic Shift 档案是否含"移除/删除"字段 (只读, 不写库)
set -u
UA="vibedollar-probe/1.0 (+https://vibedollar.net)"
API="https://arctic-shift.photon-reddit.com/api"

echo "=== 1. posts/search 原始字段 (取 2 条)"
curl -s -m 40 -A "$UA" "$API/posts/search?subreddit=ClaudeAI&limit=2&sort=desc" -o /tmp/arctic_posts.json
python3 - <<'PY'
import json
try:
    d = json.load(open("/tmp/arctic_posts.json"))
except Exception as e:
    print("解析失败:", e, open("/tmp/arctic_posts.json").read()[:200]); raise SystemExit
rows = d.get("data") or []
print("rows:", len(rows))
if rows:
    print("KEYS(全):", sorted(rows[0].keys()))
    for k in ("removed_by_category", "removed", "mod_note", "selftext", "author",
              "score", "locked", "stickied", "over_18", "num_comments"):
        if k in rows[0]:
            print(f"   {k} = {str(rows[0][k])[:70]}")
    print("含 remov/delet/mod 的键:",
          [k for k in rows[0].keys() if any(t in k.lower() for t in ("remov", "delet", "mod"))])
PY

echo
echo "=== 2. comments/search 原始字段 (对照)"
curl -s -m 40 -A "$UA" "$API/comments/search?subreddit=ClaudeAI&limit=2&sort=desc" -o /tmp/arctic_comments.json
python3 - <<'PY'
import json
try:
    d = json.load(open("/tmp/arctic_comments.json"))
except Exception as e:
    print("解析失败:", e); raise SystemExit
rows = d.get("data") or []
print("rows:", len(rows))
if rows:
    print("KEYS(全):", sorted(rows[0].keys()))
    print("含 remov/delet/mod 的键:",
          [k for k in rows[0].keys() if any(t in k.lower() for t in ("remov", "delet", "mod"))])
PY

echo
echo "=== 3. 用 inline 脚本直接问"有没有该字段"(统计 100 条里出现的键)"
curl -s -m 60 -A "$UA" "$API/posts/search?subreddit=ClaudeAI&limit=100&sort=desc" -o /tmp/arctic_posts100.json
python3 - <<'PY'
import json
d = json.load(open("/tmp/arctic_posts100.json"))
rows = d.get("data") or []
keys = {}
for r in rows:
    for k in r:
        keys[k] = keys.get(k, 0) + 1
print("样本:", len(rows), "条")
for k in sorted(keys):
    if any(t in k.lower() for t in ("remov", "delet", "mod", "selftext", "author")):
        print(f"   {k}: {keys[k]}/{len(rows)}")
print("--- 全部键:", sorted(keys))
PY
