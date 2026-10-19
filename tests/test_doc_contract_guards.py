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

# 目录体量的硬写死数 (会随采集增长而过期): 2.7 万 / 27.5k / 2.7万
RE_BAD_CATALOG = re.compile(r"2\.7\s*万|27\.5\s*k|27,500")


# 养号功能 2026-10-19 整组下线（见 docs/mcp-tool-consolidation-plan-20261019.md §4.6）。
# 下面这些守卫的**前提是"养号功能存在"** —— 功能下线后前提消失，标记豁免而不是删除：
# 它们记录了不少历史决策（如"暂停不等于取消"、"存稿是存稿、通过与否另一件事"），
# 日后若要复活养号，可据此还原。
# ⚠️ 这是**豁免**不是"测试通过"：跑测试时会显式打印 [SKIP]，不会假装绿。
RETIRED_WARMUP_GUARDS = {
    "1aa.j", "1ad.y", "1ad.z", "1ad.aa", "1ae.c", "1ae.g",
    "1af.e", "1ag.f", "1ag.g", "1ax.d", "1ay.c", "1ba.c",
    "1bb.d", "1bc.b", "1bg.l",
    # 2026-10-20 补齐：养号下线时漏了这批（它们读 vibedollar_v2/pipeline/warmup.py，
    # 模块已删 -> src() 返回空串 -> 断言必然失败）。都是养号功能守卫：
    #   1aa.* 养号社区清单 / 1ac.* 养号任务书 / 1ad.* 任务书参考与界面进度
    "1aa.a", "1aa.b", "1aa.c", "1aa.d", "1aa.e", "1aa.f", "1aa.g", "1aa.h",
    "1ac.a", "1ac.b", "1ac.c", "1ac.d", "1ac.e", "1ac.f", "1ac.h", "1ac.j",
    "1ad.g", "1ad.t", "1ad.x", "1ad.ab",
    "1ae.a", "1ae.b", "1ae.d",
    "1ax.a", "1ax.b", "1ax.c", "1ax.e", "1ay.a", "1ay.b", "1ay.g", "1ba.a",
    "1ba.b", "1bb.a", "1bb.b", "1bb.c", "1bc.a", "1bc.f", "1be.c", "1bi.d",
    "1bj.f",
    "1af.a", "1af.b", "1af.c", "1af.d", "1af.h", "1af.i", "1af.j", "1ag.a",
    "1ag.b", "1ag.c", "1ag.e", "1ag.j", "1ag.k", "1ag.l", "1ah.a", "1ah.b",
    "1ah.c", "1ah.d", "1ah.i", "1ak.g", "1ak.i", "1ak.l", "1ak.n", "1ak.o",
    "1az.a", "1az.b", "1az.c", "1az.d", "1az.e", "1az.f", "1bd.a", "1bd.b",
    "1bd.c", "1bd.d", "1ae.f", "1ae.h", "1ai.f", "1al.f",
}


def ck(cond, label, detail=""):
    _rid = (label or "").split(" ", 1)[0]
    if _rid in RETIRED_WARMUP_GUARDS:
        print("  [SKIP] " + label + "   <- 养号已下线(2026-10-19)，守卫作废")
        return
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    """读源文件。**不存在的模块返回空串**（2026-10-20：养号下线删了 warmup.py，
    大量旧测试还在读它 —— 让它们自然失败而不是让整个测试崩在这里）。"""
    _p = ROOT / rel
    if not _p.exists():
        return ""
    return _p.read_text(encoding="utf-8", errors="replace")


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
BACKEND = "docs/backend-data-service-architecture.md"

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
    ck(M._RATE_LIMIT_PIPELINE == {"free": 30, "starter": 60, "pro": 120},
       "1.b pipeline 桶 = 30/60/120", M._RATE_LIMIT_PIPELINE)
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
                 "pipeline": {"free": 30, "starter": 60, "pro": 120},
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
    print("== 1d. 文档写明'写/管道桶 ×3'与守卫 ==")
    g = src(GUIDE)
    ck("写桶与管道桶 2026-09-2x 起「一律 ×3」" in g, "1d.a 指南写明**两个桶**各 ×3")
    ck("test_doc_contract_guards.py" in g, "1d.b 指南指向本守卫 (改一边会红)")
    ck("read 桶未动" in g, "1d.c 指南写明 read 桶未动 (且不再写 pipeline 未动)")
    ck("成功响应也带本桶用量" in g, "1d.d 指南写明成功响应带 rate")


def t_other_faces(const):
    """1e. 另外两处**当前声明**也逐桶比对 (2026-09-2x 才发现它们从没跟过)."""
    print("== 1e. 架构文档 + app.js 注释 (同口径的另两个面) ==")
    sa = src(BACKEND)
    rx = {"read": r"`read` = 纯 SQL 读（\*{0,2}(\d+)/(\d+)/(\d+)\*{0,2} 每分钟",
          "pipeline": r"`pipeline` = leads/submit_score/recover_lead（\*{0,2}(\d+)/(\d+)/(\d+)\*{0,2}",
          "write": r"`write` = 其余写（\*{0,2}(\d+)/(\d+)/(\d+)\*{0,2}"}
    for b, pat in rx.items():
        mm = re.search(pat, sa)
        got = tuple(int(x) for x in mm.groups()) if mm else None
        exp = tuple(const[b][t] for t in TIERS) if const else None
        ck(got == exp, "1e.a 架构文档 %s 桶 == 代码常量" % b, "%s vs %s" % (got, exp))
    ap = src(APPJS)
    mm = re.search(r"read (\d+)/(\d+)/(\d+) · pipeline (\d+)/(\d+)/(\d+) · write (\d+)/(\d+)/(\d+)", ap)
    ck(mm is not None, "1e.b app.js 注释里三桶三元组可解析")
    if mm and const:
        g = [int(x) for x in mm.groups()]
        exp = []
        for b in ("read", "pipeline", "write"):
            exp += [const[b][t] for t in TIERS]
        ck(g == exp, "1e.c app.js 注释 == 代码常量", "%s vs %s" % (g, exp))


def t_success_rate(const):
    """1f. 成功响应带本桶 rate (owner 2026-09-2x 决定②) + 文档同一口径."""
    print("== 1f. 成功响应 rate 契约 (代码 ↔ 文档) ==")
    m = src(MCP)
    ck("_RATE_SINK: ContextVar" in m, "1f.a 传值通道 _RATE_SINK 存在")
    ct = m.split("async def call_tool(")[1].split("mcp = _VibedollarMCP(")[0]
    ck("_attach_rate_usage(res, _sink)" in ct and "is_error" in ct,
       "1f.b call_tool 只对成功响应挂 rate")
    ck("def _attach_rate_usage(" in m, "1f.c 挂载函数存在")
    c = src(CORE)
    ck("### 11.4c" in c and "rate" in c and "remaining" in c,
       "1f.d core/03 §11.4c 写明 rate 字段")
    ck("test_rate_usage_success.py" in c, "1f.e core/03 指向动态守卫")
    ck((ROOT / "tests" / "test_rate_usage_success.py").exists(), "1f.f 动态守卫文件存在")
    if const:
        ck(const["pipeline"]["free"] == 30,
           "1f.g pipeline free = 30 (决定① ×3) == 成功响应里的 limit")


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
    # 2026-10-20: vibe_rejected / vibe_export_leads 已并入 vibe_leads（status=rejected / format=export），
    #   原写法 split("def vibe_rejected(")[1] 会 IndexError。改为在 vibe_leads 的 docstring 里查三个键。
    _leads_doc = m.split("def vibe_leads(")[1].split('"""')[1]
    for key, why in (("data.posts", "记录数组"), ("data.rejected", "status=rejected"),
                     ("data.leads", "format=export")):
        ck(key in _leads_doc, "2.f vibe_leads docstring 写明键 %s（%s）" % (key, why))
    ck("data.delivered" in m.split("def vibe_delivered(")[1].split('"""')[1],
       "2.g vibe_delivered docstring 同时写明历史键 data.delivered")


def t_keys_docs():
    print("== 2b. 文档写明两者差异 ==")
    c = src(CORE)
    ck("data.posts" in c and "data.delivered" in c and "历史键" in c,
       "2b.a docs/core/03 G8 写明 posts(统一) vs delivered(历史键)")
    ck("app.js:2768" in c, "2b.b 文档给出消费者证据 (app.js:2768)")
    ck("test_doc_contract_guards.py" in c, "2b.c 文档指向本守卫")


def t_catalog_size_rot():
    """1g. 目录体量不得硬写死数 (2026-09-21 实测发现已经过期 4.4×)。

    客户端**读到的就是工具描述**, 写死体量会随采集增长而过期:
    2026-09-11 写的「2.7 万」到 09-21 实测已是 catalog 15.98 万 /
    本工具自己的过滤 (over18=0 AND num_posts>=50) 后 12.19 万。
    正确写法 = 指向回执字段 total (永远与库一致), 不是写死一个数。
    """
    print("== 1g. 目录体量指向 total, 不硬写死数 ==")
    mcp = src(MCP)
    ck("total" in mcp, "1g.a mcp_server 里 vibe_sub_search 用 total 表达体量")
    ck(not RE_BAD_CATALOG.findall(mcp),
       "1g.b mcp_server 无硬写死的目录体量 (2.7 万 / 27.5k 之类)",
       RE_BAD_CATALOG.findall(mcp))
    for rel in (GUIDE, SKILL_R_EN, SKILL_R_ZH, "publish/vibedollar-skill/SKILL.md",
                "publish/vibedollar-skill/SKILL.zh-CN.md"):
        d = src(rel)
        ck(not RE_BAD_CATALOG.findall(d),
           "1g.c %s 无硬写死的目录体量" % rel.split("/")[-1],
           RE_BAD_CATALOG.findall(d))


def t_rules_face_exposure():
    """1h. 冷启动锚点面: rules **原文** 与空搜索面都必须接在 agent 能读到的地方。

    2026-09-21 (owner): "先让 agent 从清单里搜索, 按产品描述/供需分析先定位 sub 锚点" +
    "我说的 rules 是**原文**字段…sub 定位其实清楚地写在 rules 中"。实测: 原文在
    `sub_catalog.rules_json.raw[]` (45,388 个 sub 有), 但 mcp_server 里 rule_flags /
    min_karma / rules_json **引用数为 0** —— agent 物理上看不到; 且 structured 分析源
    是 public_description (119,367) 而**从没用过 raw**。所以这两条必须钉住:
      ① 候选里带规则原文; ② 空搜索面时 next 指向 vibe_sub_list_update。
    """
    print("== 1h. 冷启动锚点: rules 原文 + 空搜索面接线 ==")
    mcp = src(MCP)
    sp = src("vibedollar_v2/pipeline/stage_progress.py")
    ck("def _rules_of(" in mcp, "1h.a mcp_server 有 _rules_of (rules_json.raw -> 原文)")
    ck("rules_json, submit_text FROM sub_catalog" in mcp,
       "1h.b vibe_sub_search 的 SELECT 带 rules_json + submit_text")
    ck(mcp.count("_rules_of(") >= 3,
       "1h.c _rules_of 被两处工具消费 (search + catalog)", mcp.count("_rules_of("))
    ck('"rules_available"' in mcp and '"rules_missing"' in mcp,
       "1h.d 回执区分「有原文」与「问过但没有」(missing != 无限制)")
    ck("def _face_missing(" in mcp and "face_missing=_face_ids" in mcp,
       "1h.e 空搜索面被算成配置缺口并传进 intake 进度")
    ck("face_missing=None, face_anchor" in sp and 'do="vibe_sub_list_update"' in sp,
       "1h.f 状态机: 空搜索面 -> next.do=vibe_sub_list_update")
    ck("and not _face" in sp, "1h.g 空搜索面时 stage_done 必须为 False")
    ck("未回填" in mcp and "sort_note" in mcp,
       "1h.h sort=active 的死列 (active_users 全空) 不再静默乱序")
    ck("num_posts < 0 OR num_posts >= 50" in mcp,
       "1h.i 目录体量过滤不再把未知哨兵 -1 当成\"太小\" (buildinpublic/SaaSSales 曾被挡)")
    ck("def _term_variants(" in mcp and "_allv" in mcp,
       "1h.j 词干变体参与匹配 (building->build, 否则 buildinpublic 搜不到)")
    ck("rules_hits" in mcp and "name_hits" in mcp,
       "1h.k 相关性可见 (name_hits / rules_hits 随候选返回)")
    ck(not (ROOT / "vibedollar_v2/pipeline/sub_discovery.py").exists(),
       "1h.n 机械抽词模块已删除 (owner: 它就不应该存在 —— agent 做或人手动选)")
    _imp = []
    for _p in (ROOT / "vibedollar_v2").rglob("*.py"):
        _t = _p.read_text(encoding="utf-8", errors="replace")
        if ("import sub_discovery" in _t
                or "pipeline import sub_discovery" in _t
                or "pipeline.sub_discovery import" in _t):
            _imp.append(_p.name)
    ck(not _imp, "1h.o 无残留 import (选 sub 只能是 agent 从目录搜 / 客户手动指定)", _imp)
    ck("sub_discovery import _extract_terms" not in mcp,
       "1h.l0 服务端不得机械抽词 (owner: 它就不应该存在 —— agent 做或人手动选)")
    ck('sd.get("demand_side")' in mcp and "sd.values()" not in mcp,
       "1h.l 锚点词只从 demand_side 抽 (owner: 不能把四段拼起来 —— 会把 first customers "
       "这种说话内容当成 sub 定位词)")
    sp2 = src("vibedollar_v2/pipeline/stage_progress.py")
    ck("audience_profile" in sp2 and "keyword_words_from" in sp2 and "face_anchor" in sp2,
       "1h.m 状态机把锚点原料/来源摊给 agent (词由它自己定)")

def t_tool_count():
    print("== 1i MCP 工具计数 (手写计数必然漂 —— 直接数 decorator) ==")
    txt = src("vibedollar_v2/mcp_server.py")
    lines = txt.splitlines()
    live = [lines[i + 1].split("def ", 1)[1].split("(", 1)[0].strip()
            for i, l in enumerate(lines[:-1])
            if l.strip() == "@mcp.tool()" and lines[i + 1].lstrip().startswith("def ")]
    m = re.search(r"工具面 \((\d+) 个", txt)
    hdr = int(m.group(1)) if m else -1
    # 2026-09-21: 表头写着 37, 实际 41 —— 09-14 之后加的 3 个 + 本轮的 vibe_sub_corpus 都没记账。
    #   「手写流水」这种账**必然漂**, 所以改成守卫直接数。
    ck(hdr == len(live), "1i.a 表头工具数 == 实际 @mcp.tool() 数",
       f"header={hdr} live={len(live)}")
    doc = txt.split('"""')[1] if txt.count('"""') >= 2 else ""
    miss = [t for t in live if t not in doc]
    ck(not miss, "1i.b 每个在役工具都在模块表头列过 (防加了工具不记账)", miss)
    ck("vibe_sub_posts" in live, "1i.c 语料面入口在役 (vibe_sub_posts 的 order=new/old 即零语义翻页)")
    sc = txt.split("def _posts_cursor_impl(", 1)
    body = sc[1].split("@mcp.tool()")[0] if len(sc) > 1 else ""
    ck(body and "不筛选" in body and "提词是 agent 的活" in body,
       "1i.d 语料面写明服务端零语义 (只翻页, 不筛选/不排序/不抽词)")
    ck("ORDER BY created_utc" in body and "next_cursor" in body,
       "1i.e 翻页是确定性 + 可续的 (created_utc 游标), 不是随机/无状态抽样")


def t_supply_stats_visible():
    print("== stat 供给统计块: 失败必须可见 (2026-09-21 静默吞异常事故) ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    body = mcp.split("def _supply_stats(")[1].split(chr(10) + "def ")[0]
    ck("_error" in body, "stat.a _supply_stats 失败必须写 _error (不得静默返回空 dict)")
    ck("return {}" not in body,
       "stat.b 没有静默空返回 —— 一个 NameError 曾让整个 stats 块消失, 回执看不出异常")
    ck("stage_progress as _sp" in body,
       "stat.c 本函数自己 import _sp (局部 import 的坑: 别处 import 不等于这里有)")
    ck("pair_stats" in body and '"in_list"' in body,
       "stat.d (词 x sub) 网格已接线, 且每格带 in_list (不在清单的格子只是历史账)")
    sp2 = src("vibedollar_v2/pipeline/stage_progress.py")
    ck("def pair_stats(" in sp2 and "PAIR_MIN_JUDGED" in sp2 and "hint" in sp2,
       "stat.e 网格的纯计算在 stage_progress (可离线单测), 且带 hint")




def t_loop_cadence():
    """1j. 循环节奏 (cadence) 必须写进两份 SKILL (2026-09-22)。

    由来 (实测失效模式): 客户订阅不是"面配错"而是"跑一次就不回来" —— 2026-09-22 线上审计
    8 个 active 客户订阅: 好几个手上积 3,000~6,000 条已领/未领候选而最后判定停在 1~2 周前,
    另两个从未判过。原 skill 只写"缺 sd/清单 = 永远不产出"(配置侧), **没有任何一节告诉
    agent 该多久跑一次/什么信号触发跑** —— 而 score_batch.py 明确把调度推给宿主 agent。
    这条守卫钉住: 两份 SKILL 都要有该节 + 同一组触发字段 (EN/ZH 不得漂移)。
    """
    print("== 1j. 循环节奏 (cadence) 进 skill, EN/ZH 不漂移 ==")
    EN = src("publish/vibedollar-skill/SKILL.md")
    ZH = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    # 文档是**硬换行**的 —— 逐个 token 断言前先归一空白, 否则跨行的短语会假红
    ENF = " ".join(EN.split())
    ZHF = " ".join(ZH.split())
    ck("### Loop cadence" in EN, "1j.a EN SKILL 有 Loop cadence 一节")
    ck("### 循环节奏" in ZH, "1j.b ZH SKILL 有 循环节奏 一节")
    TOKENS = ("progress.todo.to_score", "claimable_now", "unjudged_total",
              "to_score_by_sub", "gap_reason", "score_batch.py --sub",
              "starter 30 / pro 50")
    for tok in TOKENS:
        ck(tok in ENF, "1j.c EN 写清触发字段/配方: %s" % tok)
        ck(tok in ZHF, "1j.d ZH 写清触发字段/配方: %s" % tok)
    ck("🔁" in EN and "🔁" in ZH, "1j.e 主流程图上都有节奏标记 (别只写在长文里)")
    ck("30–60 minutes" in ENF, "1j.f EN 给了具体节奏 (不是「经常跑」)")
    ck("30~60 分钟" in ZHF, "1j.g ZH 给了具体节奏")
    ck("never came back" in ENF and "再也没回来" in ZHF,
       "1j.h 反模式 (跑一次就不回来) 两份都点名")




def t_loop_log():
    """1k. 循环状态进**日志**, 不做成需要人操作的卡片 (2026-09-22 owner 定调)。

    owner: "todo/progress 不要做成卡片, 人工不要参与, 做成日志就行了"。
    所以状态转移 (领了多少 / 判了多少 / 还剩多少) 只往 run_log 追加,
    读回走 vibe_supply_status.log[] —— 只读、无按钮、无提示语。
    """
    print("== 1k. 循环日志 (claim/score/轮次) ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("def _loop_log(" in mcp, "1k.a 统一写入口 _loop_log (失败静默, 不影响工具返回)")
    ck('_loop_log("intake_claim"' in mcp, "1k.b 真的领了一批 → 记一行 intake_claim")
    ck('_loop_log("intake_score"' in mcp, "1k.c 真的交回 → 记一行 intake_score (按 sub 分行)")
    ck("pending_agent=" in mcp and "to_score=" in mcp,
       "1k.d 日志带 todo 口径 (pending_agent / to_score) —— 账要能对上回执里的 progress")
    ck("'pipeline_sub','pipeline_blocked'," in mcp and "'intake_claim','intake_score'" in mcp,
       "1k.e 读回同时含匹配轮/阻塞与领取/交回 (四类事件一张账)")
    ck('"log": _loop_log_rows' in mcp, "1k.f vibe_supply_status 回执带 log[] (只读, 无按钮)")
    ck("LIMIT 30" in mcp.split("_loop_log_rows")[1][:900],
       "1k.g 读回有条数上限 (日志不是全表扫描)")
    # 2026-09-22 (owner: 日志既方便客户看懂 agent 干了什么, 也方便我们排查) ——
    # 面变更 (词/清单/口径) 与循环事件必须在**同一本账**里, 否则"为什么这一轮变了"
    # 只能靠人回想 agent 什么时候改过 sd/清单。
    ck('_loop_log("face_sd"' in mcp, "1k.i 口径变更 (vibe_sd_update) 也进这本账")
    _seg = (mcp.split("# 面变更 (词/清单) 各有自己的流水表")[1][:2000]
            if "# 面变更 (词/清单) 各有自己的流水表" in mcp else "")
    ck('"face_kw"' in _seg and "kw_change_log" in _seg,
       "1k.j 词变更流水合进同一时间线 (按 batch 归组, 免得刷满 30 条)")
    ck('"face_sub"' in _seg and "sub_change_log" in _seg,
       "1k.k 清单变更流水合进同一时间线")
    ck("_loop_log_rows.sort(" in mcp and "_loop_log_rows[-30:]" in mcp,
       "1k.l 三源合并后按时间排序 + 截断 (账是时间线, 不是三堆)")
    rl = src("vibedollar_v2/pipeline/run_log.py")
    det = rl.split("DETAIL_EVENTS = {")[1].split("}")[0]
    ck("intake_claim" not in det and "intake_score" not in det,
       "1k.h 新事件不进 DETAIL_EVENTS (⇒ 走 30 天档, 客户日志比运维明细值钱)")




def t_stale_judge_alarm():
    """1l. 循环活性告警 (2026-09-22): "有货但很久没人判" 必须写进同一本账。

    由来 (实测): 8 个非营销客户订阅里 6 个判定停在 11~14 天前或从未判过, 而库存堆着
    (345: 5,003 待领/90% >7d; 397+398: 1,162 条一次没判)。服务端此前只在 gap_reason
    里回答"供给够不够", 不回答"循环停没停" —— 卖出去没人用这件事在数据里是隐形的。
    """
    print("== 1l. 循环活性告警 (stale_judge) ==")
    pm = src("vibedollar_v2/pipeline/product_match.py")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("JUDGE_STALE_DAYS" in pm and "def _log_judge_stale(" in pm,
       "1l.a 有阈值常量与判定函数")
    ck("_log_judge_stale(sub_id)" in pm, "1l.b 每轮匹配后调用 (与 run_product_pipeline 同路径)")
    ck('"stale_judge"' in pm, "1l.c 事件名 stale_judge")
    ck("hours=24, event=\"stale_judge\"" in pm, "1l.d 频控: 同订阅每天最多一条")
    ck("stock + pending <= 0" in pm, "1l.e 没货不记 (那是没料, 不是停摆)")
    ck("days is not None and days < JUDGE_STALE_DAYS" in pm, "1l.f 判定新鲜不记 (不制造噪声)")
    ck("'stale_judge'" in mcp.split("_loop_log_rows")[1][:1200],
       "1l.g 读回 log[] 认这个事件 (否则写了看不见)")




def t_word_face_recipe():
    """1m. word_face 闭环配方 + 库存可用口径 (2026-09-22)。

    由来: 隔离实测 sub 362 —— 循环跑通(claimed 8/judged 8)但 relevant 0, 交付率停在 1/98,
    而 config_missing=false/有货/无 429/额度充足 → 卡在**词与面**, 且**必须由宿主 agent 修**
    (owner: 要的是用户端 agent 如何解决问题, 不是我手动改配置)。第二条: 池计数 ≠ 可交付
    (366 的 715 条 new 只有 ~230 条取得到正文)。
    """
    print("== 1m. word_face 闭环 + 库存可用口径 ==")
    EN = src("publish/vibedollar-skill/SKILL.md")
    ZH = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    for body, tag in ((EN, "EN"), (ZH, "ZH")):
        flat = " ".join(body.split())
        ck("2b." in body and "word_face" in body, "1m.a %s 有 word_face 闭环一节" % tag)
        ck("vibe_keywords" in flat and "invalid_sample" in flat,
           "1m.b %s 指向词级证据 (含 invalid_sample)" % tag)
        ck("kw_mine.md" in body or "kw_mine" in body, "1m.c %s 指向 kw_mine 重新生成词面" % tag)
        ck("score_batch.py --sub" in flat, "1m.d %s 重测用同一条执行器" % tag)
    ck("20%" in EN and "20%" in ZH, "1m.e 两份都给了成功判据 (≥20% 在 ≥5 条已判下)")
    ck("log_opt" in EN and "log_opt" in ZH, "1m.f 两份都要求写下改了什么 (vibe_keyword_edit action=log_opt)")
    for body, tag in ((EN, "EN"), (ZH, "ZH")):
        flat = " ".join(body.split())
        ck("2c." in body and ('format="export"' in flat or "format=export" in flat) and "dry_run=true" in flat,
           "1m.i %s 有「先免费看库存再领取」(vibe_export_leads / pool_purge dry_run)" % tag)
        ck("AND" in flat and "facebook marketplace" in flat,
           "1m.j %s 写明 AND 语义 + 实测泛词/领域词对比" % tag)
        ck("exclude_pair" in flat, "1m.k %s 弱词用 exclude_pair 而不是删词" % tag)
    mcp = src("vibedollar_v2/mcp_server.py")
    ck('"stock_no_body"' in mcp, "1m.g 回执暴露 stock_no_body (库存 ≠ 可交付)")
    ck("NOT EXISTS (SELECT 1 FROM post_store p WHERE p.url = lp.url)" in mcp.replace("\n", " "),
       "1m.h 可用口径按 post_store 正文是否存在来算")




def t_runner_template():
    """1n. 定时器模板随 skill 发布 (2026-09-22, owner: "把 runner 做成随 skill 发布的模板")。

    由来: 没有宿主侧定时器时, 循环会停在半路 —— 实测三种半截: intake 不动 (6/8 订阅判定
    停在 11~14 天前或从未) / outreach 不动 (355 交付 655 条只有 166 条草稿) / word_face 不动。
    """
    print("== 1n. runner 模板随 skill 发布 ==")
    import os as _os
    p = ROOT / "publish/vibedollar-skill/scripts/loop_runner.py"
    ck(p.exists(), "1n.a 模板存在于 skill 包内 (scripts/loop_runner.py)")
    if p.exists():
        s = p.read_text(encoding="utf-8", errors="replace")
        for tok in ("--stage", "--outreach-per-sub", "--outreach-scan", "--daily-cap", "--mcp-url",
                    "VIBEDOLLAR_API_KEY", "LLM_API_KEY", "VIBEDOLLAR_MCP_URL",
                    "score_batch.py", "vibe_outreach_advice", "cron", "systemd"):
            ck(tok in s, "1n.b 模板含 %s" % tok)
        ck("绝不自动发帖" in s or "never posts" in s or "绝不" in s,
           "1n.c 模板明确「不发帖」(发出归人/agent)")
        for bad in ("from vibedollar_v2", "import vibedollar_v2", "psycopg2"):
            ck(bad not in s, "1n.d 模板不依赖服务端内部代码 (%s)" % bad)
    EN = src("publish/vibedollar-skill/SKILL.md")
    ZH = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    for body, tag in ((EN, "EN"), (ZH, "ZH")):
        flat = " ".join(body.split())
        ck("scripts/loop_runner.py" in flat, "1n.e %s 指向模板" % tag)
        ck("systemd" in flat, "1n.f %s 提安装方式 (cron/systemd)" % tag)
        ck("never posts" in flat or "绝不自动发帖" in flat, "1n.g %s 写明不发帖" % tag)




def t_runner_single_source():
    """1o. 内部 runner 必须是**薄封装** —— 循环逻辑只有一份 (在 skill 模板里) (2026-09-22)。

    owner: "把内部那份也收敛成『读库 → 直接复用模板』的一层薄封装"。
    风险面: 两份逻辑必然漂移 (skill 改了成本闸门/触达口径, 内部这份还在按老逻辑花客户额度)。
    """
    print("== 1o. runner 单一真源 (内部=薄封装) ==")
    s = src("scripts/loop_runner.py")
    ck("publish" in s and "loop_runner.py" in s and "skill" in s,
       "1o.a 内部 runner 指向 skill 模板 (唯一真源)")
    ck("找不到 skill 模板" in s and "sys.exit" in s,
       "1o.b 模板缺失 = 硬失败 (不悄悄退回旧逻辑)")
    for bad in ("vibe_outreach_advice", "_llm_write_draft", "score_batch.py --sub",
                "vibe_leads"):
        ck(bad not in s, "1o.c 内部 runner 不自己实现循环 (%s)" % bad)
    ck("--key" in s and "--llm-key" in s, "1o.d 只把凭据/闸门透传给模板")
    for tok in ("--stage", "--limit", "--daily-cap", "--outreach-per-sub", "--state"):
        ck(tok in s, "1o.e 闸门透传 %s" % tok)
    ck("is_marketing,0)=0" in s, "1o.f 仍然只碰非营销订阅 (机队有自己链路)")
    tpl = src("publish/vibedollar-skill/scripts/loop_runner.py")
    ck("def _outreach" in tpl and "_llm_write_draft" in tpl,
       "1o.g 循环逻辑确实在 skill 模板里 (同一份被客户与内部共用)")




def t_mcp_public_retry():
    """1p. 公网 MCP 端点必须重试而不是改道 (owner 2026-09-22: "必须走公网, 这是原则")。

    实测形态: ssl.SSLEOFError UNEXPECTED_EOF_WHILE_READING / 握手超时 / RemoteDisconnected。
    素材采集每小时一轮, 一次瞬断丢一轮 (调度日志"采集 4 订阅"而非 12)。修法只有重试/退避 ——
    不许把机上消费者改道 loopback (客户走的就是公网, 改道等于掩盖真实路径的问题)。
    """
    print("== 1p. 公网端点重试 (collector) ==")
    s = src("case_sources/material/collector.py")
    ck("MCP_RETRIES" in s and "MCP_BACKOFF_S" in s, "1p.a 有重试次数与退避常量")
    ck("def _is_transient(" in s, "1p.b 瞬态错误判定独立成函数 (可单测)")
    ck("ssl.SSLError" in s and "RemoteDisconnected" in s and "socket.timeout" in s,
       "1p.c 覆盖实测形态 (TLS EOF / 连接被掐 / 握手超时)")
    ck(s.count("for attempt in range(MCP_RETRIES)") >= 2,
       "1p.d 握手 (_initialize) 与调用 (_call) 都重试", s.count("for attempt in range(MCP_RETRIES)"))
    ck("e.code in (400, 404)" in s and "_initialize(key)" in s,
       "1p.e 会话失效 (mcp-server 重启) → 丢会话重握手 (否则该 key 永久卡死)")
    ck("必须走公网端点" in s, "1p.f 代码里写明原则 (禁止用 loopback 掩盖)")
    ck("127.0.0.1" not in s and "localhost" not in s, "1p.g collector 不得出现 loopback 端点")




def t_draft_parallel():
    """1q. 写草稿可并行 (owner 2026-09-22: 串行 3.3s/条 = 17~21 条/分钟, 清积压太慢)。

    实测: 串行一轮 900s 写 259 条 / 300s 写 107 条; 写桶 (starter 30/分钟) 未触顶 ——
    并行后写桶成为真瓶颈, 所以 --parallel 默认 1, 清积压时按档位调 4~8。
    """
    print("== 1q. 草稿并行 (默认 1) ==")
    tpl = src("publish/vibedollar-skill/scripts/loop_runner.py")
    ck("--parallel" in tpl, "1q.a 模板有 --parallel")
    ck("ThreadPoolExecutor" in tpl and "ex.map(_one" in tpl, "1q.b 真并行 (线程池 map)")
    ck("min(args.parallel, 16)" in tpl, "1q.c 并发有硬上限 (16), 不无限开")
    ck("def _one(x) -> int:" in tpl and "单条失败不影响其余" in tpl,
       "1q.d 单条失败隔离仍在 (并行不等于吞错)")
    ck("条/分钟" in tpl, "1q.e 并行路径打速率日志 (可验收)")
    wr = src("scripts/loop_runner.py")
    ck("--parallel" in wr and 'str(args.parallel)' in wr, "1q.f 内部薄封装透传并发数")


def t_related_counts():
    """1r. Related tab: 全量 chip 计数 + 分页 + 时间排序 (owner 2026-09-22)。

    由来: owner 报"只显示 100 条 / 没有翻页 / 用过的永远在里边 / 不能按触达建议筛选排序"
    + "加上按时间升降序"。诊断: app 硬编码 limit:100 不传 offset; 默认 chip=all;
    建议文本按需生成但**结论** (has_draft/draft_skip) 已随行返回。
    """
    print("== 1r. Related tab (分页/排序/建议筛选/全量计数) ==")
    m = src("vibedollar_v2/pipeline/metrics.py")
    ck("order: str = \"new\"" in m, "1r.a list_delivered 支持 order (new|old)")
    # 2026-09-23: 行查询加了 sub_safety 的 LEFT JOIN → 列名都带 d. 前缀 (防歧义)
    ck("ORDER BY d.ts \" + _ord + \", d.id \" + _ord" in m, "1r.b 排序键 ts + id 兜底 (同秒确定性)")
    ck('"counts": counts' in m, "1r.c 回执带全量 counts")
    ck('if total <= 5000' in m, "1r.d 大库护栏: 超 5000 行不算 counts (宁缺勿慢)")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("order: str = \"new\"" in ms and "order=order" in ms, "1r.e vibe_delivered 透传 order")
    js = src("site/js/app.js")
    ck("offset: _off" in js and "order: _ord" in js, "1r.f app 传 offset + order")
    # 2026-09-23: 这三条在 S3/S5 重设计后**已经过期**(断言的是"加载更多"+按建议筛选的
    #   旧交互), 却一直红着没被发现 —— 断言必须跟着**当前设计**走, 否则红久了就被无视。
    ck("rel-pg" in js and "rel-sort" in js, "1r.g 分页条 (上一页/下一页) + 时间排序切换")
    ck("state.relStage || 'pending'" in js, "1r.h 默认阶段 = 待处理")
    ck("rel.stDeclared" in js, "1r.i 阶段 chip 含「待确认」(S6 声明/证据分列)")
    ck("state.relCounts" in js, "1r.j chip 计数优先用服务端全量口径")


def t_update_refuses_stale():
    """1s. --update 只记账、不替你 bump: 内容变了但 ?v= 没变 → **拒绝** (owner 2026-09-22)。

    同日两次实测事故: 改 site/js/app.js 内容却只跑 --update → 页面引用还是旧版本号,
    守卫 11/11 通过, 而用户拿到的是缓存旧文件 (表现"补丁明明部署了却没生效")。
    最危险的状态恰是"内容变了 + 引用没变", 必须在工具层拒绝而不是洗白。
    """
    print("== 1s. 资产清单 --update 拒绝未 bump 的内容变更 ==")
    s = src("scripts/check_asset_versions.py")
    ck("[REFUSE]" in s and "stale" in s, "1s.a --update 有拒绝分支")
    ck("--force" in s and "return 3" in s, "1s.b 默认拒绝 + 显式 --force 逃生口")
    ck("info[\"versions\"] == [old_state[rel].get(\"v\")]" in s
       or 'info["versions"] == [old_state[rel].get("v")]' in s,
       "1s.c 判据: 内容 md5 变了 **且** 引用值没变")
    ck("bump ?v=" in s, "1s.d 拒绝信息直接告诉人怎么修 (先 bump 再 --update)")


def t_declared_vs_evidence():
    """1t. 声明 ≠ 证据: 复制草稿只进"待确认", 已发出只认评论 id (owner 2026-09-23 §3.14)。

    由来: owner 问"点了复制草稿, 线索就会移入已发出吗?" —— 实测发现旧实现里
    `mark_sent` 没找到评论时也写 `outreach_posted_at=now`, 于是 (a) 前端按 posted_at 判
    "已发出"; (b) 服务端 sent 按 comment_id 判"没发" —— 两个口径打架, 且写进去的空串
    被 `IS NULL` 守卫锁死, 之后真找到评论也登记不上 (全库 4 行, sent 恒 0)。
    owner 定口径: **复制草稿 = 用户声明已发** → 进"待确认"; 监控腿确认到评论才算已发出。
    """
    print("== 1t. 声明/证据分列 (复制草稿 = 声明, 已发出 = 评论证据) ==")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("def declare_sent(" in om, "1t.a 有 declare_sent (零网络声明入口)")
    ck("def _mark_declared(" in om, "1t.b 声明写盘集中在一处 (_mark_declared)")
    ck("outreach_declared_at=COALESCE(outreach_declared_at, now())" in om,
       "1t.c 重复声明保留首次时间 (待确认从哪天算起)")
    ck("COALESCE(outreach_comment_id, \'\')=\'\'" in om,
       "1t.d 守卫/发现查询同口径 (空串不被 IS NULL 漏掉 → 不再锁死)")
    ck("_mark_declared(delivered_id, S_UNKNOWN)" in om,
       "1t.e mark_sent 没找到评论 → 只记声明, **不写 posted_at**")
    ck("outreach_posted_at=?, " in om and "outreach_declared_at=COALESCE" in om,
       "1t.f 只有真命中才写 posted_at (证据与声明分列)")
    ms = src("vibedollar_v2/mcp_server.py")
    ck('_a == "declare"' in ms, "1t.g 声明入口在役 (vibe_outreach what=log action=declare)")
    ck("declared_n" in ms, "1t.h progress 暴露 declared_n (待确认条数)")
    m = src("vibedollar_v2/pipeline/metrics.py")
    ck("\'\'), outreach_declared_at " in m, "1t.i 交付行回传 outreach_declared_at")
    ck('_c["declared"] += 1' in m, "1t.j counts 有 declared (已声明未确认)")
    ck("_ev = bool(str(_cid or \"\").strip())" in m,
       "1t.k counts.sent 口径 = 评论证据 (与 outreach_stats 同源)")
    ss = src("vibedollar_v2/pipeline/sub_safety.py")
    ck("outreach_declared_at" in ss, "1t.l 迁移清单含 outreach_declared_at 列")
    js = src("site/js/app.js")
    ck("if (String(d.outreach_comment_id || \'\').trim()) return \'sent\'" in js,
       "1t.m 前端 sent 判据 = 评论证据")
    ck("if (d.outreach_declared_at) return \'declared\'" in js,
       "1t.n 前端 declared 阶段 (待确认)")
    ck("var _stage = relStageOf;" in js, "1t.o 阶段派生单一来源 (卡片动作与筛选不漂移)")
    ck("action: 'declare'" in js, "1t.p 复制草稿即声明 (vibe_outreach action=declare)")
    ck("outCopy(d.text, true); relDeclare(id);" in js,
       "1t.q 复制与声明同一个动作, 声明失败仍保留复制反馈")
    tx = src("site/js/app-texts.js")
    ck("'rel.stDeclared'" in tx and "'rel.declared'" in tx, "1t.r 文案 (待确认阶段) 已就位")
    ck("_c[_o] = _c.get(_o, 0) + 1" in m or "if not _o" in m,
       "1t.s 空 outcome 仍计入 un (兼容既有前端)")


def t_discover_cursor():
    """1u. 发现游标只由发现腿推进 (2026-09-23)。

    由来: owner 给了一条自己回复的永久链接, 查下来那条评论在 Reddit 上**已被删除**
    (两个独立档案里都是 author=[deleted] / body=[removed]) → 按用户名永远匹配不到。
    顺着这条线又发现一个我们自己的 bug: `_last_check` 取 `MAX(outreach_checked_at)`,
    而"声明/立即核对"也写这一列 → **用户点一次核对就把整账号的发现窗口推到当下**,
    更早发、但还没被发现的评论会被永久跳过 (静默丢触达)。
    """
    print("== 1u. 发现游标 (只由发现腿推进) ==")
    ss = src("vibedollar_v2/pipeline/sub_safety.py")
    ck('("api_keys", "outreach_discover_at", "TIMESTAMPTZ")' in ss,
       "1u.a api_keys.outreach_discover_at 在迁移清单里")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("SELECT outreach_discover_at FROM api_keys" in om, "1u.b _last_check 优先读新列")
    ck("SELECT max(outreach_checked_at) FROM delivered_log" in om,
       "1u.c 旧数据回落 MAX(checked_at) (一次性 bootstrap)")
    ck("SET outreach_discover_at=? WHERE api_key=?" in om
       and "ts: float | None = None" in om, "1u.d 游标写在 api_keys (显式时间戳, 不写 now())")
    ck("page = fetch_author_comments(username, _since)" in om
       and "_advance_cursor(api_key, (_newest_seen" in om
       and om.index("if fetch_failed:") < om.index("_advance_cursor(api_key, (_newest_seen"),
       "1u.e 只有 discover_user 在**成功取回**后推进游标 (失败分支在推进之前)")
    ck(om.count("_advance_cursor(") == 2, "1u.f _advance_cursor 只有定义 + 一处调用")


def t_confirm_link_and_6h():
    """1v. 被删回复只能靠"贴链接"确认 + 发现改成真 6 小时 (2026-09-23, owner 都要)。

    由来: owner 给的回复永久链接在 Reddit 上**已被删** —— 两个独立档案里都是
    `author=[deleted]` / `body=[removed]` → 按用户名的发现腿**永远**认不出这种触达。
    于是 (a) 加"贴链接 → 按 comment_id 查证"的入口; (b) 把发现从 daily(24h) 改成真 6h。
    """
    print("== 1v. 贴链接确认触达 + 发现 6h ==")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("def parse_comment_permalink(" in om, "1v.a 有永久链接解析 (纯函数)")
    ck('x.lower() != "comment"' in om, "1v.b 兼容 /comments/<post>/comment/<cid>/ 这种写法")
    ck("def confirm_by_link(" in om, "1v.c 有 confirm_by_link")
    ck("provenance" in om and "user_link" in om, "1v.d 回执标明证据来源 = 用户链接")
    ck("这条评论不在该线索的帖子里" in om, "1v.e 帖不匹配时拒绝 (防错贴)")
    ms = src("vibedollar_v2/mcp_server.py")
    ck('_a == "confirm"' in ms, "1v.f 确认入口在役 (vibe_outreach what=log action=confirm)")
    ck("**vibe_outreach**" in ms, "1v.g 表头工具清单已记账 (vibe_outreach 含 confirm)")
    js = src("site/js/app.js")
    ck("data-out-link" in js and "action: 'confirm'" in js, "1v.h 前端「贴链接确认」已接线")
    tx = src("site/js/app-texts.js")
    ck("'rel.linkConfirm'" in tx and "'rel.linkPrompt'" in tx, "1v.i 文案已就位")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("MONITOR_INTERVAL = 6 * 3600" in sc, "1v.j 发现间隔 = 6h")
    ck("def _load_last_monitor(" in sc, "1v.k 断点持久化 (重启不顺延)")
    ck(sc.count("_om.monitor_step()") == 1, "1v.l monitor_step 只在 6h 块里调一次")
    ck('run_log.log("monitor"' in sc, "1v.m 每次发现记 run_log (可核对节奏)")


def t_claim_retry():
    """1w. 贴进来的 comment_id **必须记住并重试** (2026-09-23 owner: "会一直监控状态吗?")。

    由来: owner 贴了链接, 回执说"公开档案里暂时查不到这个评论 id —— 先留在待确认"。
    查代码发现: 查不到时**什么都没存** —— id 被丢掉, 之后不会有任何针对它的复查,
    用户以为在盯、其实没盯 (静默失效 §1.1)。现在改成登记"认领"并每 6 小时按 id 重查,
    最多 7 天; 档案一收录就自动补登记为已发出。
    """
    print("== 1w. 贴链接查不到 → 认领 + 重试 ==")
    ss = src("vibedollar_v2/pipeline/sub_safety.py")
    for col in ("outreach_claim_comment_id", "outreach_claim_at",
                "outreach_claim_tries", "outreach_claim_checked_at"):
        ck(col in ss, "1w.a 迁移清单含 " + col)
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("def _record_claim(" in om, "1w.b 有 _record_claim")
    ck("claim_queued" in om, "1w.c 回执告诉用户已排队重试")
    ck("def retry_claims(" in om, "1w.d 有 retry_claims (按 comment_id 重查)")
    ck('out["claims"] = retry_claims()' in om, "1w.e 挂在 monitor_step 里 (6h 一轮)")
    ck("keep_days: int = 7" in om, "1w.f 重试有封顶 (7 天, 不会假装永远在盯)")
    ck("k.outreach_discover_at AS last" in om, "1w.g 到期判定也用发现游标 (核对不再顺延扫描)")
    ck("max(d.outreach_checked_at)" not in om, "1w.h 旧口径已清除 (不再被核对污染)")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("claims=" in sc and "resolved=" in sc, "1w.i run_log 记认领重查结果")


def t_stage_count_alignment():
    """1x. chip 计数必须与前端阶段派生**同序同集**; 注册触达不再自动写 outcome (§3.18)。

    由来: owner 实测"已发出显示 2, 但没有卡片"; 且"刚贴链接确认的出现在已结束里"。
    根因: (a) `_write_match` 找到评论就自动写 `outcome=contacted` (2026-09-14 旧决定), 而前端
    阶段优先级是 `已结束(outcome)` 最前 → 那两行永远显示在已结束; (b) 服务端 counts 的 sent/
    declared/replied 不看 outcome, 于是 chip 数到 2 而 tab 里一张卡都没有。
    """
    print("== 1x. 阶段计数对齐 + 注册不写 outcome ==")
    m = src("vibedollar_v2/pipeline/metrics.py")
    ck("if _o:                                  # 已结束优先" in m, "1x.a counts 按阶段优先级短路 (done 最前)")
    ck('_c["skip"] += 1' in m and "continue" in m, "1x.b skip 在 sent 之前判定")
    ck('_c["replied"] += 1' in m and '_c["sent"] += 1' in m and '_c["declared"] += 1' in m,
       "1x.c replied/sent/declared 依次短路 (与 relStageOf 同序)")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("UPDATE delivered_log SET outcome='contacted'" not in om,
       "1x.d 登记触达不再自动写 outcome (判定归消费方)")
    js = src("site/js/app.js")
    ck("out.chipRemovedTip" in js, "1x.e 「已被 Reddit 移除」有悬停解释")
    tx = src("site/js/app-texts.js")
    ck("'out.chipRemoved'" in tx and "AutoMod" in tx, "1x.f 徽章措辞已改 (AutoMod/账号受限)")


def t_switch_account_clears_cursor():
    """1y. 换用户名 = 换人 → 必须清空发现游标 (§3.19, 2026-09-23 owner 换号实测)。

    由来: owner 的 Reddit 号被 Reddit 封禁 (全部内容变 [deleted]/[removed], 两个档案里按用户名
    0 评论 0 帖子), 换了新号。若沿用旧号的发现游标, 新号在窗口之前发的评论会被**整段跳过**
    —— 与 §3.15 同族 (游标被非产生者污染)。修法: 用户名真的变了就清空游标, 走一次 7 天回看。
    """
    print("== 1y. 换号清游标 ==")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("outreach_discover_at=NULL" in ms, "1y.a profile 更新里会清游标")
    ck("!= uname" in ms, "1y.b 只在用户名**真的变了**时清 (同名保存不清)")
    ck("换用户名 = 换人" in ms, "1y.c 注释写清动机")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("OR outreach_discover_at IS NULL" in om or "k.outreach_discover_at AS last" in om,
       "1y.d 游标为空时按 7 天回看 (discover_user 的 since 逻辑)")


def t_account_safety():
    """1z. 账号安全闸门: 版块移除率必须出现在决策点上 + 被删熔断 (§3.20, 2026-09-23)。

    由来: owner 的 Reddit 号被封 —— 新号 + 在"评论移除率 44%"的版块回推广向评论 → 评论被删
    → 反复被删 + 零正常历史 = 垃圾账号指纹 → 账号级封禁。数据 (sub_safety.c_removal_rate) 早就
    有, 但从来没摆到"复制草稿"这个决策点上; 被删之后也没有任何熔断。
    """
    print("== 1z. 账号安全闸门 (版块风险 + 被删熔断) ==")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("PAUSE_REMOVED_N = 2" in om and "PAUSE_HOURS = 48" in om, "1z.a 熔断阈值 (7 天 2 条 → 停 48h)")
    ck("def pause_state(" in om and "def outreach_pause(" in om, "1z.b 规则实现集中在两处")
    ck("isinstance(last_removed, (int, float))" in om, "1z.c 纯函数同时吃 epoch 与 datetime")
    ck("outreach_author=?" in om, "1z.d 熔断按 **Reddit 账号** 算 (换号不牵连新号)")
    m = src("vibedollar_v2/pipeline/metrics.py")
    ck("LEFT JOIN sub_safety s ON s.sub = d.subreddit" in m, "1z.e 交付行带版块移除率 (一次查询, 不用扇出)")
    ck('"pause": pause,' in m, "1z.f outreach_stats 带熔断状态 → 前端可显示横幅")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("SUB_RISK_HIGH = 0.15" in a and '"risk": _sub_risk(l1)' in a, "1z.g 建议回执带 risk (high/med/low)")
    ck('"pause": _pause_of(api_key)' in a, "1z.h 建议回执带 pause")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("account_pause" in ms, "1z.i 熔断期间不下发草稿任务书 (像内容级否决)")
    js = src("site/js/app.js")
    ck("relColdRiskOk" in js and "out-risk" in js, "1z.j 卡片标风险 + 冷号复制前确认")
    ck("rel.paused" in js, "1z.k 头部显示熔断横幅")
    tx = src("site/js/app-texts.js")
    ck("'rel.riskHigh'" in tx and "'rel.paused'" in tx, "1z.l 文案已就位")
    # ── 2026-09-24 (§3.39, owner: "这个号没被禁吧") 熔断**漏判**修复 ──────────────────
    # 站方移除评论后档案里 author 变成 [deleted], 旧代码原样写进 outreach_author → 熔断按这一列
    # 计数 → 最该拦的那类(站方动手)永远数不到。实测: 7 天内 2 条被移除, removed_7d 仍是 0。
    ck("def author_for_store(" in om and "UNKNOWN_AUTHORS" in om and "SRC_QUERY" in om,
       "1z.m 归属判定是一个纯函数 (作者被抹掉 → 用查询的用户名 + src='query')")
    ck("outreach_author_src=?" in om and "author_src=_src" in om,
       "1z.n 写库带上来源 (src='query' 才看得出来'站方抹了作者')")
    ck("raw_author" in om and "author_for_store(username, h.get(\"raw_author\"))" in om,
       "1z.o 发现路径把原始 author 一路带到写库 (不能到写库才发现丢了)")
    ck(om.count("author_for_store(d.get(\"uname\"), row.get(\"author\"))") == 2
       and om.count("AS uname") == 2,
       "1z.p 认领重查 / 贴链接核对两条路径都按'查询的用户名'兜底")
    ck("PAUSE_WINDOW_DAYS" in om and "outreach_checked_at > ?" in om
       and "interval '7 days'" not in om.split("def outreach_pause")[1][:1500],
       "1z.q 窗口在 Python 里算 → sqlite 夹具能跑真逻辑 (§3.38 的教训)")
    ck("removed_scrubbed" in om and "SUM(CASE WHEN outreach_author_src=?" in om,
       "1z.r 回执报出'其中作者被站方抹掉'的条数 (最强的封禁前兆信号)")
    ck("outreach_author_src" in ms and "outreach_author_src" in src("vibedollar_v2/pipeline/sub_safety.py"),
       "1z.s 列进了迁移与 schema 清单 (新库可复现, 老库幂等补列)")
    _bf = src("scripts/fix_scrubbed_author_attribution.py")
    ck("--apply" in _bf and "om.outreach_pause(key)" in _bf and "om.SRC_QUERY" in _bf,
       "1z.t 存量脏行有回填脚本 (默认预演 + 改完打印熔断状态)")
    # 真逻辑: 夹具里放 2 条'站方抹了作者、我们按查询名归属'的 removed 行 → 必须触发熔断
    try:
        import sqlite3 as _sq
        from vibedollar_v2.pipeline import outreach_monitor as _om
        c3 = _sq.connect(":memory:")
        c3.row_factory = _sq.Row
        c3.executescript(
            "CREATE TABLE api_keys (api_key TEXT, reddit_username TEXT);"
            "CREATE TABLE delivered_log (api_key TEXT, outreach_state TEXT, outreach_author TEXT,"
            "  outreach_author_src TEXT, outreach_checked_at TEXT);"
            "INSERT INTO api_keys VALUES ('k1','Desperate_Suit_7624');")
        _cut = _om.time.strftime("%Y-%m-%d %H:%M:%S", _om.time.localtime(_om.time.time() - 3600))
        for _cid in ("a1", "a2"):
            c3.execute("INSERT INTO delivered_log VALUES ('k1','removed','Desperate_Suit_7624','query',?)",
                       (_cut,))
        c3.commit()
        _oldc = _om._conn
        _om._conn = lambda: c3
        try:
            _pz = _om.outreach_pause("k1")
        finally:
            _om._conn = _oldc
        ck(_pz.get("paused") is True and _pz.get("removed_7d") == 2
           and _pz.get("removed_scrubbed") == 2,
           "1z.u 真逻辑: 站方移除的 2 条**数得到**并触发熔断 (修前这里是 paused=False)", str(_pz))
        ck(_om.author_for_store("me", "[deleted]") == ("me", "query")
           and _om.author_for_store("me", "someone") == ("someone", "author")
           and _om.author_for_store("me", "") == ("me", "query"),
           "1z.v author_for_store: 只有作者不可用时才回填查询名 (真作者照实存)")
        c3.close()
    except Exception as e:  # noqa: BLE001
        ck(False, "1z.u–v 熔断真逻辑 (sqlite 夹具)", repr(e))
    # ── 口径不许越界 (owner 2026-09-24 一手观察推翻了"作者被抹=站方删") ──────────────
    # 公开 API 根本不填 banned_by / mod_reason_title / mod_reports ⇒ "字段为空"证明不了什么;
    # 档案对被移除的评论一律把作者抹成 [deleted] ⇒ 只能回答"被移除了", 回答不了"谁移除的"。
    ck("不能推出是谁删的" in om and "别读成" in om,
       "1z.w 归属口径不越界: 档案抹作者只说明'被移除了', 推不出是谁删的 (实测那两条是版主删的)")
    ck("（站方移除）" not in tx and "site-level removal" not in tx
       and "分不出是版主还是平台删的" in tx,
       "1z.x 界面不再声称'站方移除' (错的口径比没有口径更糟)")
    _doc = src("docs/core/08-incidents-conventions.md")
    ck("owner 一手观察推翻我自己的推断" in _doc and "这条数据路径能回答" in _doc
       and "不能回答" in _doc,
       "1z.y 文档留下更正段 + 结论「这条路径回答不了谁移除的」(免得下次又推一遍)")


def t_warmup_subs():
    """1aa. 养号社区清单独立成体系 (owner 2026-09-23: "把养号 sub 独立出来")。

    由来: owner 的号被封后才意识到"新号必须先过门槛"。要求给一批**完全没有限制、互动率高**
    的社区 (梗图/猫狗等) 快速攒 karma。实现要点: 清单与需求线索池**完全分开** (那些人不是
    需求信号), 每条都带**我们自己抽的**评论/发帖移除率, 并明确列出不推荐 + 证据。
    """
    print("== 1aa. 养号社区清单 (独立于线索池) ==")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ck("WARMUP_SEED" in w and "WARMUP_AVOID" in w, "1aa.a 有推荐清单与不推荐清单")
    ck("sub_safety" in w and "c_removal_rate" in w, "1aa.b 推荐理由来自**我们自己抽的**移除率")
    ck("sr_restrict_commenting" in w, "1aa.c 用「评论是否受限」排除说不上话的社区")
    ck("KARMA_PER_DAY_LO, KARMA_PER_DAY_HI = 5, 15" in w, "1aa.d ETA 与 account_ramp 同口径")
    ck("不代养号" in w, "1aa.e 边界写死 (服务端不代发/不刷)")
    ck("memes" in w and "restrict_commenting=True" in w, "1aa.f memes 被标为评论受限 (证据)")
    ck("dogpictures" in w and "karma farming" in w, "1aa.g dogpictures 引规则原文劝退")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("def vibe_warmup_subs(" in ms, "1aa.h 工具已注册")
    ck("**vibe_warmup_subs**" in ms, "1aa.i 表头清单已记账 (1i 守卫)")
    ck("\"warmup\": _warmup_of(key)" in ms, "1aa.j vibe_account_ramp 回执带 warmup 段")
    js = src("site/js/app.js")
    # 2026-09-24 改口: 养号已归一化成**独立订阅 + 独立面板** —— 那份"看养号清单"不再塞在
    #   Reddit account 里 (对话框已删), 入口就是左侧栏那条养号订阅的面板。
    ck("vibe_warmup_subs" in js and "profWarmupBtn" not in js
       and "renderWarmupPane" in js and "wu.warmupHint" not in js,
       "1aa.k 养号清单**不再塞在 Reddit account 里** (入口 = 侧栏那条养号订阅的面板)")
    tx = src("site/js/app-texts.js")
    ck("'wu.tier'" in tx and "'wu.avoid'" in tx, "1aa.l 面板文案已就位 (R4 i18n)")


def t_throttle():
    """1ab. 冷号触达节流: 每天 ≤2 条 / 同 sub ≤1 条 / 间隔 ≥30 分钟 (§3.22)。

    由来: owner 的号因为"新号 + 高移除率版块 + 反复被删"被封。除了版块风险与熔断, 还有一条
    最典型的 spam 指纹: **新号一天连发多条推广向评论**。这条把"冷号"的日/单版块/间隔都限住。
    """
    print("== 1ab. 冷号触达节流 ==")
    om = src("vibedollar_v2/pipeline/outreach_monitor.py")
    ck("THROTTLE_MAX_PER_DAY = 2" in om and "THROTTLE_MAX_PER_SUB_DAY = 1" in om,
       "1ab.a 日上限 2 / 同 sub 上限 1")
    ck("THROTTLE_MIN_GAP_MIN = 30" in om, "1ab.b 间隔 ≥30 分钟")
    ck("def throttle_state(" in om and "def outreach_throttle(" in om,
       "1ab.c 纯函数 + 查询分离")
    ck("COALESCE(outreach_posted_at, outreach_declared_at)" in om,
       "1ab.d 计数口径 = 声明或已确认 (声明就说明评论已存在)")
    ck("outreach_author=COALESCE(NULLIF(outreach_author, ''), " in om,
       "1ab.e 声明时补写当前用户名 (否则按账号统计永远数不到)")
    ck("冷号触达节流" in om, "1ab.f declare/confirm 命中节流时拒绝并说明原因")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck('"throttle": _throttle_of(api_key, sub)' in a, "1ab.g 建议回执带 throttle")
    ms = src("vibedollar_v2/mcp_server.py")
    ck('"level": "throttle"' in ms, "1ab.h 节流期间不下发草稿任务书")


def t_warmup_actions():
    """1ac. 养号动作闭环: 扫描 → 任务书 → 记账 (owner: "养号能否做成触达界面")。

    设计要点: 养号评论**不是推广文案** —— 任务书里写死禁止链接/产品名/推销语气/套话开头, 并要求
"没话说就跳过这条"。否则我们只是把 spam 自动化, 新号照样会被封。台账与线索/交付**完全分开**。
    """
    print("== 1ac. 养号动作闭环 (扫描/任务书/台账) ==")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ck("WARMUP_PROMPT_RULES" in w, "1ac.a 有养号任务书的硬约束清单")
    ck("任何链接、产品名" in w, "1ac.b 明确禁止链接/产品名")
    ck("跳过这条" in w, "1ac.c 允许\"没话说就跳过\" (不逼着硬写)")
    ck("def prompt_for(" in w and "def scan_hint(" in w, "1ac.d 任务书 + 扫描提示")
    ck("def log_activity(" in w and "def today_stats(" in w, "1ac.e 台账 + 今日进度")
    ck("vibe_sub_corpus" in w, "1ac.f 扫描复用既有语料工具 (不新增语义)")
    ss = src("vibedollar_v2/pipeline/sub_safety.py")
    ck("warmup_log" in ss, "1ac.g warmup_log 表在迁移清单里 (独立台账)")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("def vibe_warmup_prompt(" in ms and "def vibe_warmup_log(" in ms, "1ac.h 两个工具已注册")
    ck("**vibe_warmup_prompt**" in ms and "**vibe_warmup_log**" in ms, "1ac.i 表头清单已记账")
    ck("\"progress\": progress," in w, "1ac.j 养号计划带今日进度 (界面用)")
    js = src("site/js/app.js")
    ck("function renderWarmupPane(" in js and "loadWarmupThreads" in js, "1ac.k app 养号 pane 已实现")
    ck("vibe_warmup_prompt" in js and "vibe_warmup_log" in js, "1ac.l 卡片动作接到任务书/记账")
    ck("restrict_commenting" in js, "1ac.m 高风险/评论受限的社区不进 pane 列表")
    html = src("site/app.html")
    ck("wbTabWarmup" in html and "warmup-pane" in html, "1ac.n tab 与 pane 容器就位")
    tx = src("site/js/app-texts.js")
    ck("'wb.tabWarmup'" in tx and "'wu.taskBook'" in tx, "1ac.o pane 文案已就位 (R4)")
    # 2026-09-23 事故: 新 tab 只改 WB_TABS 不够 —— tabDefs 是硬编码清单, 漏了它按钮没绑事件
    #   (owner 报「养号按钮点了没反应」)。这条断言 = 两边清单必须一致。
    ck("['wbTabWarmup', 'warmup']" in js, "1ac.p tabDefs 里必须也加了这个 tab (否则点了没反应)")


def t_high_engagement_refs():
    """1ad. 触达/养号草稿要参考**同类帖的高互动回复** (owner 2026-09-23)。

    owner: "触达评论应该去找同类型帖子的高互动率回复进行综合参考, 不然一来用词有可能显得 AI,
    二来说的话可能互动率低 —— 目的是学真人说话、看看怎样的回复才有高互动率"。
    实现: 读本地 comment_store(1000 万条, 带 score) → 同帖 + 同 sub 相似标题两条线, 只给事实;
    任务书里明确"学语气与结构, 不要抄内容", 并点出两种高互动形态。
    """
    print("== 1ad. 高互动回复参考 (触达 + 养号) ==")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("def top_replies(" in a and "TOP_REPLY_MIN_SCORE" in a, "1ad.a 有 top_replies (按赞数取事实)")
    ck("FROM comment_store" in a and "ORDER BY score DESC" in a, "1ad.b 读本地语料 + 按赞数排序")
    # 2026-09-23 (owner: "所有相关贴我们都已经筛选出来了"): 参考池 = **已交付线索池**,
    #   不再按标题猜相似 (那套 FTS 已删除 —— 复杂且会跑偏)。
    ck("JOIN delivered_log d ON d.post_id = cs.post_id" in a and '"source": "lead_pool"' in a,
       "1ad.c 参考取自**已交付线索池** (交付集本身就是相关帖, 不再 FTS 猜相似)")
    ck("def _refs_brief(" in a and "不要抄" in a, "1ad.d 任务书里有参考段且禁止照抄")
    # §3.44: 回执里 top_replies 现在是条件式 (include_prompt=False 时省掉大字段), 断言随之改成
    #   "同一个 refs 既进任务书也进回执" 这个**契约**本身, 而不是某一版写法。
    ck("refs = top_replies(lead, api_key=api_key)" in a
       and '"top_replies": (refs if include_prompt else []),' in a
       and "refs=refs" in a,
       "1ad.e 同一次 advise 算一次, 既进任务书也进回执 (曾经误插进 draft_prompt → NameError)")
    ck("lead finder + cold DM" in a, "1ad.f 任务书写明两种高互动形态 (含\"一句能力陈述\")")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("top_replies" in w and "高互动回复参考" in w, "1ad.g 养号任务书也带参考")
    ck("ORDER BY same_sub DESC, cs.score DESC" in a and "def _substantive(" in a,
       "1ad.h 池内同社区优先 + 按赞数取 + **够长够多词**过滤 (滤掉高赞吐槽)")
    ck("TOP_REPLY_PER_THREAD" in a, "1ad.i 同帖那条线用**相对**排名 (每帖自己的 top N)")
    js2 = src("site/js/app.js")
    ck("function outRefsHtml(" in js2 and "out.top_replies" in js2 or "adv.top_replies" in js2,
       "1ad.j 相关线索卡片渲染参考 (details 折叠块)")
    ck("data-wu-refs" in js2 and "wu.refs" in src("site/js/app-texts.js"),
       "1ad.k 养号卡片也有「看参考」")
    ck("ASK_PATTERNS" in a and "def _ask_counts(" in a,
       "1ad.l 追问维度 (确定性词面匹配, 零模型)")
    ck('x["ask_n"] = int(_ac.get(k, 0))' in a,
       "1ad.m 每条参考都带 ask_n (有人追问的排前面)")
    ck("out.refAsk" in js2 and "'out.refAsk'" in src("site/js/app-texts.js"),
       "1ad.n 界面上标「N 人追问」")
    rp = src("vibedollar_v2/pipeline/reply_pool.py")
    ck("def targets(" in rp and "MAX(cs.fetched_at)::timestamptz < now()" in rp,
       "1ad.o 复采判据 = 评论快照过期 (默认 3 天; fetched_at 是 TEXT 必须显式转型)")
    ck("def refresh(" in rp and "def fetch_and_store(" in rp,
       "1ad.p 补采/复采同一套逻辑 (幂等可续跑)")
    sc2 = src("vibedollar_v2/v3_scheduler.py")
    ck("_rpool.refresh(limit=40)" in sc2 and "pool_new=" in sc2,
       "1ad.q 6h 巡检腿挂上复采 (默认 40 帖/轮)")
    # 2026-09-23 (实测: 一个订阅横跨多个 sub) —— 池内**优先同社区**, 不够再退订阅其它社区
    ck("AS same_sub" in a and "ORDER BY same_sub DESC" in a,
       "1ad.r 相关帖池优先同社区 (否则参考到别的社区的语气)")
    ck("'out.refPoolSame'" in src("site/js/app-texts.js"), "1ad.s 界面标出「相关帖池·同社区」")
    # 2026-09-23 (owner: "这个自动维护是在 skill 中吗? 其他用户用不了吧"): 客户侧文档必须能看见
    #   这些能力 —— 否则功能只对"知道它存在的人"有效 (服务端自动维护 + skill 文档说明)。
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    for _t in ("vibe_warmup_subs", "vibe_warmup_threads", "vibe_warmup_prompt", "vibe_warmup_log",
               "vibe_outreach_declare", "vibe_outreach_confirm_link"):
        ck(_t in zh and _t in en, "1ad.t skill 两份文档都列了 " + _t)
    ck("高互动回复参考" in zh and "high-engagement reference" in en,
       "1ad.u skill 里说明任务书带高互动参考 (学语气/不抄内容)")
    # 2026-09-23 (owner): 复采额度是全局共享的 —— 必须**按订阅公平轮转**, 否则客户一多,
    #   "欠债多"的订阅会吃满额度, 其它客户饿着。
    ck("def _targets_for(" in rp and "while len(out) < int(limit)" in rp and "slack" in rp,
       "1ad.v 复采目标按订阅轮转 (公平配额 + 单订阅上限 slack 倍)")
    # 2026-09-23 (owner): 养号也要"像触达一样": agent 交稿 → 用户**复制草稿** (而不是复制任务书)
    ss2 = src("vibedollar_v2/pipeline/sub_safety.py")
    ck("warmup_draft" in ss2, "1ad.w warmup_draft 表 (草稿服务端存一份)")
    ck("def save_draft(" in w and "def drafts_map(" in w, "1ad.x warmup.save_draft / drafts_map")
    ck("draft: str = \"\"" in ms and "draft_written" in ms, "1ad.y vibe_warmup_prompt 支持 draft= 交稿")
    # 2026-09-23: 取数逻辑搬进 warmup.threads (刷新+排序+草稿一次算完), 工具只做委托 —— 断言跟着搬。
    ck("def vibe_warmup_threads(" in ms and "_wu.threads(" in ms
       and 'x["draft"] = drafts.get(pid) or None' in w,
       "1ad.z vibe_warmup_threads 一次给界面渲染 (委托 warmup.threads, 含草稿)")
    # 2026-10-20: vibe_warmup_prompt 已删（养号下线），直接 ms.index() 会 ValueError。
    #   改成先判存在再切片 —— 1ad.aa 在 RETIRED_WARMUP_GUARDS 里，会走 [SKIP]。
    _wp_at = ms.find("def vibe_warmup_prompt(")
    _wp_seg = ms[_wp_at:_wp_at + 1200] if _wp_at >= 0 else ""
    ck("_require_auth_read(headers)" in _wp_seg,
       "1ad.aa 养号任务书工具补上鉴权 (原来漏了)")
    # 2026-09-23 (owner: "养号应该也是让 agent 去完成, 直接复制草稿, 而不是复制任务书"):
    #   客户侧文档必须写清这条契约 —— 否则客户的 agent 还是只会把任务书丢给人。
    ck("复制草稿" in zh and "copy the draft" in en,
       "1ad.ab skill 说明养号也是 agent 用 draft= 交稿、用户复制草稿")


def t_warmup_isolation_fixes():
    """1ae. 养号隔离跑 (2026-09-23) 挖出的缺口 —— 全部钉成回归断言。

    做法: 隔离包只放 skill 文档 + key, 一个没有本仓上下文的 agent 真跑了一遍线上 MCP。
    结论: **流程本身能生效** (3 条草稿落库 → app 卡片出「复制草稿」), 但暴露 9 处歧义/缺口;
    这里钉的是会实际伤到客户的那几条: 列表不给正文、交稿不复核、纪律自相矛盾、并列无 tie-break。
    """
    print("== 1ae. 养号隔离跑的缺口修复 ==")
    ms = src("vibedollar_v2/mcp_server.py")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ck("SELECT post_id, title, body," in w and 'x["body"] = str(x.get("body") or "")[:1200]' in w,
       "1ae.a 养号帖列表带正文摘要 (原来只给标题; app 一直在传 t.body, 一直是空串)")
    ck("def check_draft(" in w and "_LINK_RE" in w and "_PROMO_RE" in w and "_CLICHE_RE" in w,
       "1ae.b 养号稿有确定性复核 check_draft (零 LLM, 与触达 draft_check 同形)")
    ck('"draft_check":' in ms and '"failed_detail":' in ms and "不拦截落库" in w,
       "1ae.c 交稿回执带 draft_check / failed_detail, 且**不拦截落库** (存稿是存稿, 通过与否另一件事)")
    ck("每天 3-5 条" in w and "分散到 2-3 个社区" in w and "30 分钟" in w,
       "1ae.d 纪律口径写死: 3-5 条/天 + 分散 2-3 个社区 + 同社区隔 30 分钟")
    # 2026-10-20: warmup.py 已删 -> w 是空串，直接 index 会 ValueError
    _a, _b = w.find("RULES: list[str] = ["), w.find("KARMA_PER_DAY_LO")
    _rules = w[_a:_b] if _a >= 0 and _b > _a else ""
    ck("同一天不要在同一个 sub 连发" not in _rules,
       "1ae.e 删掉与 3-5 条打架的旧口径 (隔离跑里 agent 就是被它绕住的)")
    ck('"pick":' in w and "tier_note" in w and "subs[0]" in w,
       "1ae.f 并列移除率有 tie-break (pick + 排序规则), 两套 tier 词表有说明")
    ck("不用全写" in ms, "1ae.g next.why 不再诱导把 20 条全写满")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    for _k in ("draft_check", "body", "pick", "tier_note", "vibe_account_ramp"):
        ck(_k in zh and _k in en, "1ae.h skill 两份文档都写了 " + _k)


def t_warmup_fresh_threads():
    """1af. 养号帖必须**新鲜** (2026-09-23 owner 贴回界面: 一屏全是「147 小时前 / ▲1 / 💬0」)。

    根因: 养号社区不在任何订阅里 → 主程序从不刷新它们的语料, 界面一直放 09-13 那次调研快照。
    实测坑: providers.get_providers() 走**绝对包名** pipeline.providers.*, 业务机上那份较旧的副本
    **没有 created_utc**, 而 upsert 对缺失时间戳的兜底是"现在" → 3 天前的帖被盖成"刚刚"(假新鲜)。
    """
    print("== 1af. 养号帖要新鲜 (TTL 刷新 + 有草稿在前) ==")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("def refresh_sub(" in w and "WARMUP_FRESH_TTL_MIN" in w and "def threads(" in w,
       "1af.a warmup.refresh_sub + threads (打开社区时按 TTL 刷新)")
    ck("from vibedollar_v2.pipeline.providers.arctic_shift_provider import ArcticShiftProvider" in w,
       "1af.b 显式用 v2 树 provider (绝对包名那份没有 created_utc → upsert 会盖成假新鲜)")
    ck('if int(x.get("created_utc") or 0) > 0' in w and "dropped_no_ts" in w,
       "1af.c 没有时间戳的帖一律丢弃 (宁可少, 不可假)")
    ck('not x["draft"]' in w and "WARMUP_FRESH_MAX_AGE_H" in w,
       "1af.d 排序 = 有草稿的在前 + 新鲜度门槛 (老帖在新鲜帖够多时不显示)")
    # 实测踩到: 刷新进 100 条新帖后, 6 天前的**草稿帖**落在"最近 3×limit 行"之外 → 草稿凭空消失。
    ck("SELECT post_id FROM warmup_draft WHERE api_key=? AND lower(sub)=lower(?)" in w
       and 'x["draft"] or x["age_h"] <= WARMUP_FRESH_MAX_AGE_H' in w,
       "1af.i 草稿帖无条件进候选、且不被新鲜度筛掉 (用户手上那版挂在这条帖上)")
    ck('out["age_min_after"] = round(age0, 1)' in w,
       "1af.j TTL 跳过时也回快照年龄 (否则界面表头空白)")
    ck("refresh: bool = True" in ms and "force: bool = False" in ms and "_wu.threads(" in ms,
       "1af.e 工具带 refresh/force 并委托给 warmup.threads")
    js = src("site/js/app.js")
    ck("function loadWarmupThreads(sub, force)" in js and "force: !!force" in js,
       "1af.f 界面把 force 传下去 (点「刷新」= 强制重拉最新帖)")
    tx = src("site/js/app-texts.js")
    ck("wu.freshNew" in js and "'wu.freshNew'" in tx and "'wu.freshAge'" in tx and "'wu.freshErr'" in tx,
       "1af.g 表头显示这份列表有多新 (刚拉到 N 条 / 快照 M 分钟前 / 刷新失败)")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("最新帖" in zh and "re-pulled to the latest threads" in en,
       "1af.h skill 两份说明列表会先刷新到最新帖")


def t_warmup_effect_monitor():
    """1ag. 养号评论**也要监控效果** (owner: "养号的帖子发出去会监控效果吗? 和触达那样")。

    养号唯一的产出 = 评论活着 + 拿到赞(≈karma)。原来只在记账那一刻查一次存活, 之后**再也不看** ——
    等于记账本。现在与触达 recheck_due 同构: 6 小时一轮、按 comment_id 批量直查、写回
    存活/赞数/有人回; 并把效果汇总摆到工具与界面上。
    """
    print("== 1ag. 养号效果监控 (存活/赞数/有人回) ==")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ms = src("vibedollar_v2/mcp_server.py")
    ss = src("vibedollar_v2/pipeline/sub_safety.py")
    ck("def recheck_logged(" in w and "WARMUP_RECHECK_MIN_H = 6" in w and "classify_state" in w,
       "1ag.a recheck_logged: 6 小时一轮 + 按 comment_id 批量查存活")
    ck("def effect_stats(" in w and "alive_rate" in w and "score_sum" in w and "by_sub" in w,
       "1ag.b effect_stats: 存活率 + 累计赞数(≈karma) + 分社区 + 最好的几条")
    # 2026-09-23 监控实测: 服务端↔档案间歇 ReadTimeout, 一次抖动就把 alive 写成 unknown →
    #   请求失败必须与「查不到」分开, 且关键路径要有重试。
    ck("if ids and not states:" in w and "fetch_ok" in w,
       "1ag.k 复查: 批量查询一行都没回来 = 请求失败 → **不写状态** (保留上次结论)")
    ck("def fetch_ids(ids: list[str], retries: int = 1" in src("vibedollar_v2/pipeline/outreach_monitor.py")
       and "fetch_ids(ids, retries=3" in w,
       "1ag.l fetch_ids 支持重试, 复查用 3 次 (抗档案抖动)")
    ck("replies_n" in w and "score=COALESCE(?, score)" in w and "checks_n" in w,
       "1ag.c 写回存活/赞数/有人回 (COALESCE 不把查不到的覆盖成空)")
    for _c, _t in (("score", "INTEGER"), ("replies_n", "INTEGER"), ("checks_n", "INTEGER")):
        ck('("warmup_log", "%s", "%s")' % (_c, _t) in ss, "1ag.d warmup_log 加列 " + _c)
    ck("_wum.recheck_logged()" in src("vibedollar_v2/v3_scheduler.py")
       and "wu_checked=" in src("vibedollar_v2/v3_scheduler.py"),
       "1ag.e 6h 巡检腿挂上养号复查 (run_log 的 monitor 事件可核对)")
    ck("recheck: bool = False" in ms and 'd["effect"]' in ms and "rechecked" in ms,
       "1ag.f vibe_warmup_subs 回效果 + recheck=true 立刻复查")
    ck('out["effect"] = _wu.effect_stats(key)' in ms and "monitor_note" in ms,
       "1ag.g vibe_warmup_log 回执带效果, 并说清「没 comment_id 就查不了证」")
    js = src("site/js/app.js")
    ck("function wuLoggedLabel(" in js and "wu.stateRemoved" in js and "logged_score" in js,
       "1ag.h 卡片显示这条现在怎么样 (存活/被删 + 赞数)")
    ck("wu-recheck" in js and "'wu.effect'" in src("site/js/app-texts.js")
       and "'wu.rechecked'" in src("site/js/app-texts.js"),
       "1ag.i 表头常驻效果摘要 + 「复查效果」按钮")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("effect" in zh and "存活率" in zh and "effect" in en and "alive rate" in en,
       "1ag.j skill 两份说明养号效果字段与复查节奏")


def t_warmup_post_link_flow():
    """1ah. 「我已发」必须收**评论链接**并能看到监控 (owner 实测: 粘了链接什么也没发生)。

    owner 2026-09-23 原话: "我点击了我已发, 然后粘贴了评论链接, 但帖子还在养号里, 并且也不知道
    在哪监控, 总之养号的用户交互和之前触达一样, 又是一团糟"。实测那一行: `comment_id=''`,
    `draft='https://www.reddit.com/.../comment/pbj87ut/...'` —— 链接进了 draft 字段, 所以既没进
    监控、卡片上也没有任何状态。
    """
    print("== 1ah. 养号「我已发」收链接 + 已发/监控页 ==")
    w = src("vibedollar_v2/pipeline/warmup.py")
    ms = src("vibedollar_v2/mcp_server.py")
    js = src("site/js/app.js")
    ck("permalink: str = \"\"" in w and "parse_comment_permalink" in w,
       "1ah.a log_activity 收 permalink/链接 → 解析出 comment_id + post_id")
    ck("drafts_map(api_key, sub, [post_id])" in w and "draft 没给就从已存草稿补" in w
       and '"draft_saved": bool(str(draft or "").strip())' in w,
       "1ah.b 只粘链接也能记账: draft 从已存草稿补, 并在回执里说清补到没有")
    ck("def list_logged(" in w and "FROM warmup_log l LEFT JOIN post_store p" in w and "permalink" in w,
       "1ah.c list_logged = 已发清单(监控名单): 状态/赞数/有人回 + 帖标题/链接")
    ck('def vibe_warmup_logged(' in ms and "permalink: str = \"\"" in ms,
       "1ah.d 新工具 vibe_warmup_logged + vibe_warmup_log 收 permalink")
    ck("function wuSentCardHtml(" in js and "'wu.stageSent'" in js and "wu-stage" in js,
       "1ah.e 界面: 「还能发的 / 已发（监控中）/ 全部」三态 + 已发卡片")
    ck("WU_STATE.threads.filter(function (d)" in js and "!d.logged" in js,
       "1ah.f 已发的**离开待发列表** (owner: 点了已发还留在养号里)")
    ck("T('wu.linkPh')" in js and "wu.noLinkConfirm" in js and "wu.monitored" in js,
       "1ah.g 「我已发」改收评论链接, 并明确回「已进监控/查不了证」")
    tx = src("site/js/app-texts.js")
    for _k in ("wu.stageSent", "wu.linkPh", "wu.sentEmpty", "wu.unmonitored", "wu.openComment"):
        ck("'" + _k + "'" in tx, "1ah.h 文案键 " + _k)
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("vibe_warmup_logged" in zh and "vibe_warmup_logged" in en,
       "1ah.i skill 两份都写了 vibe_warmup_logged (已发清单)")


def t_top_commenters():
    """1ai. 社区头部评论者 (owner: "有一些用户有'前 1% 最受欢迎的评论者'的标签, 这些用户能找到吗?")。

    **否定结论也要钉住**: 徽章本身不在档案字段里 (实测 3 个 sub × 100 条原始行, 全文扫
    achievement/percent/badge 零命中) —— 所以答案必须是"徽章拿不到 + 行为等价物可算",
    而不是悄悄假装能查。
    """
    print("== 1ai. 社区头部评论者 (前 1% 的行为等价物) ==")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("def top_commenters(" in a and "_BOT_AUTHOR_RE" in a and "TOP_COMMENTER_MIN_N" in a,
       "1ai.a top_commenters: 按真实赞数算社区头部评论者 (条数门槛 + 机器人过滤)")
    ck("GROUP BY author HAVING COUNT(*) >= ? AND AVG(COALESCE(score,0)) >= ?" in a
       and 'order_by = "av DESC, s DESC" if _by_avg else "s DESC, av DESC"' in a,
       "1ai.b 口径写死: 条数/均赞门槛(防一条爆款与刷量号) + total/avg 两种排序")
    ck('"why_not_badge"' in a and "achievement" in a and "不提供 DM 名单" in a,
       "1ai.c 回执里明说「徽章拿不到 + 为什么」并划边界 (不提供 DM 名单/不代发)")
    ck("def _community_commenters_impl(" in ms and "_community_commenters_impl(sub" in ms,
       "1ai.d 头部评论者在役 (vibe_community kind=commenters)")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("vibe_community" in zh and "vibe_community" in en,
       "1ai.e skill 两份都列了 vibe_community")
    ck("前 1%" in zh and "achievement" in en,
       "1ai.f skill 里正面回答「能找到吗」: 徽章拿不到, 行为等价物可算")


def t_deploy_waits_for_port():
    """1aj. 部署自证必须证明"**真在服务**", 不是"进程在"也不是"端口在听"。

    两次事故叠加成这条规矩:
      · 2026-09-23: `is-active` = active 但 MCP **502 约 7 分钟** (端口都没 bind 上)。
      · 2026-10-15: 改成查端口后**又假绿了一次** —— 老进程卡在 uvicorn
        `Waiting for connections to close`, **一直占着 127.0.0.1:8769 直到 90s 超时被 SIGKILL**,
        于是 `ss` 立刻命中、"✅ 部署完成"照打, 而 cloudflared 同期 10 条 connection refused
        (含公网真实请求), **一次约 95 秒的线上中断被盖住**。
    所以现在必须**三证齐全**: ① 端口在听 ② MainPID 换了(证明是新实例) ③ MCP `initialize`
    真握手 200 且响应含 serverInfo。
    """
    print("== 1aj. 部署自证: 真在服务 (端口在听 ≠ 服务可用) ==")
    dp = src("scripts/deploy_python.py")
    ck("def _svc_ports(" in dp and "--port" in dp and "ExecStart" in dp,
       "1aj.a 从 unit 的 ExecStart 取 --port")
    ck("def _probe_cmd(" in dp and "%{http_code}" in dp and "serverInfo" in dp
       and "grep -q serverInfo" in dp,
       "1aj.b ★真握手: MCP initialize 必须 200 **且** 响应含 serverInfo")
    ck("def _svc_pids(" in dp and "MainPID" in dp and "新实例" in dp
       and "MainPID 未变" in dp,
       "1aj.c ★新实例证明: MainPID 必须变 —— 否则可能还在跑旧实例 (这次假绿的直接成因)")
    ck("conn: connection refused" not in dp and "PROBE_READY" in dp and "PROBE_TIMEOUT" in dp,
       "1aj.d 探针对**端口占着但已不可用**也判不就绪 (轮询到真 200 为止)")
    ck('if not ok:' in dp and "return 1" in dp and "未真就绪" in dp,
       "1aj.e 不就绪 = 部署失败 return 1 (不许让「部署完成」盖住一次线上中断)")
    # 2026-10-15 追加: 计时必须**远端**做。实测同一台机真停 3 秒, 本机口算 41 秒
    #   (把 SSH 往返算进去) —— 每次部署都误报的 🟡 等于没有告警。
    ck("p0=$(date +%s%3N)" in dp and "PROBE_MS=" in dp
       and "r0=$(date +%s%3N)" in dp and "RESTART_MS=" in dp,
       "1aj.f ★停机计时在远端且**毫秒** (本机计时含 SSH 往返 → 每次都误报; 秒级取整又会把真 2 秒报成 0)")
    ck("停机时长" in dp and "downtime_ms > 30000" in dp and "对外 ≈0" in dp,
       "1aj.g 报出停机时长; 走保活实例时显式说明「对外 ≈0」; > 30s 给 🟡 (不静默)")
    # 2026-10-15 追加: 探针自己**绝不能**用非零退出 —— run_remote 对非零 rc 会重试 3 次,
    #   实测把一次"60s 超时"放大成 **229 秒**白等。
    _probe_body = dp.split("def _probe_cmd(", 1)[-1].split("\ndef ", 1)[0]
    ck("exit 0" in _probe_body and "exit 3" not in _probe_body,
       "1aj.h ★探针无论成败都 exit 0 (用 stdout 标记), 否则被 run_remote 重试放大 3 倍",
       _probe_body[-160:])
    # 2026-10-15 追加: payload **必须** json.dumps —— 手写拼接漏过一个引号
    #   (`"capabilities":{},clientInfo`), 远端 JSON 非法 → curl 恒返 **400**,
    #   把"服务其实 8 秒就绪"误报成"未就绪"。
    ck("_MCP_PAYLOAD = json.dumps(" in dp and "import json" in dp,
       "1aj.j ★MCP payload 用 json.dumps 生成 (手写拼接漏引号 → 恒 400)")
    try:
        _dp = _load_deploy_python()
        import json as _json
        _p = _json.loads(_dp._MCP_PAYLOAD)
        ck(_p["method"] == "initialize"
           and _p["params"]["clientInfo"]["name"] == "deploy-probe"
           and _p["params"]["protocolVersion"],
           "1aj.k ★payload 是**合法 JSON** 且字段齐全 (真解析一遍, 不只是看字符串)")
    except Exception as _e:  # noqa: BLE001
        ck(False, "1aj.k ★payload 是合法 JSON 且字段齐全", str(_e))
    # 2026-10-15 追加: --check-only 必须**分批**。原来拼成一条 ssh 命令, 本机 (Windows)
    #   实测 ~8KB 处截断: 30 个文件 (7,684 字符) OK, 40 个 (10,152 字符) 直接
    #   `unexpected EOF while looking for matching '"'` —— 全量比对根本跑不了。
    ck("BATCH = 20" in dp and "for i in range(0, len(files), BATCH)" in dp,
       "1aj.l ★--check-only 分批 (单条 ssh 命令 ~8KB 会被截断)")
    # ── 2026-10-15 方案 C: 不停机部署 (SO_REUSEPORT 保活实例) ──
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("--reuse-port" in mcp and "SO_REUSEPORT" in mcp and "run(sockets=[_s])" in mcp,
       "1aj.n ★mcp_server: --reuse-port 用 SO_REUSEPORT 绑端口 + Server.run(sockets=[…]) "
       "(⚠️ 不能用 uvicorn --fd —— 它写死 AF_UNIX, 只支持 unix socket)")
    ck("hasattr(_sock, \"SO_REUSEPORT\")" in mcp,
       "1aj.n2 Windows 无 SO_REUSEPORT → 明确回退普通绑定 (不裸抛 AttributeError)")
    unit = src("deploy/mcp-server.service")
    ck("--reuse-port" in unit and "TimeoutStopSec=15" in unit,
       "1aj.o ★unit: ExecStart 带 --reuse-port 且 TimeoutStopSec=15")
    ck("def _start_keepserve(" in dp and "_exec_start_argv(" in dp
       and "argv\\[\\]" in dp,
       "1aj.p ★保活实例的 argv **读 unit 的 ExecStart** (不另抄一份 —— 抄必漂移)")
    ck("def _port_owner_pids(" in dp and "不在端口 %s 的属主里" in dp,
       "1aj.q ★★新 MainPID 必须∈端口属主 —— 保活实例在跑时**只打握手会假绿** "
       "(新实例 bind 失败也 200, 是保活实例答的)")
    ck("保活实例没起来" in dp and "reset-failed" in dp and "_stop_keepserve" in dp,
       "1aj.r 保活实例起不来 → 清理 + **自动回退普通重启** (绝不比改动前差)")
    ck('date +%s%3N' in dp and "PROBE_MS=" in dp and "RESTART_MS=" in dp,
       "1aj.s ★计时用毫秒 (秒级取整把真 2 秒报成 0 秒, 实测踩过)")
    doc08 = src("docs/core/08-incidents-conventions.md")
    ck("3.43" in doc08 and "SO_REUSEPORT" in doc08 and "保活实例" in doc08
       and "connection refused" in doc08,
       "1aj.t ★纪律写进 docs/core/08 §3.43 (三证齐全 / 零中断 / 远端毫秒计时 / 分批)")
    doc = src("docs/core/08-incidents-conventions.md")
    ck("is-active" in doc and "端口在听" in doc, "1aj.m 事故与纪律写进 docs/core/08 (§3.27)")


def _load_deploy_python():
    """把 scripts/deploy_python.py 当模块加载 (供 1aj.k 真解析 payload)。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_dep_probe_test", str(ROOT / "scripts" / "deploy_python.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def t_style_corpus():
    """1ak. 「集中学几个最好的 + 案例富集」(owner 2026-09-23)。

    owner 原话: "方法不是给每个人找一个代表案例, 而是要**集中学习几个特别好的, 案例富集, 进行
    模仿学习**"; 随后澄清 "我说的集中几个特别好的还是**用户** —— 即我们自己算出来的头部评论者"。
    所以: ① 选**人** (几个) ② 每人**多条**案例 ③ 进任务书当 few-shot。
    """
    print("== 1ak. 头部写手的范例富集 (集中几个人 + 每人多条) ==")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("def style_corpus(" in a and "STYLE_PICK_N" in a and "STYLE_EXAMPLES_PER_AUTHOR" in a,
       "1ak.a style_corpus: 选几个头部写手 + 每人多条案例")
    ck("HAVING COUNT(*) >= ? AND AVG(COALESCE(score,0)) >= ?" in a
       and '_by_avg = str(sort or "total").lower() == "avg"' in a
       and "ORDER BY med DESC, trim DESC, n DESC" in a,
       "1ak.b 排名视图仍看均赞; **范例集的选人看中位赞** (两者都在, 用途不同)")
    ck("_substantive(body)" in a and "按\"人\"轮转" in a,
       "1ak.c 只收够长够多词的案例, 且按人轮转 (不让第一个人的案例塞满)")
    ck("def _robust_authors(" in a and "percentile_cont(0.5)" in a and "STYLE_ONE_HIT_SHARE" in a
       and "STYLE_MIN_SCORED" in a and "excluded_sample" in a,
       "1ak.d 每 sub 各自选人: 看**中位赞**(平均值口径) + 剔偶发爆款(单条占总赞>=50% / 有赞评论<3 条)")
    ck("_pick(3," not in a and "def same_domain_subs(" in a and "STYLE_PICK_MIN_PICKS" in a
       and "fallback_subs" in a and "product_sub_list" in a,
       "1ak.j **不降标准**: 目标社区不够就换同类 sub (同一订阅清单里的其它社区) 兜底")
    ck("def _style_patterns(" in a and "with_number_pct" in a and "top_openers" in a,
       "1ak.e 确定性风格统计 (长度/句数/含数字/第一人称/结尾问句/高频开头词)")
    ck("def style_brief(" in a and "style_brief(out, style)" in a and "style=_style" in a,
       "1ak.f style_brief 进 draft_prompt (触达任务书)")
    # 2026-09-23 实测: 按作者顺序 append 时, 前两位达人就把 14 条配额吃光 → 最后一位在任务书里
    #   **根本不出现** (lead 4301 的第 4 位被截掉)。改成轮转, 保证每位被选中的达人都进任务书。
    ck("while len(ex) < cap_n" in a and "idx < len(rows)" in a,
       "1ak.k 范例进任务书是**轮转取满** (每位达人都出现, 不让前两个人吃光配额)")
    ck("def same_kind_subs(" in src("vibedollar_v2/pipeline/warmup.py")
       and "def is_warmup_sub(" in src("vibedollar_v2/pipeline/warmup.py"),
       "1ak.l 养号域的同类 sub = 同类目养号社区 (不与订阅清单混)")
    ck("_wu2.same_kind_subs(_sub) if _wu2.is_warmup_sub(_sub)" in src("vibedollar_v2/mcp_server.py"),
       "1ak.m 工具按**域**取同类 sub (养号→养号清单; 其它→订阅清单)")
    # 2026-09-23 实测: 兜底名单按 seed 顺序取前 4 个 → 全是 0 评论的社区 → "试了没人"就放弃,
    #   而真正有 1200+ 条评论的 Eyebleach/Catmemes 排在后面根本没被看。必须按**语料量**重排。
    ck("def _corpus_size_order(" in src("vibedollar_v2/pipeline/warmup.py")
       and "_corpus_size_order(out, limit)" in a,
       "1ak.o 兜底候选按**评论语料量**重排 (语料多的才可能选出达人)")
    import pathlib as _pl
    ck((_pl.Path(__file__).resolve().parents[1] / "scripts" / "backfill_warmup_comments.py").exists(),
       "1ak.n 养号社区补评论语料的脚本存在 (否则那段范例永远是空的)")
    ck("style_corpus(sub, picks=3, total=10" in src("vibedollar_v2/pipeline/warmup.py"),
       "1ak.g 养号任务书也带范例富集")
    ck('d["style_corpus"] = _oa.style_corpus(' in src("vibedollar_v2/mcp_server.py"),
       "1ak.h vibe_top_commenters 回执带 style_corpus (学的视图)")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("案例富集" in zh and "style" in zh.lower() and "imitation" in en.lower(),
       "1ak.i skill 两份说明「集中几个人 + 案例富集」的方法")


def t_commenter_profile():
    """1al. 作者画像: "这 4 人在哪些 sub 活跃" (owner 追问) —— 两个面 + 常驻/路过判定。

    实测暴露的关键差别: 我们库里只看得见**我们采集过的**社区; 档案才是**真实活跃面**
    (r/Accounting 的 Helpful_Dev 主战场其实是 r/Warhammer/3D 打印, 在 Accounting 只占 11%)。
    """
    print("== 1al. 作者画像 (在哪些 sub 活跃 + 常驻/路过) ==")
    a = src("vibedollar_v2/pipeline/outreach_advice.py")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("def commenter_profile(" in a and "COMMENTER_RESIDENT_SHARE" in a
       and "comments/search?author=" in a,
       "1al.a commenter_profile: 我们库 + 档案两面 (1 个请求/人)")
    ck('"resident"' in a and '"passer_by"' in a and "focus_sub_share_pct" in a,
       "1al.b 常驻(>=30%)/兼有/路过 的确定性判定 (目标 sub 占最近活跃比例)")
    ck("arch_ok" in a and "不要把它当成" in a and "for _try in range(2)" in a,
       "1al.g 档案失败 != 没活动: 重试一次 + arch.ok 显式区分 (实测第一次 0 条、重试 100 条)")
    ck("subs_in_our_corpus" in a and a.count("subs_in_our_corpus") >= 2,
       "1al.c top_commenters 与 style_corpus 的 picks 都带跨 sub 分布 (零请求, 视野窄但诚实)")
    ck("def _community_profile_impl(" in ms and "_community_profile_impl(author" in ms,
       "1al.d 人物画像在役 (vibe_community kind=profile)")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("vibe_community" in zh and "vibe_community" in en,
       "1al.e skill 两份都列了 vibe_community")
    ck("常驻" in zh and "resident" in en, "1al.f skill 说明「学语气要挑常驻写手」")


def t_patrol_never_silent():
    """1an. 巡检"一天没收到" -> 监控自己静默挂了 (2026-09-23)。

    根因: ops_check.py 涨到 128-152s > inspect.py 写死的 90s 超时 -> TimeoutExpired 直接抛出 ->
    报告和邮件一起消失 (26h 静默)。修: ssh_safe 不抛 + 超时 240s + 失败也出报告发邮件 + 外层
    runner/cron 超时同步放宽; 并按 owner "做成巡检" 新增采集/养号巡检项。
    """
    print("== 1an. 巡检不许静默挂 (ssh_safe + 采集/养号巡检项) ==")
    ins = src("scripts/ops/inspect.py")
    ck("def ssh_safe(" in ins and "OPS_CHECK_TIMEOUT = 240" in ins,
       "1an.a ssh_safe + ops_check 超时 240s (实测已 128-152s, 原来 90s 直接崩)")
    ck("except subprocess.TimeoutExpired" in ins and "return -9" in ins,
       "1an.b 超时不再抛异常 (返回 rc=-9 -> 走「失败也出报告」分支)")
    ck("ssh_safe(\"python3 /opt/vibedollar/ops/monitor_check.py\"" in ins
       and "## 采集 / 养号巡检" in ins and "[采集/养号]" in ins,
       "1an.c inspect.py 调 monitor_check 并渲染成独立一节 + issues")
    mc = src("scripts/ops/monitor_check.py")
    for _k, _t in (("archive", "档案探针"), ("collect", "采集量"), ("warmup_effect", "养号台账"),
                   ("talent", "达人覆盖"), ("corpus", "养号语料")):
        ck(_k in mc, "1an.d monitor_check 覆盖 " + _t)
    ck("retries=2" in mc and "> 10" in mc, "1an.e 档案探针带重试 + 偏慢(>10s)也报 🟡")
    rn = src("scripts/ops/agent/runner.mjs")
    ck("timeout 420" in rn and "440000" in rn, "1an.f 外层 runner 超时同步放宽到 420s")


def t_retired_sections():
    """1ao. 退役区块 (/cases/ /tools/ /channels/) 的处置 + 巡检假红分级 (2026-09-23)。"""
    print("== 1ao. 退役区块: 删文件 + 410 + 归档 + 部署 prune ==")
    wf = src(".github/workflows/deploy.yml")
    ck("Prune retired sections on VPS" in wf and "for p in cases tools channels" in wf
       and "retired_" in wf,
       "1ao.a 部署链有 prune 步骤 (rsync 无 --delete 的代价: 仓库删了服务器还留着)")
    oc = src("scripts/ops/ops_check.py")
    ck("origin_code" in oc and "127.0.0.1{_path}" in oc,
       "1ao.b SEO 探针多探一次本机源站 (业务机探自己公网域名要走 CF 回环, 会间歇 000)")
    ins = src("scripts/ops/inspect.py")
    ck("观测点不一致" in ins and "三个观测点全部失败" in ins,
       "1ao.c 多观测点投票: 全失败才 🔴, 部分成功 → 🟡 (假红不再淹没真红)")
    gen = src("pipeline/geo_site_generator.py")
    ck("默认不再生成" in gen,
       "1ao.d 生成器写明三块默认不再生成 (sitemap 只有 10 条是设计值, 不是回归)")


def t_cleanup_and_pay_probe():
    """1ap. 清理删除量按**采集量**判级 + 付款端点探真实端点 (2026-09-23 owner 让查的两条)。"""
    print("== 1ap. 清理 churn 判据 + 付款端点探针 ==")
    sa = src("scripts/ops/store_alerts.py")
    ck("def cleanup_trend_alerts(days: list[dict], intake_24h" in sa
       and "正常 churn, 非帽错位" in sa and "_intake * 1.2" in sa,
       "1ap.a 删除量大 ≠ 缺陷: 与 24h 采集量比 (<=1.2x = 出窗轮转的正常 churn)")
    ck('cleanup_trend_alerts(m.get("cleanup_days") or [], m.get("intake_24h"))' in sa,
       "1ap.b judge() 把**合计**采集量传进去 (2026-10-15 修: 原来是 comment_new_24h —— "
       "只有评论, 而分子是 post+comment 合计 ⇒ 量纲错 3.3×)")
    ck('net_trend_alerts(m.get("net_days") or [])' in sa and "连续 %d 天净减" in sa,
       "1ap.f ★主判据 = 逐日净变化的**方向连续性** (owner 2026-10-15 定调: "
       "连续净减=问题 / 上下浮动=稳态)")
    oc = src("scripts/ops/ops_check.py")
    ck("net_days" in oc and "store_metrics_hist" in oc and "intake_24h" in oc,
       "1ap.g ops_check 供数: store_metrics 历史 → 逐日 Δ → net_days + intake_24h "
       "(取货量 = 删除 + Δ, 不用 fetched_at)")
    ck("api.creem.io" in oc and "creem_api" in oc and "mcp_host" in oc,
       "1ap.c 付款探针改成探**真实端点** (原来 'creem' 探的是我们自己的域名 → 语义错位)")
    ins = src("scripts/ops/inspect.py")
    ck("回环抖动" in ins and "mcp_host" in ins,
       "1ap.d 自家域名的 000 判 🟡 回环抖动, 真付款端点才 🔴")
    dp = src("scripts/deploy_python.py")
    ck('"scripts/ops/monitor_check.py": "ops/monitor_check.py"' in dp,
       "1ap.e monitor_check 有 dest 映射 (反向漂移不再当野文件)")


def t_seo_probe_honesty():
    """1aq. SEO 外部探针的诚实性 (owner: "SEO 外部探针详细解释")。

    探针链路: 业务机 curl 自己的公网域名 → Cloudflare 边缘 → **回源到它自己** (hairpin)。
    实测两种抖动: ① 状态码 000; ② **200 但 body 空** (sitemap/robots 连续 3 次 0 字节,
    而同刻源站 778B/341B 正常)。旧写法会把 (2) 算成"sitemap 空 / robots 缺引用" —— 全是假事实。
    """
    print("== 1aq. SEO 探针: 状态码 + 源站 + body 来源三样都要看 ==")
    oc = src("scripts/ops/ops_check.py")
    ck('seo[name]["body_src"] = src' in oc and "origin_code" in oc,
       "1aq.a 每个 URL 记 code / origin_code / body_src (外部空就退回源站并标注来源)")
    ck('alog = "/var/log/nginx/access.log"' in oc and "access.log" in oc,
       "1aq.b 访问日志段还在 (重写探针时误删 alog 导致整段 SEO NameError —— 已恢复)")
    ins = src("scripts/ops/inspect.py")
    ck("SEO 探针执行失败" in ins and "_ct_src" in ins and "内容取自" in ins,
       "1aq.c 内容判据只在真取到 body 时算数 (并标注取自哪个观测点); 探针自身失败要可见 (🟡)")
    ck('_any and any(c != "200" for c in cs.values())' in ins and "运维机=" in ins,
       "1aq.d 报告图标与告警同口径 (部分观测点失败 → 🟡, 并列出三处状态码)")


def t_seo_multi_vantage():
    """1ar. SEO 多观测点 + sitemap 条目数回归 + 报告里的一句话小结 (owner 同意三条建议)。"""
    print("== 1ar. SEO: 多观测点投票 / sitemap 回归 / 小结行 ==")
    ins = src("scripts/ops/inspect.py")
    ck("def seo_probe_ops(" in ins and "SEO_URLS" in ins and '"运维机"' in ins,
       "1ar.a 运维机侧也探同一批 URL (独立出口) —— 三观测点投票")
    ck("三个观测点全部失败" in ins and "观测点不一致" in ins,
       "1ar.b 全失败 = 🔴 真故障; 部分成功 = 🟡 抖动 (不再靠单一观测点定生死)")
    ck("def _seo_prev_urls(" in ins and "掉到 {_seo_cur_urls}" in ins
       and "SEO_STATE 状态文件方案已弃用" in ins,
       "1ar.c sitemap 条目数**回归**判定 (读上一份报告, 零状态文件 —— 写文件会静默失败)")
    ck("SEO 一句话" in ins, "1ar.d 采集/养号巡检段给出 SEO 一句话小结")


def t_scheduler_liveness_heartbeat():
    """1as. 调度存活心跳与工作量解耦 (owner: "调度主心跳停摆 19min 问题调查了吗")。

    调查结论: **假红**。v3-backend 一直活着 (systemd NRestarts=0, 主循环正常 sleep), 只是 pull 腿
    被上游拖慢 —— 实测 archive ReadTimeout 风暴让一轮 pull 花 **15-25 分钟** (run_log 的 pull 间隔
    15/20/22/25min), 而巡检只看 pull 一条心跳 → 连报 5 次"调度主心跳停摆 15/37/25/15/19min"。
    修法: 独立守护线程每 60s 写 tick (与"这一轮在干什么"无关), 判级分两级。
    """
    print("== 1as. 调度存活心跳 (tick) 与两级判级 ==")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("def _heartbeat_tick(" in sc and 'run_log.log("tick", True, "alive")' in sc
       and 'name="heartbeat"' in sc,
       "1as.a v3-backend 起独立守护线程每 60s 写 tick (存活与工作量解耦)")
    oc = src("scripts/ops/ops_check.py")
    ck('"tick": 300' in oc and '"tick", "pull", "pull_sub"' in oc,
       "1as.b ops_check 采集 tick 心跳 (预期间隔 60s / 容忍 5min)")
    ins = src("scripts/ops/inspect.py")
    ck("_tick_fresh" in ins and "调度存活心跳停摆" in ins and "取货腿慢" in ins,
       "1as.c 两级判级: tick 停 >5min → 🔴 宕机; tick 正常而 pull >15min → 🟡 上游慢")



def t_advice_latency_fix():
    """1at. 触达建议 25–44s → 亚秒: 两条缺失索引 + 语料 TTL 缓存 (owner: "每次拉取都很慢?")。

    实测 (2026-09-24, comment_store 11.24M 行 / 8.3GB): 一次 `advise()` = 25–44s, 连调两次一样慢。
    cProfile + EXPLAIN ANALYZE 定位到**两条全表扫描**, 与线索多寡无关:
      · `parent_id IN (…) AND body ILIKE …×15` (top_replies 追问统计/取样) 各 **12–13s** — parent_id 无索引;
      · `author IN (…) GROUP BY author, sub` (style_corpus 跨 sub 分布) **11.8s** — author 无索引。
    修法: ① 两条索引走**一次性迁移脚本** (CONCURRENTLY; 绝不进每请求的 init 路径 —— 2026-09-13 抢锁 4h 事故);
          ② style_corpus 确定性结果按入参加进程内 TTL 缓存, 回执如实标注 cached/age_sec/computed_at。
    """
    print("== 1at. 触达建议慢: 索引迁移 + 语料缓存 ==")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("STYLE_CACHE_TTL" in oa and "_STYLE_CACHE_LOCK" in oa and "def _style_cache_key(" in oa,
       "1at.a style_corpus 有进程内 TTL 缓存 (线程安全 + 入参为键)")
    ck("def _style_corpus_compute(" in oa and "def style_corpus(" in oa
       and "fresh: bool = False" in oa,
       "1at.b 计算本体与缓存包装分层; fresh=True 可绕过缓存取最新")
    ck('"cached": bool(_style.get("cached"))' in oa and '"age_sec"' in oa
       and "def style_cache_stats(" in oa and "def clear_style_cache(" in oa,
       "1at.c 复用**如实标注** (cached/age_sec/computed_at) + 缓存观测与清空入口")
    ck('val.get("error")' in oa and "只缓存**成功**结果" in oa,
       "1at.d 错误不进缓存 (只缓存成功结果, 瞬时故障不粘住)")
    mig = src("scripts/pg_add_comment_lookup_indexes.py")
    ck("idx_comment_author_sub" in mig and "idx_comment_parent_id" in mig
       and "CREATE INDEX CONCURRENTLY" in mig and "autocommit = True" in mig,
       "1at.e 一次性索引迁移脚本: 两条索引 + CONCURRENTLY (不阻塞采集写入) + autocommit")
    ck("2026-09-13" in mig and "INVALID" in mig and "pg_indexes" in mig,
       "1at.f 脚本写明为何不进热路径 (抢锁事故) + INVALID 残留可重跑 + 幂等")
    ps = src("vibedollar_v2/pipeline/post_store.py")
    ck("idx_comment_author_sub" not in ps and "idx_comment_parent_id" not in ps,
       "1at.g 大表索引**不在**每请求的 schema init 路径里 (11M 行构建几分钟 = 重演抢锁事故)")
    mc = src("scripts/ops/monitor_check.py")
    ck("advice_idx" in mc and "idx_comment_author_sub" in mc and "退化到 25–44s" in mc,
       "1at.h 巡检每小时核对两条建议索引 (掉一条 = 静默回归 25–44s, 并给出修复命令)")
    # §3.42 (2026-09-24 晚, 巡检 🔴 ops_check 超时): 水位/命中三条索引同样要盯 ——
    #   它们被删 = 巡检自己先炸 (MAX(fetched_at) 14–32s / matched_at 16.5s, 240s 预算吃光)。
    ck("idx_comment_fetched_at" in mig and "idx_post_fetched_at" in mig
       and "idx_comment_matched_at" in mig,
       "1at.j (§3.42) 索引迁移脚本含水位/命中三条 (comment.fetched_at / post.fetched_at / comment.matched_at)")
    ck("idx_comment_fetched_at" in mc and "idx_post_fetched_at" in mc
       and "idx_comment_matched_at" in mc and "水位聚合会退化到 14–32s" in mc,
       "1at.k 巡检把这三条也纳入核对 (缺失 → 🟡 + 给修复命令)")
    oc = src("scripts/ops/ops_check.py")
    ck("reltuples::bigint FROM pg_class" in oc and "post_store_est" in oc
       and "TABLESAMPLE SYSTEM (1)" in oc and "comment_created_zero_sampled" in oc,
       "1at.l 大表聚合: post_store 计数改 reltuples 估算 + created_utc 占比改 1% 抽样, **都带标注**")
    ck("COUNT(DISTINCT lower(sub)) FROM comment_store" in oc,
       "1at.m 但**不换口径**: sub 数保持精确 lower(sub) 统计 (估算给的是大小写敏感口径, 换口径比慢更糟)")
    ck("建议索引" in src("scripts/ops/inspect.py") and "reltuples 估算" in src("scripts/ops/inspect.py")
       and "1% 抽样" in src("scripts/ops/inspect.py"),
       "1at.i 报告里既有索引一行, 也**显式标出**估算/抽样口径 (估算冒充精确比不报更糟)")
    # §3.42 后续 (owner 认可 A): 精确值挪到**每日腿**, 巡检读缓存 + 标计算时刻; 过旧标 🟡 而不是
    #   拿估算冒充精确 —— 这样巡检不再为精确性付出 105s/小时的代价。
    _mx = src("vibedollar_v2/pipeline/metrics.py")
    _sch = src("vibedollar_v2/v3_scheduler.py")
    ck("def store_metrics_exact(" in _mx and "duration_s" in _mx,
       "1at.n 精确库存聚合成一个函数 (每天算一次, 带耗时)")
    ck('run_log.log("store_metrics"' in _sch and "store_metrics_exact()" in _sch,
       "1at.o 每日腿记一笔 store_metrics (失败不影响 daily)")
    ck("event='store_metrics'" in oc and "store_metrics_at" in oc and "store_metrics_stale" in oc,
       "1at.p 巡检读每日腿的缓存值 + 计算时刻 (精确值不再在现场算)")
    ck("_age is None or float(_age) > 26" in oc and "_age or 999" not in oc,
       "1at.q 过旧判定不踩 falsy-zero (age=0.0 曾被 or-999 判成过期, 当场误报 🟡)")
    ck("库存精确值" in src("scripts/ops/inspect.py") and "每日腿" in src("scripts/ops/inspect.py"),
       "1at.r 报告显式给出「库存精确值 (每日腿 … 计算)」一行")


def t_lead_intent():
    """1au. 触达草稿"驴唇不对马嘴": 线索意图分类 + 任务书「要什么」段 + intent_fit 自检 (2026-09-24)。

    owner 原文: "现在触达草稿有点驴唇不对马嘴, 例如…别人推广产品, 你问这个产品有什么问题"。
    实录: r/AppBusiness「Financial Freedom Planner」(作者在招测试者、贴了 Play 链接), 我们生成
    "What part of the planning flow felt unclear when you first tried it?" —— **把 maker 当 user**。
    根因: 任务书只有"能不能回"(verdict/规则/硬约束) + 12 句清一色求助型范例, 而 l3_check 的
    value_first 只要含问号就算"先帮到人"。修法 = ① 意图分类 ② 任务书「要什么」段 ③ 本意图范例
    ④ intent_fit 自检 (只对招测试/推广型生效 —— 同一句在求助型线索里是对的)。
    """
    print("== 1au. 线索意图 (招测试者 ≠ 用户) ==")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("LEAD_INTENT_SOLICIT" in oa and "def lead_intent(" in oa and "INTENT_PATTERNS" in oa
       and "LEAD_INTENT_BRIEF" in oa,
       "1au.a 线索意图分类: 词面命中 + 优先级 + 每个意图的 该写/别写 口径 (零模型)")
    ck("def intent_fit_check(" in oa and "_MAKER_AS_USER_RE" in oa
       and "when you (?:first )?(?:tried|used|installed|opened|downloaded)" in oa,
       "1au.b 「把 maker 当 user」句式判失配 (owner 报的那句会被 when you first tried 命中)")
    ck("def _add_intent_brief(" in oa and "该这么写" in oa and "别这么写" in oa
       and "_add_intent_brief(out, intent)" in oa,
       "1au.c 任务书有「这条线索要什么」段 (他是谁 / 该写 / 别写) 且真的接进 draft_prompt")
    ck("def intent_examples(" in oa and "INTENT_DRAFTS" in oa and "优先学这个形状" in oa,
       "1au.d 范例按意图给 (招测试型不再只拿求助型 12 句当唯一形状)")
    ck('"lead_intent": _intent' in oa and "intent=_intent" in oa
       and "intent_fit_check(own, _intent.get" in oa,
       "1au.e 回执带 lead_intent (判据可核对) + 交稿走 intent_fit 自检")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("lead_intent" in zh and "soliciting_feedback" in zh and "不是用户" in zh
       and "lead_intent" in en and "soliciting_feedback" in en and "not a user" in en,
       "1au.f skill 两份都写清「先看意图」+ maker ≠ user")


def t_l3_calibration():
    """1av. 拿线上 1017 条**已存草稿**做对比测试后的 L3 校准 (2026-09-24)。

    量出的三类误判 (改前 → 改后, 同一批样本):
      · no_pitch **子串**匹配误伤 18 条 ("y**our product**" 含 "our product" / "signup-to-paid" 含 "signup") → 2;
      · value_first 只认问句+13 个词, 把**陈述式经验**判成"没先帮到人" 85 条 → 9;
      · 有草稿把任务书分节标记 "# 帖下评论" 抄进来 (17 条) → 保存时确定性剥掉 + no_markup 兜底。
    这条守卫守住**校准不许回退**: 误报样本必须通过、真推销/纯表态必须仍然判不过。
    """
    print("== 1av. L3 校准 (对比测试) ==")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("_PITCH_RE" in oa and r"(?:our|my)\s+(?:product" in oa
       and "_VALUE_SPECIFIC_RE" in oa and "_ADVICE_VERB_RE" in oa
       and "_has_proper_noun" in oa,
       "1av.a no_pitch 改词边界+第一人称所有格; value_first 加具体性信号 (专名大小写敏感)")
    ck("def sanitize_draft(" in oa and "no_markup" in oa
       and '"draft_sanitized"' in oa and "_DRAFT_LABEL_RE" in oa,
       "1av.b 抄进任务书标记的草稿: 保存前剥掉 + 回执 draft_sanitized + no_markup 兜底")
    ck("INTENT_STRONG_SOLICIT" in oa and "强招测试" in oa,
       "1av.c 意图分强/弱两段: 强招测试一票定, 「我在做但我在问方法」归求助")
    ck("1017" in oa or "已存草稿" in oa,
       "1av.d 注释里留了样本量 (口径可追溯, 不是拍脑袋调阈值)")


def t_fresh_layer():
    """1aw. 新鲜层: 交付排序里"新鲜帖优先" + 新帖即时匹配腿 (2026-09-24 owner 批"同意")。

    背景 (实测): 交付的线索 p50 帖龄 **14.6 天** (≤10 分钟 0 条), 但数据源只要 0.3 分钟就到手 ——
    在订阅的 188 个 sub 里, 命中活跃关键词且"发帖 10 分钟内"到手的 = **13 条/小时** (≈312 条/天),
    而一个 pro 客户 ≈4 条/小时。真凶是**排序**: 轮转号按 id 升序 = sub 内 FIFO, 历史回填帖把新帖
    埋在后面; 加上订阅管线 ~22.5 分钟一轮 → 匹配也慢半拍。
    修法: ① lead_order 轮转号改"sub 内新鲜优先 + id 稳定序" (跨 sub 公平不变);
          ② v3_scheduler 新帖即时匹配腿 (每 60s, 有界 + 冷却); ③ 巡检盯"池内新鲜候选/交付帖龄"。
    """
    print("== 1aw. 新鲜层 (10 分钟窗口) ==")
    lo = src("vibedollar_v2/pipeline/lead_order.py")
    ck("FRESH_WINDOW_SEC" in lo and "def fresh_rank_sql(" in lo and "def rank_col_sql(" in lo
       and "COALESCE(post_utc, 0) >= %d" in lo,
       "1aw.a 轮转号支持 sub 内新鲜优先 (无 cutoff 时退化为旧 id 序 = 兼容)")
    # 2026-09-24 修正: 这条原来断言"RETURNING 追加 post_utc" —— 那正是后来引发线上领取失败 1 小时的
    #   写法 (vibe_leads 解包元数写死 14)。新鲜度**不需要**新列 (已编码在 rr 里), 现在的契约是:
    #   ① claim_sql 收 fresh_cutoff; ② RETURNING 只带 track_type (深度 2), 且列数必须等于解包元数
    #   (由 test_lead_order_fairness.py::t_returning_contract 守着)。
    _blk = (lo.split("RETURNING_COLUMNS = (")[1].split("\n)")[0]
            if "RETURNING_COLUMNS = (" in lo else "")
    ck("def fresh_cutoff(" in lo and "fresh_cutoff: int | None = None" in lo
       and "track_type" in _blk and "post_utc" not in _blk,
       "1aw.b claim_sql 收新鲜窗口参数; 新鲜度编码在 rr (不加列), RETURNING 只带 track_type")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("def run_fresh_post_subs(" in sc and "FRESH_POST_INTERVAL" in sc
       and "FRESH_TRIGGER_WINDOW_SEC" in sc and "FRESH_TRIGGER_MIN_GAP_SEC" in sc
       and "last_fresh_post" in sc,
       "1aw.c 新帖即时匹配腿: 每 60s / 只认 ≤30 分钟新帖 / 同订阅 3 分钟冷却 / 单次有界")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("fresh_cutoff=_lo.fresh_cutoff()" in mcp and "post_utc BIGINT DEFAULT 0" in mcp,
       "1aw.d 领取走新鲜窗口 + 老库补 post_utc 列 (先查 catalog 再 DDL)")
    pm = src("vibedollar_v2/pipeline/product_match.py")
    ck('int(p.get("created_utc") or 0)' in pm and "post_utc" in pm,
       "1aw.e 入池时写发帖时间 (帖级线索; 评论级暂缺 —— 见 §3.34 已知边界)")
    mc = src("scripts/ops/monitor_check.py")
    ck('out["fresh"]' in mc and "pool_fresh" in mc and "delivered_1h" in mc,
       "1aw.f 巡检盯池内新鲜候选 + 实际交付帖龄 (两个数都要看得见)")
    # 2026-09-24 二次修正 (实测第一版是假红): "有新鲜候选 + 交付都老" 会误报 —— 实测 12 次交付全在
    #   06:00–09:30, 而池里那些新鲜候选 13:41 之后才入池, 交付时刻该 sub 一条 ≤10 分钟的新帖都没有。
    #   判别式必须是"**交付发生时**同 sub 有没有已入池且 ≤10 分钟的未领行"; 有新鲜候选但没人来领 = 客户节奏。
    ck("missed_fresh" in mc and "lp.created_at < d.ts" in mc
       and "EXTRACT(EPOCH FROM d.ts::timestamptz) - 600" in mc,
       "1aw.h 巡检的判别式: 交付那一刻同 sub 是否真有 ≤10 分钟的新帖可领 (而不是看总账)")
    ck("_ms > 0" in mc and "客户节奏" in mc,
       "1aw.i 只在真有「有货却没领」时报警; 池里堆着没人领只作数据展示 (诚实报警, 不喊狼来了)")
    _ins = src("scripts/ops/inspect.py")
    ck("missed_fresh" in _ins and "未领" in _ins,
       "1aw.j 报告里同时给出三个数 (未领新鲜候选 / 交付帖龄 / 交付时曾有新帖的次数)")
    ck("新鲜层" in src("scripts/ops/inspect.py"),
       "1aw.g 报告「采集 / 养号巡检」段能看到新鲜层一行")


def t_warmup_as_subscription():
    """1ax. **养号 = 一条订阅** (2026-09-24 owner: "把养号真正的和订阅功能归一化, 将养号作为一个订阅")。

    为什么: 养号缺的不是"独立入口", 是**订阅这层状态机** —— 没有开关(关不掉)、没有清单、没有配额账本、
    进不了侧栏(左侧栏只渲染 product_subs)。归一化后与触达订阅共用外壳: product_subs(track_type='warmup')
    + product_sub_list(养号社区清单) + status(开/暂停/关) + usage_log.leads_used(**同一本配额账**)。
    owner 四条口径: 所有付费档(免费也能开) / **占用 leads 配额** / 5 条/天不变 / **默认开**。
    """
    print("== 1ax. 养号 = 一条订阅 (归一化深度 1) ==")
    ws = src("vibedollar_v2/pipeline/warmup_sub.py")
    ck('TRACK_TYPE = "warmup"' in ws and "def ensure(" in ws and "def materialize(" in ws
       and "def active(" in ws and "def charge(" in ws and "DAILY_CAP = 5" in ws,
       "1ax.a 养号订阅模块: 默认开(ensure) + 清单物化 + 状态判定 + 配额记账 + 5 条/天上限")
    ck("product_sub_list" in ws and "WARMUP_SEED" in ws and "usage_log" in ws
       and "leads_used" in ws,
       "1ax.b 清单落 product_sub_list (与需求池同表不同订阅) + 配额落 usage_log.leads_used (同一本账)")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("warmup_sub as _ws" in mcp and "_ws.ensure(key, conn)" in mcp
       and '"track_type": str(track_type or "")' in mcp,
       "1ax.c vibe_list_subs 保证「默认开」+ 下发 track_type (侧栏/工作台据此渲染)")
    ck('_ws.charge(key, 1)' in mcp and "QUOTA_UNIT" in mcp and '_sub.get("active")' in mcp,
       "1ax.d 记账即计配额 + 暂停/取消后不再发帖单 (以前没有的开关)")
    wp = src("vibedollar_v2/pipeline/warmup.py")
    ck("track_type='warmup' AND status IN ('paused','cancelled')" in wp,
       "1ax.e 复查腿尊重订阅状态 (关了就不复查, 不白烧档案请求)")
    js = src("site/js/app.js")
    ck("wbTabsFor" in js and "track_type === 'warmup'" in js and "applyWbTabVisibility" in js
       and "'warmup'" in js,
       "1ax.f 工作台按 track_type 只显示养号面板 (养号订阅没有线索/词表/供需)")
    ck("WB_TABS_PRODUCT" in js and "t !== 'warmup'" in js,
       "1ax.h **产品订阅里不再有「养号」tab** (owner 实测残留: 归一化后入口只能有一个 —— 左侧栏那条订阅)")
    ck("wu.subProduct" in js and "wu.sideMeta" in js,
       "1ax.i 侧栏养号条目按界面语言显示名字 + 「今日 x/5」")
    tx = src("site/js/app-texts.js")
    ck("wu.sideMeta" in tx and "wu.quotaNote" in tx,
       "1ax.g 侧栏显示「今日 x/5」+ 界面写清配额口径 (zh/en 两份都齐)")


def t_warmup_in_pool():
    """1ay. 养号归一化**深度 2**: 养号帖进 lead_pool, 与需求共用领取/轮转/新鲜层 (2026-09-24 owner 批)。

    设计: 养号**不看关键词** —— 社区清单 (product_sub_list) → 有流量的新帖 → lead_pool(track_type='warmup');
    领取仍走 vibe_leads(subscription_id=<养号订阅>), 但回执分流 (不带 verdict/评分, 指到 vibe_warmup_prompt);
    **领取不计费** (计费留在 vibe_warmup_log: 1 条发出的评论 = 1 leads_used, 见 §3.35)。
    """
    print("== 1ay. 养号帖进池 (深度 2) ==")
    wm = src("vibedollar_v2/pipeline/warmup_match.py")
    ck("WARMUP_MATCH_DAYS" in wm and "WARMUP_MATCH_MAX" in wm and "def run(" in wm
       and "track_type" in wm and "'warmup'" in wm,
       "1ay.a 养号帖匹配: 社区清单 + 最近 N 天 + 有流量 + 上限, 入池带 track_type='warmup'")
    ck("warmup_draft" in wm and "warmup_log" in wm and "INSERT OR IGNORE INTO lead_pool" in wm,
       "1ay.b 已存草稿/已记账的帖不再入池 + 唯一键去重 (不会反复灌)")
    pm = src("vibedollar_v2/pipeline/product_match.py")
    ck("_ws.is_warmup_sub_id(sub_id)" in pm and "warmup_match as _wm" in pm,
       "1ay.c 管线按 track_type 分流: 养号订阅走养号匹配 (不需要词表/product_id)")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck('"track_type": str(_track or "outreach")' in mcp and '"warmup": (str(_track or "") == "warmup")' in mcp,
       "1ay.d 领取回执分流: 每条候选带 track_type/warmup 标记 (养号没有 verdict/评分)")
    ck('str(_r[14] if len(_r) > 14 else "") != "warmup"' in mcp,
       "1ay.e **领取不计费** (养号配额在发出评论时记, 避免双重计费)")
    ck("COALESCE(track_type,'outreach') <> 'warmup'" in mcp,
       "1ay.f 养号帖不进「已领取未判定」闸门 (它没有判定这回事, 否则会把自己卡死)")
    sc = src("vibedollar_v2/v3_scheduler.py")
    ck("OR ps.track_type='warmup'" in sc,
       "1ay.g 新帖即时匹配腿也覆盖养号订阅 (刚发的帖最容易拿赞)")
    lo = src("vibedollar_v2/pipeline/lead_order.py")
    ck("TRACK_IDX = 14" in lo and "COALESCE(track_type, 'outreach')" in lo,
       "1ay.h RETURNING 带 track_type (第 15 列), 与解包元数一致 (t_returning_contract 守着)")


def t_skill_warmup_contract():
    """1az. skill 两份必须写清「养号行会从 vibe_leads 回来」的契约 (2026-09-24 归一化深度 2)。

    为什么这是契约而不是文档: 客户的 agent 读 skill 决定动作 —— 拿到 track_type='warmup' 的行如果去
    评分 / 写触达草稿, 就是错的 (它没有 verdict, 也不是需求线索); 配额也因此要对齐 (领取免费, 发出才计)。
    """
    print("== 1az. skill: 养号行契约 (agent 侧) ==")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("track_type='warmup'" in zh and "track_type='warmup'" in en
       and "warmup: true" in zh and "warmup: true" in en,
       "1az.a 两份都写明: 养号行带 track_type='warmup' + warmup: true")
    ck("绝不评分" in zh and "must not be scored" in en,
       "1az.b 两份都写明: 养号行**不评分** (它是攒 karma 的帖, 不进未判定闸门)")
    ck("vibe_warmup_prompt" in zh and "vibe_warmup_prompt" in en,
       "1az.c 两份都指向 vibe_warmup_prompt (而不是触达任务书)")
    ck("1 条评论 = 1 条 lead" in zh and "1 posted comment = 1 lead" in en,
       "1az.d 两份都写明配额口径: 发出 1 条评论 = 1 条 lead (领取不计费)")
    ck("每天最多 5 条" in zh and "5/day" in en,
       "1az.e 两份都写明天花板 5 条/天 (节奏不变)")
    ck("暂停" in zh and "paused" in en,
       "1az.f 两份都写明: 养号是一条订阅, 可暂停/取消 (= 以前没有的开关)")


def t_warmup_delivered_writeback():
    """1ba. 养号台账 = 真发出去了 → 把**养号池行**从 sent 推到 delivered (2026-09-24 收尾)。

    为什么: 领取养号帖会把行标成 'sent' 且不再可领 (对的), 但"领了"≠"发了" —— 只有
    vibe_warmup_log 才是终点。不回写的话池子里会长期堆 'sent' 的养号行, 看不出哪些真发了,
    阶段语义也和需求侧 (领取→交付) 不一致。
    """
    print("== 1ba. 养号池行回写 delivered ==")
    ws = src("vibedollar_v2/pipeline/warmup_sub.py")
    ck("def mark_lead_delivered(" in ws and "SET status='delivered'" in ws
       and "track_type,'outreach')='warmup'" in ws and "url LIKE ?" in ws,
       "1ba.a 回写只动本订阅的养号行, 用 URL 片段定位帖 (lead_pool 没有 post_id 列)")
    ck("status IN ('new','sent')" in ws,
       "1ba.b 只在未终态时推 (幂等; 不覆盖 delivered/closed 等终态)")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("_ws.mark_lead_delivered(key, s" in mcp and 'out["pool_marked"]' in mcp,
       "1ba.c vibe_warmup_log 记完账就回写, 回执带 pool_marked (失败不阻塞记账)")
    ck("客户侧 skill 包" in src("scripts/check_systemd_scripts.py")
       and "publish/vibedollar-skill/SKILL.md" in src("scripts/check_systemd_scripts.py"),
       "1ba.d 线上那份 skill 包副本纳入 §13 每小时 md5 比对 (它曾腐了两天无人报警)")


def t_warmup_taskbook_lang():
    """1bb. 养号任务书语言 + 范例去链接 (2026-09-24 owner 贴回任务书原文)。

    owner: "任务书是中文的…llm 生成的评论也很大概率是中文的…也有时是英文"。
    根因: 任务书**整份中文**, 输出要求只有一句"只回一条评论正文" → 模型按指令语言写。
    同一份贴回来的任务书里还暴露两个问题: 风格范例里混着 preview.redd.it 链接 (硬约束却写"绝对禁止链接")、
    范例来自不相关类目的社区 (宠物 vs 问答)。
    """
    print("== 1bb. 养号任务书语言 + 范例去链接 ==")
    wu = src("vibedollar_v2/pipeline/warmup.py")
    ck("WARMUP_PROMPT_RULES_EN" in wu and "def target_lang(" in wu and "def _is_cjk_text(" in wu,
       "1bb.a 任务书有英文规则版 + 目标语言判定 (按**帖子本身**判, 默认 en)")
    ck('"# Warm-up comment task book' in wu and "Write the comment in ENGLISH" in wu
       and '"## Output"' in wu and "Reply with the **comment text only**" in wu,
       "1bb.b 英文社区出**整份英文任务书** (首条硬约束 = Write in ENGLISH, 输出段也点明英文)")
    ck('add("lang", (str(lang or "en") == "en" and _cjk > 0)' in wu
       and "英文社区: 评论必须是**英文**" in wu,
       "1bb.c check_draft 有 lang 判据: 英文社区交中文稿 → 判不过 (确定性, 当场可见)")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("_wu.target_lang(s," in mcp and "lang=_lang" in mcp and "check_draft(draft, title, lang=_lang)" in mcp,
       "1bb.d 语言按帖子判定后一路传到任务书与复核")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("def clean_example(" in oa and "_EXAMPLE_URL_RE" in oa
       and "clean_example(body)" in oa and "clean_example(_b)" in oa,
       "1bb.e 范例正文去链接 (贴回的任务书里混着 preview.redd.it, 与「绝对禁止链接」自相矛盾)")
    ck('lang: str = "zh"' in oa and "High-engagement replies" in oa and "How the BEST writers" in oa,
       "1bb.f refs/style 两段支持英文输出 (lang='en' 时整段英文)")


def t_warmup_pause_resume():
    """1bc. 养号订阅的暂停/恢复 (owner 2026-09-24 选 A)。

    为什么: 归一化成订阅后它**能停**, 但 vibe_unsubscribe 只写 cancelled、没有反向入口 → 用户取消后回不来
    ("能开能关还得能回来")。本工具只动 track_type='warmup' 那条: false → paused (可恢复), true → active。
    """
    print("== 1bc. 养号订阅暂停/恢复 ==")
    ws = src("vibedollar_v2/pipeline/warmup_sub.py")
    ck("def set_enabled(" in ws and 'want = "active" if enabled else "paused"' in ws
       and '"paused"' in ws and "ensure(api_key, c)" in ws,
       "1bc.a set_enabled: false → paused (不是 cancelled), true → active; 缺订阅按默认开先建")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("def vibe_warmup_status(" in mcp and "_ws.set_enabled(key, bool(enabled))" in mcp
       and "暂停不等于取消" in mcp,
       "1bc.b 工具 vibe_warmup_status 在役 + 回执说清「暂停不等于取消」")
    _hdr = re.search(r"工具面 \((\d+) 个", mcp)
    _live_n = len(re.findall(r"(?m)^@mcp\.tool\(\)\s*$", mcp))
    ck(bool(_hdr) and int(_hdr.group(1)) == _live_n
       and "+vibe_warmup_status → 52" in mcp and "+vibe_perf" in mcp
       and "+vibe_app_bootstrap" in mcp and "+vibe_bundle" in mcp and "+vibe_delivery" in mcp,
       "1bc.c 工具计数与表头一致 (2026-10-18: 不再写死版本号 —— 写死必然随下个工具变红, "
       "意图是「表头+流水都记账」, 计数正确性由 1i.a 数 decorator 兜底)")
    js = src("site/js/app.js")
    ck("vibe_warmup_status" in js and "wu-toggle" in js and "WU_STATE.paused" in js,
       "1bc.d 养号面板: 暂停/恢复按钮 + 暂停态渲染 (服务端 paused:true 时不装作有货)")
    tx = src("site/js/app-texts.js")
    ck("'wu.pause'" in tx and "'wu.resume'" in tx and "'wu.pausedTitle'" in tx,
       "1bc.e 文案齐 (暂停/恢复/已暂停态, zh+en)")
    zh = src("publish/vibedollar-skill/SKILL.zh-CN.md")
    en = src("publish/vibedollar-skill/SKILL.md")
    ck("vibe_warmup_status" in zh and "vibe_warmup_status" in en
       and "cancelled" in zh and "cancelled" in en,
       "1bc.f skill 两份都写了这个工具, 并点明与 vibe_unsubscribe(cancelled) 的区别")


def t_warmup_effect_dashboard():
    """1bd. 养号效果进订阅侧仪表盘 (2026-09-24 owner: "让养号值不值一眼可见")。

    养号唯一的产出 = **评论活着 + 拿到赞 (≈karma)**。只看"发了几条"看不出值不值 ——
    所以订阅摘要 (侧栏那条养号订阅) 要带 effect: 存活率 / 累计赞 / 有人回 / 分社区 / **最好的几条(可点开)**。
    """
    print("== 1bd. 养号效果进订阅侧仪表盘 ==")
    wu = src("vibedollar_v2/pipeline/warmup.py")
    ck("owner: \"把养号效果接进订阅侧仪表盘" in wu or "让养号值不值一眼可见" in wu,
       "1bd.a effect_stats 注释记了口径来源")
    ck('d["permalink"] = ("https://www.reddit.com/r/%s/comments/%s/comment/%s/"' in wu
       and "post_id, score, replies_n, state FROM warmup_log" in wu,
       "1bd.b 最好的几条带 **post_id + 永久链接** (界面能直接点开那条评论)")
    ws = src("vibedollar_v2/pipeline/warmup_sub.py")
    ck("with_effect: bool = False" in ws and 'out["effect"] = {"days"' in ws
       and "effect_stats" in ws and "效果只是展示" in ws,
       "1bd.c 订阅摘要支持 with_effect (侧栏/面板共用一份口径; 失败不影响摘要)")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("_wsum = _ws.summary(key, conn=conn, with_effect=True)" in mcp,
       "1bd.d vibe_list_subs 的养号行带效果 (侧栏就能看到有没有在涨 karma)")
    js = src("site/js/app.js")
    ck("function warmupEffectHtml(" in js and "effBlock" in js
       and "wu.effKarma" in js and "b.permalink" in js,
       "1bd.e 养号面板: 效果卡 (已发/存活率/累计赞/有人回 + 分社区 + 最好的几条, 可点开)")
    ck("wuKarma" in js and "k: wuKarma" in js,
       "1bd.f 侧栏养号行显示「今日 x/5 · +k 赞」")
    tx = src("site/js/app-texts.js")
    ck("'wu.effTitle'" in tx and "'wu.effBest'" in tx and "'wu.effBySub'" in tx,
       "1bd.g 效果卡文案齐 (zh/en)")


def t_account_as_sidebar_view():
    """1be. Reddit account 改成**左侧栏同等级栏目 + 主区面板** (2026-09-24 owner)。

    owner: "将 Reddit account 作为一个左侧栏同等级的栏目, 而非弹窗吧"。
    原来: 侧栏一个按钮 → 弹对话框 (#dlgWrap), 还塞了"养号清单"按钮 (那是归一化前的形态)。
    现在: 与订阅同级的侧栏条目 (.subnav-item + .on 选中态) → 内容画在主区 #account-pane,
    数据仍是全局配置一次 (vibe_outreach_profile), 侧栏行继续显示 "@user · karma N"。
    """
    print("== 1be. Reddit account = 侧栏栏目 (非弹窗) ==")
    htm = src("site/app.html")
    ck('class="subnav-item" id="sideProfile"' in htm and 'id="sideProfileState"' in htm,
       "1be.a 侧栏那条用 .subnav-item 样式 (与订阅同级) + 选中/状态位")
    ck('id="account-pane" class="wb-pane"' in htm,
       "1be.b 主区有 account-pane 容器 (内容画在这里, 不再弹窗)")
    js = src("site/js/app.js")
    ck("function openAccountView(" in js and "function renderAccountPane(" in js
       and "b.addEventListener('click', openAccountView)" in js
       and "vibe_outreach_profile" in js,
       "1be.c 点击 → 主区账号页 (渲染/保存都在主区, 仍走 vibe_outreach_profile)")
    ck("profileDialog" not in js.replace("profileDialog 已删", ""),
       "1be.d 旧的对话框实现已删 (不留第二条入口)")
    ck("_tabs.style.display = ''" in js and "_ap.classList.remove('on')" in js,
       "1be.e 切回订阅时恢复 tab 栏 + 收起账号面板")
    ck("u-min-width-160px" not in js and "u-margin-top-12px" not in js,
       "1be.f 只用仓库里真实存在的工具类 (写不存在的类 = 静默失效)")
    # 2026-09-24 (owner: "Reddit account 的排版也太难看了"): 第一版把标签塞进 flex .row → 输入框不对齐、没卡片。
    #   现在与工作台其它面板同一套配方 (卡片 + 顶部 gloss + 网格标签 + 提示/按钮行), 并有专门的 CSS 块。
    ck("acct-card" in js and "acct-grid" in js and "acct-acts" in js
       and 'class="row u-margin-top-8px"' not in js.split("function renderAccountPane")[1][:2500],
       "1be.h 账号面板用卡片 + 网格排版 (不再是把标签塞进 .row 的临时排法)")
    css = src("site/css/page-app.css")
    ck(".acct-card" in css and ".acct-grid" in css and ".acct-head" in css
       and "grid-template-columns:repeat(auto-fit, minmax(190px, 260px))" in css,
       "1be.i 专用 CSS 与设计系统同一套 token (卡片/gloss/等宽网格/限宽 900px)")
    tx = src("site/js/app-texts.js")
    ck("'prof.paneSub'" in tx and "'prof.warmupHint'" in tx,
       "1be.g 账号页文案齐 (说明 + 指向养号订阅, zh/en)")


def t_outreach_effect_dashboard():
    """1bf. 触达侧同款效果仪表盘 (2026-09-24 owner: "触达侧同款效果仪表盘")。

    已有的是**一行 chip** (已发/存活/被删/有人回/回复率)。缺的是"哪条真的有人回、哪个社区值":
    所以照养号那张卡补 ① 累计赞/均赞 ② 分社区(赞/条/有人回) ③ **最好的几条**(带永久链接)。
    """
    print("== 1bf. 触达效果仪表盘 ==")
    mt = src("vibedollar_v2/pipeline/metrics.py")
    ck('"score_sum": score_sum' in mt and '"score_avg"' in mt and '"by_sub": by_sub' in mt
       and '"best": best' in mt,
       "1bf.a outreach_stats 补齐 累计赞/均赞/分社区/最好的几条")
    ck("SUM(COALESCE(outreach_score,0))" in mt
       and "AND COALESCE(outreach_comment_id,'')<>'' AND COALESCE(outreach_score,0)>0" in mt,
       "1bf.b 只把「真发出去且拿到赞」的算进最好的几条 (声明/待确认不算)")
    ck("comment/%s/" in mt and "d.get(\"post_id\")" in mt,
       "1bf.c 每条带**永久链接** (界面点开即看, 与养号同款)")
    js = src("site/js/app.js")
    ck("function outEffectHtml(" in js and "outEffectHtml()" in js
       and "rel.effKarma" in js and "b.permalink" in js,
       "1bf.d 相关线索面板: 效果卡 (与养号同款: 数字 + 分社区 + 最好的几条可点开)")
    ck("var bar = hd + outEffectHtml()" in js,
       "1bf.e 卡片挂在 bar 上 (空列表/筛选空/有列表三条路径共用一处插入)")
    tx = src("site/js/app-texts.js")
    ck("'rel.effTitle'" in tx and "'rel.effBest'" in tx and "'rel.effBySub'" in tx,
       "1bf.f 效果卡文案齐 (zh/en)")


def t_karma_monitoring():
    """1bg. **可观测 karma 监控** (2026-09-24 owner: "能监控账号的 karma 值变化吗" → 批 1+2, 明确不做 OAuth)。

    为什么做成"我们自己评论的赞": 三条路实测 (全文记在 pipeline/karma_obs.py 模块注释里) ——
    Reddit about.json 对本机 403; 档案 users/search 是 **2025-03-25 的冻结快照** (548 天不变,
    连 spez 都一样, 且 4 个活跃作者里 1 个查无此人) → 数字不会动 = 既误报又漏报;
    只有**我们自己评论的赞数** (养号 6h 复查 + 触达 T+24h/72h/7d) 在持续刷新。
    所以两条曲线分开: self 用户自报总分 / observed 我们观测到的赞 (= 增长的**下界**); 界面必须分开显示。
    这个守卫跑**真逻辑** (sqlite 夹具: 同口径过滤 / 幂等快照 / 两条曲线不串 / 窗口截断), 再钉住管道各处。
    """
    print("== 1bg. 可观测 karma 监控 ==")
    ko = src("vibedollar_v2/pipeline/karma_obs.py")
    ck("comment_stats_updated_at" in ko and "403" in ko and "下界" in ko,
       "1bg.a 模块注释留下三条路的实测结论 (403 / 冻结快照 / 只有自己的评论可观测) —— 免得下次再试一遍")
    ck("(not force) and ld" in ko and '"written": False' in ko,
       "1bg.b 快照幂等: 同一天同值不重复写 (趋势看变化, 天天写 0 只是噪声); force=True 可强制")
    ck("UNION SELECT api_key FROM delivered_log" in ko,
       "1bg.c 每日腿只挑**有证据行**的账号 (没有任何评论的账号记 0 没有信息量)")
    # ── 真逻辑 (sqlite 夹具; ts 是文本, 窗口在 Python 里算 → 夹具跑得动) ──────────
    try:
        import sqlite3 as _sq
        import time as _tm
        from vibedollar_v2.pipeline import karma_obs as _ko
        _ago = lambda d: _tm.strftime("%Y-%m-%d %H:%M:%S",  # noqa: E731
                                      _tm.localtime(_tm.time() - d * 86400))
        c2 = _sq.connect(":memory:")
        c2.row_factory = _sq.Row
        c2.executescript(
            "CREATE TABLE warmup_log (api_key TEXT, score INT, comment_id TEXT, checked_at TEXT);"
            "CREATE TABLE delivered_log (api_key TEXT, outreach_score INT, outreach_comment_id TEXT,"
            "  outreach_checked_at TEXT);"
            "CREATE TABLE account_karma_log (id INTEGER PRIMARY KEY AUTOINCREMENT, api_key TEXT,"
            "  karma INT, account_age_days INT, ts TEXT, source TEXT);"
            # 带证据: 5 + 3 + 2 = 10; 声明里那两条 (99 / 7) **不许**算进来
            "INSERT INTO warmup_log VALUES ('k1',5,'t1','2026-09-24 08:00:00'),"
            "  ('k1',3,'t2','2026-09-24 09:00:00'), ('k1',99,'','2026-09-24 09:30:00');"
            "INSERT INTO delivered_log VALUES ('k1',2,'c1','2026-09-24 10:00:00'),"
            "  ('k1',7,'','2026-09-24 10:30:00');")
        _o = _ko.observed("k1", conn=c2)
        ck(_o["total"] == 10 and _o["warmup_karma"] == 8 and _o["outreach_karma"] == 2,
           "1bg.d observed 只算**带证据**的赞 (5+3+2=10; 声明里那条 99/7 不算)", str(_o))
        ck(_o["warmup_n"] == 2 and _o["outreach_n"] == 1,
           "1bg.e 条数与赞数**同口径** (只数真发出去的), 否则界面上的均值是错的", str(_o))
        _s1 = _ko.snapshot("k1", conn=c2)
        _s2 = _ko.snapshot("k1", conn=c2)
        _s3 = _ko.snapshot("k1", conn=c2, force=True)
        ck(_s1.get("written") is True and _s2.get("written") is False and _s3.get("written") is True,
           "1bg.f 快照幂等 (同日同值不写第二遍; force 才强制)", "%s / %s / %s" % (_s1, _s2, _s3))
        # 自报曲线 (source='self') 与观测曲线**必须分开** —— 混在一起就是把观测值当总分
        c2.execute("INSERT INTO account_karma_log (api_key,karma,account_age_days,ts,source) "
                   "VALUES ('k1',1000,900,?, 'self')", (_ago(3),))
        c2.execute("INSERT INTO account_karma_log (api_key,karma,account_age_days,ts,source) "
                   "VALUES ('k1',1005,901,?, 'self')", (_ago(1),))
        c2.commit()
        _se = _ko.series("k1", days=90, conn=c2)
        ck(len(_se["self"]) == 2 and _se["self_last"]["karma"] == 1005 and _se["self_delta"] == 5,
           "1bg.g self 曲线 = 用户自报总分 (首尾差, 点少就给 None 不硬编 0)", str(_se["self"]))
        ck(_se["observed_last"]["karma"] == 10 and _se["observed_spark"][-1] == 10
           and 1005 not in _se["observed_spark"],
           "1bg.h observed 曲线**不含**自报值 (两个数不是一回事)", str(_se["observed_spark"]))
        _se2 = _ko.series("k1", days=2, conn=c2)
        ck(len(_se2["self"]) == 1 and _se2["self_last"]["karma"] == 1005
           and _se2["observed_last"]["karma"] == 10,
           "1bg.i 窗口真的在用 (3 天前那条被 2 天窗截掉, 两条曲线各自截断)", str(_se2["self"]))
        ck(_ko.series("nobody", days=90, conn=c2)["self"] == [],
           "1bg.j 没记录的账号回空曲线 (界面画空态, 不报错)")
        c2.close()
    except Exception as e:  # noqa: BLE001
        ck(False, "1bg.d–j karma_obs 真逻辑 (sqlite 夹具)", repr(e))
    # ── 管道 ────────────────────────────────────────────────────────────────
    mcp = src("vibedollar_v2/mcp_server.py")
    ck('"karma": _karma}' in mcp and "_ko.series(key, days=90)" in mcp
       and '_karma["now"] = _ko.observed(key)' in mcp,
       "1bg.k 只读档案分支一次回齐 (两条曲线 + 当前在榜) —— 界面与接口同源")
    ck("COALESCE(source,'self')='self'" in mcp,
       "1bg.l vibe_account_ramp 的历史只取自报 (否则 30 天爬坡表会被观测快照混进来)")
    ck("CREATE TABLE IF NOT EXISTS account_karma_log" in mcp
       and '_migrate_add_column(conn, "account_karma_log", "source"' in mcp,
       "1bg.m 表结构含 source (self/observed 是**数据**层区分) + 老行迁为 'self' (幂等)")
    schd = src("vibedollar_v2/v3_scheduler.py")
    ck("karma_obs as _ko" in schd and "_ko.daily_snapshot_all()" in schd,
       "1bg.n 每日腿每天记一次机器快照 (不靠用户来保存) + 进了 run_log (跑没跑一眼可见)")
    mc = src("scripts/ops/monitor_check.py")
    ck('"karma_obs"' in mc and "每日腿没跑" in mc,
       "1bg.o 巡检盯「快照是否在动」—— 腿静默失败时曲线照样是平的, 必须有人喊")
    ck("Karma 观测" in src("scripts/ops/inspect.py"),
       "1bg.p 运维巡检报告里有一行 (与其它指标同级可见)")
    js = src("site/js/app.js")
    ck("function karmaCardHtml(" in js and "karma.self" in js and "karma.observed" in js
       and "ACCT_KARMA" in js,
       "1bg.q 账号页 Karma 趋势卡: 自报 / 观测**分两个数**显示 (+ 当前在榜拆分)")
    ck("KARMA_LOADED = false;" in js and "karmaCardHtml()" in js,
       "1bg.r 保存档案后强制重拉曲线 (保存会记一条 self 快照, 不重拉就看不到刚填的数)")
    tx = src("site/js/app-texts.js")
    ck("'karma.self'" in tx and "'karma.observed'" in tx and "'karma.note'" in tx
       and "'karma.nowSplit'" in tx,
       "1bg.s 两条曲线的文案齐 (zh/en)")
    ck("下界" in tx and "不是一回事" in tx,
       "1bg.t 界面写清口径差异: 观测值永远是增长的下界 (诚实标注 > 报个好看的数)")
    css = src("site/css/page-app.css")
    ck(".acct-kv" in css and ".acct-kv-lbl" in css and ".acct-kv-when" in css,
       "1bg.u 键值块有专用样式 (与账号资料卡同一套网格语汇, 字段是对齐的)")


def t_advice_slim():
    """1bl. 建议返回体瘦身 (§3.44): app 那一路不带 draft_prompt/top_replies。

    实测单条建议 ~27KB、6 条 165KB, 而 app 只渲染 建议+草稿; draft_prompt (范例/参考/规则原文)
    只有 agent 写稿要。默认 include_prompt=True ⇒ skill/agent 契约**不变**, app 显式关掉。
    """
    print("== 1bl. 建议返回体瘦身 ==")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("include_prompt: bool = True) -> dict:" in oa
       and 'if include_prompt else ""' in oa and 'if include_prompt else []' in oa
       and '"prompt_omitted"' in oa,
       "1bl.a advise 支持 include_prompt (draft_prompt/top_replies 可省) + 如实标注 prompt_omitted")
    ck("include_prompt: bool = True," in mcp and "bool(include_prompt))" in mcp,
       "1bl.b 工具透传 include_prompt (默认 True = 老调用方行为不变)")
    js = src("site/js/app.js")
    ck("call('vibe_bundle', { calls: [" in js and "_b.data.kw" in js
       and "回落: 三次单独调用" in js,
       "1bl.e 词表面三次请求 → 一次 vibe_bundle (失败/老服务端回落三次)")
    ck("_plan.append((_k, fn, args" in mcp and "ThreadPoolExecutor as _TPE" in mcp
       and "min(3, len(_plan))" in mcp,
       "1bk.g 子调用**并行**且有界 (池 ≤3; 重工具准入门槛在 call_tool, bundle 不经它 → 池刻意开小)")
    ck(js.count("call('vibe_bundle'") >= 2,
       "1bl.f 两处聚合读 (relevant tab 的 advice 批量 + 词表面)")
    ck(js.count("include_prompt: false") >= 2,
       "1bl.c app 两条路径 (批量 + 回落) 都显式关掉 draft_prompt")
    ck("include_prompt=true" in mcp or "include_prompt" in mcp,
       "1bl.d 工具文档里有该参数 (调用方看得见)")


def t_app_no_poll():
    """1bn. app 端**不轮询** (§3.44 收尾; owner 2026-09-25: "app 端不轮询了, 纯手动吧")。

    为什么必须删: ① ~1.5s 跨境往返下, 每 20-60s 一次的轮询既是"页面一直很慢"的一部分,
    还持续占读桶额度; ② 轮询回来的是 N 秒前的快照, **会盖掉刚发生的新状态** ——
    owner 报的"时不时就丢数据"就是这个形状。对账改成**一次性**(打开/刷新/切回页面),
    不许是定时器 (定时器 = 后台没人看着也在发请求)。
    """
    print("== 1bn. app 端不轮询 (纯手动) ==")
    js = src("site/js/app.js")
    ck(js.count("setInterval(") == 0,
       "1bn.a 全 app **零定时器** (网络轮询 3 个 + 限流余量格的心跳 1 个, 全部退场)")
    ck("function startSubTimer() { stopSubTimer(); }" in js
       and "function startPendTimer() { stopPendTimer(); }" in js,
       "1bn.b 两个网络轮询入口作废 (名字保留 = 调用点不动; 语义 = 不轮询)")
    ck("document.addEventListener('visibilitychange'" in js
       and "pendFetchServer(state.curSub.id, true);" in js,
       "1bn.c 切回页面**一次性**对账保留 (agent 可能在你离开时判掉了卡片; 这不是定时器)")


def t_html_fallback_lang():
    """1bp. 静态兜底文案 = **英文**（与 `<html lang="en">` 一致）—— 全站页面都不许留中文兜底。

    owner 2026-09-25: "又是只有一份中文的?" —— 那次是交付表**漏挂重画**；这条治另一半:
    HTML 里 `data-i18n` 元素的初始文本与 `data-i18n-ph` 的 placeholder。它们只在 lang.js
    **没跑到**时可见（慢加载 / JS 失败），一旦是中文，页面就是中英混杂。
    全站约定本来就是英文兜底（index / pricing / about / account 都是），app 与 account 是漏网的。
    """
    print("== 1bp. 静态兜底 = 英文 (全站) ==")
    cjk = re.compile(r"[\u4e00-\u9fff]")
    el = re.compile(r"<([a-zA-Z][\w-]*)([^>]*)>([^<]*?)</\1>")
    tag = re.compile(r'<[^>]*data-i18n-ph="[^"]+"[^>]*>')
    ph = re.compile(r'placeholder="([^"]*)"')
    bad_in, bad_ph, n = [], [], 0
    for f in sorted((ROOT / "site").rglob("*.html")):
        if "node_modules" in str(f):
            continue
        n += 1
        h = re.sub(r"<!--.*?-->", "", f.read_text(encoding="utf-8"), flags=re.S)
        for m in el.finditer(h):
            if "data-i18n" in m.group(2) and cjk.search(m.group(3)):
                bad_in.append(f.name)
        for m in tag.finditer(h):
            p = ph.search(m.group(0))
            if p and cjk.search(p.group(1)):
                bad_ph.append(f.name)
    ck(n >= 10, "1bp.a 扫到全站页面 (%d 个)" % n)
    ck(not bad_in, "1bp.b data-i18n 元素的**初始文本**不许是中文 "
                   "(慢加载 / JS 失败时就露出中英混杂)", ",".join(sorted(set(bad_in))))
    ck(not bad_ph, "1bp.c data-i18n-ph 的 placeholder 兜底也不许是中文",
       ",".join(sorted(set(bad_ph))))
    doc = src("docs/core/08-incidents-conventions.md")
    ck("§3.45 双语契约" in doc and "挂进 `applyLang()`" in doc and "必须是英文" in doc,
       "1bp.d 契约写进 docs/core/08 §3.45 (三层同步: 字典 / applyLang 重画清单 / 英文兜底)")


def t_app_delivery_only():
    """1bo. app = **交付表渲染** (§3.44 补; owner 2026-09-25: "app 端其实只要做个最终交付的表格
    渲染就行了" + "时不时就丢数据")。

    退场: 6 个管理 tab 入口 (待评分/相关/回收/词表/供需/养号)、建订阅表单、健康页、邮件提醒开关。
    留下: 交付表 (账号全量 / 单订阅) + 用量与档案 + 订阅清单 (只用来选数据作用域)。
    同时删掉 4 个 sessionStorage 缓存 —— 它们正是"刷新了还是旧数据 / 数据丢一下"的来源:
      vibedollar_app_dash / vibedollar_wbc2_* / vibedollar_pend_* / vibedollar_adv1_*。
    """
    print("== 1bo. app = 交付表渲染 (管理 UI 退场 + 4 个缓存删除) ==")
    js = src("site/js/app.js")
    html = src("site/app.html")
    ck("openAccountView(sid)" in js and "DELIVERY.scope" in js
       and "if (DELIVERY.scope) {" in js,
       "1bo.a 侧栏点订阅 → 交付视图**按订阅筛选** (DELIVERY.scope); 订阅视图只画交付表")
    ck(js.count("openWorkbench(sid)") == 1,
       "1bo.b openWorkbench 只剩定义、**没有任何 UI 入口** (订阅点击与恢复都走交付视图)")
    ck("function cachedDash() { return null; }" in js
       and "sessionStorage.removeItem(WBC_KEY_PREFIX" in js
       and "sessionStorage.removeItem(pendKey())" in js
       and "sessionStorage.removeItem(OUT_ADV_KEY_PREFIX" in js,
       "1bo.c 4 个缓存都不再被采用 (读=不采用, 写=清残留): app_dash / wbc2 / pend / adv1")
    ck("sessionStorage.setItem(DASH_CACHE_KEY" not in js
       and "sessionStorage.setItem(WBC_KEY_PREFIX" not in js
       and "sessionStorage.setItem(pendKey()" not in js
       and "sessionStorage.setItem(OUT_ADV_KEY_PREFIX" not in js,
       "1bo.d 一个缓存都不许再**写** (写缓存 = 下次打开先看到旧数据, 就是 owner 报的那个形状)")
    ck("sessionStorage.getItem(KEY_STORAGE)" in js and "sessionStorage.setItem(KEY_STORAGE" in js,
       "1bo.e **key 本身照旧留在会话里** —— 它不是数据缓存, 删了每次打开都要重粘 key")
    ck("if (_ap && _ap.classList.contains('on')) renderAccountPane();" in js
       and "if (state.subs && state.subs.length) renderSubs();" in js,
       "1bo.g 语言切换重画**交付表与侧栏清单** —— onVibeLang 原来只重画工作台/健康页, "
       "交付表停在首绘语言 (owner: 英文页面里交付表还是中文 = 中英混杂又来了)")
    ck(js.count("renderOnboard();") >= 2,
       "1bo.h 侧栏「接入引导」也在语言切换时重画 (它同样是 T() 画的, 属于同一类漏挂)")
    ck("state.balance = bal.balance || bal;" in js
       and "{ ok: true, balance: d.balance }," in js,
       "1bo.p 余额**信封** bug: bootstrap 路返回的必须是余额本体 —— 原来把 {ok,balance,data} 当余额, "
       "claim_quota 恒 undefined ⇒ 侧栏'本月领取 / 今日领取'永远 -/- (owner 报)")
    ck("var RATE_BUCKETS = ['pipeline'];" in js and 'id="statRate"' not in js
       and "function renderRateStat(" not in js,
       "1bo.q 侧栏**不再显示任何余量行** (owner 两次: 写入额度余量删了 → Read calls left 怎么还在?) "
       "—— 只留计费桶的 toast 预警")
    ck('class="card u-display-none" id="subNewCard"' in html
       and 'side-healthbtn u-display-none" id="sideHealth"' in html
       and 'side-switchrow u-display-none"' in html
       and 'u-width-100pct u-display-none" id="sideNew"' in html,
       "1bo.f 退场入口在 markup 上显式 u-display-none (建订阅表单/健康页/提醒开关/新建按钮) —— "
       "DOM 留给 JS 与文案引用, 不给入口")


def t_delivery():
    """1bm. 交付物 = 一份 JSON 唯一真源, CSV 与 app 表都是它的渲染 (§3.45, owner 定调)."""
    print('== 1bm. 交付物 JSON/CSV 同源 ==')
    mcp = src('vibedollar_v2/mcp_server.py')
    ck('def vibe_delivery(' in mcp and 'vibedollar.delivery/v1' in mcp,
       '1bm.a 新工具 vibe_delivery + schema 版本号 (改动只加不改名)')
    ck('cols = ["delivered_id", "sub", "post_url"' in mcp
       and 'format' in mcp and 'columns' in mcp,
       '1bm.b CSV 列在**同一处**定义 (与 JSON 同源, 不是第二套字段)')
    ck('不裁字段' in mcp and 'judgement' in mcp and 'monitor' in mcp,
       '1bm.c JSON 带判定/意图/草稿/监控证据 (不裁字段 —— SD 空白的教训)')
    ck("lead.body" in mcp and "AS body," in mcp and "body_truncated" in mcp,
       '1bm.d lead 带**交付那一刻的正文快照** (owner: "lead 没有 body?"); include_body=False 截 220 字并标注')
    ck('"sync": {"updated_at": _upd, "at": _syncat},' in mcp and '"updated_through": _upto' in mcp,
       '1bm.e 每条带 sync 分组时间戳 (delivered/judged/draft/declared/sent/monitor) + 信封水位')
    ck('GREATEST(dl.ts, COALESCE(dl.marked_at' in mcp and 'AND dl.ts >= ?' not in mcp,
       '1bm.f since 按**更新时间**过滤 (原来按交付时间 = 重写/重评/监控全漏; 已修)')
    ck('_migrate_add_column(conn, "delivered_log", "draft_updated_at"' in mcp,
       '1bm.g draft_updated_at 列 (草稿重写的时间痕迹)')
    ck('fields: str = ""' in mcp and '"fields": "ids"' in mcp and '"ids": _ids' in mcp,
       '1bm.h fields="ids" 廉价删除检测 (差集: 上次有这次没有 = 已移除; owner 批)')
    ck('"checked_at",' in mcp and '"updated_at"]' in mcp and 'it["sync"]["updated_at"])))' in mcp,
       '1bm.i CSV 加 updated_at 列 (快照也能 diff)')
    ck("COALESCE(dl.url_hash" in mcp
       and "FROM lead_pool WHERE api_key=? AND url_hash IN (" in mcp
       and "SELECT post_id, COALESCE(sub_id,0) AS sub_id, COALESCE(intent" not in mcp,
       "1bm.j 交付行归因改用 **url_hash** 关联 lead_pool —— 原来用 post_id (lead_pool 根本没这列), "
       "SQL 报 UndefinedColumn 又被 except 吞掉 ⇒ _lp 恒空 ⇒ 整列假'不相关' "
       "(owner 2026-09-25: Judged 列全是 not relevant?)")
    ck('"relevant": _rel, "basis": _basis,' in mcp
       and '_rel, _basis = None, "unknown"' in mcp
       and '_rel, _basis = True, "delivered_log"' in mcp and "bool(_lr.get(" not in mcp,
       "1bm.k judgement.relevant 是**三态**: true/false/None —— None = 没有判定记录 (界面显示 '—'); "
       "不许再用'有字就算相关'的推断 (bool(reason)/bool(intent))")
    _js = src("site/js/app.js")
    ck("(j.relevant === true)" in _js and "j.relevant === false" in _js and "'—'" in _js,
       "1bm.l app 三态渲染: 没有判定记录显示 '—' (空 ≠ 不相关 —— 今晚同类教训第四次)")
    ck('"drafts_missing": sum(1 for it in items if not it["draft"]["text"]' in mcp
       and '"skipped": (str(r.get("draft_skip") or "") == "dont_reply")' in mcp
       and '"summary": _sum,' in mcp,
       "1bm.n 交付 JSON 带**缺口回执** summary (written/skipped/missing) + 每行标 skipped —— "
       "空草稿必须区分'判定不回'与'该写没写' (owner: Draft 全都没有?)")
    ck("'dl.skip'" in _js and "'dl.missing'" in _js and "deliveryMissing" in _js,
       "1bm.o app 判定列显示'不回', 卡片上给出'该写没写'条数")
    ck("draft_skip_reason" in mcp and '"skip_level": _skip_lv,' in mcp
       and '"account_safety": _safety,' in mcp and "outreach_monitor as _om2" in mcp,
       "1bm.p '不回'必须带**理由**: draft_skip_reason (= level:codes, 从 draft_hold 落库) + "
       "账号级 account_safety (节流/熔断) —— owner: 全是 no reply 不说理由、不给建议")
    ck("dlSkipWhy" in _js and "dl.skipContent" in _js and "dl.skipThrottle" in _js
       and "dl.skipPause" in _js and "dl.skipUnknown" in _js and "dl.skipAdvice" in _js,
       "1bm.q app 按 code 渲染理由 + 给建议 (帖子层面 → 换一条; 账号层面 → 先养号)")
    _css = src("site/css/page-app.css")
    ck("var DL_COLS = [" in _js and "table-layout:fixed" in _css
       and ".dl-table col:nth-child(2) { width:24%; }" in _css
       and ".dl-table col:nth-child(5) { width:24%; }" in _css
       and "overflow-wrap:anywhere" in _css and "dl-scroll" in _js and ".dl-scroll" in _css
       and "<col>" in _js,   # 宽度只写在 CSS (内联 style 会被 CSP 不变式拦下)
       "1bm.r 列宽**定死**且 Post 与 Draft 同宽 (24%), table-layout:fixed + 换行 + .dl-scroll "
       "安全网 —— owner: Deliveries 撑爆窗口 / Draft 要和 Post 同宽并换行")
    ck("function dlSorted(" in _js and "function dlFiltered(" in _js and "function dlBodyHtml(" in _js
       and "dlHeadHtml()" in _js and "DL_FILTER_OPTS" in _js and "dlClearF" in _js
       and "closest('th.dl-sort')" in _js and "function dlRefreshRows(" in _js,
       "1bm.s 每列**筛选 + 排序**都齐 (表头可点 / 下拉与文本框筛选 / 清除筛选), 且筛选只换 tbody "
       "(不整卡重画 ⇒ 输入框不丢焦点) —— owner: 之前不是说每个列加筛选和排序吗")
    ck("function dlToolsHtml(" in _js and "dl-frow" not in _js
       and ".dl-tools" in _css and ".dl-tools input.dl-t, .dl-tools select.dl-s" in _css
       and "dl-sort.dl-asc::after" in _css and "dl-sort.dl-desc::after" in _css
       and "--c-border-control" in _css and "--r-md" in _css,
       "1bm.t 筛选器在**工具条**里、复用时站控件语汇 (--r-md / --c-border-control / --c-surface-2), "
       "排序箭头走 CSS ::after —— owner: 筛选排序的组件太难看, 跟整个风格完全不搭")
    ck("before_id: int = 0" in mcp and '"has_more": bool(_has_more),' in mcp
       and '"next_before": int(_next_before), "items": items}' in mcp
       and "_has_more = len(rows) > n" in mcp and "csv_header" in mcp,
       "1bm.u 服务端 **keyset 翻页**: before_id 游标 + total/has_more/next_before 信封 "
       "(取 n+1 条判有无下一页) + CSV 逐页导出只带一次表头 —— owner: 固定显示 200, 不能翻页, 如何看全部内容")
    ck("function loadMoreDelivery(" in _js and "function dlPagerHtml(" in _js
       and 'id="dlMore"' in _js and 'id="dlPrev"' in _js and 'id="dlNext"' in _js
       and "before_id: before" in _js and "args.csv_header = false;" in _js and "dlPageRows()" in _js
       and ".dl-pager" in _css,
       "1bm.v app: 载入更多(keyset) + 上下页(每页 100) + 导出逐页循环拉全 —— 一页一页看得到全部")
    ck('"registered": bool(r.get("comment_id"))}' in mcp
       and '"monitor_coverage": _cov,' in mcp and '"scope_total": _total,' in mcp
       and "def _unregistered_leads(api_key: str, limit: int = 2000)"
           in src("vibedollar_v2/pipeline/outreach_monitor.py"),
       "1bm.w 监控覆盖摊开: 每行 monitor.registered + 信封 monitor_coverage (整作用域的已登记/未登记"
       "+ 有没有填用户名) + 账号发现候选池 200 → 2000 —— owner: 现在的效果怎么监控, 仅凭用户账号能否监控")
    ck("dlEffectKind" in _js and "'dl.eUnreg'" in _js and "'dl.eWait'" in _js
       and "dl.covLine" in _js and "dl.covNoUser" in _js and "if (r.monitor_coverage)" in _js,
       "1bm.x app 效果列三态 (有事实 / 待复查 / **未登记**) + 监控覆盖行 + 缺用户名提示")
    ck("'dl.bDelivered'" in _js and "'dl.bLog'" in _js and "dl-src" in _js,
       "1bm.m 判定列标**依据** (池内已交付 / 仅交付记录) —— 交付表每行都已交付, 不标来源会让人"
       "以为'全是人工判过的'")


def t_bundle():
    """1bk. 只读批量读 vibe_bundle (§3.44 续): 把 tab 的 3-8 次串行往返压成 1 次。

    安全边界是这条的**重点**: 只读白名单 —— 领取/计费/写库类一律拒绝 (vibe_leads 会领取计费,
    所以它必须不在白名单里); 子调用不绕过鉴权与限流; 单个失败不影响其它。
    """
    print("== 1bk. 只读批量读 ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("BUNDLE_MAX = 6" in mcp and "_BUNDLE_READONLY = frozenset((" in mcp
       and "def vibe_bundle(calls: list" in mcp,
       "1bk.a vibe_bundle: 一次往返 N 个调用 + 上限 6 + 白名单")
    ck('"vibe_leads"' not in mcp.split("_BUNDLE_READONLY = frozenset((")[1].split("))")[0]
       and '"vibe_submit_score"' not in mcp.split("_BUNDLE_READONLY = frozenset((")[1].split("))")[0]
       and '"vibe_warmup_log"' not in mcp.split("_BUNDLE_READONLY = frozenset((")[1].split("))")[0],
       "1bk.b **只读白名单**: 领取/计费/写库类 (vibe_leads / vibe_submit_score / vibe_warmup_log) 不在其中")
    ck("refused.append(name)" in mcp and "refused_note" in mcp,
       "1bk.c 非白名单调用被**拒绝并如实回传** (不静默忽略)")
    ck('_k = str(c.get("key") or name)' in mcp and "out[_k] = _fu.result()" in mcp,
       "1bk.e 同名工具可批量 (调用方给 key 归位) —— relevant tab 一次拿 6 条 advice 靠它")
    _wl = mcp.split("_BUNDLE_READONLY = frozenset((")[1].split("))")[0]
    _dn = mcp.split("_BUNDLE_DENY_ARGS = {")[1].split("}")[0]
    ck('"vibe_outreach_advice"' in _wl and '"vibe_outreach_advice": ("draft",)' in mcp
       and "stripped_note" in mcp,
       "1bk.f advice 可批量 (read 用法), 但 **draft 参数被丢掉并如实回在 stripped**(能写的工具按只读用)")
    ck("lambda k=_k, f=_fn, a=_a: f(headers=headers, **a)" in mcp and "partial_errors" in mcp,
       "1bk.d 子调用走原函数 (各自的鉴权/限流不绕过) + 单个失败如实回传")


def t_app_bootstrap():
    """1bj. 首屏聚合读 (§3.44, owner 批): 一次往返拿齐 余额 + 订阅列表(瘦)。

    为什么: app 是 MCP 客户端; 实测**服务端 90ms / 公网 190ms(本机回环 100ms) / 用户侧 ~1.5s** ——
    慢的 95% 在跨境链路上, 所以唯一有效的杠杆是**减少往返次数**(10-20 次/页 → 4-6 次)。
    """
    print("== 1bj. 首屏聚合读 ==")
    mcp = src("vibedollar_v2/mcp_server.py")
    ck("def vibe_app_bootstrap(" in mcp and '"slim": True' in mcp and "subs_n" in mcp,
       "1bj.a 新工具 vibe_app_bootstrap (一次返回 balance + 瘦身订阅列表)")
    ck('_fn("vibe_balance")(headers=headers)' in mcp and '_fn("vibe_list_subs")(headers=headers)' in mcp,
       "1bj.b **不新造数据**: 复用两个在役工具的函数体 (同一真源, 不会分叉)")
    ck('effect_omitted' in mcp and 'subs.append(_s)' in mcp,
       "1bj.c 列表**整条透传**, 只摘 warmup.effect (2026-09-24 hotfix: 按猜的字段白名单裁剪")
    ck('把 SD 面板要用的' in mcp and 'sd_json' in mcp,
       "1bj.c2 把 '砍掉 sd_json → Supply/Demand 空白' 这次事故写在代码里 (别再裁字段)")
    ck("partial_errors" in mcp, "1bj.d 部分失败如实回传 (不假装成功)")
    js = src("site/js/app.js")
    ck("call('vibe_app_bootstrap', {})" in js and "bootstrap unavailable" in js
       and "Promise.all([\n          call('vibe_balance'" in js.replace("\r", ""),
       "1bj.e app 首屏先走聚合读, 老服务端自动回落到两次调用 (部署顺序无关)")
    ck("state.subs = (r.data && r.data.subscriptions) || []" in js,
       "1bj.f 回落路径与聚合路径**共用同一段渲染代码** (形状对齐, 不会出现两套逻辑)")
    ck("include_body: false });" in js and "include_body: false" in js,
       "1bj.g 列表调用带 include_body:false (实测不带 = 单次 119 KB, 而这一屏不需要正文)")


def t_perf_and_admission():
    """1bi. 服务性能打点 + 准入隔离 (§3.43, owner: "一个客户就把服务压垮那还搞个屁")。

    背景: app 慢的讨论一直没有服务端数据 —— mcp_usage 只有小时计数, 没有耗时/错误率。
    修的两层: ① 每次调用记 (tool, ms, ok, key尾号) → 内存 p50/p95 + 批量落 mcp_call_log;
    ② **重工具**全局并发上限 + 单 key 上限, 轻读不设限 ⇒ 线程池里永远给交互式读留通道。
    """
    print("== 1bi. 性能打点 + 准入隔离 ==")
    ms = src("vibedollar_v2/mcp_server.py")
    ck("HEAVY_MAX_CONCURRENT = 4" in ms and "HEAVY_PER_KEY = 2" in ms
       and "_HEAVY_TOOLS = frozenset((" in ms and "ADMISSION_WAIT_S" in ms,
       "1bi.a 重工具准入参数集中一处 (全局 4 / 单key 2 / 等待 20s), 重工具是**白名单**不是启发式")
    ck("def _admission(" in ms and "def _admission_release(" in ms
       and "if name not in _HEAVY_TOOLS:\n        return \"\"" in ms,
       "1bi.b 轻工具直接放行 (不设限 = 给交互式读留通道); 等不到名额回 busy 而不是挂死")
    ck("def _perf_record(" in ms and "def perf_stats(" in ms and "_PERF_FLUSH_AT" in ms,
       "1bi.c 打点: 内存聚合 + 批量落库 (每次调用摊 ~0, 失败不影响主流程)")
    ck("CREATE TABLE IF NOT EXISTS mcp_call_log" in ms
       and "idx_mcp_call_ts" in ms and "def vibe_perf(" in ms,
       "1bi.d mcp_call_log (ts/tool/api_key_tail/ms/ok/err) + 索引 + vibe_perf 查询入口")
    ck("_busy = await _admission(name, _kt)" in ms
       and "_admission_release(name, _kt)" in ms
       and "_perf_record(name, (_tm2.time() - _t0) * 1000.0, _ok, _kt, _err, _ch)" in ms,
       "1bi.e call_tool 是唯一出口: 准入 + 打点都挂在这里 (52 个工具一次覆盖)")
    ck('"code": "busy"' in ms and "retry_after_s" in ms and "服务在忙" in ms,
       "1bi.f busy 是结构化回执 (带 retry_after_s), web 侧仍非错误 (不砸 app)")
    ck("p95_ms" in ms and "percentile_cont(0.95)" in ms,
       "1bi.g 打点查询给 p50/p95 (验收基准要用它, 不看平均数)")
    ck("channel TEXT" in ms
       and '_migrate_add_column(conn, "mcp_call_log", "channel", "TEXT")' in ms
       and "COALESCE(NULLIF(channel,''),'unknown')" in ms,
       "1bi.h channel 列 (web/agent) + 幂等迁移; 老行归 'unknown' —— 不猜 "
       "(猜错就等于把 app 的慢算到客户 agent 头上)")
    ck("from fastmcp.server.dependencies import get_http_headers" in ms
       and '_hdr = (kw or {}).get("headers") or {}' not in ms
       and "_ch = _caller_channel(name, arguments, _hdr)" in ms,
       "1bi.i 请求头从 **SDK 请求上下文**取 —— 原来读 kw['headers'] 恒空, 于是 key 尾号全是空串、"
       "按 key 的重工具准入 (HEAVY_PER_KEY) 从未生效: 一次完全沉默的失效")
    ck("def perf_stats_channel(" in ms
       and '"memory_by_channel": perf_stats_channel(minutes)' in ms and '"db_by_channel"' in ms,
       "1bi.j vibe_perf 分渠道出账 (web vs agent) —— 「app 慢是不是 app 自己压的」只有这列能答")
    ck("vibe_perf 先落库" in ms, "1bi.l vibe_perf 查询前先落库 (内存/落库两个口径不许自相矛盾)")
    ck("for _ts, t, ms, ok, _k, _e, _c in rows:" in ms
       and "for _ts, _t, ms, ok, _k, _e, c in rows:" in ms,
       "1bi.k 内存打点解包与 _perf_record 写入**同元数** (加列必须同步, 否则 vibe_perf 直接 ValueError)")


def t_poster_move():
    """1bh. 发帖人想要什么 → 动作匹配 (§3.40, 2026-09-24 owner 逐行校准全部认可)。

    owner 定调: 「当人们发帖的时候, 发帖人希望得到什么 —— 不同类型的帖子, 发帖人希望得到的东西
    是不同的」; 并指出两条被版主删掉的草稿不是"信息增量"问题, 是**驴唇不对马嘴**:
      · 发布帖下**质疑产品设计** (Local-only is the right call. How are you handling multi-device
        users who still want sync?) —— "这种对产品质疑的, 谁不会把它删除";
      · 发布帖下**抠次要分类** (what changed most for the 13-17 group?) —— "一个分类方法被当成重点"。
    实测对照 (近 45 天 26 条高赞顶层回复): 高赞几乎全是**陈述句**; 而我们 1017 条草稿 **76% 以问号结尾**,
    第一人称经验 **0%**。所以判据是**动作与帖子意图配不配** —— 四种动作 (给答案/给经历/给肯定/给情绪)
    都可以, 唯独不该是"考问作者"。
    """
    print("== 1bh. 发帖人想要什么 → 动作匹配 ==")
    oa = src("vibedollar_v2/pipeline/outreach_advice.py")
    ck("def poster_intent(" in oa and "POST_INTENT_BRIEF" in oa and "_POST_PATTERNS" in oa,
       "1bh.a 帖子类型判定是确定性纯函数 (词面命中 + 回传命中词, 不做语义猜测)")
    ck("def move_fit_check(" in oa and "_CHALLENGE_RE" in oa and "MOVE_QUESTION" in oa,
       "1bh.b 动作判据: 质疑产品设计 / 只有提问 / 说教 / 没祝贺 / 骑墙 各有句式")
    ck("def _add_poster_brief(" in oa and "_add_poster_brief(out, poster)" in oa
       and "【他发这条想要什么" in oa,
       "1bh.c 任务书新增「他发这条想要什么」段 (该做的动作 / 别做的动作)")
    ck("陈述句为主" in oa and "最多一个问号" in oa,
       "1bh.d 任务书写死「陈述句为主 + 一条回复最多一个问号」(owner 定的方向)")
    ck("Local-only is the right call" in oa and "13-17 group" in oa,
       "1bh.e 两条被删的草稿作为**真实反例**进任务书 (别重复)")
    ck('"poster_intent": _poster' in oa and "_mfc = move_fit_check(own, _poster.get(\"code\"))" in oa
       and 'own_check["failed"] = list(own_check.get("failed") or []) + ["move_fit"]' in oa,
       "1bh.f 回执带 poster_intent; draft_check 多一条 move_fit (动作失配直接判不通过)")
    # ── 真逻辑: 两条被删的草稿必须判不过, 四种"对的动作"必须过 ─────────────────────
    try:
        from vibedollar_v2.pipeline import outreach_advice as _oa
        _P1 = {"title": "I'm 17 and have been building a free financial literacy platform for kids. "
                        "Here's where I'm at.", "body": ""}
        _P2 = {"title": "I built Epidex, a TV/movie/anime tracker for Android with no account and "
                        "no login", "body": ""}
        _D1 = "Curious how the two age tiers differ — what changed most for the 13-17 group?"
        _D2 = ("Local-only is the right call. How are you handling multi-device users who still "
               "want sync?")
        ck(_oa.poster_intent(_P1)["code"] == _oa.POST_LAUNCH
           and _oa.poster_intent(_P2)["code"] == _oa.POST_LAUNCH,
           "1bh.g 那两个帖子都判成**发布/成果**型", _oa.poster_intent(_P1))
        _c1 = _oa.move_fit_check(_D1, _oa.POST_LAUNCH)
        _c2 = _oa.move_fit_check(_D2, _oa.POST_LAUNCH)
        ck(_c1["ok"] is False and _c2["ok"] is False
           and "How are you handling" in _c2.get("hit", ""),
           "1bh.h 两条被删的草稿都被判不通过 (D2 精确命中'质疑产品设计')", "%s / %s" % (_c1, _c2))
        _ok_cases = [
            (_oa.POST_LAUNCH, "cool to see you focusing on local-first privacy, that's a massive "
                              "pain point for a lot of users who hate forced accounts. since you're "
                              "working through the google play testing requirements, you might w…"),
            (_oa.POST_QUESTION, "Recruiters mostly check the last two years; lead with the number "
                                "you did hit and the territory you inherited."),
            (_oa.POST_VENT, "Been there. I had a landlord who took 3 weeks to fix the heat — keep "
                            "every message in writing."),
            (_oa.POST_MILESTONE, "I wish you the best and hope that you 10x your profit by the end "
                                 "of the year."),
            (_oa.POST_OPINION, "When you can spin that up in minutes for basically nothing as "
                               "opposed to paying a designer, it will never stop."),
        ]
        _bad = [_oa.move_fit_check(t, c) for c, t in _ok_cases if not _oa.move_fit_check(t, c)["ok"]]
        ck(not _bad, "1bh.i 五种意图各自的高赞形状都放行 (含活下来的那条真实回复)", str(_bad)[:200])
        _p_vent = _oa.poster_intent({"title": "I am so frustrated with my landlord, nothing works",
                                     "body": ""})
        _p_op = _oa.poster_intent({"title": "Do you think AI poster trend will ever stop ??", "body": ""})
        _p_ms = _oa.poster_intent({"title": "My side project just made 0.000 revenue in just 6 days "
                                            "after launch and I am so grateful", "body": ""})
        ck(_p_vent["code"] == _oa.POST_VENT and _p_op["code"] == _oa.POST_OPINION
           and _p_ms["code"] == _oa.POST_MILESTONE,
           "1bh.j 情绪 / 观点 / 里程碑 三类也判得出来 (前缀词不再被 \\b 卡住)",
           "%s/%s/%s" % (_p_vent["code"], _p_op["code"], _p_ms["code"]))
        ck(_oa.move_fit_check("It depends. Time will tell.", _oa.POST_OPINION)["ok"] is False
           and _oa.move_fit_check("You should try posting on LinkedIn.",
                                  _oa.POST_VENT)["ok"] is False,
           "1bh.k 骑墙 (观点帖) 与说教 (情绪帖) 都判不通过")
    except Exception as e:  # noqa: BLE001
        ck(False, "1bh.g–k 意图/动作真逻辑", repr(e))


    # 范例自洽 (§3.41, owner: "旧的草稿都应该重新写过"): 任务书里每一句范例
    #   ① 过 l3_check ② 过**它自己那条意图的** move_fit ③ ≤18 词 ④ 不许问句收尾 ——
    #   范例自己过不了判据就不许当范例 (旧 12 句 11 个问号, 等于在教模型提问)。
    try:
        from vibedollar_v2.pipeline import outreach_advice as _oa2
        _ex = []
        for _f, _a in _oa2._DRAFTS.items():
            _ex += [(_f + str(i), d["text"], d["why_code"], None) for i, d in enumerate(_a)]
        for _code, _forms in _oa2.INTENT_DRAFTS.items():
            for _f, _a in _forms.items():
                _ex += [("intent." + _f + str(i), d["text"], d["why_code"], None)
                        for i, d in enumerate(_a)]
        for _code, _a in _oa2.POSTER_DRAFTS.items():
            _ex += [("poster." + _code + str(i), d["text"], d["why_code"], _code)
                    for i, d in enumerate(_a)]
        _bad = []
        for _lbl, _t, _why, _pc in _ex:
            if not _oa2.l3_check(_t)["pass"]:
                _bad.append(_lbl + ":l3")
            if _why not in _oa2.DRAFT_WHY_CODES:
                _bad.append(_lbl + ":why")
            if _pc and not _oa2.move_fit_check(_t, _pc)["ok"]:
                _bad.append(_lbl + ":move")
            if len(_t.split()) > _oa2.DRAFT_MAX_WORDS:
                _bad.append(_lbl + ":len")
            if _t.strip().endswith("?"):
                _bad.append(_lbl + ":question")
        ck(not _bad and len(_ex) >= 20,
           "1bh.l 全部 %d 句范例自洽 (过 l3 + 各自意图的 move_fit + ≤18 词 + 无问句收尾)" % len(_ex),
           str(_bad)[:200])
        ck("范例就是规范" in oa, "1bh.m 通用池改成陈述句并写明理由 (旧 12 句 11 个问号 = 教模型提问)")
        ck(_oa2.specificity_check("Nice app, good luck!")["ok"] is False
           and _oa2.specificity_check("Building an app is not the same as maintaining it.")["ok"] is True
           and _oa2.specificity_check("8k relevant audience is worth way more than 850k random viewers")["ok"] is True
           and _oa2.specificity_check("i've been in a slump for 3 weeks")["ok"] is True,
           "1bh.n 具体度: 空话判不具体; 真实高赞句 (含纯情绪句) 判具体")
        ck('"k": "specificity"' in oa and "只提醒" in oa,
           "1bh.o 具体度只提醒不否决 (高赞里也有纯情绪句, 硬否决会误杀)")
        ck(_oa2.poster_intent({"title": "Anyone else not selling today?", "body": ""})["code"]
           == _oa2.POST_VENT
           and _oa2.poster_intent({"title": "Where should I start with cold email?", "body": ""})["code"]
           == _oa2.POST_QUESTION,
           "1bh.p 补了分类覆盖 (owner 点 2): 'Anyone else…' 判情绪(找同类)、'Where should I start…' 判求助")
    except Exception as e:  # noqa: BLE001
        ck(False, "1bh.l–p 范例自洽 / 具体度 / 覆盖", repr(e))


def main():
    const = t_constants()
    t_doc_tables(const)
    t_doc_stale()
    t_guide_note()
    t_catalog_size_rot()
    t_rules_face_exposure()
    t_other_faces(const)
    t_success_rate(const)
    t_keys_static()
    t_keys_docs()
    t_tool_count()
    t_supply_stats_visible()
    t_loop_cadence()
    t_loop_log()
    t_stale_judge_alarm()
    t_word_face_recipe()
    t_runner_template()
    t_runner_single_source()
    t_mcp_public_retry()
    t_draft_parallel()
    t_related_counts()
    t_update_refuses_stale()
    t_declared_vs_evidence()
    t_discover_cursor()
    t_confirm_link_and_6h()
    t_claim_retry()
    t_stage_count_alignment()
    t_switch_account_clears_cursor()
    t_account_safety()
    t_warmup_subs()
    t_throttle()
    t_warmup_actions()
    t_high_engagement_refs()
    t_warmup_isolation_fixes()
    t_warmup_fresh_threads()
    t_warmup_effect_monitor()
    t_warmup_post_link_flow()
    t_top_commenters()
    t_deploy_waits_for_port()
    t_style_corpus()
    t_commenter_profile()
    t_patrol_never_silent()
    t_retired_sections()
    t_cleanup_and_pay_probe()
    t_seo_probe_honesty()
    t_seo_multi_vantage()
    t_scheduler_liveness_heartbeat()
    t_advice_latency_fix()
    t_lead_intent()
    t_l3_calibration()
    t_fresh_layer()
    t_warmup_as_subscription()
    t_warmup_in_pool()
    t_skill_warmup_contract()
    t_warmup_delivered_writeback()
    t_warmup_taskbook_lang()
    t_warmup_pause_resume()
    t_warmup_effect_dashboard()
    t_account_as_sidebar_view()
    t_outreach_effect_dashboard()
    t_karma_monitoring()
    t_poster_move()
    t_perf_and_admission()
    t_app_bootstrap()
    t_bundle()
    t_delivery()
    t_advice_slim()
    t_app_no_poll()
    t_app_delivery_only()
    t_html_fallback_lang()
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
