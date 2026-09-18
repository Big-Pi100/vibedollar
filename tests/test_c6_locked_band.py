"""C6 死带治理的静态守卫 (2026-09-18, owner 拍板 ②③ + 带末端闭环)。"""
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

print("== C6 死带治理 (② 退避封顶 / ③ 零推进留痕 / 带末端闭环) ==")
check("C6-7 ★零推进带留痕 (③: 不改游标、只归因) + 每遍重置 + 完成清空",
      "C6_LOCKED_STAMP=" in SRC and ">> \"$C6_LOCKED_STAMP\"" in SRC
      and ": > \"$C6_LOCKED_STAMP\"" in SRC and "rm -f \"$C6_LOCKED_STAMP\"" in SRC,
      "缺 stamp 定义/追加/重置/清空之一")
check("C6-8 ★页级退避封顶 10s (②: 实测 40s 退避让 60s 一片只够 1 页)",
      "\"CATALOG_RETRY_SLEEPS\", \"10 10 10\"" in _SC
      and "for _attempt in (20, 40, 60)" not in _SC,
      "退避阶梯仍是 20/40/60 或没有可覆盖开关")
check("C6-9 退避可覆盖且脏值不炸 (try/except 兜底)",
      "CATALOG_RETRY_SLEEPS" in _SC and "_sleeps = [10, 10, 10]" in _SC)
check("C6-10 ★stale 判据含 last_pass_done_at (走完无新行的带不再永久假 stale)",
      SRC.count("COALESCE(last_pass_done_at, \x27-infinity\x27)") >= 2,
      "两处判据(bands_stale_n/c6_bands_pending)没有同时纳入 last_pass_done_at")
check("C6-11 ★sub_catalog 区分 上游应答无行=带末端 与 请求失败 (否则 last_pass_done_at 永不写)",
      "not d.get(\"error\")" in _SC and "视为该带末端" in _SC,
      "仍把 data 空 与 请求失败 混为一谈")

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)