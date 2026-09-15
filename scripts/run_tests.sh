#!/bin/bash
# run_tests.sh — 一键跑全部 PG 集成验收测试（临时库 vibedollar_test）
#
# 为什么需要它: 本项目的验收测试都是"真库真表"的集成测试（不需要真实 API key / 不碰生产
# 数据），但每支都要手动设 DSN、还要防误连生产。这里统一:
#   · DSN 默认取 vibedollar_test（可用 VIBEDOLLAR_TEST_DSN 覆盖）
#   · **库名不含 test 直接拒绝**（防误连生产）
#   · 库不存在时给出创建命令（生产 schema 用 pg_dump --schema-only 复制）
#   · 依次跑 tests/test_*.py，逐个打印结果，最后汇总
#
# 用法（业务机）:
#   bash /opt/vibedollar/scripts/run_tests.sh
#   VIBEDOLLAR_TEST_DSN="<临时库 DSN>" bash scripts/run_tests.sh
set -uo pipefail

# 2026-09-15 (P1): 不再内置口令 —— 未显式给 VIBEDOLLAR_TEST_DSN 时，
# 由 VIBEDOLLAR_PG_DSN 换库名推导（角色/口令复用，库名换成 *_test）
# 2026-09-15 (P1) 修正: 上面写成 ${VIBEDOLLAR_PG_DSN:?...}%/* 时, %/* 会落进 :? 的
#   错误消息里变成**字面量**, 库名被污染成 'vibedollar_test}' → 测试永远连不上。
if [ -n "${VIBEDOLLAR_TEST_DSN:-}" ]; then
  DSN="$VIBEDOLLAR_TEST_DSN"
else
  : "${VIBEDOLLAR_PG_DSN:?请设 VIBEDOLLAR_PG_DSN（见 /opt/vibedollar/.env）}"
  DSN="${VIBEDOLLAR_PG_DSN%/*}/vibedollar_test"
fi
DBNAME="${DSN##*/}"
PY="${PY:-/opt/vibedollar/venv/bin/python}"
ROOT="${ROOT:-/opt/vibedollar}"

echo "=== 目标库: $DBNAME ==="
case "$DBNAME" in
  *test*) : ;;
  *) echo "❌ 拒绝: 库名不含 test（防误连生产）— 用 VIBEDOLLAR_TEST_DSN 指定临时库"; exit 2 ;;
esac

if ! psql "$DSN" -tAc 'SELECT 1' >/dev/null 2>&1; then
  echo "❌ 连不上 $DBNAME（或不存在）。创建方式:"
  echo "   sudo -u postgres pg_dump -d vibedollar --schema-only --no-owner --no-privileges \\"
  echo "     --no-comments -f /tmp/vd_schema.sql"
  echo "   sudo -u postgres createdb -O vibedollar $DBNAME"
  echo "   psql \"$DSN\" -q -f /tmp/vd_schema.sql"
  exit 3
fi

cd "$ROOT" || exit 3
TESTS=$(ls -1 tests/test_*.py 2>/dev/null)
[ -n "$TESTS" ] || { echo "❌ $ROOT/tests/ 下没有 test_*.py"; exit 3; }

export VIBEDOLLAR_DB_MODE=postgres
export VIBEDOLLAR_PG_DSN="$DSN"

PASS=0; FAIL=0; FAILED=""
for t in $TESTS; do
  echo
  echo "══════ $t ══════"
  out=$("$PY" "$t" 2>&1)
  rc=$?
  echo "$out" | tail -6
  last=$(echo "$out" | grep -E '^=== [0-9]+/[0-9]+ PASS ===' | tail -1)
  if [ "$rc" = "0" ] && [ -n "$last" ]; then
    echo "  → ✅ $last"
    PASS=$((PASS + 1))
  else
    echo "  → ❌ 失败 (rc=$rc)  ${last:-无 PASS 汇总行}"
    echo "$out" | grep -E '^FAILED' | head -5 | sed 's/^/     /'
    FAIL=$((FAIL + 1)); FAILED="$FAILED $t"
  fi
done

echo
echo "══════ 汇总: $PASS 个通过 / $FAIL 个失败 ══════"
[ -n "$FAILED" ] && echo "失败:$FAILED"
[ "$FAIL" = "0" ]
