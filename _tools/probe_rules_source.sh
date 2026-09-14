#!/bin/bash
# 探: sub 规则文本有没有零凭据来源? (决定 sub_safety.rules_* 怎么填)
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
PG="sudo -u postgres psql -d vibedollar -tA"

code() { curl -s -o /tmp/_r.out -w "%{http_code}" -m 20 -A "$UA" "$1"; }

echo "=== [1] Reddit 规则端点 (我们 IP 的直连情况) ==="
for u in \
  "https://www.reddit.com/r/SaaS/about/rules.json" \
  "https://old.reddit.com/r/SaaS/about/rules.json" \
  "https://www.reddit.com/r/SaaS/about.json" \
  "https://www.reddit.com/r/SaaS/wiki/config/automoderator.json" ; do
  printf "  http=%s bytes=%s  %s\n" "$(code "$u")" "$(wc -c < /tmp/_r.out)" "$u"
done

echo
echo "=== [2] RSS / sidebar 里有没有规则 ==="
printf "  rss_sub=%s\n" "$(code https://www.reddit.com/r/SaaS/.rss)"
grep -oiE '<title>[^<]{0,60}' /tmp/_r.out | head -5
printf "  sidebar_html=%s bytes=%s\n" "$(code https://www.reddit.com/r/SaaS/about/sidebar)" "$(wc -c < /tmp/_r.out)"

echo
echo "=== [3] Arctic Shift 的 subreddit 元数据端点给了什么字段 ==="
curl -s -m 25 "https://arctic-shift.photon-reddit.com/api/subreddits/search?subreddit=SaaS&limit=1" > /tmp/_as.json
head -c 700 /tmp/_as.json; echo
python3 - <<'PY'
import json
try:
    d = json.load(open('/tmp/_as.json'))
    rows = d.get('data') or []
    print("  keys:", sorted(rows[0].keys()) if rows else "(empty)")
except Exception as e:
    print("  parse err:", e)
PY

echo
echo "=== [4] 兜底: 库里已有的 public_description 覆盖情况 (零请求可得) ==="
$PG -c "SELECT 'sub_catalog rows=' || count(*) || '  desc_nonempty=' || count(*) FILTER (WHERE coalesce(public_description,'') <> '') FROM sub_catalog"
$PG -c "SELECT '锚点(207)里有描述的=' || count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active') a JOIN sub_catalog c ON lower(c.display_name)=a.s WHERE coalesce(c.public_description,'') <> ''"
$PG -c "SELECT '  sample: ' || left(coalesce(public_description,''), 160) FROM sub_catalog WHERE lower(display_name)='saas'"
