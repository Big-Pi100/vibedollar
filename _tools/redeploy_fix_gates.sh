#!/bin/bash
# 修三个点后重部署 + 复验 (due_leads 表名 / gates 去噪 / rules_text 出处标注)
set -uo pipefail
PY=/opt/vibedollar/venv/bin/python
PG="sudo -u postgres psql -d vibedollar -tA"

sudo cp /tmp/sub_safety.py /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py || exit 1
m1=$(md5sum /tmp/sub_safety.py | cut -d' ' -f1); m2=$(md5sum /opt/vibedollar/vibedollar_v2/pipeline/sub_safety.py | cut -d' ' -f1)
[ "$m1" = "$m2" ] && echo "deploy md5 OK $m1" || { echo MISMATCH; exit 1; }
cd /opt/vibedollar
$PY -m py_compile vibedollar_v2/pipeline/sub_safety.py && echo "compile OK" || exit 1

echo
echo "=== [1] 修好的 daily 保鲜查询路径 (之前报 UndefinedColumn) ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --check-threads --scored-only --limit 50 --dry-run

echo
echo "=== [2] gates 去噪后 (SaaS: 只应有 flair, 不该有'限制发帖') ==="
PYTHONPATH=/opt/vibedollar $PY -m vibedollar_v2.pipeline.sub_safety --view --sub SaaS | $PY -c "
import json,sys
v=json.load(sys.stdin)
print('  gates =', v.get('gates'))
print('  restrict_posting(原始, 仍照存) =', v.get('restrict_posting'))
print('  restrict_commenting =', v.get('restrict_commenting'), ' link_flair_enabled =', v.get('link_flair_enabled'))
print('  rules_url =', v.get('rules_url'))
print('  rules_text[:100] =', (v.get('rules_text') or '')[:100])
"

echo
echo "=== [3] 门槛分布 (全体已采集) ==="
$PG -c "SELECT '  限制评论=' || count(*) FILTER (WHERE sr_restrict_commenting) || ' / 需flair=' || count(*) FILTER (WHERE sr_link_flair_enabled) || ' / restrict_posting=' || count(*) FILTER (WHERE sr_restrict_posting) || '  (共 ' || count(*) || ' 行有政策)' FROM sub_safety WHERE rules_fetched_at IS NOT NULL"

echo
echo "=== [4] 抽查: 需 flair 的 sub 里规则文本来自哪 ==="
$PG -c "SELECT '  ' || sub || ' | ' || left(coalesce(rules_text,'(null)'), 60) FROM sub_safety WHERE sr_link_flair_enabled AND rules_fetched_at IS NOT NULL ORDER BY sub LIMIT 5"

echo
echo "=== [5] 单元测试 (纯函数部分) ==="
$PY _tools/test_sub_safety.py 2>&1 | tail -6
