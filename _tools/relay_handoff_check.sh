#!/bin/bash
# 2026-09-13: C2 进度 + P1/P2 接力衔接 + P2 评论通道与锚点刷新的重叠测量 (只读)
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
cd /opt/vibedollar
echo "=== 现在 $(date '+%F %T')"

echo
echo "########## ① C2 进度 ##########"
Q "SELECT 'catalog_total='||count(*) FROM sub_catalog"
Q "SELECT 'catalog_fetched0='||count(*) FROM sub_catalog WHERE COALESCE(fetched,0)=0"
ps -eo pid,etime,cmd | grep -E 'backfill_sub_catalog|pool_phase_supervisor' | grep -v grep
echo "--- 接力日志尾部 (含 C2 自己的 ETA)"
tail -6 /opt/vibedollar/_pool_phase.log

echo
echo "########## ② P2 计划 (脚本自带 dry-run --json: 权威数字) ##########"
timeout 300 ./venv/bin/python -m scripts.shallow_pool_sweep --tier hot --cap-hot 3000 \
    --both --json 2>/dev/null | ./venv/bin/python -c "
import json, sys
raw = sys.stdin.read()
i = raw.find('{')
d = json.loads(raw[i:]) if i >= 0 else {}
s = d.get('summary') or {}
print('subs=%s  requests=%s (帖 %s / 评 %s)' % (s.get('subs'), s.get('requests'),
      s.get('posts_requests'), s.get('comment_requests')))
print('hot=%s  eta_hours_at_1400rph=%s  apply=%s  **c2_running=%s**' % (
      s.get('hot'), s.get('eta_hours_at_1400rph'), s.get('apply'), s.get('c2_running')))
pl = d.get('plan') or []
print('--- 评论缺口最大的前 8 个 hot sub:')
for p in sorted(pl, key=lambda x: -(x.get('comment_deficit') or 0))[:8]:
    print('   %-26s 评论 have=%-6s 缺=%-6s 帖缺=%-6s' % (
        p.get('sub'), p.get('comment_have'), p.get('comment_deficit'), p.get('deficit')))
tot = sum((p.get('comment_deficit') or 0) for p in pl)
print('--- hot 计划内评论缺口合计 = %s 条' % tot)
"

echo
echo "########## ③ 重叠: 我的锚点集 A vs P2 hot 集 H ##########"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   H AS (
     SELECT DISTINCT lower(sub) AS s FROM product_sub_list
     UNION SELECT DISTINCT lower(subreddit) FROM lead_pool
       WHERE status='delivered' AND delivered_at >= to_char(now()-interval '7 day','YYYY-MM-DD'))
   SELECT '|A|(锚点)='||(SELECT count(*) FROM A)
        ||' |H|(P2 hot)='||(SELECT count(*) FROM H)
        ||' |A∩H|='||(SELECT count(*) FROM A a JOIN H h ON h.s=a.s)
        ||' |A−H|(只我刷)='||(SELECT count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM H h WHERE h.s=a.s))
        ||' |H−A|(P2 独有)='||(SELECT count(*) FROM H h WHERE NOT EXISTS (SELECT 1 FROM A a WHERE a.s=h.s))"

echo
echo "########## ④ 深度遮蔽风险: 我的 7 天刷新会不会顶满 3000 让 P2 跳过 ##########"
echo "--- 锚点里现有评论 >=3000 的 sub 数 (P2 会跳过这些)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT lower(sub) AS s, count(*) n FROM comment_store GROUP BY 1)
   SELECT 'anchor>=3000='||count(*) FROM A a JOIN C c ON c.s=a.s WHERE c.n >= 3000"
echo "--- 锚点里近 7 天评论量 >=2500 的 sub (一次 7 天刷新即可顶满 → 会被 P2 视为无缺口)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C7 AS (SELECT lower(sub) AS s, count(*) n FROM comment_store
          WHERE fetched_at::timestamp > now() - interval '7 day' GROUP BY 1)
   SELECT 'anchor_7d>=2500='||count(*) FROM A a JOIN C7 c ON c.s=a.s WHERE c.n >= 2500"
echo "--- 具体的: 近 7 天评论量前 8 的锚点 (这些最可能被顶满)"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id = psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active')
   SELECT a.s||' 7d='||c.n||' 总='||coalesce((SELECT count(*) FROM comment_store x WHERE lower(x.sub)=a.s),0)
   FROM A a JOIN (SELECT lower(sub) s, count(*) n FROM comment_store
                  WHERE fetched_at::timestamp > now() - interval '7 day' GROUP BY 1) c
     ON c.s = a.s ORDER BY c.n DESC LIMIT 8"

echo
echo "########## ⑤ 锚点刷新节奏 vs P2 预算 (配额是否互相挤) ##########"
Q "SELECT ts||' '||detail FROM run_log WHERE event='comment_refresh' ORDER BY id DESC LIMIT 4"
echo "--- 近 1 小时 comment_store 新增 (含 CLI 补跑/锚点刷新/P2)"
Q "SELECT 'comment_new_1h='||count(*) FROM comment_store WHERE fetched_at::timestamp > now() - interval '1 hour'"
echo "--- 近 1 小时 post_store 新增"
Q "SELECT 'post_new_1h='||count(*) FROM post_store WHERE fetched_at::timestamp > now() - interval '1 hour'"
echo "=== done $(date '+%F %T')"
