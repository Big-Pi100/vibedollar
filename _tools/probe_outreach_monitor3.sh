#!/bin/bash
# Probe 3: is the AUTHOR query near-real-time? (critical for "detect right after they post")
# Read-only. ASCII only.
B=https://arctic-shift.photon-reddit.com/api

echo "=== fresh active authors, taken from the newest comments of a busy sub ==="
curl -s -m 30 "$B/comments/search?subreddit=ClaudeAI&limit=20&sort=desc" > /tmp/_p5.json
python3 - <<'PY' > /tmp/_p5authors.txt
import json
d=json.load(open('/tmp/_p5.json'))['data']
seen=[]
for c in d:
    a=c.get('author')
    if a and a not in seen and a not in ('AutoModerator',):
        seen.append(a)
        print(a, c['id'], c['created_utc'], c.get('link_id'))
    if len(seen) >= 4:
        break
PY
cat /tmp/_p5authors.txt

echo
echo "=== for each author: query by author, is their brand-new comment already there? ==="
while read -r A CID CUT LID; do
  echo "--- author=$A  (the comment we saw: id=$CID created_utc=$CUT) ---"
  curl -s -m 30 "$B/comments/search?author=$A&limit=100&sort=desc" > /tmp/_p6.json
  python3 - "$A" "$CID" "$CUT" <<'PY'
import json,sys,time
a,cid,cut=sys.argv[1],sys.argv[2],int(sys.argv[3])
d=json.load(open('/tmp/_p6.json')).get('data') or []
print("  n =", len(d))
if d:
    ts=[int(c['created_utc']) for c in d]
    print("  newest =", time.strftime('%Y-%m-%d %H:%M', time.gmtime(max(ts))), "lag_h =", round((time.time()-max(ts))/3600,2))
    hit=[c for c in d if c['id']==cid]
    print("  contains the brand-new comment?", bool(hit), "| that comment lag_h =", round((time.time()-cut)/3600,2))
PY
done < /tmp/_p5authors.txt
