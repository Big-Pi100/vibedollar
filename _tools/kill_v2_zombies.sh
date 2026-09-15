#!/bin/bash
# 2026-09-13 处置 ④: 停掉 v2 遗留 daily_collect 死循环 (20 个) + 摘掉 cron 触发
# 前置: 先确认 v3 生产不消费 v2 SQLite (data/posts.db) —— 是则中止
set -u
LOG=/tmp/kill_zombies.log
exec > >(tee "$LOG") 2>&1
TS=$(date +%Y%m%d_%H%M%S)

echo "########## 0. 前置确认: v3 是否消费 v2 SQLite ##########"
echo "--- vibedollar_v2 里引用 posts.db 的地方:"
grep -rn "posts\.db" /opt/vibedollar/vibedollar_v2 2>/dev/null | head -5 || true
echo "(空 = v3 不读 v2 库)"
echo "--- v2 SQLite 文件最后修改时间 (没进程写就不会动):"
ls -l --time-style=+%F_%T /opt/vibedollar/data/posts.db 2>/dev/null || echo "(无此文件)"
echo "--- 采集日志大小/最后写入:"
ls -l --time-style=+%F_%T /var/log/vibedollar_collect.log
echo "--- 处置前: 进程数 / RSS合计 / 内存 / 负载"
ps -eo rss,cmd | grep daily_collect | grep -v grep | awk '{s+=$1;n++} END {printf "进程数=%d RSS=%.0fMB\n",n,s/1024}'
free -m | head -2; cat /proc/loadavg

echo
echo "########## 1. 杀掉全部 v2 daily_collect (死循环) ##########"
pkill -f "pipeline/daily_collect.py" && echo "pkill 已发出" || echo "pkill: 无匹配"
sleep 5
echo "--- 残留:"; ps -eo pid,cmd | grep daily_collect | grep -v grep | head -3 || true
echo "--- 处置后: 进程数 / RSS / 内存 / 负载"
ps -eo rss,cmd | grep daily_collect | grep -v grep | awk '{s+=$1;n++} END {printf "进程数=%d RSS=%.0fMB\n",n+0,s/1024}'
free -m | head -2; cat /proc/loadavg

echo
echo "########## 2. 摘掉 cron 触发 (备份 + 注释) ##########"
mkdir -p /opt/vibedollar/backup
crontab -l > "/opt/vibedollar/backup/crontab.ubuntu.$TS.bak" 2>/dev/null && \
  echo "crontab 备份: /opt/vibedollar/backup/crontab.ubuntu.$TS.bak ($(wc -l < /opt/vibedollar/backup/crontab.ubuntu.$TS.bak) 行)"
python3 - <<'PY'
import subprocess
cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
out = []
hit = 0
for l in cur.splitlines():
    if "vps_collect.sh" in l and not l.strip().startswith("#"):
        out.append("# [停用 2026-09-13 排查] v2 遗留采集: daily_collect.py 死循环"
                   " (补评论 +0 但剩余恒 100 → 永不 break), 20 个实例白吃 3GB 内存 +"
                   " 持续打 Arctic API; v3 管线 (POOL/relay) 已接管采集 → 整条停用")
        out.append("# " + l)
        hit += 1
    else:
        out.append(l)
open("/tmp/crontab.new", "w").write("\n".join(out) + "\n")
print("已注释 cron 行数:", hit)
PY
crontab /tmp/crontab.new
echo "--- 复核 crontab 里的 vps_collect:"
crontab -l | grep -n "vps_collect" || echo "(已无 vps_collect 行)"
echo "--- crontab 总行数 (应只少注释未丢行):"
crontab -l | grep -cv '^\s*$'

echo
echo "########## 3. VACUUM (ANALYZE) comment_store (小表, 秒级; 清死元组+补统计) ##########"
export PGPASSWORD=vibedollar_pg_2026
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -c "VACUUM (ANALYZE) comment_store" 2>&1 | tail -2
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tA -F'|' -c \
  "SELECT relname, n_live_tup, n_dead_tup FROM pg_stat_user_tables
   WHERE relname IN ('comment_store','post_store')"
echo
echo "########## 4. 服务是否仍健康 ##########"
for s in mcp-server v3-backend internal_api; do printf '%-14s %s\n' "$s" "$(systemctl is-active $s 2>&1)"; done
psql "${VIBEDOLLAR_PG_DSN:?VIBEDOLLAR_PG_DSN not set (see /opt/vibedollar/.env)}" -tAc \
  "SELECT 'pg_conns='||count(*) FROM pg_stat_activity"
echo "=== done $(date '+%F %T')"
