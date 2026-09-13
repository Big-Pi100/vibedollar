#!/bin/bash
# 2026-09-13 排查 ④: 僵尸 daily_collect.py 到底在干什么 (只读)
echo "=== 现在 $(date '+%F %T')"
echo "########## vps_collect.sh (cron 06:00 调用) ##########"
cat -n /opt/vibedollar/scripts/vps_collect.sh 2>/dev/null
echo
echo "########## daily_collect.py 主循环 ##########"
sed -n '1,60p' /opt/vibedollar/pipeline/daily_collect.py 2>/dev/null | cat -n
echo "...(尾部)"
tail -30 /opt/vibedollar/pipeline/daily_collect.py 2>/dev/null | cat -n
echo
echo "########## 是否在干活: /proc io + 网络 ##########"
for P in $(ps -eo pid,etimes,cmd --sort=-etimes | grep daily_collect | grep -v grep | head -3 | awk '{print $1}'); do
  echo "--- pid=$P etime=$(ps -o etime= -p $P 2>/dev/null)"
  grep -E '^(read_bytes|write_bytes|rchar|wchar)' /proc/$P/io 2>/dev/null
  echo "sockets: $(ss -tnp 2>/dev/null | grep -c "pid=$P")   cpu=$(ps -o %cpu= -p $P)"
done
echo
echo "########## 采集日志最近活动 (是否还在写) ##########"
ls -l --time-style=+%F_%T /var/log/vibedollar_collect.log 2>/dev/null
tail -6 /var/log/vibedollar_collect.log 2>/dev/null
echo "--- 今天这个日志被写过吗"
find /var/log/vibedollar_collect.log -newermt "$(date +%F) 00:00" 2>/dev/null | head -1 || echo "(今天未写)"
echo
echo "########## 内存占用合计 ##########"
ps -eo rss,cmd | grep daily_collect | grep -v grep | awk '{s+=$1; n++} END {printf "进程数=%d RSS合计=%.0f MB\n", n, s/1024}'
echo "--- 系统内存/负载"
free -m | head -2
cat /proc/loadavg
echo
echo "########## 有无 flock/单例保护 ##########"
grep -nE "flock|pgrep|pidfile|lock" /opt/vibedollar/scripts/vps_collect.sh 2>/dev/null || echo "(无任何单例保护 — 每天必起新实例)"
echo "=== done $(date '+%F %T')"
