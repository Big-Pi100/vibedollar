"""app「词表 / Sub」读链契约守卫 (2026-09-19) —— 静态 + 动态构造数据 + ★逆测。

owner 报障: "APP 的「词表 / Sub」无法正确显示测试账号的数据"。
根因不是字段改错, 而是**缓存只写不失效 + 失败态缺失** (见下); 但字段契约同样脆弱
(app 按字符串取值 / 服务端按字面量建响应, 任一边改名都是静默空表), 所以这里两道都守:

  T1-T2  静态: app/服务端两侧的字段名 + 数组层级一致 (scripts/check_app_read_contract.py)
  T3     动态: 按契约构造响应, 跑一遍 app 的读取路径 (缺字段/错层级即失败)
  T4-T6  ★逆测: 服务端改名/删字段/挪层级、app 改取值、构造数据缺字段 —— 必须被抓
  T7     ★逆测: 守卫自身不许空转 (checker --selftest 必须全绿)
  T8     新鲜度不变量: 缓存 TTL / 点 tab 强刷 / 失败可见 (本次修的三处)
  T9     ★逆测: 去掉任一条新鲜度不变量 → 必须红
  T10    app 调用参数与工具签名一致 (status='all' / mode='list')

运行 (纯静态 + 纯函数, 无需 PG):
    python tests/test_app_read_contract.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import check_app_read_contract as GK          # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


JS = GK.APP_JS.read_text(encoding="utf-8")
PY = GK.MCP_PY.read_text(encoding="utf-8")

print("== T1-T2. 静态: 字段名 + 数组层级 (app 期望 ⇄ 服务端产出) ==")
_bad = GK.check_static(JS, PY)
check("T1 四条读链的字段/层级契约一致", not _bad, "; ".join(_bad[:4]))
check("T2 工具函数都能定位到 (改名/搬走后守卫不会静默放过)",
      all(GK.tool_body(PY, c["tool"]) for c in GK.CONTRACTS),
      str([c["tool"] for c in GK.CONTRACTS if not GK.tool_body(PY, c["tool"])]))

print("== T3. 动态: 按契约构造数据跑一遍读取路径 ==")
for c in GK.CONTRACTS:
    _d = GK.check_dynamic(c, GK.sample_response(c))
    check("T3 放行 %s 的构造响应" % c["name"], not _d, "; ".join(_d[:3]))

print("== T4-T6. ★逆测: 改坏必须被抓 ==")
_b1 = PY.replace('"keywords": [', '"keyword": [')
check("T4 服务端把 keywords 改名", _b1 != PY and bool(GK.check_static(JS, _b1)))
import re as _re                                                    # noqa: E402
_b2 = _re.sub(r'\s*"n_invalid": kw_stats[^\n]*\n', "\n", PY, count=1)
check("T4b 服务端删掉字段 n_invalid", _b2 != PY and bool(GK.check_static(JS, _b2)))
_b3 = PY.replace('"subs": listed, "count": len(listed),',
                 '"data": {"subs": listed}, "count": len(listed),')
check("T4c 服务端把 sub 清单挪进 data 包裹 (层级变了)",
      _b3 != PY and bool(GK.check_static(JS, _b3)))
_b4 = PY.replace('"delivered": 0, "rejected": 0})', '"deliv": 0, "rejected": 0})')
check("T4d 服务端字段改名 (delivered→deliv, 同函数里还有同名元组也不许漏判)",
      _b4 != PY and bool(GK.check_static(JS, _b4)))
check("T5 app 改取值表达式 (r.data.keywords→r.data.keyword)",
      bool(GK.check_static(JS.replace("r.data.keywords", "r.data.keyword"), PY)))
check("T5b app 把 sub 清单取值改成 ce.data.items",
      bool(GK.check_static(JS.replace("ce.data.subs", "ce.data.items"), PY)))
_kw = GK.CONTRACTS[0]
_d1 = GK.sample_response(_kw)
del _d1["data"]["keywords"][0]["n_invalid"]
check("T6 构造数据缺字段 → 动态读取路径报错", bool(GK.check_dynamic(_kw, _d1)))
check("T6b 数组位置不是数组 → 报错",
      bool(GK.check_dynamic(_kw, {"ok": True, "data": {"keywords": "x"}})))
check("T6c 条目不是对象 → 报错",
      bool(GK.check_dynamic(_kw, {"ok": True, "data": {"keywords": ["s"]}})))
check("T6d data 包裹型响应缺 data → 报错",
      bool(GK.check_dynamic(_kw, {"ok": True, "subs": []})))

print("== T7. ★逆测: 守卫不许空转 (checker 自带反证全绿) ==")
check("T7 checker --selftest 返回 0", GK.selftest() == 0)

print("== T8-T9. 读取链新鲜度/失败态不变量 ==")
_f = GK.check_freshness(JS)
check("T8 词表缓存 TTL + 点 tab 强刷 + 在途去重 + 失败可见 全在", not _f, "; ".join(_f))
for _mk, _lb in GK.FRESHNESS_MARKERS:
    _mut = JS.replace(_mk, "/* gone */")
    check("T9 ★去掉不变量 '%s' → 红" % _lb,
          _mut != JS and bool(GK.check_freshness(_mut)))

print("== T10. app 调用参数 = 工具签名 (读链在 app 参数下可跑通) ==")
check("T10 词表按 status='all' 拉 (否则 removed/monitor 不可见)",
      "call('vibe_keywords', { subscription_id: sid, status: 'all' })" in JS)
check("T10b 搜索面按 subs=[] + mode='list' 只读拉清单",
      "subscription_id: sid, subs: [], mode: 'list' }" in JS)
check("T10c 命中统计按 subscription_id 拉", "call('vibe_subs', { subscription_id: sid })" in JS)

print("\n共 %d 项, 失败 %d" % (PASSED + FAILED, FAILED))
if __name__ == "__main__":
    sys.exit(1 if FAILED else 0)
