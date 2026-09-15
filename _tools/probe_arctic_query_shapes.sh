#!/bin/bash
# 2026-09-13 实测 Arctic 档案的两种查询形态: ① 按 id 精确查(批量上限) ② 按 sub 抽样统计率
set -u
UA="vibedollar-probe/1.0 (+https://vibedollar.net)"
API="https://arctic-shift.photon-reddit.com/api"
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=60000"
Q() { psql "$DSN" -tA -c "$1"; }

echo "=== 取样本 id (库里的真帖/真评论)"
PID=$(Q "SELECT post_id FROM post_store WHERE length(post_id) BETWEEN 5 AND 8 ORDER BY pid DESC LIMIT 1")
CID=$(Q "SELECT comment_id FROM comment_store ORDER BY fetched_at DESC LIMIT 1")
echo "post_id=$PID  comment_id=$CID"

echo
echo "########## 形态 A: 按 id 精确查 (posts/ids) ##########"
curl -s -m 30 -A "$UA" "$API/posts/ids?ids=$PID" -o /tmp/a1.json
python3 - <<'PY'
import json
d = json.load(open("/tmp/a1.json"))
rows = d.get("data") if isinstance(d, dict) else d
print("type:", type(d).__name__, "| keys:", list(d.keys())[:6] if isinstance(d, dict) else "-")
if rows:
    r = rows[0]
    print("rows:", len(rows))
    print("  关键字段: removed_by_category=%r locked=%r archived=%r over_18=%r stickied=%r distinguished=%r selftext=%r" % (
        r.get("removed_by_category"), r.get("locked"), r.get("archived"),
        r.get("over_18"), r.get("stickied"), r.get("distinguished"), str(r.get("selftext"))[:20]))
else:
    print("空结果:", str(d)[:200])
PY

echo
echo "########## 形态 A2: 批量 id (测上限: 10 / 50 / 100 个) ##########"
for N in 10 50 100; do
  IDS=$(Q "SELECT string_agg(post_id, ',') FROM (SELECT post_id FROM post_store WHERE length(post_id) BETWEEN 5 AND 8 ORDER BY pid DESC LIMIT $N) t")
  CNT=$(echo "$IDS" | tr ',' '\n' | grep -c .)
  curl -s -m 40 -A "$UA" "$API/posts/ids?ids=$IDS" -o /tmp/a2_$N.json
  python3 -c "
import json,sys
try:
    d=json.load(open('/tmp/a2_$N.json'))
    rows = d.get('data') if isinstance(d,dict) else d
    print('  请求 $CNT 个 id → 返回', len(rows) if rows else 0, '行', '' if rows else str(d)[:120])
except Exception as e:
    print('  请求 $CNT 个 id → 解析失败:', e, open('/tmp/a2_$N.json').read()[:120])
"
done

echo
echo "########## 形态 A3: 评论按 id 精确查 (comments/ids) ##########"
curl -s -m 30 -A "$UA" "$API/comments/ids?ids=$CID" -o /tmp/a3.json
python3 - <<'PY'
import json
d = json.load(open("/tmp/a3.json"))
rows = d.get("data") if isinstance(d, dict) else d
if rows:
    r = rows[0]
    print("rows:", len(rows), "| body=%r removal_reason=%r mod_note=%r" % (
        str(r.get("body"))[:24], r.get("removal_reason"), r.get("mod_note")))
else:
    print("空:", str(d)[:200])
PY

echo
echo "########## 形态 B: 按 sub 抽样统计率 (L1) ##########"
for S in wicked_edge ClaudeAI; do
  curl -s -m 40 -A "$UA" "$API/comments/search?subreddit=$S&limit=100&sort=desc" -o /tmp/b_$S.json
  curl -s -m 40 -A "$UA" "$API/posts/search?subreddit=$S&limit=100&sort=desc" -o /tmp/bp_$S.json
  python3 -c "
import json
def cnt(p, kind):
    try: d=json.load(open(p))
    except Exception: return (0,0,0,-1)
    rows=d.get('data') or []
    n=len(rows)
    if kind=='c':
        rem=sum(1 for r in rows if str(r.get('body') or '') in ('[removed]','[deleted]') or r.get('removal_reason'))
    else:
        rem=sum(1 for r in rows if r.get('removed_by_category'))
        auto=sum(1 for r in rows if r.get('removed_by_category')=='automod_filtered')
    return (n, rem)
nc,rc = cnt('/tmp/b_$S.json','c')
np_,rp = cnt('/tmp/bp_$S.json','p')
print('  %-14s 评论: n=%d 被删=%d (率 %.0f%%) | 帖: n=%d 被删=%d (率 %.0f%%)' % (
    '$S', nc, rc, (100.0*rc/nc if nc else 0), np_, rp, (100.0*rp/np_ if np_ else 0)))
"
done
echo "=== done $(date '+%F %T')"
