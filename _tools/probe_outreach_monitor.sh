#!/bin/bash
# Probe: can we monitor a user's outreach (comment on a lead / reply to a comment)?
# Read-only. ASCII only. Run on the business box.
PG="sudo -u postgres psql -d vibedollar -tA"
B=https://arctic-shift.photon-reddit.com/api
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

echo "=== [0] egress IP ==="
curl -s -m 15 https://ifconfig.me; echo

echo
echo "=== [1] sample ids from our DB ==="
$PG -c "SELECT 'post_id='||post_id||'  sub='||subreddit FROM post_store WHERE post_id <> '' ORDER BY created_utc DESC LIMIT 3"
$PG -c "SELECT 'comment_id='||comment_id||'  link_id='||coalesce(link_id,'')||'  parent_id='||coalesce(parent_id,'') FROM comment_store ORDER BY created_utc DESC LIMIT 3"

PID=$($PG -c "SELECT post_id FROM post_store WHERE post_id <> '' ORDER BY created_utc DESC LIMIT 1")
CID=$($PG -c "SELECT comment_id FROM comment_store ORDER BY created_utc DESC LIMIT 1")
echo "PID=[$PID]  CID=[$CID]"

echo
echo "=== [2] Arctic Shift: can we filter comments by link_id / parent_id / author? ==="
echo "-- /comments/search?link_id=t3_$PID&limit=2 --"
curl -s -m 25 "$B/comments/search?link_id=t3_$PID&limit=2" | head -c 600; echo
echo "-- /comments/search?author=spez&limit=1 --"
curl -s -m 25 "$B/comments/search?author=spez&limit=1" | head -c 400; echo
echo "-- /comments/ids?ids=$CID --"
curl -s -m 25 "$B/comments/ids?ids=$CID" | head -c 400; echo

echo
echo "=== [3] Reddit public endpoints reachable from this box? ==="
for u in \
  "https://www.reddit.com/comments/$PID.json?limit=5&sort=new" \
  "https://api.reddit.com/comments/$PID" \
  "https://old.reddit.com/comments/$PID.json" \
  "https://www.reddit.com/r/all/comments/$PID/.rss" ; do
  code=$(curl -s -m 20 -o /tmp/_om.out -w "%{http_code}" -A "$UA" "$u")
  echo "http=$code  bytes=$(wc -c < /tmp/_om.out)  $u"
done
echo "-- head of last body --"
head -c 300 /tmp/_om.out; echo

echo
echo "=== [4] do we store any reddit username / profile today? ==="
$PG -c "SELECT table_name||'.'||column_name FROM information_schema.columns WHERE table_schema='public' AND (column_name ILIKE '%user%' OR column_name ILIKE '%author%' OR column_name ILIKE '%account%' OR column_name ILIKE '%profile%' OR column_name ILIKE '%reddit%') ORDER BY 1"

echo
echo "=== [5] does comment_store hold author (so we could match a username)? ==="
$PG -c "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema='public' AND table_name='comment_store'"
$PG -c "SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema='public' AND table_name='post_store'"
