#!/bin/bash
# 2026-09-13 修复 catalog_register_used (rowcount 在游标上) + 重跑补登记 + 验证
set -u
LOG=/tmp/deploy_catalog2.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar

echo "=== 1. 部署修好的 post_store.py"
DST=/opt/vibedollar/vibedollar_v2/pipeline/post_store.py
EXPECT=$(cat /tmp/post_store.py.md5)
echo "live_before=$(md5 $DST)"
CP -a "$DST" "/opt/vibedollar/backup/post_store.py.pre_catreg2_$(date +%Y%m%d_%H%M%S)"
[ "$(md5 /tmp/post_store.py)" = "$EXPECT" ] || { echo SRC_MISMATCH; exit 1; }
CP /tmp/post_store.py "$DST" && echo "live_after=$(md5 $DST)"
[ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py && echo COMPILE_OK || exit 1
sudo -n systemctl restart mcp-server v3-backend 2>/dev/null || systemctl restart mcp-server v3-backend
sleep 12
echo "mcp-server=$(systemctl is-active mcp-server) v3-backend=$(systemctl is-active v3-backend)"

echo
echo "=== 2. 补登记前"
Q "SELECT 'catalog_total='||count(*) FROM sub_catalog"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '锚点不在目录='||count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s)"

echo
echo "=== 3. 重跑 --register-used"
timeout 300 ./venv/bin/python scripts/sub_catalog.py --register-used 2>&1 | tail -4

echo
echo "=== 4. 补登记后 (锚点缺口应 →0)"
Q "SELECT 'catalog_total='||count(*) FROM sub_catalog"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '锚点不在目录='||count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s)"
Q "SELECT 'C2待补(含新登记)='||count(*) FROM sub_catalog
   WHERE over18=0 AND (num_posts>=50 OR num_posts<0)
     AND (fetched IS NULL OR fetched=0 OR posts_90d IS NULL OR posts_90d<0)"
Q "SELECT '新登记行(fetched=0,subs=0)='||count(*) FROM sub_catalog
   WHERE COALESCE(fetched,0)=0 AND COALESCE(subscribers,0)=0 AND num_posts<0"

echo
echo "=== 5. 关键几个现在在目录了吗"
Q "SELECT 'in_catalog: '||string_agg(display_name,', ') FROM sub_catalog
   WHERE lower(display_name) IN ('buildinpublic','n8n','postgres','seogrowth',
                                 'saassales','scaleinpublic','befreelance','dogwalking')"
echo "--- P2 (hot) 是否仍看不见它们 (非 hot = 只在池内, 不在订阅清单/近7天交付)"
./venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline.db import db_conn
from scripts.shallow_pool_sweep import plan
conn = db_conn()
try:
    pl = plan(conn, override_cap=3000, comment_cap=3000, days=90)
finally:
    conn.close()
by = {p["sub"].lower(): p for p in pl}
for t in ("buildinpublic", "n8n", "postgres", "seogrowth", "saassales"):
    p = by.get(t)
    print("  %-16s %s" % (t, ("在 plan (帖缺 %s)" % p["deficit"]) if p
                          else "不在 plan — 原因: 非 hot (不在订阅清单/近7天交付)"))
PY
echo "=== done $(date '+%F %T')"
