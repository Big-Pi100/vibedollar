#!/bin/bash
# 2026-09-13 部署: comment_store.created_utc + P2 深度口径 (tier 分口径) + 实测新 plan
set -u
LOG=/tmp/deploy_p2depth.log
exec > >(tee "$LOG") 2>&1
DSN="${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}"
export PGPASSWORD=vibedollar_pg_2026
export PGOPTIONS="-c statement_timeout=180000 -c lock_timeout=3000"
Q() { psql "$DSN" -tA -F'|' -c "$1"; }
md5() { md5sum "$1" | cut -d' ' -f1; }
CP() { sudo -n cp "$@" 2>/dev/null || cp "$@"; }
cd /opt/vibedollar
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 1. 部署两个文件 ##########"
for pair in "post_store.py:vibedollar_v2/pipeline/post_store.py" \
            "shallow_pool_sweep.py:scripts/shallow_pool_sweep.py"; do
  base="${pair%%:*}"; rel="${pair##*:}"
  SRC=/tmp/$base; DST=/opt/vibedollar/$rel; EXPECT=$(cat /tmp/$base.md5)
  echo "--- $rel  live_before=$(md5 $DST)"
  CP -a "$DST" "/opt/vibedollar/backup/$(basename $rel).pre_p2depth_$TS" || { echo BACKUP_FAIL; exit 1; }
  [ "$(md5 $SRC)" = "$EXPECT" ] || { echo "SRC_MISMATCH $base $(md5 $SRC)"; exit 1; }
  CP "$SRC" "$DST" || { echo COPY_FAIL; exit 1; }
  echo "    live_after=$(md5 $DST)  expect=$EXPECT"
  [ "$(md5 $DST)" = "$EXPECT" ] || { echo DST_MISMATCH; exit 1; }
done
./venv/bin/python -m py_compile vibedollar_v2/pipeline/post_store.py scripts/shallow_pool_sweep.py \
  && echo COMPILE_OK || exit 1

echo
echo "########## 2. 重启 (init 会补 comment_store.created_utc) ##########"
sudo -n systemctl restart mcp-server v3-backend 2>/dev/null || systemctl restart mcp-server v3-backend
sleep 15
echo "mcp-server=$(systemctl is-active mcp-server) v3-backend=$(systemctl is-active v3-backend)"
echo "--- 新列是否存在"
Q "SELECT 'comment_created_utc_col='||count(*) FROM information_schema.columns
   WHERE table_name='comment_store' AND column_name='created_utc'"
Q "SELECT 'comment_cols='||count(*) FROM information_schema.columns WHERE table_name='comment_store'"

echo
echo "########## 3. 实证: 真刷一个 sub → created_utc 是否落库 ##########"
Q "SELECT 'with_created_utc_before='||count(*) FROM comment_store WHERE created_utc > 0"
timeout 300 ./venv/bin/python -m vibedollar_v2.pipeline.sub_pull \
    --refresh-comments --sub pchelp 2>&1 | ./venv/bin/python -c "
import json,sys
d=json.load(sys.stdin); print('  refreshed=%s n_comments=%s' % (d.get('refreshed'), d.get('n_comments')))"
Q "SELECT 'with_created_utc_after='||count(*) FROM comment_store WHERE created_utc > 0"
Q "SELECT 'pchelp_oldest='||coalesce(to_char(to_timestamp(min(created_utc)),'MM-DD HH24:MI'),'-')
        ||' newest='||coalesce(to_char(to_timestamp(max(created_utc)),'MM-DD HH:MI'),'-')
   FROM comment_store WHERE lower(sub)='pchelp' AND created_utc > 0"

echo
echo "########## 4. P2 新 plan 实测 (tier 分口径) ##########"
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
mode = {}
for p in pl:
    mode[p.get("comment_mode") or "-"] = mode.get(p.get("comment_mode") or "-", 0) + 1
req = sum(p["requests_all"] for p in pl)
creq = sum(p["comment_requests"] for p in pl)
preq = sum(p["requests"] for p in pl)
print("plan 条数=%d  请求合计=%d (帖 %d / 评 %d)  ETA≈%.1fh @1400rph"
      % (len(pl), req, preq, creq, req / 1400.0))
print("评论通道口径分布:", mode)
deep = [p for p in pl if p.get("comment_mode") == "depth"]
print("depth 口径 sub 数=%d, 其评论请求合计=%d" % (len(deep), sum(p["comment_requests"] for p in deep)))
print("前 8 条 (按请求数):")
for p in sorted(pl, key=lambda x: -x["requests_all"])[:8]:
    print("  %-24s 帖缺=%-5s 评论have=%-6s 口径=%-6s 评论req=%-3s raw=%-6s" % (
        p["sub"], p["deficit"], p["comment_have"], p.get("comment_mode") or "-",
        p["comment_requests"], p.get("comment_raw")))
t20 = ["wicked_edge", "bjj", "handyman", "pcmasterrace", "roverpetsitting", "vancouver", "army"]
by = {p["sub"].lower(): p for p in pl}
print("--- 之前被顶满的那几个现在的口径:")
for t in t20:
    p = by.get(t)
    print("  %-22s %s" % (t, ("口径=%s raw=%s" % (p.get("comment_mode"), p.get("comment_raw")))
                          if p else "不在 plan"))
PY
echo "=== done $(date '+%F %T')"
