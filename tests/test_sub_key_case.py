"""sub 名**大小写漂移**守卫 —— 静态 + 纯函数 + ★逆测 (2026-09-19)。

背景 (实测, 不是假设): DQ3 (2026-09-19 14:59) 把 sub_catalog.display_name 归一到
真实大小写 (audioai -> AudioAI), 但**只同步了** sub_catalog + product_sub_list,
漏了 sub_scope_llm / sub_rule_llm 等以 sub 名做键的表。剩下两处**精确大小写**判据
于是把同一条复核记录读成"不存在":
  · scripts/ops/ops_check.py   scope 脏值判定 (s.sub = c.display_name)
  · scripts/merge_sub_rules.py scope 闸门查表 (scope_by_sub.get(nm))
实测: 22 行"脏值"全部是同文本 keep 行的大小写变体 (lower()=lower() 反事实 -> 0);
而只要先跑一次 merge_sub_rules --scope, 这批已落 scope 就会被判"未复核"并**清空**。

本测试覆盖:
  T1-T2  静态: 全仓无未归一的 sub<->display_name 比较 / 键清单覆盖仓库 DDL
  T3-T4  ★逆测: 精确大小写形状**必须**被扫出来; 归一写法**必须**放过 (守卫不是空转)
  T5     ★逆测: 新表漏登记 -> 键清单不变量红
  T6     键清单是**单一真源** (归一脚本直接消费它, 不许各写一份)
  T7-T8  ★逆测(核心): 小写键的复核行, 用 catalog 真值查得到 (旧口径查不到 = 清空机理)
  T9     fail-closed 不退化 (空 verdict 不入闸)
  T10    静态接线: ops_check / merge_sub_rules / llm_review 三处都走同一口径
  T11    白名单质量 (每条有原因 / 逐字匹配 / 文件存在)
运行 (纯静态 + 纯函数, 无需 PG):
    python tests/test_sub_key_case.py
"""
import os
import shutil
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import check_sub_key_case as GK                    # noqa: E402
import scripts.merge_sub_rules as MRG              # noqa: E402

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


def _read(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as f:
        return f.read()


# 判据检查一律看**去掉整行注释**的源码 —— 注释里解释"原来错在哪"会**引用**旧写法,
# 那不是可执行 SQL (守卫扫描器本身也按 tokenize 跳过注释)。
OC_SRC = chr(10).join(ln for ln in _read("scripts/ops/ops_check.py").splitlines()
                      if not ln.lstrip().startswith("#"))
MG_SRC = _read("scripts/merge_sub_rules.py")
LLM_SRC = _read("scripts/llm_review_sub_rules.py")
FX_SRC = _read("scripts/fix_sub_catalog_case.py")

print("== T1-T2. 静态: 全仓清扫 ==")
_hits = GK.scan_repo(_ROOT)
check("T1 全仓没有未归一的 sub<->display_name 精确大小写比较 (%d 处)" % len(_hits),
      not _hits, "; ".join("%s:%s" % (h["path"], h["snippet"]) for h in _hits[:4]))
_miss = GK.undeclared(GK.discover_repo(_ROOT))
check("T2 仓库 DDL 里的 sub 名键**全部在册** (新表漏登记 = 红)",
      not _miss, "未登记: " + str(_miss))

print("== T3-T4. ★逆测: 守卫必须能抓 / 且不误伤 ==")
_s = GK.scan_sql_text("FROM sub_scope_llm s JOIN sub_catalog c ON s.sub = c.display_name")
check("T3 ★逆测: 精确大小写 join 被扫出来", _s == ["s.sub = c.display_name"], str(_s))
_s2 = GK.scan_sql_text("JOIN sub_catalog c ON lp.subreddit <> c.display_name")
check("T3b ★逆测: 反向 + <> 也抓", _s2 == ["lp.subreddit <> c.display_name"], str(_s2))
_s3 = GK.scan_sql_text("SELECT 1 FROM x WHERE x.sub = 'saas'")   # 与非 display_name 比较: 不是本类
check("T3c 不误伤: sub 与**字面量/其它列**比较不算本类", not _s3, str(_s3))
_ok = [
    "WHERE lower(s.sub) = lower(c.display_name)",
    "WHERE btrim(lower(s.sub)) = btrim(lower(c.display_name))",
    "WHERE NORM(s.sub) = NORM(c.display_name)",
]
_bad = [q for q in _ok if GK.scan_sql_text(q)]
check("T4 已归一写法 (%s) 全部放过" % ", ".join(q.split("WHERE ")[1][:16] for q in _ok),
      not _bad, str(_bad))

print("== T5. ★逆测: 新表漏登记 -> 不变量红 ==")
_tmp = tempfile.mkdtemp(prefix="_tmp_subkey_")
try:
    os.makedirs(os.path.join(_tmp, "vibedollar_v2"))
    with open(os.path.join(_tmp, "vibedollar_v2", "newmod.py"), "w", encoding="utf-8") as f:
        f.write("DDL = '''CREATE TABLE IF NOT EXISTS brand_new_keyed (\n"
                "    id INTEGER PRIMARY KEY,\n"
                "    sub TEXT DEFAULT '',\n"
                "    note TEXT\n"
                ")'''\n")
    _disc = GK.discover_repo(_tmp)
    check("T5 仓库 DDL 扫描发现新表的 sub 键",
          ("brand_new_keyed", "sub") in _disc, str(sorted(_disc)))
    check("T5b ★逆测: 未登记的新表 -> undeclared() 报出来 (否则漏同步没人管)",
          ("brand_new_keyed", "sub") in GK.undeclared(_disc))
finally:
    shutil.rmtree(_tmp, ignore_errors=True)

print("== T6. 键清单单一真源 + 质量 ==")
check("T6 归一脚本直接消费 check_sub_key_case 的键清单 (不是各写一份)",
      "from check_sub_key_case import" in FX_SRC and "SYNC_KEYS" in FX_SRC
      and "EXEMPT_KEYS" in FX_SRC)
_sync = {(t, c) for t, c, _w in GK.SYNC_KEYS}
_ex = {(t, c) for t, c, _w in GK.EXEMPT_KEYS}
check("T6b 同步/豁免两集**不相交**", not (_sync & _ex), str(sorted(_sync & _ex)))
check("T6c 每条都写了**原因** (>=10 字), 不是只列名字",
      all(len(str(w).strip()) >= 10 for _t, _c, w in GK.SYNC_KEYS + GK.EXEMPT_KEYS))
check("T6d 核心两张表在**同步**清单里 (漏了就是本次事故复发)",
      ("sub_scope_llm", "sub") in _sync and ("sub_rule_llm", "sub") in _sync)
check("T6e 计费/交付史**明确豁免** (不是漏登记, 是有意不动)",
      ("delivered_log", "subreddit") in _ex)

print("== T7-T8. ★逆测(核心): 小写键查得到 (旧口径查不到 = 清空机理) ==")
_rows = [("audioai", "Stay on topic", "keep")]          # DQ3 改名**前**落在复核表里的写法
_gate = MRG.load_scope_gate(_rows)
check("T7 闸门键已归一 (小写键存进去)", list(_gate.keys()) == ["audioai"], str(_gate))
check("T7b ★逆测: 用 catalog 真值 'AudioAI' 查得到 keep",
      _gate.get(MRG._ck("AudioAI")) == {"Stay on topic": "keep"})
check("T7c 旧口径 (精确大小写) **查不到** —— 这就是'被判未复核 -> 清空'的机理",
      _gate.get("AudioAI") is None)
check("T7d _ck 同时吃掉大小写与首尾空白",
      MRG._ck("  AudioAI ") == "audioai" and MRG._ck(None) == "")
# ★端到端: 真跑 build_structured
_raw = [{"short_name": "Stay on topic", "description": "posts must be related to the sub"}]
_cand, _ = MRG.scope_candidate(_raw, {})
_g2 = MRG.load_scope_gate([("audioai", _cand, "keep")])
_st_new, _ = MRG.build_structured(_raw, "", "", {}, {},
                                  scope_review=_g2.get(MRG._ck("AudioAI")) or {})
_st_old, _ = MRG.build_structured(_raw, "", "", {}, {},
                                  scope_review=_g2.get("AudioAI") or {})
check("T7e ★端到端: 小写键的复核 -> 用 'AudioAI' 仍落 scope",
      _st_new["scope"] == {"text": _cand}, str(_st_new["scope"]))
check("T7f ★逆测: 旧口径 -> scope=None (merge --scope 会把它从库里清掉)",
      _st_old["scope"] is None, str(_st_old["scope"]))
_llm_rows = [("saas", "No Spam", "no_soliciting", "all", "hard", "banned",
              "evidence-text", "", "high")]
_lg = MRG.load_llm_gate(_llm_rows)
check("T8 ★逆测: 小写键的 LLM 规则行, 用 'SaaS' 查得到",
      (_lg.get(MRG._ck("SaaS")) or {}).get("No Spam") is not None
      and (_lg.get("SaaS") is None),
      str(_lg))
check("T9 fail-closed 不退化: 空 verdict 不入闸 (读不到 != 判 keep)",
      MRG.load_scope_gate([("x", "t", ""), ("x", "t2", None)]) == {})

print("== T10. 静态接线: 三处同一口径 ==")
_D = chr(34)
check("T10 ops_check 脏值判据用 lower() 两侧 (不再是 s.sub = c.display_name)",
      "lower(s.sub) = lower(c.display_name)" in OC_SRC
      and "s.sub = c.display_name" not in OC_SRC)
check("T10b ops_check 的 scope_dirty 走**常量** SCOPE_DIRTY_SQL (判据单点, 可测)",
      "SCOPE_DIRTY_SQL = (" in OC_SRC
      and "_rlc.execute(SCOPE_DIRTY_SQL)" in OC_SRC)
check("T10c merge 闸门查表键**归一** (两处: scope + llm)",
      "scope_by_sub.get(_ck(nm)) or {}" in MG_SRC
      and "llm_by_sub.get(_ck(nm)) or {}" in MG_SRC
      and "def _ck(name)" in MG_SRC)
check("T10d llm_review 的候选枚举与 merge **同源** (否则复核的候选与落点分叉)",
      "MRG.load_llm_gate" in LLM_SRC and "MRG.LLM_RULE_SQL" in LLM_SRC
      and "MRG._ck(nm)" in LLM_SRC)
check("T10e 归一脚本建了 ops_check 判据要用的表达式索引 (否则逐行 Seq Scan)",
      "sub_scope_llm (lower(sub), scope_text)" in FX_SRC
      and "--ensure-indexes" in FX_SRC)

print("== T12. 传播的两条走法 + 分叉合并的安全网 ==")
check("T12 ★撞 PK (同名两行本来就都在) 有**脚本化**的合并路径, 不是撞了就崩",
      "def _merge_fork(" in FX_SRC and "SAVEPOINT sp_case" in FX_SRC
      and "ROLLBACK TO SAVEPOINT sp_case" in FX_SRC)
check("T12b 合并 = 规范行只**补空**不覆盖 (COALESCE(NULLIF(...)))",
      'COALESCE(NULLIF(b."' in FX_SRC)
check("T12c 删漂移行**先整行留档** (可回滚), 不是裸删; 且顺序是 先备份后删",
      "def _write_backup(" in FX_SRC and "_write_backup(c, backup_dir, forks)" in FX_SRC
      and FX_SRC.index("_write_backup(c, backup_dir, forks)") < FX_SRC.index("_merge_fork(c, table, col, old, new,"))
check("T12d fork 用 **pgcode 23505** 判定 (唯一键冲突), 不是按报错文本猜",
      'getattr(e, "pgcode", "") == "23505"' in FX_SRC)
check("T12e --dry 与实际落库走**同一段**代码 (试改 + 回滚), 不是两套判据",
      "propagate(c, drift, True, a.backup_dir)" in FX_SRC
      and "propagate(c, drift2, False, a.backup_dir)" in FX_SRC
      and "c.rollback()" in FX_SRC)
check("T12f 传播只按**精确旧值**匹配 (WHERE col=?) -> 天然幂等, 重跑命中 0",
      'UPDATE "{t}" SET "{c}"=? WHERE "{c}"=?' in FX_SRC)
check("T12g 归一脚本 --check 同时守**两件事**: 键清单不变量 + 漂移必须为 0",
      "def _check_keys(" in FX_SRC and "_check_keys(c)" in FX_SRC
      and "仍有大小写漂移" in FX_SRC)

print("== T11. 白名单质量 ==")
check("T11 白名单每条都写了原因", all(len(str(v).strip()) >= 8 for v in GK.EXACT_OK.values()))
check("T11b 白名单是**逐字**匹配, 没有通配 (否则会整片放行)",
      all(("*" not in k[1] and "?" not in k[1]) for k in GK.EXACT_OK))
check("T11c 白名单指向的文件都在仓库里 (死条目会掩盖真命中)",
      all(os.path.isfile(os.path.join(_ROOT, k[0])) for k in GK.EXACT_OK),
      str([k[0] for k in GK.EXACT_OK]))

print()
print("=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
