#!/usr/bin/env python3
"""供需四段 (判定口径) 的 agent<->app 协作守卫 (2026-09-2x owner 审计)。

owner 原话: "现在在看 app 端和 agent 的实际使用 … 例如 Supply/Demand 就无法正确显示。
现在要理顺 agent 和 app 的协作流程"。

实测事实 (线上测试账号 sub 375/400):
  · product_subs.sd_json **长度 0** -> app 供需 tab 四个框全空 (它显示得没错, 是**没数据**);
  · 后台 2026-09-05 去 LLM 后 **sd_json 不再自动生成** (desc_fetch._gen_sd_json 已停用,
    只在离线脚本里可手动跑) -> 只能靠 vibe_sd_update: app 手填 或 agent 生成后回传;
  · 而它是**判定口径** (product_match/batch_score 的评分上下文) -- 空着 = 评分缺产品定位;
  · 两端此前**都没提示**: app 只显示四个空白框 (eng.sdEmptyHint 这个键写了但从没接线),
    agent 侧 setup_state 也不查这一项 -> 断点就在这里。

修法:
  A. setup_state 新增 sd_missing / recommended_steps (**不进** missing、**不置** config_missing
     -- 缺口径不阻塞产出, 只降质);
  B. vibe_leads 成功分支带 _sd_gap_fields (只在缺失时出现 -> 自消, 不制造长期噪音);
  C. app 供需 tab 空态说明 (是什么/为什么重要/谁来补) + 已填时状态行;
  D. 健康页逐个订阅给进度 (串行查询, 订阅多时原来只有一行"加载中…")。

跑法: python tests/test_sd_scope_handoff.py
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
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


PM = src("vibedollar_v2/pipeline/product_match.py")
MCP = src("vibedollar_v2/mcp_server.py")
JS = src("site/js/app.js")
TEXTS = src("site/js/app-texts.js")
HTML = src("site/app.html")
OC = src("scripts/ops/ops_check.py")
BF_SRC = src("scripts/backfill_sd_json.py")


def t_setup_state():
    print("== A) setup_state: 缺口径可判, 但**不阻塞产出** ==")
    ck('"sd_missing": False, "recommended_steps": []' in PM, "A.a 新字段默认值在位")
    ck("SELECT product_id, sd_json FROM product_subs WHERE id=?" in PM, "A.b 同一次查询取 sd_json")
    ck('out["sd_missing"] = not str(' in PM, "A.c sd_missing = sd_json 为空")
    ck('out["config_missing"] = bool(out["missing"])' in PM,
       "A.d config_missing **仍只**由 missing 决定 (缺口径不改它)")
    seg = PM.split('if out["kw_count"] <= 0:')[1][:400]
    ck('"sd_missing" not in seg', "A.e 逆测: sd 不进 missing 分支")
    ck('if out["sd_missing"]:' in PM and 'out["recommended_steps"] = [SD_STEP]' in PM,
       "A.f 缺失时才给 recommended_steps")


def t_message():
    print("== B) 提示文案单一源 + 指向 vibe_sd_update ==")
    ck("SD_STEP = (" in PM and "vibe_sd_update" in PM, "B.a SD_STEP 存在且点名工具")
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("pm_probe", ROOT / "vibedollar_v2/pipeline/product_match.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        msg = m.sd_missing_message()
        ck("vibe_sd_update" in msg and "判定口径" in msg, "B.b 动态调用: 文案含工具名与口径说明", msg)
        ck(hasattr(m, "setup_state"), "B.c setup_state 可调用")
    except Exception as exc:  # noqa: BLE001
        ck(False, "B.d 能 import 并调用 sd_missing_message", repr(exc)[:120])


def t_mcp():
    print("== C) vibe_leads 把缺口径提示带给 agent ==")
    ck("def _sd_gap_fields(conn, sub_id: int) -> dict:" in MCP, "C.a helper 存在")
    body = MCP.split("def _sd_gap_fields(")[1].split("@mcp.tool()")[0]
    ck("setup_state(sub_id, conn)" in body, "C.b 复用 setup_state (同一真源, 复用连接)")
    ck('return {"sd_missing": True,' in body and '"sd_note"' in body, "C.c 只在缺失时返回三件套")
    leads = MCP.split("def vibe_leads(")[1].split("# ── 订阅模式")[0]
    ck("**_sd_gap_fields(conn, subscription_id)" in leads, "C.d 成功分支 splat 进去")
    ck(leads.count("_sd_gap_fields(conn, subscription_id)") == 1, "C.e 只挂一处 (不制造重复噪音)")


def t_app():
    print("== D) app 供需 tab: 空态说清楚 + 已填给状态 ==")
    ck('id="sdEmpty"' in HTML and 'data-i18n="sd.emptyT"' in HTML, "D.a 空态块在 HTML 里")
    ck('data-i18n="sd.emptyB"' in HTML and 'data-i18n="sd.emptyHow"' in HTML, "D.b 影响与两条路径都在")
    fn = JS.split("function renderSdPane(")[1].split("function wbEntry(")[0]
    ck("var box = $('sdEmpty');" in fn and "box.hidden = !empty;" in fn, "D.c 四段全空才显示空态")
    ck("T('sd.hasScope')" in fn, "D.d 已填时状态行")
    for k in ("sd.emptyT", "sd.emptyB", "sd.emptyHow", "sd.hasScope", "health.loadingN"):
        m = re.search(r"^\s*'" + re.escape(k) + r"':\s*\{(.*)$", TEXTS, re.M)
        b = m.group(1) if m else ""
        ck("zh:" in b and "en:" in b, "D.e %s 有 zh+en" % k, b[:80])
    ck("vibe_sd_update" in TEXTS, "D.f 文案里点名 vibe_sd_update (告诉人 agent 怎么补)")


def t_health():
    print("== E) 健康页逐个给进度 (串行查询别只显示[加载中]) ==")
    ck("function bumpHealthProgress(" in JS, "E.a 进度函数存在")
    h = JS.split("function renderHealth(")[1].split("function bumpHealthProgress(")[0]
    ck(h.count("bumpHealthProgress(active, i + 1, list)") == 2,
       "E.b 成功与失败两条路径都给进度", h.count("bumpHealthProgress"))
    ck("skRows(1)" in JS.split("function bumpHealthProgress(")[1][:300], "E.c 进度用骨架屏 (UI 约定 R5)")


def t_repair():
    print("== F) 修复工具: 定向重建 + 清空留痕 + 巡检可见 (owner 同意后实施) ==")
    BF = src("scripts/backfill_sd_json.py")
    ck('ap.add_argument("--ids"' in BF, "F.a 支持 --ids 定向重建 (不必全库花 LLM)")
    ck("int(r[0]) in want" in BF, "F.b --ids 真的过滤")
    ck("need_rebuild.append(sid)" in BF, "F.c 'bad -> 清空' 记录待重建清单")
    ck('open("/opt/vibedollar/_sd_needs_rebuild.txt", "a"' in BF, "F.d 清空**留痕**到文件 (本次事故的成因就是不留痕)")
    ck("--mode active --ids" in BF, "F.e 输出里直接给可复制的重建命令")
    ck("sd_json='' WHERE id=?" in BF and "product_en='' WHERE id=?" in BF,
       "F.f product_en 只在自身污染时才清 (原逻辑保留)")
    ck('OUT["sd_scope"] = _sd' in OC, "F.g 巡检新增 sd_scope 块 (active 缺口径可见)")
    ck('_sd["active_missing"]' in OC and "缺供需四段" in OC, "F.h 文案点名[缺供需四段]与影响")
    ck("backfill_sd_json --mode active --ids" in OC, "F.i 告警里给可执行的修复命令")
    ck("vibe_sd_update" in OC, "F.j 同时给出 agent 侧的修复路径")


def main():
    t_setup_state()
    t_message()
    t_mcp()
    t_app()
    t_health()
    t_repair()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
