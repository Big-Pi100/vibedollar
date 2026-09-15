#!/bin/bash
# 2026-09-13 实证 cap=300: 对一个"从未拉过评论"的大 sub 真跑一次
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=120000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
cd /opt/vibedollar
for S in antiwork vent; do
  echo "########## $S ##########"
  echo "--- 跑前: 评论数 / 陈旧度"
  Q "SELECT 'comments='||count(*)||' last='||coalesce(max(fetched_at),'(从未)')
     FROM comment_store WHERE lower(sub)='$S'"
  timeout 300 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull \
      --refresh-comments --sub "$S" 2>&1 | ./venv/bin/python -c "
import json,sys
d=json.load(sys.stdin)
print('  refreshed=%s n_comments=%s stale=%s errs=%s' % (
    d.get('refreshed'), d.get('n_comments'), d.get('stale'), d.get('errs')))
print('  >>> cap=300 判定:', 'PASS (新增 <= 300)' if (d.get('n_comments') or 0) <= 300 else 'FAIL (超过 300!)')
"
  echo "--- 跑后: 该 sub 在库里的评论总数 (应 <= ~300)"
  Q "SELECT 'comments='||count(*) FROM comment_store WHERE lower(sub)='$S'"
done
echo "--- 对照: cap=300 之前 (今天 CLI 补跑 cap=3000) 的 sub 量级"
Q "SELECT lower(sub)||'='||count(*) FROM comment_store GROUP BY 1 ORDER BY count(*) DESC LIMIT 5"
echo "=== done $(date '+%F %T')"
