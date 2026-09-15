#!/bin/bash
# 2026-09-13 部署: sub_catalog 写穿登记(①) + 存量补登记(②) + 枚举门槛 50(③)
set -u
LOG=/tmp/deploy_catalog.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 1. 部署 5 个文件 ##########"
for pair in "post_store.py:vibedollar_v2/pipeline/post_store.py" \
            "sub_pull.py:vibedollar_v2/pipeline/sub_pull.py" \
            "mcp_server.py:vibedollar_v2/mcp_server.py" \
            "sub_catalog.py:scripts/sub_catalog.py" \
            "backfill_sub_catalog.py:scripts/backfill_sub_catalog.py"; do
  base="${pair%%:*}"; rel="${pair##*:}"
  SRC=/tmp/$base; DST=/opt/vibedollar/$rel; EXPECT=$(cat /tmp/$base.md5)
  echo "--- $rel live_before=$(md5 $DST)"
  CP -a "$DST" "/opt/vibedollar/backup/$(basename $rel).pre_catreg_$TS" || { echo BACKUP_FAIL; exit 1; }
  [ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $base $(md5 $SRC)"; exit 1; }
  CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
  echo "    live_after=$(md5 $DST)"
  [ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
done
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py vibedollar_v2/pipeline/sub_pull.py \
  vibedollar_v2/mcp_server.py scripts/sub_catalog.py scripts/backfill_sub_catalog.py \
  && echo COMPILE_OK || exit 1

echo
echo "########## 2. 重启服务 ##########"
sudo -n systemctl restart mcp-server v3-backend 2>/dev/null || systemctl restart mcp-server v3-backend
sleep 15
echo "mcp-server=$(systemctl is-active mcp-server) v3-backend=$(systemctl is-active v3-backend)"

echo
echo "########## 3. 补登记前: 缺口基线 ##########"
Q "SELECT 'catalog_total='||count(*) FROM sub_catalog"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '锚点不在目录='||count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s)"
Q "SELECT 'C2待补(USABLE+PENDING)='||count(*) FROM sub_catalog
   WHERE over18=0 AND (num_posts>=50 OR num_posts<0)
     AND (fetched IS NULL OR fetched=0 OR posts_90d IS NULL OR posts_90d<0)"

echo
echo "########## 4. 跑一次性补登记 (--register-used) ##########"
# 注意: 从 scripts/ 目录跑 (模块导入路径) — 与 cron 同口径
cd /opt/vibedollar && timeout 300 ./venv/bin/python scripts/sub_catalog.py --register-used 2>&1 | tail -5

echo
echo "########## 5. 补登记后: 复核 ##########"
cd /opt/vibedollar
Q "SELECT 'catalog_total='||count(*) FROM sub_catalog"
Q "WITH A AS (
     SELECT DISTINCT lower(psl.sub) AS s FROM product_sub_list psl
       JOIN product_subs ps ON ps.id=psl.sub_id WHERE ps.status='active'
     UNION SELECT lower(sub) FROM sub_monitor WHERE status='active'),
   C AS (SELECT DISTINCT lower(display_name) AS s FROM sub_catalog)
   SELECT '锚点不在目录='||count(*) FROM A a WHERE NOT EXISTS (SELECT 1 FROM C c WHERE c.s=a.s)"
Q "SELECT 'C2待补(USABLE+PENDING)='||count(*) FROM sub_catalog
   WHERE over18=0 AND (num_posts>=50 OR num_posts<0)
     AND (fetched IS NULL OR fetched=0 OR posts_90d IS NULL OR posts_90d<0)"
echo "--- 之前缺的那几个现在在目录了吗"
Q "SELECT string_agg(display_name,', ') FROM sub_catalog
   WHERE lower(display_name) IN ('dogadvice','malegrooming','puppy101','newtubers','dogs',
                                 'buildinpublic','n8n','postgres','seogrowth')"

echo
echo "########## 6. 写穿登记实证 (临时 sub 登记 → 复核 → 清理) ##########"
./venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import post_store
import psycopg2
t = "__writethrough_probe__"
r1 = post_store.catalog_ensure(t)
r2 = post_store.catalog_ensure(t)          # 第二次应 False (幂等)
print("  首次登记:", r1, " 再次登记:", r2)
c = post_store._conn()
try:
    row = c.execute("SELECT fetched, num_posts, subscribers FROM sub_catalog "
                    "WHERE lower(display_name)=?", (t,)).fetchone()
    print("  目录行 (fetched,num_posts,subscribers):", tuple(row) if row else None)
    c.execute("DELETE FROM sub_catalog WHERE lower(display_name)=?", (t,))
    c.commit()
    print("  探针行已清理")
finally:
    c.close()
PY

echo
echo "########## 7. P2 现在能看见它们吗 (plan 复核) ##########"
./venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline.db import db_conn
from scripts.shallow_pool_sweep import plan
conn = db_conn()
try:
    pl = plan(conn, override_cap=3000, comment_cap=3000, days=90, tier="hot")
finally:
    conn.close()
by = {p["sub"].lower(): p for p in pl}
print("P2 (hot) plan 条数=%d 请求=%d ETA≈%.2fh"
      % (len(pl), sum(p["requests_all"] for p in pl),
         sum(p["requests_all"] for p in pl) / 1400.0))
for t in ("dogadvice", "buildinpublic", "n8n", "postgres", "seogrowth", "malegrooming"):
    p = by.get(t)
    print("  %-16s %s" % (t, ("在 plan: 帖缺=%s 评论have=%s 口径=%s"
                              % (p["deficit"], p["comment_have"], p.get("comment_mode") or "-"))
                          if p else "不在 plan"))
PY
echo "=== done $(date '+%F %T')"
