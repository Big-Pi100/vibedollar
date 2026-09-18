"""合并：`sub_rule_llm`(已回溯清理) + 确定性映射 + 数值门槛 → `rules_json.structured`（冻结版 v1.1）。

产出两样：
  ① 写回 `sub_catalog.rules_json` 的结构化部分（`structured` 键；`raw` 原文不动）
  ② 打印**精口径分布表**（per-code 的 sub 数，替代早期"提及口径"）
字段口径见 docs/sub-rules-schema-v1-20260914.md：bans/topic_bans/scope/process/gates/notes
+ 每条带 applies_to / enforcement / evidence / by；`scope` 映射到 `scope.text`；
`gate_*` 映射进 `gates`；提案池进 `proposed`。
用法（业务机）：/opt/vibedollar/venv/bin/python /tmp/merge_rules_json.py [--dry]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import metrics as M          # noqa: E402
from vibedollar_v2.pipeline import sub_rules_map as RM   # noqa: E402
from vibedollar_v2.pipeline import sub_rules as SR       # noqa: E402

# -- structured 形状 (2026-09-18 线上实测固化) --
#   实测 95,217 行 100% 有 structured: 它是本脚本写进 rules_json 的**嵌套对象**,
#   **不是**顶层键 (冻结文档 §2 的旧示例画在顶层, 已在 §2.0 更正)。
#   守卫: tests/test_rules_leg.py 把本常量 <-> 文档机器可读块 双方比对。
STRUCTURED_KEYS = ("bans", "topic_bans", "scope", "process", "gates", "gates_stated",
                   "notes", "by", "disagreements", "unmapped", "proposed", "merged_at")
# 结构待补判据 (单一真源): 抓取腿刚写的新行没有 structured 键 -> 只增量处理这些。
#   为何不全量跑: 全表 15.8 万行逐行 UPDATE = 每循环十几分钟白烧;
#   而 "raw 变了 structured 没变" 在**只补 pending** 的前提下不可能发生
#   (fetch_sub_rules 只选 rules_json IS NULL, 即从无 raw 的行)。
#   ⚠️ 用 jsonb_exists(..) 而**不是** `jsonb ? 'structured'`: 本脚本经 PgConn 执行,
#      它的 SQLite→PG 桥会把**字符串外**的 `?` 当成参数占位换成 %s (db.py:178)
#      → `rules_json %s 'structured'` 直接语法错。函数形式语义相同且没有 `?`。
STRUCT_PENDING_SQL = ("rules_json IS NOT NULL AND NOT jsonb_exists(rules_json, 'structured')")

_ap = argparse.ArgumentParser(description="merge rules -> rules_json.structured")
_ap.add_argument("--dry", action="store_true", help="only compute, do not write")
_ap.add_argument("--only-new", action="store_true",
                 help="only rows missing structured (relay stage-6 pairing leg)")
_A = _ap.parse_args()
DRY = bool(_A.dry)
ONLY_NEW = bool(_A.only_new)
BANS_GROUPS = {"no_selfpromo", "no_low_effort", "no_links", "no_short_links", "no_reposts",
               "no_selling", "no_fundraising", "no_soliciting", "no_dm", "no_service_offers",
               "no_hate_speech", "no_harassment", "no_trolling", "no_personal_attacks",
               "no_misinformation"}
TOPIC = {"no_nsfw_content", "no_piracy", "no_politics", "no_crime", "no_medical"}
PROC = {"flair_required", "title_format", "approval_required", "megathread_required",
        "spoiler_tag_required", "comment_format_required"}
GATE_MAP = {"gate_account_age": "min_account_age_days", "gate_karma": "min_karma"}

c = M._conn()
try:
    # ⚠️ 2026-09-14 修复（静默降级）：`submit_text` / `description` 在**列**上，不在 rules_json 里。
    # 之前只 SELECT rules_json → "三源合并"实际退化成单源（gates 全空）且**不报错**；
    # 是黄金样例（fashionreps 应有 `min_account_age_days=30`）把这个静默降级逮出来的。
    _where = "WHERE rules_json IS NOT NULL"
    if ONLY_NEW:
        _where += " AND NOT jsonb_exists(rules_json, 'structured')"
    # ⚠️ 2026-09-18 实测修复 (性能, 不是语义): 回写必须按 **主键 id** 定位。
    #   原来按 `lower(display_name)=?` → 该表达式**没有函数索引** (唯一索引 uq_sub_catalog_norm
    #   用的是 lower(btrim(regexp_replace(...))), 与查询表达式不同) → 每行 UPDATE 一次
    #   **全表 Seq Scan**: EXPLAIN 实测 179ms/行 (Rows Removed by Filter: 158,007)
    #   → 合并腿只有 **7 行/秒**; 24,000 行要 57 分钟, 6.3 万行要 2.5 小时。
    #   改成 `WHERE id=?` = Index Scan (sub_catalog_pkey) → 数量级提速, 且语义**完全等价**
    #   (id 就是刚 SELECT 出来的那一行; 归一化唯一索引保证 lower(display_name) 也只命中 1 行)。
    subs = c.execute("SELECT id, display_name, rules_json, COALESCE(submit_text,''), "
                     "COALESCE(description,'') FROM sub_catalog " + _where).fetchall()
    print("结构化合并: 选中 %d 行%s" % (len(subs), "  (--only-new)" if ONLY_NEW else ""))
    llm = {}
    for r in c.execute("""SELECT sub, short_name, COALESCE(code,''), COALESCE(applies_to,''),
                                 COALESCE(enforcement,''), COALESCE(policy,''),
                                 COALESCE(evidence,''), COALESCE(proposed_code,''),
                                 COALESCE(confidence,'')
                          FROM sub_rule_llm""").fetchall():
        llm[(r[0], r[1])] = r[2:]
    code_subs = Counter()
    written = 0
    _t0 = time.time()      # P4-⑤: 进度输出的基准时刻
    for _sid, nm, rj, cat_submit, cat_desc in subs:
        d = rj if isinstance(rj, dict) else json.loads(rj)
        raw = d.get("raw") or []
        st = {k: [] for k in ("bans", "topic_bans", "process")}
        notes, proposed, by, disagreements, unmapped = [], [], {}, [], []
        # 2026-09-15 (P4-③): gates_stated = 「归档说有门槛但**没给数值**」的键。
        #   原先直接往 gates 里写**字面量字符串 "stated"** → schema 里 gates.* 应是 int|null,
        #   混进字符串后每个消费方都得特判; 而那段"清理"逻辑只遍历已拿到真值的键, 属**死代码**,
        #   stated 从来没被清掉。现在移到这里: 信息不丢、gates.* 类型干净。
        #   纪律不变: 「有门槛但无数字」!= 「没有门槛」→ 消费侧必须显示**未知**。
        scope_text, gates, gates_stated = None, {"min_account_age_days": None,
                                                 "min_karma": None,
                                                 "min_comment_karma": None,
                                                 "min_link_karma": None,
                                                 "selfpromo_ratio_pct": None,
                                                 "negative_karma_moderated": None}, []
        for r in raw:
            if not isinstance(r, dict):
                continue
            sn = (r.get("short_name") or "")[:200]
            desc = r.get("description") or ""
            det = RM.map_one(sn, desc)
            row = llm.get((nm, sn))
            code = row[0] if row else ""
            applies = row[1] if row else det.get("applies_to") or "unknown"
            enf = row[2] if row else "unknown"
            policy = (row[3] if row else "unknown") or "unknown"
            ev = (row[4] if row else "") or sn
            prop = row[5] if row else ""
            if prop:
                proposed.append(prop)
            dcode = det.get("code") or ""
            if dcode and code and dcode != code:
                disagreements.append({"short_name": sn, "det": dcode, "llm": code})
            if not code:
                if dcode not in ("", "scope"):
                    unmapped.append({"short_name": sn, "det": dcode})
                continue
            item = {"code": code, "applies_to": applies, "enforcement": enf,
                    "evidence": ev[:200]}
            by[code] = "llm" if row else "rules_api"
            if code == "scope":
                scope_text = scope_text or ev[:200]
                continue
            if code in GATE_MAP:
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
            elif code in BANS_GROUPS:
                item["policy"] = policy
                st["bans"].append(item)
            elif code in TOPIC:
                st["topic_bans"].append(item)
            elif code in PROC:
                st["process"].append(item)
            else:
                notes.append(code)
            code_subs[code] += 1
        # ── 数值门槛：**三源合并 + 冲突取严**（2026-09-14 实测结论）──
        # 为什么必须三源：`r/fashionreps` 的 "account MUST be over 30 days" **只在 submit_text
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
        # (旧版是遍历 gates_by 再判 gates.get(k)=="stated" —— 遍历的全是**已有真值**
        #  的键, 条件永远不成立, 属死代码, 已删。)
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
                      "process": st["process"], "gates": gates,
                      "gates_stated": sorted(gates_stated),   # P4-③: 「有门槛无数值」
                      "notes": notes,
                      "by": by, "disagreements": disagreements[:20],
                      "unmapped": unmapped[:20], "proposed": sorted(set(proposed)),
                      "merged_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S")}
        _extra = set(structured) - set(STRUCTURED_KEYS)
        assert not _extra, "structured 键未登记: %s (登记后才能固化形状)" % sorted(_extra)
        d["structured"] = structured
        if not DRY:
            c.execute("UPDATE sub_catalog SET rules_json=?::jsonb, rules_analyzed_at=now() "
                      "WHERE id=?",
                      (json.dumps(d, ensure_ascii=False), _sid))
            written += 1
        # 2026-09-15 (P4-⑤): **进度输出** —— 全量 8,505 条原先进程中途**零输出**,
        #   只在最后打一行汇总; 长运行里无法判断"跑到哪 / 是不是卡住了"
        #   (只能另开连接数 structured 计数)。每 500 条一行, 与每 200 条提交**解耦**。
        if written % 200 == 0 and not DRY:
            c.commit()
            if written % 500 == 0:
                _el = time.time() - _t0
                _rate = written / _el if _el > 0 else 0.0
                print("  ... 已写 %d/%d (%.0fs, %.0f 条/s, 预计剩余 %.0fs)"
                      % (written, len(subs), _el, _rate,
                         (len(subs) - written) / _rate if _rate > 0 else 0.0),
                      flush=True)
    if not DRY:
        c.commit()
    print("合并 sub = %d (写入 %d)" % (len(subs), written))
    print("\n=== 精口径分布表（per-code 的 sub 数；已回溯清理 + 撤销 content_type_restricted）===")
    for k, v in code_subs.most_common(22):
        print("  %-24s %d" % (k, v))
    print("\n=== 黄金样例 ===")
    for want in ("saas", "3dprinting", "fashionreps"):
        r = c.execute("SELECT rules_json->'structured' FROM sub_catalog "
                      "WHERE lower(display_name)=?", (want,)).fetchone()
        if not r or not r[0]:
            print("  r/%s: (无)" % want)
            continue
        s = r[0] if isinstance(r[0], dict) else json.loads(r[0])
        print("  r/%-14s bans=%s topic=%s scope=%s process=%s gates=%s"
              % (want, [b["code"] for b in s["bans"]][:5],
                 [b["code"] for b in s["topic_bans"]][:4],
                 (s["scope"] or {}).get("text", "")[:28] if s["scope"] else "-",
                 [b["code"] for b in s["process"]][:4], s["gates"]))
finally:
    try:
        c.close()
    except Exception:  # noqa: BLE001
        pass
