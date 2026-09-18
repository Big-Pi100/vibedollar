"""C6 死带治理的两条静态守卫 (2026-09-18, owner 拍板 ②+③)。

  · ② scripts/sub_catalog.py: 页级退避默认封顶 10s (实测 40s 退避让 60s 一片只够 1 页);
  · ③ _tools/pool_phase_supervisor.sh: 零推进带留痕 (不改游标, 只归因), 每遍重置/完成清空。

独立成文件的原因: tests/test_pool_phase_flags.py 当时正被另一个改动占用, 避免并发编辑冲突。
运行: python tests/test_c6_locked_band.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


with open(os.path.join(_ROOT, "scripts", "sub_catalog.py"), encoding="utf-8") as f:
    _SC = f.read()
with open(os.path.join(_ROOT, "_tools", "pool_phase_supervisor.sh"), encoding="utf-8") as f:
    SRC = f.read()

print("== C6 死带治理 (② 退避封顶 / ③ 零推进留痕) ==")
check('C6-7 ★零推进带留痕 (③: 不改游标、只归因) + 每遍重置 + 完成清空',
      'C6_LOCKED_STAMP=' in SRC and '>> "$C6_LOCKED_STAMP"' in SRC
      and ': > "$C6_LOCKED_STAMP"' in SRC and 'rm -f "$C6_LOCKED_STAMP"' in SRC,
      '缺 stamp 定义/追加/重置/清空之一')
check('C6-8 ★页级退避封顶 10s (②: 实测 40s 退避让 60s 一片只够 1 页)',
      '"CATALOG_RETRY_SLEEPS", "10 10 10"' in _SC
      and 'for _attempt in (20, 40, 60)' not in _SC,
      '退避阶梯仍是 20/40/60 或没有可覆盖开关')
check('C6-9 退避可覆盖且脏值不炸 (try/except 兜底)',
      'CATALOG_RETRY_SLEEPS' in _SC and '_sleeps = [10, 10, 10]' in _SC)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)