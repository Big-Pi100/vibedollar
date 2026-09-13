#!/bin/bash
# Probe 2: exact fields + archive lag + parent_id filter + RSS shape
# Read-only. ASCII only.
B=https://arctic-shift.photon-reddit.com/api
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

echo "=== [1] newest comments of a busy sub: do we get the fields needed for matching? ==="
curl -s -m 30 "$B/comments/search?subreddit=ClaudeAI&limit=10&sort=desc" > /tmp/_p2.json
python3 - <<'PY'
import json,time
d=json.load(open('/tmp/_p2.json'))['data']
print("n =", len(d))
for c in d[:4]:
    print({k: c.get(k) for k in ('id','author','link_id','parent_id','created_utc','score','removal_reason','mod_note','permalink','subreddit')})
now=time.time(); mx=max(int(c['created_utc']) for c in d); mn=min(int(c['created_utc']) for c in d)
print("newest lag_hours =", round((now-mx)/3600,2), " oldest lag_hours =", round((now-mn)/3600,2))
print("ALL KEYS:", sorted(d[0].keys()))
PY

echo
echo "=== [2] can we filter comments by parent_id (to find replies TO a comment)? ==="
RID=$(python3 -c "import json;print(json.load(open('/tmp/_p2.json'))['data'][0]['id'])")
LID=$(python3 -c "import json;print(json.load(open('/tmp/_p2.json'))['data'][0].get('link_id'))")
echo "sample comment id=[$RID] link_id=[$LID]"
echo "-- parent_id=t1_$RID --"
curl -s -m 25 "$B/comments/search?parent_id=t1_$RID&limit=3" | head -c 250; echo
echo "-- link_id=$LID&limit=3 --"
curl -s -m 25 "$B/comments/search?link_id=$LID&limit=3" | head -c 250; echo

echo
echo "=== [3] author query: does it support limit=100 + sort=desc? (1 request per USER) ==="
curl -s -m 30 "$B/comments/search?author=spez&limit=100&sort=desc" > /tmp/_p3.json
python3 - <<'PY'
import json,time
try:
    d=json.load(open('/tmp/_p3.json'))['data']
except Exception as e:
    print("ERR", e); raise SystemExit
print("n =", len(d))
if d:
    ts=[int(c['created_utc']) for c in d]
    print("newest =", time.strftime('%Y-%m-%d %H:%M', time.gmtime(max(ts))), " oldest =", time.strftime('%Y-%m-%d %H:%M', time.gmtime(min(ts))))
    print("subs seen:", sorted({c.get('subreddit') for c in d})[:10])
PY

echo
echo "=== [4] Reddit RSS (the only non-403 public endpoint): what fields? ==="
PID=$(python3 -c "import json;print((json.load(open('/tmp/_p2.json'))['data'][0].get('link_id') or 't3_x').replace('t3_',''))")
echo "PID=[$PID]"
curl -s -m 25 -A "$UA" -o /tmp/_p4.xml -w "http=%{http_code} bytes=%{size_download}\n" "https://www.reddit.com/comments/$PID/.rss"
echo "-- author / id / updated lines --"
grep -oE "<(author|name|id|updated|link)[^>]*>[^<]*" /tmp/_p4.xml | head -20
