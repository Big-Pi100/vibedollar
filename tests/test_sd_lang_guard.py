#!/usr/bin/env python3
"""默认语言 (防语言漂移) 的守卫 (2026-09-2x owner)。

owner 原话: "id 400 Supply/Demand 是中文, id 375 Supply/Demand 是英文, agent 端应该配置默认语言,
以防语言漂移"。

根因: 供需四段/判定草稿由**客户侧 LLM** 生成, 而服务端此前**不发话该用哪种语言** ——
  · sub 400 的 sd_json 是 agent 手写的中文 (产品描述却是英文);
  · sub 375 是回填生成器写的英文 (prompt 固定英文)。
同一个账号里两种语言并存 = 评分上下文语言不一致 = 漂移。

口径: 三级回落 (订阅级优先) product_subs.lang -> api_keys.lang -> 自动判 (中文占比 > 25%)。
服务端在 vibe_leads / vibe_sd_update 的响应里回带 lang + lang_source; vibe_set_lang 可配置
(subscription_id=0 = 账号默认; >0 = 单订阅覆盖); 回填生成器只会英文, 对非 en 目标**跳过并点名**。

跑法: python tests/test_sd_lang_guard.py
"""
from __future__ import annotations

import importlib.util
import pathlib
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
BF = src("scripts/backfill_sd_json.py")


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def t_detect():
    print("== A) 语言判定 (纯函数, 动态) ==")
    m = _load("vibedollar_v2/pipeline/product_match.py", "pm_lang")
    cases = [
        ("WalkLoop is a scheduling and client-billing app", "en"),
        ("独立遛狗排班 + 客户记账工具", "zh"),
        ("AI dog walker app 抖音风格", "en"),      # 短标题里混几个汉字不该翻转
        ("", "en"),
    ]
    for text, want in cases:
        got = m.detect_lang(text)
        ck(got == want, "A.%s %r -> %s" % (want, text[:26], got), got)
    ck("LANG_CHOICES" in PM and "LANG_LABELS" in PM, "A.e 选项/标签常量存在")
    ck("def resolve_lang(conn, sub_id" in PM, "A.f resolve_lang 存在")
    body = PM.split("def resolve_lang(")[1].split("def sd_missing_message(")[0]
    ck("s.lang" in body and "a.lang" in body and "detect_lang" in body,
       "A.g 三级回落顺序 (订阅 -> 账号 -> 自动判) 就写在查询里")


def t_ddl_tool():
    print("== B) 可配置: 账号默认 + 单订阅覆盖 ==")
    ck('_migrate_add_column(conn, "api_keys", "lang"' in MCP, "B.a api_keys.lang 列")
    ck('_migrate_add_column(conn, "product_subs", "lang"' in MCP, "B.b product_subs.lang 列")
    ck("def vibe_set_lang(" in MCP, "B.c vibe_set_lang 工具存在")
    seg = MCP.split("def vibe_set_lang(")[1].split("@mcp.tool()")[0]
    ck("subscription_id: int = 0" in seg, "B.d 支持 subscription_id (0=账号默认)")
    ck("_require_auth(headers)" in seg, "B.e 走 write 桶 (配置类写操作)")
    ck("if _l not in _pm.LANG_CHOICES:" in seg, "B.f 校验取值 (en/zh/空)")
    ck("UPDATE product_subs SET lang=?" in seg and "UPDATE api_keys SET lang=?" in seg,
       "B.g 两级都写")


def t_responses():
    print("== C) agent 会读到目标语言 (这才是防漂移的机制) ==")
    ck("def _lang_fields(conn, sub_id: int) -> dict:" in MCP, "C.a _lang_fields 助手")
    leads = MCP.split("def vibe_leads(")[1].split("# ── 订阅模式")[0]
    ck(leads.count("**_lang_fields(conn, subscription_id)") == 2,
       "C.b vibe_leads 成功分支 + peek 都回带 (两处)", leads.count("_lang_fields"))
    sd = MCP.split("def vibe_sd_update(")[1].split("@mcp.tool()")[0]
    ck("resolve_lang(conn, subscription_id)" in sd and "_pm_lang.detect_lang(" in sd,
       "C.c vibe_sd_update 提交时判语言")
    ck('resp["lang_mismatch"] = True' in sd, "C.d 不一致时给 lang_mismatch (不静默接受)")
    ck('resp["lang"] = _lg["lang"]' in sd and 'resp["lang_source"]' in sd,
       "C.e 无论对错都回带 lang/lang_source")


def t_generator():
    print("== D) 回填生成器只会英文 -> 非 en 目标必须跳过 (不再制造漂移) ==")
    ck("resolve_lang(conn, sid)" in BF, "D.a 生成前先取目标语言")
    ck('if _lg["lang"] != "en":' in BF, "D.b 非 en 跳过")
    ck("本生成器只会英文, 跳过" in BF, "D.c 跳过时点名原因 (可追)")
    ck("UPDATE product_subs SET lang='en' WHERE id=?" in BF, "D.d 生成后记录语言 (数据自描述)")


def t_drift_check():
    print("== E) 巡检把漂移也盯着 (与写入侧同一函数, 不会两套口径) ==")
    OC = src("scripts/ops/ops_check.py")
    ck('_sd["lang_drift"] = len(_drift)' in OC, "E.a sd_scope 里报 lang_drift")
    ck('product_match as _pm_l' in OC and "_pm_l.detect_lang(" in OC and "_pm_l.resolve_lang(" in OC,
       "E.b 复用 product_match 的同一判据")
    ck('if _got != _eff["lang"]:' in OC, "E.c 逐条比 实际 vs 目标")
    ck("防漂移" in OC and "vibe_sd_update" in OC, "E.d 告警写明原因与修复路径")


def main():
    t_detect()
    t_ddl_tool()
    t_responses()
    t_generator()
    t_drift_check()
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
