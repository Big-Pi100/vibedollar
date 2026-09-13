#!/bin/bash
# 2026-09-13 验证每小时巡检 (14:05 那轮) 的线上产出是否含「语料库健康」段
echo "=== 现在 $(date '+%F %T')"
echo "--- 等 14:05 之后的报告落地 (最多轮询 150s)"
NEW=""
for i in $(seq 1 30); do
  for f in $(ls -t /opt/vibedollar-ops/reports/health-*.md 2>/dev/null | head -3); do
    # 文件名形如 health-YYYYMMDD-HHMM.md → 取时分
    hhmm=$(basename "$f" | sed -E 's/health-[0-9]{8}-([0-9]{4})\.md/\1/')
    if [ "$hhmm" -ge "1405" ] 2>/dev/null; then NEW="$f"; break; fi
  done
  [ -n "$NEW" ] && break
  sleep 5
done
if [ -z "$NEW" ]; then
  echo "(150s 内未见 14:05 后的报告 — 列出最近 3 份)"; ls -t /opt/vibedollar-ops/reports/health-*.md | head -3
  NEW=$(ls -t /opt/vibedollar-ops/reports/health-*.md | head -1)
fi
echo "--- 检查报告: $NEW"
echo "--- 状态行:"; head -1 "$NEW"
echo "--- 语料库健康段:"
sed -n '/## 语料库健康/,/^$/p' "$NEW"
echo "--- 异常汇总里的 [根基] 行:"
grep -n '根基' "$NEW" || echo "(无 — 语料库健康)"
echo "--- 该报告是否已发信:"
grep -E "任务 inspect|mail" /tmp/vops-inspect.log 2>/dev/null | tail -3
echo "=== done $(date '+%F %T')"
