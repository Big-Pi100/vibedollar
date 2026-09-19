"""合并：sub_rule_llm(已回溯清理) + 确定性映射 + 数值门槛 → rules_json.structured（冻结版 v1.2）。

产出两样：
  ① 写回 sub_catalog.rules_json 的结构化部分（structured 键；raw 原文不动）
  ② 打印精口径分布表（per-code 的 sub 数）；
字段口径见 docs/sub-rules-schema-v1-20260914.md：bans/topic_bans/scope/process/gates/notes
+ 每条带 applies_to / enforcement / evidence / by；scope 映射到 scope.text；
gate_* 映射进 gates；提案池进 proposed。

v1.2（2026-09-18 owner 批准的**改码表**）—— 未映射长尾收敛：
  · det → canonical 映射 = 下面 **DET_CANONICAL**（唯一真源；PHRASE_MAP 的 17 个 det 全部
    穷举 + 第 18 个 det scope）。3 合 1：no_selling / no_soliciting / no_service_offers
    → no_soliciting；no_politics **不是 code** → 写进 topic_bans 的 politics 值；
    reddit_wide **不是 sub 规则**（Reddit 全站）→ notes 的 sitewide 标，不进 code/topic_bans。
  · 实测 122,683 条 / 38,187 行 unmapped → 0。只有**未登记的 det** 才落 unmapped
    （fail-closed：tests/test_rules_leg.py 对 PHRASE_MAP 的 det 集合穷举比对 →
     新增 det 不登记 = 测试红，逼人来归类，而不是静默长尾）。
  · short_name 永远只是**证据文本**（落 evidence），不做 code —— 把 69,690 种自由文本
    变成 code 正是长尾的根因。
  · LLM code 也过 canonical 闭集（sub_rules_map.canon_code）：越界 → 计数 + 落 disagreements，
    并**回落到 det 映射**（不静默丢数据）。
v1.3（2026-09-18 任务B）—— 第 18 个 det scope **落进 structured.scope**：
  · DET_CANONICAL["scope"] 由 ("skip","scope") 改成 ("scope","scope")；落点 = scope.text
    （原文标题, 截 SCOPE_TEXT_MAX=200）。**不新增 structured 键**（scope 键早已存在）。
  · 落法 = --scope 一次性补写: 只选 structured.scope 仍为空的行, 且**只在真算出 scope 时才
    写库**（否则 15 万行无效 UPDATE）。判据与形状见 docs 冻结文档 §2.4/§2.5。
用法（业务机）：
    /opt/vibedollar/venv/bin/python -m scripts.merge_sub_rules [--dry]
        [--only-new|--unmapped|--proposed|--scope]
      · --only-new : 只处理没有 structured 的行（接力阶段6 配对腿每循环跑这个）
      · --unmapped : 只处理 structured.unmapped 非空的行（2026-09-18 一次性收敛用）
      · --proposed : 提案池收敛 + **提案升格**（2026-09-18 任务B: 闭集扩容/alias 之后
                     只重写 structured.proposed 非空的行, 新旧值相同则跳过）
      · --subs-file: 只处理文件里列出的 sub（每行一个 display_name, 或 sub<TAB>short_name）。
                     **任务A 复跑 LLM 之后把新结果落进 structured 用** —— 被复跑的子集
                     才需要重算, 其余行连读都不读 (不用全表 15.8 万行的白烧)。
                     判据 = 新 structured 与旧值逐键相同(除 merged_at) 则跳过。
      · --scope    : scope 的**补写 + 清理**（2026-09-18 任务B/任务A）
v1.4（2026-09-18 任务A，owner 选**方案②**）—— scope.text **必须经复核才落**（fail-closed）：
  · 实测：v1.3 落下的 14,459 行 scope.text 里 **1,597 行（11%）不在话题范围语域**
    （Personal Attacks / Rule 1 / Rules / 2. / USO …）。根因 = det=scope 由**描述命中**判定，
    而落库按证据纪律用 **short_name 原文** —— 确定性判据天然挡不住这一类。
  · 闸门：只有 scripts/llm_review_sub_rules.py --scope-review 判 **keep** 才落；
    未复核 / verdict 越界 → **不落**；判 **drop** → 不落**且清掉已落的旧值**。
    复核结果表 sub_scope_llm（PK = sub + scope_text，与落点一一对应）。
  · 候选枚举与这里**同源**（scope_candidate / resolve_rule）：复核的文本 == 会落的值。
  · --scope 的判据从"新值有没有"升级成"**新旧值是否相同**" → drop 的行才会被真的清掉。
  · ⚠️ 连带影响: 接力阶段6 每循环跑的 **--only-new 不再落 scope**（它同样走这道闸门）。
    新 sub 的 scope 要等一次 --scope-review + --scope 才补上 —— 这是"没复核就不落"的必然
    代价，不是回归；巡检的 scope_dirty / 未复核计数就是为了让这件事**看得见**。
v1.6（2026-09-18 任务C）—— AI 内容族 / 自动化族**立码** + ctr **独立成组**:
  · 闭集新增两个 canonical code: `no_ai_generated_content` / `no_automated_engagement`（bans 组;
    各拼法全走 alias，`PROPOSAL_CANON` 因此清空）。落库仍走本脚本的**提案升格**（④），
    **不调 LLM** —— 提案早已在 sub_rule_llm 里。
  · 证据门从"只判 ctr"改成**遍历** `sub_rules_map.EVIDENCE_GATES`（受门三码）;
    拿不出证据词 ⇒ **不落码、留在 structured.proposed**（旧行为是只计数并从池里丢掉）。
  · 新增 structured 键 **`content_form`**: ctr 从 process 迁出（组归属由
    `sub_rules_map.CTR_GROUP` **单点**决定，改回 "process" 即回退）。**形状变更全链同步**:
    STRUCTURED_KEYS + doc §2.0/§2.1/§2.4 + 守卫 S6c/C10/C14。
  · 分组分派改成 **fail-closed**: 出现本函数不认的组 → 抛 AssertionError（旧行为是静默塞
    进 notes，会把"流程/形式限制"降级成"不产判定"）。
v1.5（2026-09-18 任务B，第二轮）—— 提案池收敛 + 提案升格 + 新增 --proposed:
  · 闭集新增 `content_type_restricted`（process 组）+ 一批 alias（无等价概念的 AI/自动化
    只收敛**提案名**，不立码）。
  · **提案升格**（resolve_rule ④）: 上一轮 LLM 给出 proposed_code、而当时闭集里没有这个
    概念 → 现在闭集扩了, merge 读库时把"已经能 canon_code 到闭集的提案"直接当 code ——
    省掉一次全量 LLM 复跑（花钱）。只在 ①LLM code / ②det 映射都没有时才升格（det 优先）。
  · `content_type_restricted` 的**证据门**与 llm_review 同一支（sub_rules_map.ctr_evidence_ok）:
    拿不出具体内容形式词的提案不升格（09-14 撤码的根因就是 45% 拿不出证据）。
  · 新增 `--proposed`: 只重写 structured.proposed 非空的行（新旧值相同跳过）—— 这是
    "alias/enum 改完之后用脚本自有入口收敛提案池"的入口，**不走手工 UPDATE**。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_rules_map as RM   # noqa: E402
from vibedollar_v2.pipeline import sub_rules as SR       # noqa: E402

# -- structured 形状 (2026-09-18 线上实测固化) --
#   实测 95,217 行 100% 有 structured: 它是本脚本写进 rules_json 的**嵌套对象**,
#   **不是**顶层键 (冻结文档 §2 的旧示例画在顶层, 已在 §2.0 更正)。
#   守卫: tests/test_rules_leg.py 把本常量 <-> 文档机器可读块 双方比对。
# 2026-09-18 任务C: + content_form (ctr 从 process 独立出来的组, 见 sub_rules_map.CTR_GROUP)。
#   ⚠️ 形状变更必须全链同步: 本常量 + doc §2.0/§2.1 机器可读块 + §2.4 闭集块 + 守卫 S6c。
STRUCTURED_KEYS = ("bans", "topic_bans", "scope", "process", "content_form", "gates",
                   "gates_stated", "notes", "by", "disagreements", "unmapped", "proposed",
                   "merged_at")
# 结构待补判据 (单一真源): 抓取腿刚写的新行没有 structured 键 -> 只增量处理这些。
#   为何不全量跑: 全表 15.8 万行逐行 UPDATE = 每循环十几分钟白烧;
#   而 "raw 变了 structured 没变" 在**只补 pending** 的前提下不可能发生
#   (fetch_sub_rules 只选 rules_json IS NULL, 即从无 raw 的行)。
#   ⚠️ 用 jsonb_exists(..) 而**不是** jsonb ? 'structured': 本脚本经 PgConn 执行,
#      它的 SQLite→PG 桥会把**字符串外**的 ? 当成参数占位换成 %s (db.py:178)
#      → rules_json %s 'structured' 直接语法错。函数形式语义相同且没有 ?。
# 2026-09-18 P0 (内容判据): 增量判据从"**缺 structured**"升级成"缺 structured **或**
#   structured 比**它对应的 raw**旧"。为什么必须加后半句: 抓取腿今天只选 `rules_json IS NULL`
#   (见 fetch_sub_rules.PENDING_SQL), 所以"raw 被原地刷新"现在不会发生; 但一旦发生 (重抓/修数据),
#   光判"缺 structured"就永远不会重算 → 结构化**停留在旧 raw** (这正是本任务要修的静默漏)。
#   判据用 `structured.merged_at` vs `rules_json.fetched_at` (两者都是 'YYYY-MM-DD HH:MM:SS'
#   文本, 同一台机器同一时区写出 → **字典序 = 时间序**, 不引入时区换算):
#     · merged_at >= fetched_at → structured 是在这份 raw 之后建的 ⇒ 对应;
#     · merged_at <  fetched_at → raw 是之后才刷新的 ⇒ **重算**。
#   实测线上今天该式为真的行数 = **0** (所有 structured 都是在这份 raw 之后建的), 所以
#   这次升级**不产生额外回填量**, 只是把"未来 raw 一变就自动跟上"变成结构保障。
STRUCT_STALE_SQL = (
    "NOT jsonb_exists(rules_json, 'structured') "
    "OR (rules_json->'structured'->>'merged_at') < (rules_json->>'fetched_at')")
STRUCT_PENDING_SQL = "rules_json IS NOT NULL AND (" + STRUCT_STALE_SQL + ")"
# 一次性收敛判据 (2026-09-18 改码表): structured.unmapped 非空 = 改码表之前落的未映射长尾。
#   ⚠️ 同样避开 ? 操作符 (用 jsonb_exists / -> 形式); 空数组用 coalesce 兜底。
UNMAPPED_PENDING_SQL = (
    "rules_json IS NOT NULL AND jsonb_exists(rules_json, 'structured') "
    "AND jsonb_array_length(coalesce(rules_json->'structured'->'unmapped', '[]'::jsonb)) > 0")
# 提案池收敛判据 (2026-09-18 任务B): structured.proposed 非空的行。只重写这些 ——
#   全表 15.8 万行逐行 UPDATE 不值当 (与 --unmapped/--scope 同一思路)。注意"升格"也
#   只会发生在这些行 (升格的前提就是 LLM 给过提案), 所以这一支覆盖了任务B 的全部变化。
PROPOSED_PENDING_SQL = (
    "rules_json IS NOT NULL AND jsonb_exists(rules_json, 'structured') "
    "AND jsonb_array_length(coalesce(rules_json->'structured'->'proposed', '[]'::jsonb)) > 0")

# ── 改码表: **det → canonical**（owner 2026-09-18 批准；唯一真源）────────────────
# 左 = det（sub_rules_map.PHRASE_MAP 的确定性猜测，实测只有 17 个取值 + scope）；
# 右 = (落点组, canonical code)。落点组: bans / topic_bans / process / notes /
#      scope（写 scope.text）/ skip（**保持旧行为不落**，见 scope 那条注释）。
# 纪律（比表更重要）:
#   ① short_name 永远只是**证据文本**，不做 code（它落 evidence 字段，原文另存 raw）；
#   ② LLM 复核是**闭集**（sub_rules_map.CANONICAL_ENUM），越界一律置空 + 计数。
# 穷举守卫: tests/test_rules_leg.py 用 RM.PHRASE_MAP 反推 det 集合，与本表**逐键比对**。
DET_CANONICAL = {
    # det              (组, canonical)                     实测条数 (2026-09-18 业务机)
    "no_selfpromo": ("bans", "no_selfpromo"),            # 27,030
    "behaviour_soft": ("notes", "be_civil"),             # 21,717  原文全是 Be civil/respectful
    "no_links": ("bans", "no_links"),                    # 12,358
    "no_nsfw_content": ("topic_bans", "no_nsfw"),       # 10,550
    "no_low_effort": ("bans", "no_low_effort"),          # 10,414
    "title_format": ("process", "title_format_required"),  # 7,796
    "no_reposts": ("bans", "no_reposts"),                # 7,795
    "flair_required": ("process", "flair_required"),     # 4,404
    # 不是 code: no_politics 是**话题值**本身 -> topic_bans 里 code=politics
    "no_politics": ("topic_bans", "politics"),           # 4,331
    # 不是 sub 规则: Reddit **全站**规则 -> notes 的 sitewide 标, 不进 code/topic_bans
    "reddit_wide": ("notes", "sitewide"),                # 4,322
    # 3 合 1: 卖 / 求 / 服务要约 -> no_soliciting
    "no_selling": ("bans", "no_soliciting"),             # 3,790
    "no_soliciting": ("bans", "no_soliciting"),          # 3,157
    "no_service_offers": ("bans", "no_soliciting"),      # 48
    "megathread_required": ("process", "megathread_required"),  # 2,040
    "approval_required": ("process", "approval_required"),      # 1,120
    "no_dm": ("bans", "no_dm"),                          # 1,006
    "no_piracy": ("topic_bans", "no_piracy"),            # 805
    # 第 18 个 det —— **2026-09-18 任务B: owner 决定落**（原来是 ("skip","scope"), 只记账）。
    # 实测: det=scope 的规则 15,596 条 / 14,306 个 sub（其中 498 个已由 LLM 落过 scope）。
    # 落点 = structured.scope = {"text": <原文标题, 落库前截到 SCOPE_TEXT_MAX 字>} ——
    #   形状沿用冻结文档 §2.0（scope 键早已存在, 本轮**没有新增键**）, 与 LLM 给的
    #   code=scope 走**同一条分支**（code == "scope" -> scope_text）。
    # 消费方影响实测: outreach_advice 的 agent 任务书多一行「- 话题范围: …」, 单行 ≤200 字。
    "scope": ("scope", "scope"),
}
GATE_MAP = {"gate_account_age": "min_account_age_days", "gate_karma": "min_karma"}
# scope.text 的**落库截断上限**（2026-09-18 任务B）。为什么必须截: det=scope 落进来的是
#   社区规则**标题原文**（69,690 种自由文本, 实测最长几百字）, 而这一行会进消费方
#   outreach_advice 的 agent 任务书 —— 不截断等于让版规标题把 few-shot 挤掉。
#   三级一致: 本处 200（写库）≤ outreach_advice.DRAFT_RULE_EXCERPT 300（rules_view）,
#   提示词再截 200（_add_rules_brief）。守卫见 tests/test_rules_leg.py B4。
SCOPE_TEXT_MAX = 200
# ── scope 复核闸门 (owner 2026-09-18 方案②; fail-closed) ────────────────────
# 判据来源: scripts/llm_review_sub_rules.py --scope-review 把每条候选 scope.text 判成
#   keep/drop 落 sub_scope_llm; 这里**只认 keep**。
# 为什么必须 fail-closed (而不是"没复核也先落"): 已落的 14,459 行里 1,597 行 (11%) 不是
#   话题范围陈述, 而它们**全都过了 det 映射那一关** —— 光靠确定性判据挡不住, 只有复核能挡。
#   所以"没有 keep 判定"一律**不落**, 已有值也会被清掉 (不留脏值)。
#   代价: 新 sub 要等一次复核跑完才有 scope (可接受; 额度与花费见 --scope-review 的输出)。
SCOPE_VERDICTS = ("keep", "drop")
SCOPE_REVIEW_TABLE = "sub_scope_llm"


def _ck(name) -> str:
    """sub 名查表的**归一键** (大小写不敏感)。

    2026-09-19 (大小写漂移修复): 闸门原来写的是 scope_by_sub.get(nm) —— **精确大小写**。
    DQ3 把 sub_catalog.display_name 归一到真实大小写 (audioai -> AudioAI) 时**漏同步**
    sub_scope_llm/sub_rule_llm, 于是:
      · 复核过的 keep 行**查不到** → 被判"未复核" → 已落的 scope 被**清空**
        (上次只靠"先 review 后 merge"的执行顺序侥幸躲过);
      · LLM 规则同样查不到 → 该 sub 的判定整条丢失。
    为什么归一点在 **Python 侧**: 复核表是**一次读进内存按 sub 分组**的 (逐 sub 查
    15.8 万行会 O(n²) 卡死), 查表就是 dict 取值 —— 所以键必须在这里归一。
    SQL 侧 (ops_check 的脏值判定) 用 lower() 是**同一口径**。
    """
    return str(name or "").strip().lower()


LLM_RULE_SQL = ("SELECT sub, short_name, COALESCE(code,''), COALESCE(applies_to,''), "
                "COALESCE(enforcement,''), COALESCE(policy,''), "
                "COALESCE(evidence,''), COALESCE(proposed_code,''), "
                "COALESCE(confidence,'') FROM sub_rule_llm")


def load_llm_gate(rows) -> dict:
    """sub_rule_llm 行 -> {归一键: {short_name: (...)}} (纯函数, 可单测)。"""
    out: dict = {}
    for r in rows:
        out.setdefault(_ck(r[0]), {})[r[1]] = tuple(r[2:])
    return out


def load_scope_gate(rows) -> dict:
    """sub_scope_llm 行 -> {归一键: {scope_text: verdict}} (纯函数, 可单测)。

    fail-closed: verdict 为空的行**不入闸** (读不到判定 != 判 keep)。
    """
    out: dict = {}
    for r in rows:
        if r[2]:
            out.setdefault(_ck(r[0]), {})[r[1]] = r[2]
    return out


def _load_subs_file(path: str) -> tuple:
    """读 --subs-file: 每行 `display_name` 或 `sub<TAB>short_name` (后者只取第一列)。

    去重 + 小写 (与 SQL 的 lower(display_name) 对齐); 空行/注释行跳过。
    """
    out = []
    seen = set()
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            nm = ln.split("\t")[0].strip().lower()
            if not nm or nm.startswith("#") or nm in seen:
                continue
            seen.add(nm)
            out.append(nm)
    return tuple(out)


def resolve_rule(sn: str, desc: str, row) -> dict:
    """一条规则的四步选码 (① LLM 过闭集 ② det→canonical ③ LLM 优先 ④ 提案升格)。

    **build_structured 与 scope_candidate 同源调用本函数** —— 保证"复核的候选"逐字等于
    "merge 会落的值"; 各抄一份判据 = 两份迟早分叉 (复核了 A 却落了 B, 且没人看得出来)。
    ④ 提案升格 (2026-09-18 任务B): 上一轮 LLM 因为闭集里没这个概念, 把建议写进了
       proposed_code; 闭集扩了之后**不必再花钱重跑 LLM** —— merge 读库时把"已经是闭集内
       code 的提案"直接当 code 用 (证据门同一支: content_type_restricted 必须有形式词)。
       ⚠️ 只在 ① LLM 选了 code / ② det 有映射 **都没有** 时才升格: 有 det 映射的按 det 走
       (确定性优先, 不让提案覆盖已登记的概念)。
    返回 dict: det / detcode / c_det / raw_llm / llm_code / raw_prop / prop_canon /
              prop_code / promoted / code / via_llm / registered / off_enum
    code == "" 表示落不了 (未登记 det, 或正则完全没认出)。
    """
    det = RM.map_one(sn, desc)
    raw_llm = (row[0] if row else "") or ""
    llm_code = RM.canon_code(raw_llm)
    detcode = det.get("code") or ""
    c_det, registered = "", True
    if detcode:
        dest = DET_CANONICAL.get(detcode)
        if dest is None:
            registered = False
        elif dest[0] != "skip":
            c_det = dest[1]
    # ── ④ 提案升格 (2026-09-18 任务B) ──
    raw_prop = (row[5] if row and len(row) > 5 else "") or ""
    prop_canon = RM.canon_proposal(raw_prop)      # 同义提案名收敛 (如 no_ai_content)
    prop_code = RM.canon_code(prop_canon)         # 非空 = 这条提案已经是闭集内的 code
    # 证据门 (**单一真源** sub_rules_map.EVIDENCE_GATES/evidence_ok):
    #   受门 code = content_type_restricted / no_ai_generated_content / no_automated_engagement。
    #   2026-09-18 任务C: 从"只判 ctr"改成**遍历门表** —— 新增受门 code 只改 sub_rules_map 一处。
    #   拿不出证据词 → prop_code 置空 = **不升格** (提案照旧留在 proposed, 见下面的落池分支)。
    if prop_code and not RM.evidence_ok(prop_code, (row[4] if row else "") or "", sn):
        prop_code = ""
    promoted = False
    if llm_code:
        code, via_llm = llm_code, True
    elif c_det:
        code, via_llm = c_det, False
    elif prop_code:
        code, via_llm, promoted = prop_code, True, True
    else:
        code, via_llm = "", False
    return {"det": det, "detcode": detcode, "c_det": c_det, "raw_llm": raw_llm,
            "llm_code": llm_code, "raw_prop": raw_prop, "prop_canon": prop_canon,
            "prop_code": prop_code, "promoted": promoted, "code": code, "via_llm": via_llm,
            "registered": registered, "off_enum": bool(raw_llm) and not llm_code}


def scope_candidate(raw: list, llm_lookup: dict) -> tuple:
    """该 sub **会**写进 scope.text 的候选 + 它的说明上下文 (供复核); 没候选 → (None, None)。

    ⚠️ 与 build_structured 的落点**同源** (都走 resolve_rule 的 code == "scope" 分支):
       复核的对象必须是"真要落库的那一行文本", 不能是另算的一个近似值。
    ⚠️ 它**不看**复核结果 (这是"候选"不是"结论") —— 闸门在 build_structured 里。
    """
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        sn = (r.get("short_name") or "")[:200]
        desc = r.get("description") or ""
        row = (llm_lookup or {}).get(sn)
        if resolve_rule(sn, desc, row)["code"] != "scope":
            continue
        ev = ((row[4] if row else "") or "") or sn   # 与 build_structured 的 ev 同式
        return ev[:SCOPE_TEXT_MAX], desc
    return None, None


def build_structured(raw: list, cat_submit: str, cat_desc: str, llm_lookup: dict,
                     stats: dict | None = None, scope_review: dict | None = None) -> tuple[dict, Counter]:
    """纯函数: 一个 sub 的 raw 规则 + 三源文本 + 该 sub 的 LLM 复核行 → structured。

    **不碰 DB、不读 argv** —— tests/test_rules_leg.py 的动态腿直接喂假行调它（真跑）。
    llm_lookup: {short_name: (code, applies_to, enforcement, policy, evidence,
                            proposed_code, confidence)}
    stats: 可变计数器（调用方传入; 见 counters 的键 —— 证据/验收用）。
    """
    S = stats if stats is not None else {}

    def _bump(k: str, n: int = 1) -> None:
        S[k] = S.get(k, 0) + n

    st = {k: [] for k in ("bans", "topic_bans", "process", "content_form")}
    notes, proposed, by, disagreements, unmapped = [], [], {}, [], []
    # 2026-09-15 (P4-③): gates_stated = 「归档说有门槛但**没给数值**」的键。
    #   原先直接往 gates 里写**字面量字符串 "stated"** → schema 里 gates.* 应是 int|null,
    #   混进字符串后每个消费方都得特判; 而那段"清理"逻辑只遍历已拿到真值的键, 属**死代码**,
    #   stated 从来没被清掉。现在移到这里: 信息不丢、gates.* 类型干净。
    #   纪律不变: 「有门槛但无数字」!= 「没有门槛」→ 消费侧必须显示**未知**。
    _scope_seen = False        # 第一条 det/LLM=scope 规则 (复核闸门 + 同源不变量, 见下)
    scope_text, gates, gates_stated = None, {"min_account_age_days": None,
                                             "min_karma": None,
                                             "min_comment_karma": None,
                                             "min_link_karma": None,
                                             "selfpromo_ratio_pct": None,
                                             "negative_karma_moderated": None}, []
    code_subs: Counter = Counter()
    for r in raw:
        if not isinstance(r, dict):
            continue
        _bump("rules")
        sn = (r.get("short_name") or "")[:200]
        desc = r.get("description") or ""
        row = llm_lookup.get(sn)
        # ── ①②③ 走**同源**选码 (resolve_rule) —— scope_candidate 用的是同一支 ──
        _rr = resolve_rule(sn, desc, row)
        det, raw_llm, llm_code = _rr["det"], _rr["raw_llm"], _rr["llm_code"]
        detcode, c_det, code, via_llm = (_rr["detcode"], _rr["c_det"], _rr["code"],
                                         _rr["via_llm"])
        # ── ① LLM code 过 canonical 闭集（越界 → 置空 + 计数 + 落 disagreements）──
        if _rr["off_enum"]:
            _bump("llm_code_off_enum")
            S.setdefault("llm_off_enum_codes", Counter())[raw_llm] += 1
            disagreements.append({"short_name": sn, "det": detcode,
                                  "llm": raw_llm, "out_of_enum": True})
        # ── ② det → canonical（改码表; 未登记 = fail-closed 落 unmapped）──
        if detcode and not _rr["registered"]:
            _bump("det_unregistered")
            S.setdefault("det_unregistered_kinds", Counter())[detcode] += 1
            unmapped.append({"short_name": sn, "det": detcode})
            continue
        # ── 提案池记账 · 受门码被证据门拦下 (**必须在下面的 if not code: continue 之前**) ──
        # 2026-09-18 任务C (owner 明令"拿不出证据词 **不落码、留 proposed**"):
        #   受门三码 (content_type_restricted / no_ai_generated_content /
        #   no_automated_engagement) 的提案按定义**没有别的 code** (llm_code 与 det 都空) ——
        #   若把这条记账留在下面那条 prop 分支里, 它会先被 if not code: continue 吞掉,
        #   于是"某 sub 想要 ctr/AI 码但原文拿不出证据词"在池里**永远看不见**, 只剩一个总数。
        #   提到这里 = 逐 sub 可见, 且与 proposal_evidence_blocked 计数一一对应 (反查见 doc §2.9)。
        prop = _rr["prop_canon"]
        _prop_gated_blocked = bool(prop) and not _rr["prop_code"] and prop in RM.CANONICAL_CODES
        if _prop_gated_blocked:
            _bump("proposal_evidence_blocked")
            proposed.append(prop)
        # ── ③ 选码: LLM(已是 canonical) 优先, 否则 det 映射 ──
        if not code:
            # 既没有 LLM code、det 也落不了: **保持旧行为**（不写进 unmapped —— 这批是
            # "正则完全没认出"的自由文本, 实测 9.4 万条, 塞进 unmapped 会把该字段变垃圾箱）。
            if detcode == "scope":
                _bump("scope_not_placed")
            else:
                _bump("det_none_not_placed")
            continue
        _bump("placed_llm" if via_llm else "placed_det")
        applies = row[1] if row else det.get("applies_to") or "unknown"
        enf = row[2] if row else "unknown"
        policy = (row[3] if row else "unknown") or "unknown"
        ev = (row[4] if row else "") or sn      # short_name 只是**证据文本**
        # ── 提案池 (2026-09-18 任务B): 同义拼法收敛 + **已升格成 code 的不再重复进池** ──
        # 旧行为 = 原样抄 row[5] → no_ai_content / no_ai_generated_content 各算一个提案,
        #   而"已经是闭集内 code 的提案"(如 content_type_restricted) 也混在提案池里,
        #   让"闭集外残留"永远反查不干净。现在: canon_proposal 收敛拼法; prop_code 非空
        #   = 它已经是 code → 不进提案池 (还进池就说明没落成 code)。
        if prop and _rr["prop_code"]:
            _bump("proposal_promoted" if _rr["promoted"] else "proposal_absorbed")
        elif prop and not _prop_gated_blocked:
            # 闭集**外**的新提案 → 进池 (受门码证据不足的那一类已在上面的提前记账里落池, 不重复)。
            proposed.append(prop)
        if c_det and llm_code and c_det != llm_code:
            disagreements.append({"short_name": sn, "det": c_det, "llm": llm_code})
        item = {"code": code, "applies_to": applies, "enforcement": enf,
                "evidence": ev[:200]}
        by[code] = "llm" if via_llm else "rules_api"
        grp = RM.CODE_GROUP.get(code)
        if code == "scope":
            # 2026-09-18 任务B: det=scope 与 LLM 的 code=scope 落**同一条**分支。
            # 一个 sub 有多条 scope 规则时只留**第一条**(不叠加); 截到 SCOPE_TEXT_MAX,
            # 防版规标题(自由文本)把消费方的 agent 任务书撑爆。
            # 2026-09-18 任务A(方案②): **fail-closed 闸门** —— 只有复核判 keep 才落。
            #   未复核 / verdict 越界 → 不落; 判 drop → 不落(旧值由 --scope 的新旧值比较清掉)。
            #   三档计数分开报, 让"为什么没落"可核对, 也让回归看得见 (未复核数突然涨 = 没跑复核)。
            # ⚠️ "_scope_seen" 是**同源不变量**的支点: 第一条候选判 drop 之后**不给后面的候选
            #   机会** —— 这样"候选"(scope_candidate 返回的那一条) 与 "落的值" 永远一一对应;
            #   若允许顺延, 复核表里判 drop 的第一条会被后面的 keep 悄悄替代, 复核就白做了。
            if _scope_seen:
                continue
            _scope_seen = True
            _cand = ev[:SCOPE_TEXT_MAX]
            _v = (scope_review or {}).get(_cand)
            if _v == "keep":
                scope_text = _cand
                _bump("scope_text_set")
            elif _v == "drop":
                _bump("scope_text_dropped")
            else:
                _bump("scope_text_unreviewed")
            continue
        if grp == "bans":
            item["policy"] = policy
            st["bans"].append(item)
        elif grp == "topic_bans":
            st["topic_bans"].append(item)
        elif grp == "process":
            st["process"].append(item)
        elif grp == "content_form":
            # 2026-09-18 任务C: ctr 的独立组 (组归属由 sub_rules_map.CTR_GROUP 单点决定 ——
            #   这里**不写死 code 名单**, 只按 RM.CODE_GROUP 分派; 未知组 fail-closed 走 notes)。
            st["content_form"].append(item)
        elif grp == "gates":
            # 2026-09-15 (P4-③): 只登记「有这个门槛」, **不写字符串占位**
            # 注意: gates_stated 收的是 **code**(gate_karma), 不是字段名(min_karma) ——
            # 与文档契约一致 (outreach_advice.rules_view docstring: "归档说'有门槛'
            # 但没给数值的 **code**"; mcp_server docstring 也是 gates{gate_*} 并列)。
            # 写成字段名会让消费侧比对不上 → **静默丢信息**(2026-09-15 预览实测抓到)。
            gates.setdefault(GATE_MAP[code], None)
            if code not in gates_stated:
                gates_stated.append(code)
            item["policy"] = policy
            st["bans"].append(item)
        elif grp == "notes":
            notes.append(code)
        else:
            # ★fail-closed (2026-09-18 任务C): 分派**不认**这个组 = 形状漂移 (有人加了组却没
            #   同步本函数 / STRUCTURED_KEYS / doc §2.4/§2.1)。旧行为是静默塞进 notes ——
            #   那会让"流程要求/形式限制"被当成"记录但不产判定", 消费方静默少一类约束。
            #   这里直接炸: 落库停住, 漂移立刻可见 (接力腿会红, 而不是悄悄写脏数据)。
            raise AssertionError(
                "structured 未登记的分组 %r (code=%r) —— 加组必须同步: build_structured 分派 + "
                "STRUCTURED_KEYS + doc §2.0/§2.1/§2.4 + tests/test_rules_leg.py" % (grp, code))
        code_subs[code] += 1
    # ── DQ2 (2026-09-19, 数据质量②): raw 为空时用**分析腿**兜底填 structured ──
    # 现象 (r/petsitting, 实测): rules_json.raw = [] (规则 API 没返回任何规则) →
    #   structured.bans = [] ; 而**同一行**的 rule_flags = 'no_selfpromo,read_the_faq'
    #   (分析腿从 submit_text 抽到的, rules_source=submit_text)。两列**互相矛盾**:
    #   消费侧 (outreach_advice) 读 structured 报 rules.available=false 说"本社区暂无
    #   规则归档", 运维读 rule_flags 却看到 no_selfpromo —— 谁也说不清该信哪个。
    # 判据 (owner 定调): **structured 是 canonical** → 缺的信息要**补进 structured**,
    #   而不是让两列长期并存。submit_text 里"Please no work/job offers, advertising
    #   your company…"确实是本社区的规则, 只是不在 rules API 数组里 —— 所以这是
    #   **merge 的漏**, 不是数据源没有。
    # 范围 (最小侵入): 只在 raw **一条对应分组条目都没给出**时才兜底 (st[grp] 空),
    #   只补**已登记组**的 canonical code (未登记 = fail-closed 不补, 与主循环一致),
    #   来源写进既有的 `by` 字典 (值 'submit_text'), 不新增 structured 顶层键。
    if not st["bans"]:
        _fb_txt = (cat_submit or "").strip() or (cat_desc or "").strip()
        if _fb_txt:
            try:
                _fb = SR.analyze(_fb_txt, "submit_text")
                _fb_flags, _fb_bad = SR.canon_flags(list(_fb.get("flags") or []))
                _fb_ev, _fb_evbad = SR.canon_evidence(_fb.get("evidence") or {})
            except Exception as _e:  # noqa: BLE001 — 兜底失败不该让整行 merge 失败
                print("[merge] submit_text 兜底分析失败: %r" % (_e,))
                _fb_flags, _fb_ev = [], {}
            for _c in _fb_flags:
                _grp = RM.CODE_GROUP.get(_c)
                if _grp not in ("bans", "topic_bans", "process", "content_form"):
                    continue          # 未登记组/非分组码 → 不补 (fail-closed)
                if any(x.get("code") == _c for x in st[_grp]):
                    continue
                st[_grp].append({
                    "code": _c, "applies_to": "unknown",
                    # 分析与 LLM 复核都不在手上 → 程度**不猜**, 一律 unknown
                    "enforcement": "unknown", "policy": "unknown",
                    "evidence": str(_fb_ev.get(_c) or "")[:200],
                })
                by[_c] = "submit_text"
                _bump("submit_text_fallback")
    # ── 数值门槛：**三源合并 + 冲突取严**（2026-09-14 实测结论）──
    # 为什么必须三源：r/fashionreps 的 "account MUST be over 30 days" **只在 submit_text
    # （版主须知）里**，规则数组里压根没有（数组里有的是 "14 day ban" 这种**处罚时长**）。
    # 两者互补而非冗余 —— 只从数组抽会把账号门槛整类丢掉。三源各自标 by；冲突**取更严**
    # （如两源都给 min_account_age_days → 取最大值），否则后写的会抹掉更严的那个。
    def _num(text, src):
        if not (text or "").strip():
            return {}
        r_ = SR.analyze(text, "submit_text")
        return {k: (r_[k], src) for k in ("min_account_age_days", "min_karma",
                                          "selfpromo_ratio_pct")
                if r_.get(k) is not None}

    ary_txt = " ".join((r.get("short_name") or "") + " " + (r.get("description") or "")
                       for r in raw if isinstance(r, dict))
    srcs = [_num(ary_txt, "rules_api"),
            _num(cat_submit, "submit_text"),     # ← 列上的值（修复点：原来读 d.get(...) 恒为空）
            _num(cat_desc, "description")]
    gates_by = {}
    for s_ in srcs:
        for k, (v, src) in s_.items():
            cur = gates.get(k)
            if isinstance(cur, int) and isinstance(v, int):
                if v > cur:                      # 取更严
                    gates[k], gates_by[k] = v, src
            elif cur is None:
                gates[k], gates_by[k] = v, src
    # 2026-09-15 (P4-③): 拿到真值 → 从 gates_stated 摘掉 (它不再是"未知")。
    if gates_by:
        # 拿到真值 → 摘掉对应 code (gates_by 的键是**字段名**, 要经 GATE_MAP 反查)
        gates_stated[:] = [c for c in gates_stated
                           if GATE_MAP.get(c) not in gates_by]
    # ── 2026-09-15 (P4-①): 合并语义改为 **按 code 收敛 + 具体优先** ──
    #   旧键 (code, applies_to) **太细**: 同一 code 的 both 与 post 两条会**都留下**,
    #   消费侧拿到的是**互相矛盾的策略**。实测(2026-09-15): 同 code 多 applies_to 的
    #   sub 有 **225** 个, 其中策略**真矛盾**的 **49** 个。
    #   实测 r/SaaS: no_selfpromo = both:banned + post:conditional ——
    #   而验收 §三.2 要求它得出 **conditional**; 旧的"键内取最严"给不出这个结果
    #   (both 那条永远单独存活, 消费侧只能自己猜该信哪条)。
    #   新规则(定死): 同一 code 只留一条 —— **applies_to 更具体者优先**
    #   (post/comment > both > unknown), 同具体度再按 policy 取最严。
    #   语义依据: 「这里允许发博客」比「一般不允许推广」更具体; 具体优先于泛化是版规常规。
    _SEV = {"banned": 3, "conditional": 2, "allowed": 1, "unknown": 0, "": 0}
    _SPEC = {"post": 2, "comment": 2, "both": 1, "unknown": 0, "": 0}
    _dedup: dict = {}
    for it in st["bans"]:
        key = it["code"]
        old = _dedup.get(key)
        if old is None:
            _dedup[key] = it
            continue
        _ns = _SPEC.get(it.get("applies_to", ""), 0)
        _os = _SPEC.get(old.get("applies_to", ""), 0)
        if _ns > _os or (_ns == _os and
                         _SEV.get(it.get("policy", ""), 0) > _SEV.get(old.get("policy", ""), 0)):
            _dedup[key] = it
    st["bans"] = list(_dedup.values())
    structured = {"bans": st["bans"], "topic_bans": st["topic_bans"],
                  "scope": {"text": scope_text} if scope_text else None,
                  "process": st["process"], "content_form": st["content_form"],
                  "gates": gates,
                  "gates_stated": sorted(gates_stated),   # P4-③: 「有门槛无数值」
                  "notes": notes,
                  "by": by, "disagreements": disagreements[:20],
                  "unmapped": unmapped[:20], "proposed": sorted(set(proposed)),
                  "merged_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _extra = set(structured) - set(STRUCTURED_KEYS)
    assert not _extra, "structured 键未登记: %s (登记后才能固化形状)" % sorted(_extra)
    # unmapped 数组每行截到 20 条（形状没变）；总数由调用方打印，**截断可见**。
    S["unmapped_written"] = S.get("unmapped_written", 0) + min(len(unmapped), 20)
    S["unmapped_total_uncapped"] = S.get("unmapped_total_uncapped", 0) + len(unmapped)
    return structured, code_subs


def main() -> int:
    _ap = argparse.ArgumentParser(description="merge rules -> rules_json.structured")
    _ap.add_argument("--dry", action="store_true", help="only compute, do not write")
    _ap.add_argument("--only-new", action="store_true",
                     help="only rows missing structured (relay stage-6 pairing leg)")
    _ap.add_argument("--unmapped", action="store_true",
                     help="only rows whose structured.unmapped is non-empty (one-shot tail convergence)")
    _ap.add_argument("--proposed", action="store_true",
                     help="only rows whose structured.proposed is non-empty (2026-09-18 任务B:"
                          " 提案池收敛 + 提案升格; 新旧值相同则跳过)")
    _ap.add_argument("--subs-file", default="",
                     help="只处理该文件列出的 sub (每行 display_name 或 sub<TAB>short_name);"
                          " 任务A 复跑 LLM 之后把新结果落进 structured 用")
    _ap.add_argument("--scope", action="store_true",
                     help="scope 的补写 + 清理: 只写**复核判 keep**的候选, 并清掉被判 drop 的旧值"
                          " (rows with structured; 新旧值相同则跳过)")
    A = _ap.parse_args()
    dry, only_new, only_unmapped = bool(A.dry), bool(A.only_new), bool(A.unmapped)
    only_scope, only_proposed = bool(A.scope), bool(A.proposed)
    only_subs_file = (A.subs_file or "").strip()
    from vibedollar_v2.pipeline import metrics as M    # 延迟到 main: 让本模块可被测试 import
    from vibedollar_v2.pipeline import post_store as PS
    from vibedollar_v2.pipeline import sub_rules_lock as LK
    # ── 互斥锁 (2026-09-18 P0; fail-closed) ──────────────────────────────────
    # 本脚本是 sub_catalog 的**写者**, 与阶段6 / fetch_sub_rules / sub_rules --missing
    # 是同一条链上的并发写入者。取不到锁 = **拒绝继续** (明确报错 + 退出码 9), 不等待、不绕过。
    # --dry 不写库 → 不占锁 (否则只读演练会把接力挡在门外)。
    lk = None
    if not dry:
        try:
            lk = LK.acquire("merge_sub_rules")
        except LK.LockHeld as e:
            return LK.refuse("merge_sub_rules", e)
    c = M._conn()
    try:
        # 2026-09-18 P0: 本脚本用 metrics._conn() (不走 post_store.init_tables) → 新列必须
        #   **显式**补, 否则第一次写 analyzed_raw_hash 就 column does not exist。
        #   失败 = fail-closed 退出 (宁可这条腿红着停, 也不要半途写一半)。
        if not PS.ensure_rules_columns(c):
            print("❌ analyzed_raw_hash 列未就绪 (DDL 未成功) —— 本次 merge 退出, 不写半个结果")
            return 2
        # ⚠️ 2026-09-14 修复（静默降级）：submit_text / description 在**列**上，不在 rules_json 里。
        # 之前只 SELECT rules_json → "三源合并"实际退化成单源（gates 全空）且**不报错**；
        # 是黄金样例（fashionreps 应有 min_account_age_days=30）把这个静默降级逮出来的。
        _where = "WHERE rules_json IS NOT NULL"
        _params: tuple = ()      # 只有 --subs-file 的 IN 列表会用到 (其余模式无参数)
        if only_new:
            # ★单一真源 = STRUCT_STALE_SQL (与上面常量同源; 改判据只改那一处)
            _where += " AND (" + STRUCT_STALE_SQL + ")"
        elif only_unmapped:
            _where += (" AND jsonb_exists(rules_json, 'structured')"
                       " AND jsonb_array_length(coalesce(rules_json->'structured'->'unmapped',");
            _where += " '[]'::jsonb)) > 0"
        elif only_subs_file:
            # 任务A 复跑后的定向重算: 只碰这些 sub (IN 列表来自文件, 一次性 Seq Scan,
            #   不是每行一次)。空文件 = 不选任何行 (fail-closed, 不误伤全表)。
            _names = _load_subs_file(only_subs_file)
            print("--subs-file %s: 载入 %d 个 sub" % (only_subs_file, len(_names)))
            if not _names:
                _where += " AND false"
            else:
                _where += " AND lower(display_name) IN ("
                _where += ",".join("?" for _ in _names) + ")"
                _params = tuple(_names)
        elif only_proposed:
            _where += (" AND jsonb_exists(rules_json, 'structured')"
                       " AND jsonb_array_length(coalesce(rules_json->'structured'->'proposed',"
                       " '[]'::jsonb)) > 0")
        elif only_scope:
            # 2026-09-18 任务B: scope 的空行。JSON null 与"键不存在"都要算空 ——
            #   jsonb -> 'scope' 对不存在的键给 SQL NULL, 对 JSON null 给 jsonb 'null'。
            # 2026-09-18 任务A(方案②): **不再只选空行** —— 判 drop 的行必须能被清掉,
            #   否则脏值永远留在库里 (线上 14,459 行非空 scope 就是这么攒出来的)。
            #   选中所有有 structured 的行, 靠"新旧值比较"跳过无变化者 → 只有真变化才写库
            #   (实测仍是约 1.6k 次写入, 不是 15 万次无效 UPDATE)。
            _where += " AND jsonb_exists(rules_json, 'structured')"
        # ⚠️ 2026-09-18 实测修复 (性能, 不是语义): 回写必须按 **主键 id** 定位。
        #   原来按 lower(display_name)=? → 该表达式**没有函数索引** → 每行 UPDATE 一次
        #   **全表 Seq Scan**: EXPLAIN 实测 179ms/行 (Rows Removed by Filter: 158,007)
        #   → 合并腿只有 **7 行/秒**。改成 WHERE id=? = Index Scan (sub_catalog_pkey)。
        subs = c.execute("SELECT id, display_name, rules_json, COALESCE(submit_text,''), "
                         "COALESCE(description,'') FROM sub_catalog " + _where,
                         _params).fetchall()
        _mode = (" (--only-new)" if only_new else (" (--unmapped)" if only_unmapped
                 else (" (--proposed)" if only_proposed
                       else (" (--subs-file)" if only_subs_file
                             else (" (--scope)" if only_scope else "")))))
        print("结构化合并: 选中 %d 行%s" % (len(subs), _mode))
        # 一次读全表 LLM 复核结果 → 按 sub 分组（逐 sub 过滤 8,490 行 × 15.8 万会 O(n²) 卡死）
        llm_by_sub = load_llm_gate(c.execute(LLM_RULE_SQL).fetchall())
        # 2026-09-18 任务A: scope 复核结果 = **fail-closed 闸门的数据源**。
        #   表不存在 / 没跑过 --scope-review → 空 dict → 一条 scope 都不落 (这正是预期行为,
        #   不是故障); 所以要**明确打一行**告诉人"为什么 scope 是空的"。
        #   ⚠️ 用 PRAGMA table_info 判存在 (与 ops_check 同一手法): 直接 SELECT 不存在的表在
        #      PgConn 上会中断当前事务, 后面的写就全废。
        scope_by_sub: dict = {}
        try:
            _scols = {r[1] for r in c.execute("PRAGMA table_info(sub_scope_llm)").fetchall()}
        except Exception:  # noqa: BLE001
            _scols = set()
        if not _scols:
            print("⚠️ 无 %s 表 → scope **一律不落** (fail-closed); "
                  "先跑 python scripts/llm_review_sub_rules.py --scope-review"
                  % SCOPE_REVIEW_TABLE)
        else:
            # 归一键 (_ck) 在这里统一: 复核表里的 sub 可能与 catalog 差**大小写**
            #   (DQ3 漏同步的那批) —— 不归一 = 已复核的行被判"未复核" → 清空。
            scope_by_sub = load_scope_gate(c.execute(
                "SELECT sub, scope_text, COALESCE(verdict,'') FROM sub_scope_llm").fetchall())
            print("scope 复核结果载入 %d 行 / %d 个 sub (keep 才落, 其余不落)"
                  % (sum(len(v) for v in scope_by_sub.values()), len(scope_by_sub)))
        code_subs: Counter = Counter()
        stats: dict = {}
        written = 0
        _skipped_unchanged = 0
        _t0 = time.time()      # P4-⑤: 进度输出的基准时刻
        for _sid, nm, rj, cat_submit, cat_desc in subs:
            d = rj if isinstance(rj, dict) else json.loads(rj)
            raw = d.get("raw") or []
            structured, _cs = build_structured(raw, cat_submit, cat_desc,
                                               llm_by_sub.get(_ck(nm)) or {}, stats,
                                               scope_review=scope_by_sub.get(_ck(nm)) or {})
            code_subs.update(_cs)
            if only_subs_file:
                # 任务A 复跑后的落库判据: **整个 structured 逐键比** (除 merged_at 这个时间戳),
                #   不是只比 proposed —— 因为复跑还会改 code/policy/enforcement/evidence。
                _old = (d.get("structured") or {})
                _new = {k: v for k, v in structured.items() if k != "merged_at"}
                _oldc = {k: v for k, v in _old.items() if k != "merged_at"}
                if _new == _oldc:
                    _skipped_unchanged += 1
                    continue
            if only_proposed:
                # 2026-09-18 任务B: 提案池收敛 —— 新旧 proposed 相同就跳过 (只写真变过的)。
                #   注意"升格"必然改 proposed (提案消失), 所以它一定被选中并写库。
                _old_prop = (d.get("structured") or {}).get("proposed") or []
                if (structured.get("proposed") or []) == _old_prop:
                    _skipped_unchanged += 1
                    continue
            if only_scope:
                # 2026-09-18 任务B: --scope 是**一次性补写 + 清理** —— 没算出 scope 的行不写。
                #   否则 15 万行无效 UPDATE(rules_json 整块重写 + rules_analyzed_at 推到现在),
                #   而这 15 万行本来就没有 scope 可落。只有真变化才落库。
                # 2026-09-18 任务A(方案②): 判据从"新值有没有"升级成"**新旧值是否相同**" ——
                #   判 drop 的行(新值 None / 旧值非空)必须能被真的清掉。
                _old_scope = (d.get("structured") or {}).get("scope")
                if structured.get("scope") == _old_scope:
                    _skipped_unchanged += 1
                    continue
            d["structured"] = structured
            if not dry:
                # ── 2026-09-18 P0: 合并腿**只写 rules_json + 指纹**, 不写 rules_analyzed_at ──
                # 为什么**不写** rules_analyzed_at (这是本次 P0 的根因修复):
                #   那个时间戳的语义是"**分析腿**在这行落过值", 而合并腿原先也在写 now() ——
                #   于是"合并腿把 raw 结构化了、分析腿**从没跑过**"的行被标成"已分析",
                #   分析腿此后再也不会碰它们。线上实测这种**假已分析**行 **3,804 条**
                #   (rules_analyzed_at 非空而 rule_flags/rule_evidence 全空) —— 就是这条链的产物。
                #   分析腿的判据里因此**必须**保留 `rules_analyzed_at IS NULL`
                #   (见 sub_rules.missing_reason 的 no_analysis 分支), 两条一起才是完整修复。
                # 为什么**要写**指纹: 合并腿确实消费了这份 raw (它建了 structured), 指纹列必须
                #   如实记录"结构化对应的是哪一份 raw" —— 与回填脚本的判据 (merged_at>=fetched_at)
                #   互为印证; 且它**不**影响分析腿: 分析腿另有 rules_analyzed_at 这道闸。
                c.execute("UPDATE sub_catalog SET rules_json=?::jsonb, analyzed_raw_hash=? "
                          "WHERE id=?",
                          (json.dumps(d, ensure_ascii=False), RM.raw_fingerprint(d.get("raw")),
                           _sid))
                written += 1
            # 2026-09-15 (P4-⑤): **进度输出** —— 全量 8,505 条原先进程中途**零输出**,
            #   只在最后打一行汇总; 长运行里无法判断"跑到哪 / 是不是卡住了"。
            #   每 500 条一行, 与每 200 条提交**解耦**。
            if written % 200 == 0 and not dry:
                c.commit()
                if written % 500 == 0:
                    _el = time.time() - _t0
                    _rate = written / _el if _el > 0 else 0.0
                    print("  ... 已写 %d/%d (%.0fs, %.0f 条/s, 预计剩余 %.0fs)"
                          % (written, len(subs), _el, _rate,
                             (len(subs) - written) / _rate if _rate > 0 else 0.0),
                          flush=True)
        if not dry:
            c.commit()
        print("合并 sub = %d (写入 %d%s)"
              % (len(subs), written,
                 (", 跳过无变化 %d" % _skipped_unchanged) if only_scope else ""))
        print("")
        print("=== 未映射长尾收敛 (2026-09-18 改码表; 原始计数, 未截断) ===")
        print("  规则条数合计            %d" % stats.get("rules", 0))
        print("  落 canonical (LLM 码)   %d" % stats.get("placed_llm", 0))
        print("  落 canonical (det 映射) %d" % stats.get("placed_det", 0))
        print("  **未登记 det → unmapped %d** (fail-closed; 期望 0)" % stats.get("det_unregistered", 0))
        print("  unregistered det 种类   %s" % dict(stats.get("det_unregistered_kinds") or {}))
        print("  unmapped 写入(每行截 20) %d / 未截断 %d"
              % (stats.get("unmapped_written", 0), stats.get("unmapped_total_uncapped", 0)))
        print("  LLM code 越界(闭集外)   %d %s"
              % (stats.get("llm_code_off_enum", 0),
                 dict(stats.get("llm_off_enum_codes") or {})))
        print("  提案升格为 code (任务B) %d (闭集扩容后不必重跑 LLM; 证据门同一支)"
              % stats.get("proposal_promoted", 0))
        print("  提案已是 code 未重复进池 %d (llm/det 已给出 code)"
              % stats.get("proposal_absorbed", 0))
        print("  提案证据门拦下(不落码, **留 proposed**) %d (受门三码: ctr / AI / 自动化;"
              " 拿不出证据词; 单一真源 sub_rules_map.EVIDENCE_GATES)"
              % stats.get("proposal_evidence_blocked", 0))
        print("  scope.text 落库(复核判 keep) %d (任务B; 每个 sub 只留第一条, 截 %d 字)"
              % (stats.get("scope_text_set", 0), SCOPE_TEXT_MAX))
        print("  scope 复核判 drop 不落     %d (任务A; 已落值会被 --scope 清掉)"
              % stats.get("scope_text_dropped", 0))
        print("  scope 未复核(或 verdict 越界)不落 %d (fail-closed; 必须能对上复核表的行数)"
              % stats.get("scope_text_unreviewed", 0))
        print("  det=scope 仍未落(防线)  %d (改码表之后不可能 > 0)" % stats.get("scope_not_placed", 0))
        print("  det 也认不出(旧行为不落) %d" % stats.get("det_none_not_placed", 0))
        if only_scope:
            print("  --scope 没算出 scope, 跳过不写 %d" % _skipped_unchanged)
        if only_proposed:
            print("  --proposed 提案池无变化, 跳过不写 %d" % _skipped_unchanged)
        if only_subs_file:
            print("  --subs-file structured 无变化, 跳过不写 %d" % _skipped_unchanged)
        print("")
        print("=== 精口径分布表（per-code 的规则条数；canonical 闭集）===")
        for k, v in code_subs.most_common(22):
            print("  %-24s %d" % (k, v))
        print("")
        print("=== 黄金样例 ===")
        for want in ("saas", "3dprinting", "fashionreps"):
            r = c.execute("SELECT rules_json->'structured' FROM sub_catalog "
                          "WHERE lower(display_name)=?", (want,)).fetchone()
            if not r or not r[0]:
                print("  r/%s: (无)" % want)
                continue
            s = r[0] if isinstance(r[0], dict) else json.loads(r[0])
            print("  r/%-14s bans=%s topic=%s scope=%s process=%s notes=%s gates=%s"
                  % (want, [b["code"] for b in s["bans"]][:5],
                     [b["code"] for b in s["topic_bans"]][:4],
                     (s["scope"] or {}).get("text", "")[:28] if s["scope"] else "-",
                     [b["code"] for b in s["process"]][:4], s.get("notes", [])[:4],
                     s["gates"]))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
        if lk is not None:            # ★异常路径也必须释放 (trap 之外的进程内兜底)
            lk.release()


if __name__ == "__main__":
    raise SystemExit(main())
