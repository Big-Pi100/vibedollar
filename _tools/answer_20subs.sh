#!/bin/bash
# 2026-09-13: 答 owner 问 — 那 20 个被顶满的 hot sub 是什么/在不在 P2 队列/要不要单独拉
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
cd /opt/vibedollar

echo "=== ① 那 20 个 sub 的完整名单 (锚点内 近7天评论>=2500)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active')
   SELECT a.s||' | 总='||coalesce(c.n,0)||' 7d='||coalesce(c7.n,0)
        ||' | tier='||coalesce(r.tier,'(无)')||' | 帖='||coalesce(p.n,0)
   FROM A a
   LEFT JOIN (SELECT lower(sub) s, count(*) n FROM comment_store GROUP BY 1) c ON c.s=a.s
   LEFT JOIN (SELECT lower(sub) s, count(*) n FROM comment_store
              WHERE fetched_at::timestamp > now()-interval '7 day' GROUP BY 1) c7 ON c7.s=a.s
   LEFT JOIN sub_reserve r ON lower(r.sub)=a.s
   LEFT JOIN (SELECT lower(sub) s, count(*) n FROM post_store GROUP BY 1) p ON p.s=a.s
   WHERE coalesce(c7.n,0) >= 2500 ORDER BY c7.n DESC"

echo
echo "=== ② P2 plan JSON 结构 (确认 plan 键名)"
timeout 300 ./venv/bin/python -m scripts.shallow_pool_sweep --tier hot --cap-hot 3000 \
    --both --json 2>/dev/null | ./venv/bin/python -c "
import json, sys
raw = sys.stdin.read(); i = raw.find('{')
d = json.loads(raw[i:]) if i >= 0 else {}
print('顶层键:', list(d.keys()))
pl = d.get('plan') or d.get('subs') or d.get('items') or []
print('plan 条数:', len(pl))
if pl:
    print('首条键:', list(pl[0].keys()))
    print('示例:', json.dumps(pl[0], ensure_ascii=False)[:300])
"

echo
echo "=== ③ 这 20 个 sub 在 P2 plan 里的评论缺口 (关键: 是否被判无缺口)"
timeout 300 ./venv/bin/python -m scripts.shallow_pool_sweep --tier hot --cap-hot 3000 \
    --both --json 2>/dev/null > /tmp/p2plan.json
./venv/bin/python - <<'PY'
import json
raw = open("/tmp/p2plan.json", encoding="utf-8").read()
d = json.loads(raw[raw.find("{"):])
pl = d.get("plan") or d.get("subs") or d.get("items") or []
targets = ["wicked_edge", "bjj", "handyman", "pcmasterrace", "unity3d", "dogadvice",
           "skincareaddiction", "artificialinteligence"]
by = {str(p.get("sub", "")).lower(): p for p in pl}
print("在 P2 plan 内 / 评论缺口 / 帖缺口:")
for t in targets:
    p = by.get(t)
    if p:
        print("  %-24s 在plan: 评论缺=%-6s 帖缺=%-6s requests_all=%s" % (
            t, p.get("comment_deficit"), p.get("deficit"), p.get("requests_all")))
    else:
        print("  %-24s **不在 plan 内**" % t)
crit = [p for p in pl if (p.get("comment_deficit") or 0) == 0 and p.get("comment_target")]
print("plan 内 评论缺口=0 的 sub 数: %d / %d" % (len(crit), len(pl)))
print("plan 内 评论缺口 >0 的 sub 数: %d, 缺口合计 %d" % (
    sum(1 for p in pl if (p.get("comment_deficit") or 0) > 0),
    sum((p.get("comment_deficit") or 0) for p in pl)))
PY
echo "=== done $(date '+%F %T')"
