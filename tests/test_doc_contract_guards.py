#!/usr/bin/env python3
"""公开文档/响应契约 ↔ 代码常量的**守卫测试** (2026-09-2x)。

覆盖两件"只改一边必红"的事:
  ① **档位限额表 ↔ 代码常量** —— 四份文档 + 一个公开页面里的"读/管道/写"三桶数字,
     逐档逐桶与 `mcp_server._RATE_LIMIT{,_PIPELINE,_READ}` 相等。历史教训:
     write 桶 ×3 那次提交只同步了 `docs/core/03 §11.2`, 另外 4 处(含公开定价页)
     还写着旧值 5/10/20 —— 这个守卫就是防"改了代码忘了改文档"。
  ② **列表记录数组的键** —— `vibe_leads`/`vibe_delivered` 的 `data.posts` 统一别名
     与 `data.delivered` 历史键的兼容关系(含"为什么不能直接改名"的消费者证据)。

跑法: python tests/test_doc_contract_guards.py
(本地无 fastmcp 时 ① 的常量段自动 SKIP, 文档内容段与 ② 的静态段仍然跑 ——
 与 test_g1_g8_guards.py / test_rate_limit_caller_semantics_guards.py 同风格)

② 的**动态**断言(别名与历史键逐条相同)在真库 PG 上跑, 见报告"临时库端到端"。
"""
from __future__ import annotations

import pathlib
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


MCP = "vibedollar_v2/mcp_server.py"
METRICS = "vibedollar_v2/pipeline/metrics.py"
APPJS = "site/js/app.js"
GUIDE = "docs/mcp-service-guide.md"
CORE = "docs/core/03-product-billing.md"
SKILL_B_EN = "publish/vibedollar-skill/references/billing.md"
SKILL_B_ZH = "publish/vibedollar-skill/references/billing.zh-CN.md"
SKILL_R_EN = "publish/vibedollar-skill/README.md"
SKILL_R_ZH = "publish/vibedollar-skill/README.zh-CN.md"
PRICING = "site/pricing.html"

TIERS = ("free", "starter", "pro")

try:
    import vibedollar_v2.mcp_server as M  # noqa: E402
    HAVE_M = True
    _ERR = ""
except Exception as _e:  # noqa: BLE001
    HAVE_M = False
    _ERR = repr(_e)

# 文档里的两种排版:
#   A = "读 X · 管道 Y · 写 Z"        (mcp-service-guide / docs/core/03)
#   B = "W / P / R req/min"           (skill references/billing*.md)
RE_A = re.compile(r"读 \*{0,2}(\d+)\*{0,2} · 管道 \*{0,2}(\d+)\*{0,2} · 写 \*{0,2}(\d+)\*{0,2}")
RE_B = re.compile(r"(?<![\d])(\d+) / (\d+) / (\d+) req/min")
RE_PRICING = re.compile(r"<li>(\d+) req/min</li>")
RE_STALE_A = re.compile(r"写 \*{0,2}(5|10|20)\*{0,2} req/min")
RE_STALE_PRICING = re.compile(r"<li>(5|10|20) req/min</li>")


CONST = None


def t_constants():
    print("== 1. 代码常量 (真源) ==")
    global CONST
    if not HAVE_M:
        print("  [SKIP] 本地无 fastmcp/导入失败: " + _ERR)
        return None
    ck(M._RATE_LIMIT == {"free": 15, "starter": 30, "pro": 60},
       "1.a write 桶 = 15/30/60", M._RATE_LIMIT)
    ck(M._RATE_LIMIT_PIPELINE == {"free": 10, "starter": 20, "pro": 40},
       "1.b pipeline 桶 = 10/20/40", M._RATE_LIMIT_PIPELINE)
    ck(M._RATE_LIMIT_READ == {"free": 120, "starter": 240, "pro": 480},
       "1.c read 桶 = 120/240/480", M._RATE_LIMIT_READ)
    CONST = {"read": M._RATE_LIMIT_READ, "pipeline": M._RATE_LIMIT_PIPELINE,
             "write": M._RATE_LIMIT}
    return CONST


def _expect(const, order):
    """/\"每档期望值\" 按文档排版顺序取三桶。"""
    if const is None:
        # 拿不到代码常量时退化成"硬编码期望" —— 仍然能抓文档漂移, 但不能抓"只改代码"
        const = {"read": {"free": 120, "starter": 240, "pro": 480},
                 "pipeline": {"free": 10, "starter": 20, "pro": 40},
                 "write": {"free": 15, "starter": 30, "pro": 60}}
    return [tuple(const[b][t] for b in order) for t in TIERS]


def t_doc_tables(const):
    print("== 1b. 文档表 ↔ 代码常量 (逐档逐桶) ==")
    for rel, order, rx in ((GUIDE, ("read", "pipeline", "write"), RE_A),
                           (CORE, ("read", "pipeline", "write"), RE_A),
                           (SKILL_B_EN, ("write", "pipeline", "read"), RE_B),
                           (SKILL_B_ZH, ("write", "pipeline", "read"), RE_B),
                           (SKILL_R_EN, ("write", "pipeline", "read"), RE_B),
                           (SKILL_R_ZH, ("write", "pipeline", "read"), RE_B)):
        got = [tuple(int(x) for x in m) for m in rx.findall(src(rel))]
        exp = _expect(const, order)
        ck(got == exp, "1b.%s 三档三桶 == 代码常量 (%s)" % (rel, "/".join(order)),
           f"got={got} exp={exp}")
        ck(len(got) == 3, "1b.%s 恰好 3 档 (free/starter/pro)" % rel, len(got))


def t_doc_stale():
    print("== 1c. 逆测: 旧值 (写 5/10/20) 不得再作为额度出现 ==")
    for rel, rx in ((GUIDE, RE_STALE_A), (CORE, RE_STALE_A),
                    (SKILL_B_EN, RE_B), (SKILL_B_ZH, RE_B),
                    (SKILL_R_EN, RE_B), (SKILL_R_ZH, RE_B)):
        text = src(rel)
        if rx is RE_B:
            bad = [m for m in RE_B.findall(text) if m[0] in ("5", "10", "20")]
        else:
            bad = rx.findall(text)
        ck(not bad, "1c.%s 无旧写桶值" % rel, bad)
    html = src(PRICING)
    # 定价页有 EN / CN 两套档位块 → "Starter, Pro" 这对数字重复出现; 取奇数位/偶数位配对。
    nums = [int(x) for x in RE_PRICING.findall(html)]
    _wc = (CONST or {"write": {"free": 15, "starter": 30, "pro": 60}})["write"]
    pair = (_wc["starter"], _wc["pro"])
    pairs = set(zip(nums[0::2], nums[1::2]))
    ck(len(nums) >= 2 and len(nums) % 2 == 0 and pairs == {pair},
       "1c.%s 定价页 req/min 每对 = (starter, pro) 写桶 %s" % (PRICING, pair),
       (nums, pairs))
    ck(not RE_STALE_PRICING.findall(html), "1c.%s 无旧值 5/10/20 req/min" % PRICING,
       RE_STALE_PRICING.findall(html))


def t_guide_note():
    print("== 1d. 文档写明'写桶 ×3'与守卫 ==")
    g = src(GUIDE)
    ck("写桶 2026-09-2x 起「一律 ×3」" in g, "1d.a 指南写明写桶 ×3")
    ck("test_doc_contract_guards.py" in g, "1d.b 指南指向本守卫 (改一边会红)")
    ck("read / pipeline 桶未动" in g, "1d.c 指南写明 read/pipeline 未动")


def t_keys_static():
    print("== 2. 列表记录数组的键 (统一别名 + 历史键兼容) ==")
    m = src(MCP)
    met = src(METRICS)
    app = src(APPJS)
    # ① 别名确实挂在 vibe_delivered 上, 且指向历史键那份数组 (同一个, 不是重查)
    ck('_d["posts"] = _d.get("delivered") or []' in m,
       "2.a vibe_delivered 挂 data.posts 别名 (= 同一个 delivered 数组)")
    ck('"delivered": [' in met, "2.b metrics.list_delivered 仍以 delivered 为真源键")
    # ② 消费者证据: 改名会直接打断在跑的 app → 必须保留历史键
    ck("r.data && r.data.delivered" in app,
       "2.c 消费者证据: site/js/app.js 读 r.data.delivered (→ 不能改名)")
    ck("r.data && r.data.rejected" in app,
       "2.d 消费者证据: site/js/app.js 读 r.data.rejected (vibe_rejected 同理)")
    # ③ 同族统一键 = posts (vibe_leads 用的就是它)
    ck('"posts": posts_out' in m, "2.e vibe_leads 的记录数组 = data.posts")
    # ④ 四个工具的 docstring 都写明自己的键 (差异可见)
    for name, key in (("vibe_delivered", "data.posts"), ("vibe_rejected", "data.rejected"),
                      ("vibe_export_leads", "data.leads")):
        seg = m.split("def %s(" % name)[1].split('"""')[1]
        ck(key in seg, "2.f %s docstring 写明键 %s" % (name, key), seg[:80])
    ck("data.delivered" in m.split("def vibe_delivered(")[1].split('"""')[1],
       "2.g vibe_delivered docstring 同时写明历史键 data.delivered")


def t_keys_docs():
    print("== 2b. 文档写明两者差异 ==")
    c = src(CORE)
    ck("data.posts" in c and "data.delivered" in c and "历史键" in c,
       "2b.a docs/core/03 G8 写明 posts(统一) vs delivered(历史键)")
    ck("app.js:2768" in c, "2b.b 文档给出消费者证据 (app.js:2768)")
    ck("test_doc_contract_guards.py" in c, "2b.c 文档指向本守卫")


def main():
    const = t_constants()
    t_doc_tables(const)
    t_doc_stale()
    t_guide_note()
    t_keys_static()
    t_keys_docs()
    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}:")
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
