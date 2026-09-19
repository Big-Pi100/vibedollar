"""接力**阶段6 rules 补齐腿** + rules_json 形状 的守卫 (2026-09-18 owner)。

背景 (为什么要有这个文件):
  owner 原话: "全目录的 sub rules 必须自动补齐, 随 sub_catalog 更新自动跟进, 不许再手动跑;
             rules 是触达不可或缺的数据, 不能等到用时才拉。"
  实测 (2026-09-18 业务机): 接力看守里**根本没有 rules 腿** (grep 无命中), cron 里只有
  "每月 1 日目录枚举", 而那个枚举端点 (/api/subreddits/search) **不带 rules** → 新 sub 的
  rules_json 恒为 NULL (实测待补 62,791 行 = 39.7%)。

覆盖:
  S1-S5  静态: 腿存在 / 预算变量 / stamp 逻辑 / 待补判据与脚本**逐字一致** / 复用同一支实现
  S6-S8  静态: 文档机器可读形状块 <-> 代码常量 (改了形状不改文档 = 红)
  S9-S11 静态: ops_check 采集 + inspect 渲染 + jsonb_exists (PgConn 的 ? 陷阱)
  U      纯函数: rules_leg_level 的阈值与**逆测**
  D0-D3  ★动态: 真跑 rules_backfill() (stub psql_t/$PY) —— 预算到点留 stamp / 跑完清 stamp /
         **阴性缓存不被重拉 (逆测)** / RULES_ROUNDS=0 仍跑配对腿
运行: python tests/test_rules_leg.py
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile

# 临时目录登记: 单独 rmtree 在 Windows 上会因"文件句柄还没关掉"**只删掉内容、留空目录**
#   (实测: 本仓根目录攒了 27 个 _tmp_rulesleg_*) → 统一在进程退出时再清一遍 (带重试)。
_TMPDIRS = []


def _cleanup_tmpdirs():
    if os.environ.get("KEEP_TMP") == "1":   # 调试: KEEP_TMP=1 时保留现场
        return
    for _d in _TMPDIRS:
        for _ in range(3):
            if not os.path.isdir(_d):
                break
            shutil.rmtree(_d, ignore_errors=True)


atexit.register(_cleanup_tmpdirs)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
CANON = os.path.join(_ROOT, "_tools", "pool_phase_supervisor.sh")
MIRROR = os.path.join(_ROOT, "scripts", "pool_phase_supervisor.sh")
FETCH = os.path.join(_ROOT, "scripts", "fetch_sub_rules.py")
MERGE = os.path.join(_ROOT, "scripts", "merge_sub_rules.py")
DOC = os.path.join(_ROOT, "docs", "sub-rules-schema-v1-20260914.md")
Q = chr(34)
SQ = chr(39)
FENCE = chr(96) * 3

PASSED = 0
FAILED = 0
SKIPPED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def skip(name, why):
    global SKIPPED
    SKIPPED += 1
    print("  SKIP %s (%s)" % (name, why))


def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


SRC = _read(CANON)
FS = _read(FETCH)
MG = _read(MERGE)
OC = _read(os.path.join(_ROOT, "scripts", "ops", "ops_check.py"))
IN = _read(os.path.join(_ROOT, "scripts", "ops", "inspect.py"))
DOCS = _read(DOC)
_CODE = chr(10).join(ln for ln in SRC.splitlines() if not ln.lstrip().startswith("#"))
_OC_CODE = chr(10).join(ln for ln in OC.splitlines() if not ln.lstrip().startswith("#"))
_MG_CODE = chr(10).join(ln for ln in MG.splitlines() if not ln.lstrip().startswith("#"))

print("== S1-S5. 静态: 阶段6 这条腿本身 ==")
check("S1 看守里有 rules_backfill()/rules_close() 两个函数",
      "rules_backfill() {" in SRC and "rules_close() {" in SRC)
_call = [i for i, ln in enumerate(SRC.splitlines()) if ln.strip() == "rules_backfill"]
_c6 = [i for i, ln in enumerate(SRC.splitlines()) if ln.strip() == "c6_enumerate"]
_c2r = [i for i, ln in enumerate(SRC.splitlines()) if ln.strip() == "c2_rerun"]
check("S1b 它被**排进主序列**且紧跟 c6_enumerate (只有 C6 在往目录加新行)",
      bool(_call) and bool(_c6) and bool(_c2r)
      and _c6[0] < _call[0] < _c2r[0],
      "c6=%s call=%s c2r=%s" % (_c6, _call, _c2r))
check("S2 预算变量: RULES_ROUNDS=24 片 × RULES_SLICE_SUBS=1000 sub",
      "RULES_ROUNDS=${RULES_ROUNDS:-24}" in SRC
      and "RULES_SLICE_SUBS=${RULES_SLICE_SUBS:-1000}" in SRC)
check("S2b 成本推算写进注释 (owner 要的用**实测**请求成本算给他看)",
      "333–458 个 sub/请求" in SRC and "100 分钟" in SRC
      and "320,407 个请求" in SRC and "39 分 32 秒" in SRC)
check("S3 截断必须可见: 预算到点 → 落 stamp; 正常跑完 → 删 stamp",
      "RULES_BUDGET_STAMP=${RULES_BUDGET_STAMP:-/opt/vibedollar/_sub_catalog_rules.budget_hit}" in SRC
      and "rules_stamp() {" in SRC
      and "rm -f " + Q + "$RULES_BUDGET_STAMP" + Q in SRC
      and "因预算到点提前结束(非完成)" in SRC)
check("S3b stamp 格式可解析 (rounds=i/N pending=M struct_pending=S catalog=K)",
      "rounds=%s/%s pending=%s struct_pending=%s catalog=%s" in SRC)
_pend_sql = Q + "rules_json IS NULL" + Q
check("S4 待补判据与 scripts/fetch_sub_rules.py 的 PENDING_SQL **逐字一致**",
      "RULES_PENDING_SQL=" + _pend_sql in SRC and "PENDING_SQL = " + _pend_sql in FS)
# S4b 的口径 2026-09-18 P0 升级: 判据不再是一个"字面量字符串", 而是
#   merge 侧 STRUCT_PENDING_SQL / STRUCT_STALE_SQL 两个常量的组合。**不再人肉同步两处字符串**
#   —— 这里 import 真模块取值, 与看守里的字面量**逐字比对** (最严的那种一致性检查)。
import scripts.merge_sub_rules as _MRGM  # noqa: E402
_sps = _MRGM.STRUCT_PENDING_SQL
check("S4b 结构化待补判据: 看守的字面量 == merge_sub_rules.STRUCT_PENDING_SQL (**import 真值**比对)",
      ("RULES_STRUCT_PENDING_SQL=" + Q + _sps + Q) in SRC
      and "STRUCT_PENDING_SQL = " + Q + "rules_json IS NOT NULL AND (" + Q + " + STRUCT_STALE_SQL"
      in MG,
      "merge=%r" % _sps)
check("S4c 判据含'structured 比 raw 旧'那一半 (**raw 被原地刷新**时才会重算)",
      "STRUCT_STALE_SQL" in MG and _MRGM.STRUCT_STALE_SQL in _sps
      and "merged_at" in _sps and "fetched_at" in _sps)
check("S5 走**现有抓取实现** (同一支脚本), 不另写一套 HTTP",
      "-m scripts.fetch_sub_rules --scope all --limit" in _CODE
      and "urllib" not in _CODE and "curl " not in _CODE)
check("S5b 日志每轮都打印 处理多少 → 剩余多少",
      "log " + Q + "阶段6 切片 $i/$n: 待补 $before → $after (本片处理 $((before - after)))" in SRC)
check("S5c 配对腿: 分析(--missing) + 合并(--only-new) 同一条腿内, 且**先分析后合并**",
      "rules_close" in SRC
      and "-m vibedollar_v2.pipeline.sub_rules --missing" in _CODE
      and "-m scripts.merge_sub_rules --only-new" in _CODE
      and _CODE.index("pipeline.sub_rules --missing") < _CODE.index("merge_sub_rules --only-new"))
check("S5d 看守两份副本字节一致 (prepush 第 11 项同一不变量)",
      open(CANON, "rb").read() == open(MIRROR, "rb").read())

print("== S6-S8. 静态: rules_json 形状守卫 (文档 <-> 代码) ==")


def _shape_block(doc):
    i = doc.index("<!-- RULES-JSON-SHAPE-START -->")
    j = doc.index(FENCE, i)
    k = doc.index(FENCE, j + 3)
    raw = doc[j + 3:k].strip()
    if raw.startswith("json"):
        raw = raw[4:]
    return json.loads(raw)


def _tuple_const(src, name):
    i = src.index(name + " = (")
    j = src.index(")", i)
    seg = src[i:j]
    out = []
    p = 0
    while True:
        a = seg.find(Q, p)
        if a < 0:
            break
        b = seg.find(Q, a + 1)
        if b < 0:
            break
        out.append(seg[a + 1:b])
        p = b + 1
    return tuple(out)


def _dict_keys(seg):
    """取 dict **字面量键** (只看后面紧跟冒号的那些 —— 值不会紧跟冒号)。"""
    out = []
    p = 0
    while True:
        a = seg.find(Q, p)
        if a < 0:
            break
        b = seg.find(Q, a + 1)
        if b < 0:
            break
        if seg[b + 1: b + 2] == ":":
            out.append(seg[a + 1:b])
        p = b + 1
    return tuple(out)


SHAPE = _shape_block(DOCS)
PAYLOAD_KEYS = _tuple_const(FS, "PAYLOAD_KEYS")
RAW_ITEM_KEYS = _tuple_const(FS, "RAW_ITEM_KEYS")
STRUCTURED_KEYS = _tuple_const(MG, "STRUCTURED_KEYS")
_ni = FS.index("NEGATIVE_EXTRA_KEY = ")
NEG_KEY = FS[_ni + len("NEGATIVE_EXTRA_KEY = ") + 1: FS.index(Q, _ni + len("NEGATIVE_EXTRA_KEY = ") + 1)]
check("S6 文档里有机器可读形状块 (缺了守卫就失效)", bool(SHAPE))
check("S6b 顶层键 = PAYLOAD_KEYS + structured (Merge 腿加的嵌套对象)",
      SHAPE["top_level"] == list(PAYLOAD_KEYS) + ["structured"],
      "doc=%s code=%s" % (SHAPE["top_level"], list(PAYLOAD_KEYS) + ["structured"]))
check("S6c structured 的键 = merge_sub_rules.STRUCTURED_KEYS",
      SHAPE["structured"] == list(STRUCTURED_KEYS),
      "doc=%s code=%s" % (SHAPE["structured"], list(STRUCTURED_KEYS)))
check("S6d 阴性缓存多出来的键 = NEGATIVE_EXTRA_KEY = missing",
      SHAPE["top_level_negative_extra"] == [NEG_KEY] and NEG_KEY == "missing")
check("S6e raw[] 元素的键 = RAW_ITEM_KEYS (上游归档字段)",
      SHAPE["raw_item"] == list(RAW_ITEM_KEYS) and "violation_reason" in RAW_ITEM_KEYS)
_pf = FS[FS.index("def payload_of"):FS.index("def ensure_column")]
_pf_keys = _dict_keys(_pf[_pf.index("p = {") + 4: _pf.index("if missing")])
check("S7 payload_of() 的**字面量键**与 PAYLOAD_KEYS 完全一致 (常量不是摆设)",
      tuple(sorted(_pf_keys)) == tuple(sorted(PAYLOAD_KEYS)),
      "literal=%s const=%s" % (_pf_keys, PAYLOAD_KEYS))
check("S7b merge_sub_rules 有 structured 键的 assert (新键不登记即失败)",
      "assert not _extra" in MG and all(k in MG for k in STRUCTURED_KEYS))
check("S8 文档里还写着实测数字 (待补 62,791 / 阴性 63,196 / 全表 158,008)",
      "62,791" in DOCS and "63,196" in DOCS and "158,008" in DOCS
      and "根本没有" in DOCS and "rules_json IS NULL" in DOCS)

print("== S9-S11. 静态: 巡检采集/渲染 + PgConn 陷阱 ==")
check("S9 ops_check 采集待补/结构化待补/取货-结构化落差 (第 14d 段)",
      "_rl[\"pending\"]" in OC and "_rl[\"struct_pending\"]" in OC
      and "_rl[\"lag_h\"]" in OC and "rules_leg_level(" in OC
      and "OUT[\"rules_leg\"] = _rl" in OC)
check("S9b inspect **渲染**出来 + 进异常汇总 (采了没人看 = 白采, P3-a 的教训)",
      "rules 补齐腿 (阶段6)" in IN and "rli" in IN and "[规则腿]" in IN)
check("S10 阶段6 登记进 ops_check 的 _STAGE_NAME/_STAGE_CAP_MIN",
      Q + "6" + Q + ": " + Q + "rules 补齐" + Q in OC and Q + "6" + Q + ": 90" in OC)
check("S11 不许用 jsonb 的 ? 操作符: PgConn 的 SQLite→PG 桥会把字符串外的 ? 换成 %s",
      "jsonb_exists(rules_json, " + SQ + "structured" + SQ + ")" in OC
      and "jsonb_exists(rules_json, " + SQ + "structured" + SQ + ")" in MG
      # 注释里提到这个陷阱是**对的** (要写给人看) —— 这里只查**代码行**
      and "? " + SQ + "structured" + SQ not in _OC_CODE
      and "? " + SQ + "structured" + SQ not in _MG_CODE)

print("== S12. 静态: 合并腿按**主键**回写 (性能回归守卫) ==")
# 背景: 原来 `WHERE lower(display_name)=?` 没有函数索引 → 每行 UPDATE 全表 Seq Scan
#   (EXPLAIN 实测 179ms/行 / Rows Removed by Filter: 158,007) → 只有 7 行/秒。
#   改回按 display_name 找行 = 静默退化 100 倍 (接力每循环白烧 ~1 小时)。
# 只看**回写语句本身** (黄金样例那 3 条只读查询仍用 lower(display_name), 无妨)。
_ui = _MG_CODE.index("UPDATE sub_catalog SET rules_json=?::jsonb, analyzed_raw_hash=?")
_use = _MG_CODE[_ui:_ui + 220]
check("S12 ★merge_sub_rules 按 id 回写 (Index Scan), 不再按 lower(display_name) 定位",
      "WHERE id=?" in _use and "lower(display_name)" not in _use
      and "SELECT id, display_name, rules_json" in _MG_CODE,
      "回写段=%r" % _use[:160])

print("== U. 纯函数: rules_leg_level (阈值 + 逆测) ==")
from scripts.ops.ops_check import rules_leg_level as _rll  # noqa: E402
check("U1 一切正常 → 不报", _rll(0, 0, 1.0)[0] == "")
check("U2 结构化落后取货 > 48h → 🟡 且文本点出配对腿没跟上",
      _rll(100, 50, 60.0)[0] == "🟡" and "配对腿" in _rll(100, 50, 60.0)[1])
check("U3 边界: 48.0h 不报 / 48.1h → 🟡 (阈值是 > 48)",
      _rll(100, 0, 48.0)[0] == "" and _rll(100, 0, 48.1)[0] == "🟡")
check("U4 无 max(rules_analyzed_at) (lag=None) → 不按落差报 (不编数字)",
      _rll(100, 0, None)[0] == "")
check("U5 预算截断戳 (未陈旧 + 待补>0) → 🟡 且带剩余行数",
      _rll(1000, 0, 1.0, 2.0, 1000)[0] == "🟡" and "1000" in _rll(1000, 0, 1.0, 2.0, 1000)[1])
check("U6 逆测: 戳陈旧(>=24h) → 不报; 戳在但待补=0 → 不报",
      _rll(1000, 0, 1.0, 25.0, 1000)[0] == "" and _rll(0, 0, 1.0, 2.0, 0)[0] == "")
check("U7 两条同时命中 → 合并成一条 (不丢信息)",
      _rll(1000, 5, 60.0, 2.0, 1000)[1].count("；") == 1)
# U8-U9 (2026-09-18 任务A): scope 闸门的判级 —— 脏值残留是"闸门失效"的唯一可见信号
check("U8 scope 脏值残留 > 0 → 🟡 且点明怎么修 (复核腿/merge 两条命令)",
      _rll(0, 0, 0.0, None, None, 17)[0] == "🟡"
      and "17" in _rll(0, 0, 0.0, None, None, 17)[1]
      and "scope-review" in _rll(0, 0, 0.0, None, None, 17)[1])
check("U9 逆测: 脏值 0 不报 / **None(读不到表)也不报** —— 不编数字, 不把'没复核'当成异常",
      _rll(0, 0, 0.0, None, None, 0)[0] == "" and _rll(0, 0, 0.0, None, None, None)[0] == ""
      and _rll(0, 0, 0.0)[0] == "")

print("== D. 动态: 真跑 rules_backfill() (stub psql_t / $PY) ==")
_i = SRC.index("rules_pending() {")
_j = SRC.index("run_until_done() {", _i)
FUNCS = SRC[_i:_j]
CONSTS = chr(10).join(ln for ln in SRC.splitlines() if ln.startswith("RULES_"))
DQ = chr(34)

# 假 $PY: 纯 bash + coreutils (不依赖 python —— Windows 上 bash 是 WSL, python 不一定在 PATH;
#   先例见 test_pool_phase_flags 的 "本机 bash 跑不了 → SKIP")。
#   rows.txt 第 2 列的语义**就是**真判据: NULL = rules_json IS NULL (待补);
#   RULES = 已有 raw 但没 structured; MISSING = **阴性缓存** (归档确认无规则);
#   STRUCT = 配对腿补完。所以"阴性不被重拉"这条逆测测的是**判据本身**, 不是 mock。
FAKE = chr(10).join([
    "#!/bin/bash",
    # mod = "-m" 后面那个词 (不假设位置: 看守里有的调用带 -u 有的不带)
    "mod=" + DQ + DQ + "; prev=" + DQ + DQ,
    "for a in " + DQ + "$@" + DQ + "; do [ " + DQ + "$prev" + DQ + " = " + DQ + "-m" + DQ + " ] && mod=" + DQ + "$a" + DQ + "; prev=" + DQ + "$a" + DQ + "; done",
    "echo " + DQ + "MOD=[$mod]" + DQ + " >> fakedbg.txt",
    "case " + DQ + "$mod" + DQ + " in",
    "  scripts.merge_sub_rules)",
    "    echo merge >> merge.txt",
    "    for nm in $(grep " + DQ + "|RULES$" + DQ + " rows.txt | cut -d" + DQ + "|" + DQ + " -f1); do",
    "      sed -i " + DQ + "s/^$nm|RULES$/$nm|STRUCT/" + DQ + " rows.txt",
    "    done",
    "    exit 0;;",
    "  vibedollar_v2.pipeline.sub_rules)",
    "    echo analyze >> analyze.txt",
    "    exit 0;;",
    # 2026-09-18 P0: 锁 CLI。**优先走真 python + 真锁模块** (WSL 有 /usr/bin/python3, 仓库在
    #   /mnt/e/...) —— 这样测的是**真锁**: O_EXCL 原子获取 / pid 判活 / token 校验;
    #   只有找不到 python3 时才退化成 bash 极简文件锁 (只验证看守的**接线**, 兜底用)。
    #   ⚠️ 模式放在**最前**且带通配 —— 子命令在命令行里的位置不固定 (--path 在 acquire 前)。
    "  *sub_rules_lock*)",
    "    if [ -n " + DQ + "${REPO_PY:-}" + DQ + " ]; then",
    "      PYTHONPATH=" + DQ + "$REPO" + DQ + " exec " + DQ + "$REPO_PY" + DQ +
    "        -m vibedollar_v2.pipeline.sub_rules_lock " + DQ + "${@:4}" + DQ,
    "    fi",
    "    sub=" + DQ + DQ,
    "    for a in " + DQ + "$@" + DQ + "; do",
    "      case " + DQ + "$a" + DQ + " in acquire|release) sub=" + DQ + "$a" + DQ + ";; esac",
    "    done",
    "    if [ " + DQ + "$sub" + DQ + " = " + DQ + "acquire" + DQ + " ]; then",
    "      if [ -e " + DQ + "$RULES_LOCK_PATH" + DQ + " ]; then echo " + DQ + "REFUSED bash-fallback: lock file exists" + DQ + " >&2; exit 9; fi",
    "      if ( set -C; : > lockfallback ) 2>/dev/null; then",
    "        echo " + DQ + "LOCKED token=fallbacktok path=$RULES_LOCK_PATH pid=$$ entry=bash-fallback" + DQ + ",",
    "        exit 0",
    "      fi",
    "      echo " + DQ + "REFUSED bash-fallback: lock exists" + DQ + " >&2",
    "      exit 9",
    "    fi",
    "    rm -f lockfallback",
    "    exit 0;;",
    "esac",
    "echo fetch >> calls.txt",
    "lim=0",
    "prev=" + DQ + DQ,
    "for a in " + DQ + "$@" + DQ + "; do",
    "  if [ " + DQ + "$prev" + DQ + " = " + DQ + "--limit" + DQ + " ]; then lim=" + DQ + "$a" + DQ + "; fi",
    "  prev=" + DQ + "$a" + DQ,
    "done",
    "mode=$(cat mode.txt)",
    "for nm in $(grep " + DQ + "|NULL$" + DQ + " rows.txt | cut -d" + DQ + "|" + DQ + " -f1 | head -n " + DQ + "$lim" + DQ + "); do",
    "  echo " + DQ + "$nm" + DQ + " >> seen.txt",
    "  echo " + DQ + "$nm" + DQ + " >> " + DQ + "$mode.txt" + DQ,
    "  sed -i " + DQ + "s/^$nm|NULL$/$nm|$mode/" + DQ + " rows.txt",
    "done",
    "exit 0",
    "",
])


def _wsl(p):
    """Windows 路径 → WSL 路径 (/mnt/e/...) —— 临时目录在仓库根下, 假 $PY 用它做 PYTHONPATH。"""
    d, rest = os.path.splitdrive(os.path.abspath(p))
    if d:
        return "/mnt/" + d[0].lower() + rest.replace("\\", "/")
    return p.replace("\\", "/")


def _run_leg(rows, rounds, slice_s, mode, runs=1, hold_lock=False, trap_test=False):
    """真跑抽取出来的 rules_backfill(); 返回 (stdout 键值, log 文本, 原始输出)。

    hold_lock=True : **先用真锁模块占住** $RULES_LOCK_PATH (owner_pid = 本进程 = 活的),
                     用来真跑"第二个写入者被拒 + fail-closed 跳过整段";
    trap_test=True : 生成"取锁后立刻 exit"的 stub —— 验证 **EXIT trap 释放** (不给显式
                     release 的机会)。
    """
    d = tempfile.mkdtemp(dir=_ROOT, prefix="_tmp_rulesleg_")
    _TMPDIRS.append(d)
    _lp = os.path.join(d, "rules.lock")
    _held = None
    if hold_lock:
        # 用**真锁模块**占住, 但 owner_pid 记 **1**: 本机 bash 是 WSL (Linux), 而测试进程是
        #   Windows python —— Windows pid 在 WSL 的 pid 命名空间里查不到, 会被判成"死 pid"
        #   而回收 (那是跨环境的观测差异, 不是锁的缺陷)。pid 1 在两个命名空间里都活着,
        #   这样才能真跑出"第二个写入者被拒"。业务机单环境时用测试进程自己的 pid 即可。
        import vibedollar_v2.pipeline.sub_rules_lock as _LK
        _held = _LK.acquire("guard-held", path=_lp, owner_pid=1)

    def W(n, s):
        with open(os.path.join(d, n), "w", encoding="utf-8", newline=chr(10)) as f:
            f.write(s)

    W("rows.txt", chr(10).join(rows) + chr(10))
    W("mode.txt", mode + chr(10))
    W("fakepy", FAKE)
    E = lambda k, s: "echo " + DQ + k + "=$(" + s + ")" + DQ
    stub = chr(10).join([
        "#!/bin/bash",
        "set -u",
        CONSTS,
        "RULES_ROUNDS=%d" % rounds,
        "RULES_SLICE_SUBS=%d" % slice_s,
        "RULES_ANALYZE_MAX=50",
        "RULES_BUDGET_STAMP=stamp.txt",
        "RULES_LOCK_PATH=rules.lock",      # ← 覆盖成临时文件 (真锁模块仍按真语义判别)
        "REPO=" + DQ + _wsl(_ROOT) + DQ,   # 假 $PY 走真 python3 时需要
        "REPO_PY=" + DQ + "$(command -v python3 2>/dev/null || true)" + DQ,
        # 假 $PY 是**另一个 bash 进程** —— 只有 export 过去的变量它才看得见
        "export REPO REPO_PY RULES_LOCK_PATH",
        "LOG=log.txt",
        "PY=" + DQ + "bash fakepy" + DQ,
        E("PRELOCK", "cat " + DQ + "$RULES_LOCK_PATH" + DQ + " 2>/dev/null | tr " + DQ + chr(92) + "n" + DQ + " " + DQ + ";" + DQ),
        "catalog_n() { echo 100; }",
        "log() { echo " + DQ + "$*" + DQ + " >> " + DQ + "$LOG" + DQ + "; }",
        "rate_backoff() { echo b >> rate.txt; }",
        "rate_good() { :; }",
        "psql_t() {",
        "  case " + DQ + "$*" + DQ + " in",
        "    *jsonb_exists*) grep -c " + DQ + "|RULES$" + DQ + " rows.txt ;;",
        "    *rules_json*) grep -c " + DQ + "|NULL$" + DQ + " rows.txt ;;",
        "    *) echo 0 ;;",
        "  esac",
        "}",
        FUNCS,
        # trap_test: 取锁后**立刻 exit** —— 不给 rules_lock_release 显式调用的机会,
        #   锁只能靠 EXIT trap 回来 (这是"异常/被 kill 也必须释放"的真跑验证)。
        ("rules_lock_acquire || true" if trap_test else ""),
        (E("LOCKBEFORE", "test -f " + DQ + "$RULES_LOCK_PATH" + DQ + " && echo yes || echo no")
         if trap_test else ""),
        ("exit 7" if trap_test else chr(10).join(["rules_backfill"] * runs)),
        E("PENDING", "grep -c " + DQ + "|NULL$" + DQ + " rows.txt"),
        E("RULE_ROWS", "grep -c " + DQ + "|RULES$" + DQ + " rows.txt"),
        E("NEGATIVE", "grep -c " + DQ + "|MISSING$" + DQ + " rows.txt"),
        E("SEEN", "cat seen.txt 2>/dev/null | wc -l"),
        E("FETCH_CALLS", "cat calls.txt 2>/dev/null | wc -l"),
        E("MERGED", "cat merge.txt 2>/dev/null | wc -l"),
        E("ANALYZED", "cat analyze.txt 2>/dev/null | wc -l"),
        E("STAMP", "test -f " + DQ + "$RULES_BUDGET_STAMP" + DQ + " && echo yes || echo no"),
        E("STAMPBODY", "head -n 1 " + DQ + "$RULES_BUDGET_STAMP" + DQ + " 2>/dev/null"),
        E("LOCKFILE", "test -f " + DQ + "$RULES_LOCK_PATH" + DQ + " && echo yes || echo no"),
        E("FAKEDBG", "grep -h . fakedbg.txt 2>/dev/null | tr " + DQ + chr(92) + "n" + DQ + " " + DQ + ";" + DQ + " | head -c 300"),
        "",
    ])
    W("run.sh", stub)
    try:
        _env = {k: v for k, v in os.environ.items()
                if k != "VIBEDOLLAR_SUB_RULES_LOCK_TOKEN"}   # 别让重入令牌泄进被测进程
        r = subprocess.run(["bash", "run.sh"], capture_output=True, encoding="utf-8",
                           errors="replace", cwd=d, env=_env)
    except Exception as e:
        print("    [dbg] %s: %s" % (type(e).__name__, str(e)[:120]))
        if _held is not None:
            _held.release()
        shutil.rmtree(d, ignore_errors=True)
        return None, "", ""
    out = (r.stdout or "") + (r.stderr or "")
    _keys = ("PENDING", "RULE_ROWS", "NEGATIVE", "SEEN", "FETCH_CALLS",
             "MERGED", "ANALYZED", "STAMP", "STAMPBODY", "LOCKFILE", "LOCKBEFORE",
             "FAKEDBG", "PRELOCK")
    vals = {}
    for ln in out.splitlines():
        if "=" in ln and ln.split("=", 1)[0] in _keys:
            vals[ln.split("=", 1)[0]] = ln.split("=", 1)[1].strip()
    # LOCKAFTER 由**测试进程**在子进程退出后判 (trap 是在子进程退出时才跑完的)
    vals["LOCKAFTER"] = "yes" if os.path.exists(_lp) else "no"
    try:
        with open(os.path.join(d, "log.txt"), encoding="utf-8", errors="replace") as f:
            lg = f.read()
    except OSError:
        lg = ""
    if _held is not None:              # 守卫自己占的锁, 由守卫自己放
        _held.release()
    if os.environ.get("KEEP_TMP") != "1":      # 调试用: KEEP_TMP=1 保留现场
        shutil.rmtree(d, ignore_errors=True)
    else:
        print("    [keep] %s" % d)
    return vals, lg, out


def _null(n):
    return ["s%d|NULL" % k for k in range(1, n + 1)]


_d0 = _run_leg(_null(10), 2, 3, "RULES")
_d1 = _run_leg(_null(6), 5, 3, "RULES")
_d2 = _run_leg(_null(4), 2, 2, "MISSING", runs=2)
_d3 = _run_leg(_null(5), 0, 3, "RULES")
_cases = (_d0, _d1, _d2, _d3)
if any(c[0] is None or not c[0] for c in _cases):
    skip("D0-D3 动态 rules_backfill 断言",
         "本机 bash 跑不了临时脚本 —— 业务机 Linux 上必跑 (%s)" % str(_d0[2])[:140])
else:
    check("D0 预算到点(2 片 × 3) → 处理 6 剩 4, **留 stamp** (得 %s)" % (_d0[0],),
          _d0[0].get("PENDING") == "4" and _d0[0].get("STAMP") == "yes"
          and "切片 1/2: 待补 10 → 7" in _d0[1] and "切片 2/2: 待补 7 → 4" in _d0[1]
          and "因预算到点提前结束(非完成)" in _d0[1]
          and _d0[0].get("FETCH_CALLS") == "2")
    check("D0b stamp 内容可解析 (rounds=2/2 pending=4 struct_pending=.. catalog=..): %r"
          % _d0[0].get("STAMPBODY", ""),
          "rounds=2/2 pending=4 struct_pending=" in _d0[0].get("STAMPBODY", "")
          and "catalog=100" in _d0[0].get("STAMPBODY", ""))
    check("D1 待补跑干 → **提前 break** (只用 2 片 / 预算 5) **且删掉 stamp** (得 %s)"
          % (_d1[0],),
          _d1[0].get("PENDING") == "0" and _d1[0].get("STAMP") == "no"
          and _d1[0].get("FETCH_CALLS") == "2"
          and "阶段6 完成: 待补 0" in _d1[1])
    check("D2 ★逆测: 阴性缓存不被重拉 —— 4 行**全部**归档无规则, 第一遍清空待补,",
          _d2[0].get("NEGATIVE") == "4" and _d2[0].get("PENDING") == "0"
          and _d2[0].get("FETCH_CALLS") == "2"
          and _d2[1].count("阶段6 完成: 待补 0") == 2
          and "不会被反复重拉" in _d2[1],
          "第二遍仍应 0 请求 — 得 %s" % (_d2[0],))
    check("D3 逆测: RULES_ROUNDS=0 → 不抓取(0 请求)但**配对腿照常跑** (得 %s)" % (_d3[0],),
          _d3[0].get("FETCH_CALLS") == "0" and int(_d3[0].get("ANALYZED", 0)) >= 1
          and int(_d3[0].get("MERGED", 0)) >= 1
          and "本循环不抓取" in _d3[1] and _d3[0].get("STAMP") == "yes")

print("== C1-C7. 静态: canonical 闭集 + det→canonical 改码表 (owner 2026-09-18 改码表) ==")
# 背景 (业务机实测): structured.unmapped = 122,683 条 / 38,187 行, 而 det 只有 17 个取值
#   (short_name 有 69,690 种自由文本) —— 长尾的根因就是"把自由文本变成 code"。
# 本段把改码表变成**不可静默退化**的不变量: 闭集冻结(文档<->代码) + det 穷举 + 动态真跑。
import ast as _ast  # noqa: E402

from vibedollar_v2.pipeline import sub_rules_map as _RM  # noqa: E402
import scripts.merge_sub_rules as _MRG  # noqa: E402  (纯函数模块: DB 连接已移进 main())


def _canon_block(doc):
    i = doc.index("<!-- RULES-CANONICAL-START -->")
    j = doc.index(FENCE, i)
    k = doc.index(FENCE, j + 3)
    raw = doc[j + 3:k].strip()
    if raw.startswith("json"):
        raw = raw[4:]
    return json.loads(raw)


CB = _canon_block(DOCS)
_DET_LIT = None
for _n in _ast.parse(MG).body:
    if isinstance(_n, _ast.Assign) and getattr(_n.targets[0], "id", "") == "DET_CANONICAL":
        _DET_LIT = _ast.literal_eval(_n.value)
_DET_LIT = dict(_DET_LIT or {})
check("C1 文档里有 canonical 机器可读块 (缺了守卫就失效)", bool(CB))
check("C2 文档 canonical_enum == sub_rules_map.CANONICAL_ENUM (**冻结**)",
      CB.get("canonical_enum") == {g: list(cs) for g, cs in _RM.CANONICAL_ENUM.items()},
      "doc=%s" % (CB.get("canonical_enum"),))
check("C3 文档 aliases == sub_rules_map.CANONICAL_ALIASES",
      CB.get("aliases") == dict(_RM.CANONICAL_ALIASES),
      "doc=%s" % (CB.get("aliases"),))
check("C4 文档 det_canonical == merge_sub_rules.DET_CANONICAL (唯一真源)",
      {k: tuple(v) for k, v in (CB.get("det_canonical") or {}).items()} == _DET_LIT)
_PHRASE_DETS = {c for _, _, c, _ in _RM.PHRASE_MAP}
check("C5 ★穷举 (fail-closed): PHRASE_MAP 能产出的 det 集合 == DET_CANONICAL 的键",
      _PHRASE_DETS == set(_DET_LIT),
      "PHRASE_MAP 独有=%s / 表独有=%s (未登记的新 det 必须归好类再改这里)"
      % (sorted(_PHRASE_DETS - set(_DET_LIT)), sorted(set(_DET_LIT) - _PHRASE_DETS)))
check("C5b 表里每个落点 code 都在闭集内 (skip 是【不落】标记, 除外)",
      all(g == "skip" or c in _RM.CANONICAL_CODES for g, c in _DET_LIT.values()))
check("C5c 闭集内 code 无重复 (一个 canonical code 只属于一个组)",
      len(_RM.CANONICAL_CODES) == sum(len(v) for v in _RM.CANONICAL_ENUM.values()))
_LLM_SRC = _read(os.path.join(_ROOT, "scripts", "llm_review_sub_rules.py"))
check("C6 结构规则②: LLM 复核白名单 **就是** canonical 闭集 (prompt 只许闭集内选 code)",
      "WHITELIST = {g: set(cs) for g, cs in M.CANONICAL_ENUM.items()}" in _LLM_SRC
      and "闭集外 code 被拦" in _LLM_SRC and "off_enum" in _LLM_SRC)
check("C7 结构规则①: merge 里 short_name 只落 evidence (没有把 short_name 当 code 用的路径)",
      "unmapped.append({\"short_name\": sn, \"det\": detcode})" in MG
      and "det.get(\"code\")" in MG and "ev = (row[4] if row else \"\") or sn" in MG)

print("== C8-C13. 任务A/B 第二轮: 禁止 token / ctr 复立 / 提案收敛 / 立码门槛 ==")
check("C8 禁止 token 表与闭集**互斥** (把合法 code 放进去 = 把好数据拦掉)",
      not (_RM.NON_CODE_TOKENS & _RM.CANONICAL_CODES) and len(_RM.NON_CODE_TOKENS) >= 20,
      "交集=%s" % sorted(_RM.NON_CODE_TOKENS & _RM.CANONICAL_CODES))
check("C8b scope/sitewide 是**合法 code**, 故意不在禁止表 (任务A 列的字段名里这两个是例外)",
      "scope" not in _RM.NON_CODE_TOKENS and "sitewide" not in _RM.NON_CODE_TOKENS
      and "scope" in _RM.CANONICAL_CODES and "sitewide" in _RM.CANONICAL_CODES)
check("C8c enforcement/policy 字面量也登记在禁止表 (实测 mod_review 被当 code 返回过)",
      {"mod_review", "ban", "remove", "banned", "conditional", "allowed"}
      <= _RM.NON_CODE_TOKENS)
check("C9c prompt c 加固: 输出前自检 + 话题禁令无具体码时留空 + 不许填 enforcement/policy 值",
      "输出前自检" in _LLM_SRC and "把具体话题名写进 proposed_code" in _LLM_SRC
      and "enforcement 值" in _LLM_SRC and "policy 值" in _LLM_SRC)
check("C13c llm_review 新增 --keys-file (population 逐字锁定; run_id 会被 upsert 改写)",
      '"--keys-file"' in _LLM_SRC and "_load_keys_file" in _LLM_SRC
      and "sn[:200]" in _LLM_SRC)
check("C13d --keys-file 支持 **JSONL** (TSV 遇含换行的 short_name 会断行 → 静默少跑)",
      "JSONL" in _LLM_SRC and 's.startswith("{")' in _LLM_SRC
      and "静默少跑 7 条" in _LLM_SRC)
check("C9 prompt 的禁止清单**现拼自** NON_CODE_TOKENS + 有无法映射就留空的硬约束",
      "M.NON_CODE_TOKENS" in _LLM_SRC and "一律非法" in _LLM_SRC
      and "必须填空串" in _LLM_SRC and "不许自造" in _LLM_SRC)
check("C9b prompt 里旧名不再作为**可选 code** (改码表回归守卫)",
      "behaviour_soft（全站性质选 reddit_wide）" not in _LLM_SRC
      and "be_civil（全站性质选 sitewide）" in _LLM_SRC)
check("C10 content_type_restricted: 组归属由 CTR_GROUP 单点决定 + 证据门两边同一支",
      "content_type_restricted" in _RM.CANONICAL_ENUM[_RM.CTR_GROUP]
      and _RM.CODE_GROUP["content_type_restricted"] == _RM.CTR_GROUP
      and "M.EVIDENCE_GATES" in _LLM_SRC and "M.evidence_ok" in _LLM_SRC
      and "RM.evidence_ok" in MG)
_SW: dict = {}
_STW, _ = _MRG.build_structured(
    [{"short_name": "Widgets", "description": "rule about widgets"}], "", "",
    {"Widgets": ("", "both", "unknown", "unknown", "no doxing of users", "no_doxxing", "high")},
    _SW)
check("C10b ★动态: no_doxxing 有等价概念 -> 升格成 sitewide(notes), 不进提案池",
      "sitewide" in _STW["notes"] and _STW["proposed"] == []
      and _SW.get("proposal_promoted") == 1,
      "notes=%s proposed=%s stats=%s" % (_STW["notes"], _STW["proposed"], _SW))
_SC2: dict = {}
_STC2, _ = _MRG.build_structured(
    [{"short_name": "Only static images allowed", "description": "only static images"}],
    "", "",
    {"Only static images allowed": ("", "post", "unknown", "unknown",
                                    "Only static images allowed",
                                    "content_type_restricted", "high")}, _SC2)
check("C10c ★动态: 证据够 -> 提案升格成 content_form.code=content_type_restricted (不重跑 LLM)",
      [b["code"] for b in _STC2["content_form"]] == ["content_type_restricted"]
      and _STC2["process"] == []
      and _SC2.get("proposal_promoted") == 1 and _STC2["proposed"] == [],
      "content_form=%s stats=%s" % (_STC2["content_form"], _SC2))
_SD2: dict = {}
_STD2, _ = _MRG.build_structured(
    [{"short_name": "Be Nice", "description": "be civil"}], "", "",
    {"Be Nice": ("", "post", "unknown", "unknown", "be nice to everyone",
                 "content_type_restricted", "low")}, _SD2)
check("C10d ★逆测证据门: 拿不出形式词 -> **不落码**, 但**留在 proposed** (任务C owner 明令)",
      _SD2.get("proposal_promoted", 0) == 0
      and _SD2.get("proposal_evidence_blocked") == 1
      and _STD2["content_form"] == [] and _STD2["process"] == []
      and _STD2["proposed"] == ["content_type_restricted"],
      "stats=%s proposed=%s" % (_SD2, _STD2["proposed"]))


def _conv(prop):
    _S: dict = {}
    _st, _ = _MRG.build_structured(
        [{"short_name": "No Spam Here", "description": "no spam"}], "", "",
        {"No Spam Here": ("", "both", "unknown", "unknown", "no spam", prop, "high")}, _S)
    return _st["proposed"], _S


_c1, _s1 = _conv("no_ai_content")
_c2, _s2 = _conv("no_ai_generated_content")
_c3, _s3 = _conv("no_bots")
_c4, _s4 = _conv("no_automated_engagement")


def _S_blocked() -> int:
    """4 次 _conv 里"受门码证据不足 -> 不落码、留 proposed"的次数 (任务C 新口径)。"""
    return sum(_s.get("proposal_evidence_blocked", 0) for _s in (_s1, _s2, _s3, _s4))
check("C11 ★任务C: 两族的每个拼法 canon_code 到**同一个** code (证据不足则留池 + 计数)",
      _RM.canon_code("no_ai_content") == _RM.canon_code("no_ai_generated_content")
      == "no_ai_generated_content"
      and _RM.canon_code("no_bots") == _RM.canon_code("no_automated_engagement")
      == "no_automated_engagement"
      and _c1 == _c2 == ["no_ai_generated_content"]
      and _c3 == _c4 == ["no_automated_engagement"]
      and _S_blocked() == 4,
      "ai=%s/%s bots=%s/%s blocked=%s" % (_c1, _c2, _c3, _c4, _S_blocked()))
check("C11b 两族**已立码** (bans 组) + PROPOSAL_CANON 因此清空 (没有只收敛不落码的名字)",
      _RM.CODE_GROUP["no_ai_generated_content"] == "bans"
      and _RM.CODE_GROUP["no_automated_engagement"] == "bans"
      and _RM.canon_proposal("no_ai_content") == "no_ai_generated_content"
      and _RM.canon_proposal("no_bots") == "no_automated_engagement"
      and _RM.PROPOSAL_CANON == frozenset())
check("C11c 文档 proposal_canon == 代码常量; alias 目标只有两种身份 (闭集 code / 提案名)",
      CB.get("proposal_canon") == sorted(_RM.PROPOSAL_CANON)
      and all(t in _RM.CANONICAL_CODES or t in _RM.PROPOSAL_CANON
              for t in _RM.CANONICAL_ALIASES.values()),
      "doc=%s" % (CB.get("proposal_canon"),))


def _thr_block(doc):
    i = doc.index("<!-- RULES-NEW-CODE-THRESHOLD-START -->")
    j = doc.index(FENCE, i)
    k = doc.index(FENCE, j + 3)
    raw = doc[j + 3:k].strip()
    if raw.startswith("json"):
        raw = raw[4:]
    return json.loads(raw)


TH = _thr_block(DOCS)
check("C12 立码门槛块 == 代码常量 + 三码 (ctr + 两族) + **owner 越过门槛的记录**在块里",
      TH.get("min_hits") == _RM.NEW_CODE_MIN_HITS
      and TH.get("min_subs") == _RM.NEW_CODE_MIN_SUBS
      and TH.get("new_codes_this_round") == [
          "content_type_restricted", "no_ai_generated_content", "no_automated_engagement"]
      and set((TH.get("owner_override") or {}).get("codes") or [])
      == {"no_ai_generated_content", "no_automated_engagement"}
      and (TH.get("owner_override") or {}).get("reason")
      and (TH.get("owner_override") or {}).get("measured_after_evidence_gate"),
      "doc=%s" % (TH,))
check("C12b new_code_threshold_ok 边界 (可判伪): 50/20 过; 49 或 19 或 39/39 不过",
      _RM.new_code_threshold_ok(50, 20) and not _RM.new_code_threshold_ok(49, 20)
      and not _RM.new_code_threshold_ok(50, 19)
      and not _RM.new_code_threshold_ok(39, 39))
check("C13 merge 新增 --proposed (提案池收敛的**脚本自有入口**) + 判据常量 + 升格计数",
      '"--proposed"' in MG and "PROPOSED_PENDING_SQL = (" in MG
      and "only_proposed" in MG and "proposal_promoted" in MG
      and "canon_proposal" in MG and "prop_code" in MG)
check("C13b merge 新增 --subs-file (任务A 复跑后的**定向重跑**入口 + 逐键比对跳过无变化)",
      '"--subs-file"' in MG and "_load_subs_file" in MG and "only_subs_file" in MG
      and "_new == _oldc" in MG and "merged_at" in MG)

print("== C14-C18. 任务C: ctr 独立成组 (content_form) + AI/自动化两族立码 + 证据门 ==")
# 背景 (owner 2026-09-18 任务C): ① 两族立码 (bans; 各拼法只做 alias, **一个概念一个码**);
#   ② ctr 从 process 独立成 content_form (组归属收敛到 sub_rules_map.CTR_GROUP **一行开关**);
#   ③ 证据门从"只判 ctr"扩成**门表** (AI/自动化各一条), 拿不出证据词 -> 不落码、留 proposed。
_RM_SRC = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_rules_map.py"))
check("C14 ★形状变更全链同步: content_form 在 STRUCTURED_KEYS + 文档机器可读块 + 闭集组",
      "content_form" in STRUCTURED_KEYS and "content_form" in SHAPE["structured"]
      and "content_form" in _RM.CANONICAL_ENUM
      and set(_RM.CANONICAL_ENUM["content_form"]) == {"content_type_restricted"}
      and "content_type_restricted" not in _RM.CANONICAL_ENUM["process"]
      and "content_type_restricted" not in _RM.CANONICAL_ENUM["bans"],
      "keys=%s enum=%s" % (STRUCTURED_KEYS, list(_RM.CANONICAL_ENUM)))
check("C14b ★组归属 = 一行开关 CTR_GROUP: 基表里没有 ctr, 组装式只有一处",
      isinstance(_RM.CTR_GROUP, str) and _RM.CTR_GROUP in ("content_form", "process")
      and all("content_type_restricted" not in cs for cs in _RM._BASE_ENUM.values())
      and 'CANONICAL_ENUM[CTR_GROUP] = CANONICAL_ENUM.get(CTR_GROUP, ()) + '
      '("content_type_restricted",)' in _RM_SRC
      and set(_RM.CODE_GROUP) == _RM.CANONICAL_CODES,
      "CTR_GROUP=%r base=%s" % (_RM.CTR_GROUP, list(_RM._BASE_ENUM)))
import scripts.llm_review_sub_rules as _LR  # noqa: E402  (prompt 的组清单现拼自 WHITELIST)
_gl = _LR.group_lines()
_gl_rows = [ln for ln in _gl.splitlines() if ln.startswith("content_form(")]
_wl_keep = _LR.WHITELIST.get("content_form")
try:
    _LR.WHITELIST["content_form"] = set()     # 模拟"组被开关挪走" = 空组
    _gl_empty = _LR.group_lines()
finally:
    _LR.WHITELIST["content_form"] = _wl_keep
check("C14c ★空组不渲染: 有码 -> 恰一行; 置空 -> 整行消失 (不留 content_form(): 空清单)",
      len(_gl_rows) == 1 and "content_type_restricted" in _gl_rows[0]
      and "content_form(" not in _gl_empty
      and len(_gl_empty.splitlines()) == len(_gl.splitlines()) - 1,
      "row=%s" % (_gl_rows,))
check("C14d 未被分派的组名不得是真 code (content_form 进 NON_CODE_TOKENS, 与闭集互斥)",
      "content_form" in _RM.NON_CODE_TOKENS
      and not (_RM.NON_CODE_TOKENS & _RM.CANONICAL_CODES))
_AI_ALIAS = [a for a, t in _RM.CANONICAL_ALIASES.items() if t == "no_ai_generated_content"]
_AUTO_ALIAS = [a for a, t in _RM.CANONICAL_ALIASES.items() if t == "no_automated_engagement"]
check("C15 ★两族立码: 每个拼法 canon_code 到**同一个** canonical (不是每个拼法一个码)",
      len(_AI_ALIAS) >= 10 and len(_AUTO_ALIAS) >= 6
      and {_RM.canon_code(a) for a in _AI_ALIAS} == {"no_ai_generated_content"}
      and {_RM.canon_code(a) for a in _AUTO_ALIAS} == {"no_automated_engagement"}
      and _RM.CODE_GROUP["no_ai_generated_content"] == "bans"
      and _RM.CODE_GROUP["no_automated_engagement"] == "bans",
      "ai=%d auto=%d" % (len(_AI_ALIAS), len(_AUTO_ALIAS)))
check("C15b ★证据门 (正/逆都真跑): AI 要 ai/chatgpt/llm/generated/machine…; 自动化要 bot/automated/script…",
      _RM.ai_evidence_ok("No AI/ChatGPT responses.", "No AI")
      and _RM.ai_evidence_ok("", "Please avoid using Large Language Models here")
      and _RM.ai_evidence_ok("proibido compartilhar IA", "")
      and _RM.ai_evidence_ok("text generated by machines", "")
      and not _RM.ai_evidence_ok("Content must be in English", "Content Guidelines")
      and _RM.automation_evidence_ok("Spambots will be banned on sight.", "")
      and _RM.automation_evidence_ok("No mercy for machines.", "Real botposting hours.")
      and _RM.automation_evidence_ok("no automated tools", "")
      and not _RM.automation_evidence_ok("Be nice to each other", "Be Civil")
      and _RM.evidence_ok("no_selfpromo", "whatever")   # 未登记 = 无门 (恒真)
      and set(_RM.EVIDENCE_GATES) == {"content_type_restricted",
                                      "no_ai_generated_content",
                                      "no_automated_engagement"}
      and set(_RM.EVIDENCE_GATES) <= _RM.CANONICAL_CODES,
      "gates=%s" % sorted(_RM.EVIDENCE_GATES))
_SB: dict = {}
_STB, _ = _MRG.build_structured(
    [{"short_name": "Content Guidelines", "description": "content must be in english"}], "", "",
    {"Content Guidelines": ("", "post", "unknown", "unknown", "Content must be in English",
                            "no_ai_content", "high")}, _SB)
check("C15c ★真跑: AI 族拿不出证据词 -> 不落码 + **留 proposed** (owner 明令)",
      [b["code"] for b in _STB["bans"]] == []
      and _STB["proposed"] == ["no_ai_generated_content"]
      and _SB.get("proposal_evidence_blocked") == 1,
      "bans=%s proposed=%s stats=%s" % ([b["code"] for b in _STB["bans"]],
                                       _STB["proposed"], _SB))
_SG: dict = {}
_raised = False
_cg_keep = dict(_RM.CODE_GROUP)
try:
    _RM.CODE_GROUP["no_selfpromo"] = "__weird_group__"
    try:
        _MRG.build_structured([{"short_name": "No Spam", "description": "no spam"}], "", "", {}, _SG)
    except AssertionError:
        _raised = True
finally:
    _RM.CODE_GROUP.clear()
    _RM.CODE_GROUP.update(_cg_keep)
check("C16 ★逆测 fail-closed: 未登记的分组 -> 抛 AssertionError (旧行为是静默塞进 notes)",
      _raised, "raised=%s" % _raised)
check("C17 merge 分派 content_form + structured 字面量 + 文档 §2.1 同步",
      'st = {k: [] for k in ("bans", "topic_bans", "process", "content_form")}' in MG
      and '"content_form": st["content_form"]' in MG
      and 'elif grp == "content_form"' in MG
      and "content_form" in SHAPE["structured"] and "content_form" in DOCS)
check("C18 别名表无悬空 target: 每个 alias 都 canon_code 到闭集内的同一个值",
      all(_RM.canon_code(a) == t for a, t in _RM.CANONICAL_ALIASES.items())
      and all(t in _RM.CANONICAL_CODES for t in _RM.CANONICAL_ALIASES.values())
      and not _RM.PROPOSAL_CANON)

print("== D4-D7. 动态: 真跑 merge_sub_rules.build_structured() (假行) ==")
# 为什么是"真跑": 直接调**生产同一支函数**(不是测试里再抄一份逻辑) —— 抄一份只会测到抄的那份。
_F_RAW = [
    {"short_name": "No Self Promotion", "description": "no spam or advertising"},
    {"short_name": "Be Civil", "description": "be respectful and follow reddiquette"},
    {"short_name": "No Politics", "description": "no politics allowed"},
    {"short_name": "Follow the sitewide Reddit rules",
     "description": "no doxxing / personal information"},
    {"short_name": "No Selling", "description": "no selling anything here"},
    {"short_name": "No Soliciting", "description": "do not solicit"},
    {"short_name": "No Service Offers", "description": "offering services is banned"},
    {"short_name": "Title format", "description": "titles must include a tag"},
]
_S4: dict = {}
_ST4, _ = _MRG.build_structured(_F_RAW, "", "", {}, _S4)
_bans4 = [b["code"] for b in _ST4["bans"]]
_topic4 = [b["code"] for b in _ST4["topic_bans"]]
_proc4 = [b["code"] for b in _ST4["process"]]
check("D4 5 类落点: canonical / topic_bans=politics / notes=be_civil+sitewide",
      "no_selfpromo" in _bans4 and _topic4 == ["politics"] and _proc4 == ["title_format_required"]
      and "be_civil" in _ST4["notes"] and "sitewide" in _ST4["notes"],
      "bans=%s topic=%s proc=%s notes=%s" % (_bans4, _topic4, _proc4, _ST4["notes"]))
check("D4b 3 合 1 生效: no_selling / no_soliciting / no_service_offers 三个 det -> no_soliciting",
      [_MRG.DET_CANONICAL[d] for d in ("no_selling", "no_soliciting", "no_service_offers")]
      == [("bans", "no_soliciting")] * 3 and _bans4.count("no_soliciting") == 1,
      "bans=%s" % (_bans4,))
check("D4c short_name 只是证据文本: evidence 仍是原文 (没被当成 code)",
      all(b["evidence"] in [r["short_name"] for r in _F_RAW]
          for g in ("bans", "topic_bans", "process") for b in _ST4[g])
      and "No Politics" in [b["evidence"] for b in _ST4["topic_bans"]])
check("D4d 假行 unmapped == 0 且 sitewide 没进 code/topic_bans (改码表之后不再长尾)",
      _ST4["unmapped"] == [] and _S4.get("det_unregistered", 0) == 0
      and "sitewide" not in _bans4 and "sitewide" not in _topic4)
# D5 ★逆测 (fail-closed): 未登记的新 det **必须**落 unmapped, 不许静默丢
_orig_map_one = _RM.map_one
try:
    _RM.map_one = lambda sn, desc="": {"code": "__new_det__", "applies_to": "both",
                                       "policy": "unknown", "enforcement": "unknown",
                                       "evidence": sn}
    _S5: dict = {}
    _ST5, _ = _MRG.build_structured([{"short_name": "Brand New Rule", "description": ""}],
                                    "", "", {}, _S5)
finally:
    _RM.map_one = _orig_map_one
check("D5 ★逆测 fail-closed: 未登记的新 det -> 落 unmapped (逼人来归类, 不是静默长尾)",
      _ST5["unmapped"] == [{"short_name": "Brand New Rule", "det": "__new_det__"}]
      and _S5.get("det_unregistered") == 1,
      "unmapped=%s stats=%s" % (_ST5["unmapped"], _S5.get("det_unregistered")))
# D6 LLM code 越界 -> 计数 + 回落 det 映射 (不静默丢)
_S6: dict = {}
_ST6, _ = _MRG.build_structured(
    [{"short_name": "No Self Promotion", "description": "no spam"}], "", "",
    {"No Self Promotion": ("totally_made_up_code", "both", "unknown", "banned", "ev", "", "high")},
    _S6)
check("D6 LLM 越界 code -> 计数 + 回落 det 映射 (既有计数也不丢数据)",
      [b["code"] for b in _ST6["bans"]] == ["no_selfpromo"]
      and _S6.get("llm_code_off_enum") == 1 and _ST6["unmapped"] == []
      and _ST6["disagreements"][0].get("out_of_enum") is True,
      "bans=%s stats=%s" % ([b["code"] for b in _ST6["bans"]], _S6))
# D7 LLM 历史 code -> canonical 归一 (库里不会同时留 no_nsfw 与 no_nsfw_content 两套)
_S7: dict = {}
_ST7, _ = _MRG.build_structured(
    [{"short_name": "NSFW Rule", "description": ""}, {"short_name": "Be Nice", "description": ""}],
    "", "",
    {"NSFW Rule": ("no_nsfw_content", "both", "unknown", "banned", "ev", "", "high"),
     "Be Nice": ("behaviour_soft", "both", "unknown", "unknown", "ev", "", "high")},
    _S7)
check("D7 LLM 历史 code 归一: no_nsfw_content -> no_nsfw / behaviour_soft -> be_civil",
      [b["code"] for b in _ST7["topic_bans"]] == ["no_nsfw"] and _ST7["notes"] == ["be_civil"],
      "topic=%s notes=%s" % ([b["code"] for b in _ST7["topic_bans"]], _ST7["notes"]))
check("D7b no_service_offers 保留为合法 code (活消费方 outreach_advice 依赖它)",
      _RM.canon_code("no_service_offers") == "no_service_offers"
      and "no_service_offers" in _RM.CANONICAL_ENUM["bans"])


print("== A1-A6. 任务A: rule_flags / rule_evidence 归一到 canonical (同一张 alias 表) ==")
# 背景: sub_rules.py 写 rule_flags/rule_evidence 用的是 FLAG_PATTERNS 的**检测器老名**
#   (nsfw_18 / megathread / points_to_wiki / no_selling / survey_banned), 而 merge 写的
#   rules_json.structured 早已 canonical —— 同一概念两套名字, 消费方按字面量比较必有一边失效。
# 纪律: 归一只走 sub_rules_map.CANONICAL_ALIASES / can_code(), **不另写映射**。
import pathlib as _pathlib  # noqa: E402
import re as _re  # noqa: E402

from vibedollar_v2.pipeline import sub_rules as _SR  # noqa: E402
from vibedollar_v2.pipeline import outreach_advice as _OA  # noqa: E402

_SR_SRC = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_rules.py"))
check("A1 写库前过 canonical: canon_flags / canon_evidence 走 sub_rules_map.canon_code",
      "RM.canon_code" in _SR_SRC
      and 'r = dict(r, flags=_canon, evidence=_ev)' in _SR_SRC
      and '",".join(r["flags"])' in _SR_SRC
      and 'json.dumps(r["evidence"]' in _SR_SRC,
      "写库段没走归一?")
_LEGACY = _SR.legacy_codes()
check("A2 ★穷举 fail-closed: FLAG_PATTERNS 每个检测器名都能 canon_code 到闭集内",
      all(_RM.canon_code(c) for c in _SR.FLAG_PATTERNS)
      and set(_LEGACY) == {c for c in _SR.FLAG_PATTERNS if _RM.canon_code(c) != c}
      and _LEGACY,
      "off=%s legacy=%s" % ([c for c in _SR.FLAG_PATTERNS if not _RM.canon_code(c)], _LEGACY))
_SR.FLAG_PATTERNS["__brand_new_det__"] = [r"never matches"]
check("A2b ★逆测: 新加检测器不登记 alias -> 立刻进 legacy_codes (穷举腿会红, 逼人归类)",
      "__brand_new_det__" in _SR.legacy_codes()
      and not _RM.canon_code("__brand_new_det__"))
del _SR.FLAG_PATTERNS["__brand_new_det__"]

_cf, _cfb = _SR.canon_flags(["nsfw_18", "no_selling", "survey_banned", "no_selfpromo",
                             "no_selling"])
_ce, _ceb = _SR.canon_evidence({"nsfw_18": "a", "min_karma": "k10", "no_selling": "b"})
check("A3 动态: 旧名 -> canonical (去重) / 数值键 min_karma 原样保留 / 不产第二套名字",
      _cf == ["no_nsfw", "no_soliciting", "no_selfpromo"] and _cfb == []
      and set(_ce) == {"no_nsfw", "min_karma", "no_soliciting"} and _ceb == []
      and _ce["min_karma"] == "k10",
      "flags=%s ev=%s" % (_cf, _ce))
_r8 = _SR.analyze("No selling or advertising. NSFW 18+ content is not allowed. "
                  "See the wiki for rules.", "submit_text")
_c8, _b8 = _SR.canon_flags(_r8["flags"])
check("A4 动态: 真跑 analyze() -> 落库值全是闭集内 canonical (旧名 0 残留)",
      _b8 == [] and _c8 and all(c in _RM.CANONICAL_CODES for c in _c8)
      and "no_soliciting" in _c8 and "no_nsfw" in _c8 and "read_the_faq" in _c8,
      "det=%s -> canon=%s" % (_r8["flags"], _c8))


def _consumer_blob():
    """消费方源码 (剥掉整行注释)。定义处 excluded: 检测器表 / alias 表 / det 表。"""
    _defs = {"vibedollar_v2/pipeline/sub_rules.py",
             "vibedollar_v2/pipeline/sub_rules_map.py",
             "scripts/merge_sub_rules.py"}
    out = []
    for _d in ("vibedollar_v2", "scripts"):
        for _p in (_pathlib.Path(_ROOT) / _d).rglob("*.py"):
            if "__pycache__" in str(_p):
                continue
            _rel = str(_p.relative_to(_ROOT)).replace("\\", "/")
            if _rel in _defs:
                continue
            _txt = _p.read_text(encoding="utf-8", errors="replace")
            out.append((_rel, chr(10).join(ln for ln in _txt.splitlines()
                                           if not ln.lstrip().startswith("#"))))
    return out


_CONSUMERS = _consumer_blob()
_hits: list = []
for _lg in _LEGACY:
    _rx = _re.compile(r"\b" + _re.escape(_lg) + r"\b")
    for _rel, _txt in _CONSUMERS:
        if _rx.search(_txt):
            _hits.append("%s:%s" % (_rel, _lg))
check("A5 ★消费方不再按旧码字面量比较 (vibedollar_v2 + scripts 全扫; 定义处除外)",
      not _hits, "命中: %s" % _hits[:6])

_RV_L1 = {"known": True, "comment_removal_rate": 0.01, "link_flair_enabled": False,
          "restrict_commenting": False, "restrict_posting": False}
_LEAD = {"subreddit": "x", "title": "t", "body": "b", "comment_id": "", "kw": "k"}


def _rj(bans, scope=None):
    return {"fetched_at": "2026-09-18 00:00:00",
            "rules_url": "https://www.reddit.com/r/x/about/rules/",
            "raw": [{"short_name": "No Service Offers", "description": "offering services"}],
            "structured": {"bans": bans, "topic_bans": [], "process": [], "gates": {},
                           "gates_stated": [], "notes": [], "scope": scope}}


_SO = {"code": "no_service_offers", "applies_to": "comment", "enforcement": "ban",
       "policy": "banned", "evidence": "No Service Offers"}
_SP = {"code": "no_selfpromo", "applies_to": "both", "enforcement": "unknown",
       "policy": "banned", "evidence": "No Self Promotion"}
_rv_so = _OA.rules_view(_rj([dict(_SP), dict(_SO)]))
_p_so = _OA.draft_prompt(_LEAD, _RV_L1, "careful", [], _rv_so)
check("A6 RULE_SERVICE_OFFERS 语义**不变**: canonical code 仍出提示 + 进 bans/enforcement",
      _OA.RULE_SERVICE_OFFERS == "no_service_offers"
      and [b["code"] for b in _rv_so["bans"]] == ["no_selfpromo", "no_service_offers"]
      and "禁提供服务要约" in _p_so and "no_service_offers" in _p_so
      and {"code": "no_service_offers", "enforcement": "ban"} in _rv_so["enforcement_notes"],
      "bans=%s" % [b["code"] for b in _rv_so["bans"]])
_rv_old = _OA.rules_view(_rj([dict(_SP), {"code": "no_selling", "applies_to": "comment", "policy": "banned", "evidence": "No Selling"}]))
_p_old = _OA.draft_prompt(_LEAD, _RV_L1, "careful", [], _rv_old)
check("A6b ★逆测: 旧名 no_selling 写进 structured.bans **不**命中 (消费方只认 canonical)",
      [b["code"] for b in _rv_old["bans"]] == ["no_selfpromo"]
      and "禁提供服务要约" not in _p_old)

print("== B1-B6. 任务B: 第 18 个 det scope 落进 structured ==")
check("B1 文档 det_canonical 的 scope = ['scope','scope'] (不再是 skip), 且与代码一致",
      (CB.get("det_canonical") or {}).get("scope") == ["scope", "scope"]
      and _MRG.DET_CANONICAL["scope"] == ("scope", "scope"))
check("B1b scope 是闭集内 code 且属 notes 组 (表格落点纪律)",
      "scope" in _RM.CANONICAL_CODES and _RM.CODE_GROUP["scope"] == "notes")
# 2026-09-18 任务A(方案②): scope 落库前**必须**有复核判 keep (fail-closed)。
#   所以这一段的每个 build_structured 都要显式喂 scope_review —— 这正是新纪律的体现:
#   没喂 = 未复核 = 不落 (见下面的 B7 逆测)。
_S9: dict = {}
_ST9, _ = _MRG.build_structured(
    [{"short_name": "Stay on topic", "description": "posts must be related to the sub"},
     {"short_name": "Relevance", "description": "keep posts on-topic"},
     {"short_name": "No Self Promotion", "description": "no spam"}], "", "", {}, _S9,
    scope_review={"Stay on topic": "keep"})
check("B2 动态: det=scope -> structured.scope.text = 规则标题原文 (第一条, 不叠加)",
      _ST9["scope"] == {"text": "Stay on topic"}
      and _ST9["by"].get("scope") == "rules_api" and _S9.get("scope_text_set") == 1,
      "scope=%s by=%s" % (_ST9["scope"], _ST9.get("by")))
check("B2b scope 不混进 bans/topic_bans/process/notes (它是'允许什么', 不是约束)",
      [b["code"] for b in _ST9["bans"]] == ["no_selfpromo"] and _ST9["topic_bans"] == []
      and _ST9["process"] == [] and _ST9["notes"] == [] and _ST9["unmapped"] == [])
check("B2c 形状: scope 仍是 {'text': ...} 单键; structured 键集合 == STRUCTURED_KEYS (无新键)",
      set(_ST9["scope"]) == {"text"} and set(_ST9) == set(_MRG.STRUCTURED_KEYS)
      and len(_ST9) == len(_MRG.STRUCTURED_KEYS))
_LONG = "Stay on topic " * 40
_S10: dict = {}
_ST10, _ = _MRG.build_structured([{"short_name": _LONG, "description": "stay on topic"}],
                                 "", "", {}, _S10,
                                 scope_review={_LONG[:_MRG.SCOPE_TEXT_MAX]: "keep"})
check("B3 ★超长截断: 版规标题 > 上限 -> scope.text 截到 SCOPE_TEXT_MAX, 全文不进库",
      len(_LONG) > _MRG.SCOPE_TEXT_MAX
      and len(_ST10["scope"]["text"]) == _MRG.SCOPE_TEXT_MAX
      and _MRG.SCOPE_TEXT_MAX <= _OA.DRAFT_RULE_EXCERPT,
      "len=%s max=%s" % (len(_ST10["scope"]["text"]), _MRG.SCOPE_TEXT_MAX))
_rj_b = _rj([dict(_SP)], None)
_rj_a = _rj([dict(_SP)], {"text": _ST9["scope"]["text"]})
_rj_a2 = _rj([dict(_SP)], {"text": _ST10["scope"]["text"]})
_p_b = _OA.draft_prompt(_LEAD, _RV_L1, "careful", [], _OA.rules_view(_rj_b))
_p_a = _OA.draft_prompt(_LEAD, _RV_L1, "careful", [], _OA.rules_view(_rj_a))
_p_a2 = _OA.draft_prompt(_LEAD, _RV_L1, "careful", [], _OA.rules_view(_rj_a2))
_diff = [ln for ln in _p_a.splitlines() if ln not in _p_b.splitlines()]
check("B4 ★消费方真跑 (outreach_advice.draft_prompt) 前后 diff = 恰多一行「- 话题范围: …」",
      len(_diff) == 1 and _diff[0].startswith("- 话题范围: ")
      and "Stay on topic" in _diff[0],
      "diff=%s" % (_diff,))
check("B5 ★截断在**提示词层**也生效: 200 字 scope 的增量 < 400 字 (不撑爆任务书)",
      0 < len(_p_a2) - len(_p_b) < 400
      and "- 话题范围: " in _p_a2 and len(_p_a2) < len(_p_b) + 400,
      "增量=%d" % (len(_p_a2) - len(_p_b)))
check("B6 rules_view 是消费侧第二道截断 (DRAFT_RULE_EXCERPT), 两道口径一致",
      len(_OA.rules_view(_rj([], {"text": "x" * 1000}))["scope"]["text"])
      == _OA.DRAFT_RULE_EXCERPT
      and _MRG.SCOPE_TEXT_MAX <= _OA.DRAFT_RULE_EXCERPT)

print("== B7-B13. 任务A(方案②): scope.text **必须经复核才落** (fail-closed + drop 清除) ==")
# 背景: 已落的 14,459 行里 1,597 行 (11%) 不是话题范围陈述 (Personal Attacks / Rule 1 /
#   Rules / 2. …), 而它们**全都过了 det 映射那一关**。所以闸门不能设在 det 侧, 只能设成
#   "没有复核判 keep 就不落"。
_SC: dict = {}
_STC, _ = _MRG.build_structured(
    [{"short_name": "Stay on topic", "description": "posts must be related to the sub"}],
    "", "", {}, _SC)
check("B7 ★逆测 fail-closed: 未复核 → structured.scope 为 None + 计数 scope_text_unreviewed",
      _STC["scope"] is None and _SC.get("scope_text_unreviewed") == 1
      and _SC.get("scope_text_set", 0) == 0,
      "scope=%s stats=%s" % (_STC["scope"], _SC))
_SD: dict = {}
_STD, _ = _MRG.build_structured(
    [{"short_name": "Personal Attacks", "description": "no personal attacks; stay on topic"}],
    "", "", {}, _SD, scope_review={"Personal Attacks": "drop"})
check("B8 复核判 drop → 不落 + 计数 scope_text_dropped (与'未复核'分档, 否则分不清原因)",
      _STD["scope"] is None and _SD.get("scope_text_dropped") == 1
      and _SD.get("scope_text_set", 0) == 0,
      "scope=%s stats=%s" % (_STD["scope"], _SD))
check("B8b ★drop 时返回值必须是 None —— merge 的 --scope 靠'新旧值比较'把已落旧脏值清掉",
      _STD["scope"] is None and _ST9["scope"] == {"text": "Stay on topic"})
_RAW9 = [{"short_name": "Stay on topic", "description": "posts must be related to the sub"},
         {"short_name": "Relevance", "description": "keep posts on-topic"}]
_c9, _d9 = _MRG.scope_candidate(_RAW9, {})
_ST9b, _ = _MRG.build_structured(_RAW9, "", "", {}, {}, scope_review={_c9: "keep"})
check("B9 ★同源: scope_candidate() == build_structured 判 keep 后落的值 (不是两份判据)",
      _c9 == "Stay on topic" and _ST9b["scope"] == {"text": _c9} and bool(_d9),
      "cand=%r desc=%r" % (_c9, _d9))
_LLMR = {"Relevance": ("scope", "post", "unknown", "unknown", "evidence-text", "", "high")}
_RAW9b = [{"short_name": "No Self Promotion", "description": "no spam"},
          {"short_name": "Relevance", "description": "keep posts on-topic"}]
_c9b, _ = _MRG.scope_candidate(_RAW9b, _LLMR)
_ST9c, _ = _MRG.build_structured(_RAW9b, "", "", _LLMR, {},
                                 scope_review={"evidence-text": "keep"})
check("B9b 同源(LLM 支): 候选与落点都用 LLM 证据文本 (第一条 code=scope 的那条规则)",
      _c9b == "evidence-text" and _ST9c["scope"] == {"text": "evidence-text"},
      "cand=%r scope=%s" % (_c9b, _ST9c["scope"]))
_S9d: dict = {}
_ST9d, _ = _MRG.build_structured(_RAW9, "", "", {}, _S9d,
                                 scope_review={"Relevance": "keep"})
check("B9c ★同源不变量: 第一条候选判 drop/未复核后**不顺延**给后面的候选 (复核不会被绕过)",
      _ST9d["scope"] is None and _S9d.get("scope_text_unreviewed") == 1
      and _S9d.get("scope_text_set", 0) == 0,
      "scope=%s stats=%s" % (_ST9d["scope"], _S9d))
check("B10 ★--scope 双向: 选中所有有 structured 的行 + 用**新旧值比较**跳过无变化者",
      "if structured.get(\"scope\") == _old_scope:" in MG
      and '_where += " AND jsonb_exists(rules_json, ' + SQ + 'structured' + SQ + ')"' in MG
      and "scope_by_sub.get(_ck(nm)) or {}" in MG
      and "def _ck(name)" in MG,   # 2026-09-19: 查表键**归一** (大小写不敏感)
      "缺: 新旧值比较 或 选中范围 或 复核表注入")
check("B11 复核表名/verdict 闭集**单点定义**: merge 常量 = 复核脚本用的常量",
      _MRG.SCOPE_VERDICTS == ("keep", "drop") and _MRG.SCOPE_REVIEW_TABLE == "sub_scope_llm"
      and "MRG.SCOPE_VERDICTS" in _LLM_SRC and "sub_scope_llm" in _LLM_SRC
      and "SCOPE_PROMPT_VERSION" in _LLM_SRC)
check("B12 merge 在无复核表时**明确报**'未复核就不落', 不静默空 scope",
      "无 %s 表" in MG and "PRAGMA table_info(sub_scope_llm)" in MG)


def _scope_block(doc):
    i = doc.index("<!-- RULES-SCOPE-REVIEW-START -->")
    j = doc.index(FENCE, i)
    k = doc.index(FENCE, j + 3)
    raw = doc[j + 3:k].strip()
    if raw.startswith("json"):
        raw = raw[4:]
    return json.loads(raw)


SB = _scope_block(DOCS)
_sv = _re.search(r'SCOPE_PROMPT_VERSION = "([^"]+)"', _LLM_SRC).group(1)
check("B13 文档 scope 复核块 == 代码常量 (表名/verdict 闭集/prompt 版本/闸门语义)",
      SB.get("table") == _MRG.SCOPE_REVIEW_TABLE
      and SB.get("verdicts") == list(_MRG.SCOPE_VERDICTS)
      and SB.get("prompt_version") == _sv
      and SB.get("gate") == "fail-closed",
      "doc=%s code=(%s,%s,%s)" % (SB, _MRG.SCOPE_REVIEW_TABLE, _MRG.SCOPE_VERDICTS, _sv))
check("B14 ops_check 采集 scope 闸门四数 + 脏值进判级 (采了没人看 = 白采)",
      'scope_dirty' in OC and 'scope_reviewed' in OC and '"scope_placed"' in OC
      and "scope_dirty=None" in OC and "scope_dirty" in IN
      and "scope 复核 (fail-closed)" in IN)
check("B15 逆测口径: 无复核表时三个数是 None(**不是 0**) —— 0 会被读成'复核过但全 drop'",
      '_rl["scope_reviewed"] = _rl["scope_keep"] = _rl["scope_drop"] = None' in OC
      and "_rlc.rollback()" in OC)

print("== P. 内容判据 (2026-09-18 P0: 时间戳判据 + 人工顺序纪律 → 内容判据) ==")
import hashlib as _hl  # noqa: E402
from vibedollar_v2.pipeline import sub_rules_map as _RMF  # noqa: E402
from vibedollar_v2.pipeline import sub_rules as _SRF      # noqa: E402
_SR_SRC = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_rules.py"))
_SR_CODE = chr(10).join(ln for ln in _SR_SRC.splitlines() if not ln.lstrip().startswith("#"))
_MAP_SRC = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_rules_map.py"))
_BG = _read(os.path.join(_ROOT, "scripts", "backfill_rules_raw_hash.py"))
_BG_CODE = chr(10).join(ln for ln in _BG.splitlines() if not ln.lstrip().startswith("#"))
_PS = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "post_store.py"))

check("P1 指纹函数**单一真源**: 只有 sub_rules_map 定义 def raw_fingerprint(, 三条腿都调它",
      "def raw_fingerprint(" in _MAP_SRC and _MAP_SRC.count("def raw_fingerprint(") == 1
      and "raw_fingerprint(" in _SR_CODE and "raw_fingerprint(" in _MG_CODE
      and "raw_fingerprint(" in _BG_CODE)
check("P1b 三条腿**没有第二份实现** (md5(json.dumps(...)) 只出现在 sub_rules_map)",
      _SR_CODE.count("md5(") == 0 and _MG_CODE.count("md5(") == 0
      and "md5(" in _MAP_SRC)
check("P1c 规范化口径写死在常量里 (排序键 + 稳定分隔符 + 不转义中文)",
      "FINGERPRINT_JSON_KW" in _MAP_SRC and "sort_keys" in _MAP_SRC
      and "separators" in _MAP_SRC and "ensure_ascii" in _MAP_SRC)

_fp = _RMF.raw_fingerprint
check("P2 指纹真跑: 键序不影响 (sort_keys)", _fp({"b": 1, "a": 2}) == _fp({"a": 2, "b": 1}))
check("P2b 指纹真跑: 内容变了指纹就变 (自愈判据的前提)",
      _fp([{"short_name": "No spam"}]) != _fp([{"short_name": "No spam!"}]))
check("P2c 指纹真跑: **None(rules_json IS NULL) 与 [](阴性缓存) 必须不同**",
      _fp(None) != _fp([]) and _fp(None) == _fp("null") and _fp([]) == _fp("[]"))
check("P2d 指纹真跑: 等价 JSON 文本与已解析对象同值 (SQL 侧 (rules_json->'raw')::text 可直接传)",
      _fp('[{"a": 1, "b": [1, 2]}]') == _fp([{"b": [1, 2], "a": 1}]))
check("P2e 指纹确定性: 同输入两次调用同值 + 32 位十六进制",
      _fp([1, 2, 3]) == _fp([1, 2, 3]) and len(_fp([1, 2, 3])) == 32)

_FPROW = [{"short_name": "Be civil", "description": "no spam"}]
_H = _fp(_FPROW)
_AT = "2026-09-18 10:00:00"
check("P3 --missing 判据 ①: rules_analyzed_at IS NULL → no_analysis (合并腿先落 structured 也不算已分析)",
      _SRF.missing_reason(_H, _FPROW, None, _AT) == "no_analysis")
check("P3b 判据 ②: 指纹为空 (列刚加/回填留空) → hash_null",
      _SRF.missing_reason("", _FPROW, _AT, _AT) == "hash_null")
check("P3c 判据 ③ ★自愈主判据: 指纹 ≠ 当前 raw 指纹 → hash_mismatch",
      _SRF.missing_reason(_fp([{"short_name": "OLD"}]), _FPROW, _AT, _AT) == "hash_mismatch")
check("P3d 判据 ④ 兜底: 指纹一致但 rules_fetched_at 比 rules_analyzed_at 新 → text_stale",
      _SRF.missing_reason(_H, _FPROW, _AT, "2026-09-18 11:00:00") == "text_stale")
check("P3e 逆测: 指纹一致 + 时间戳不新 → **空串** (不重分析; 否则每轮全表白跑)",
      _SRF.missing_reason(_H, _FPROW, _AT, "2026-09-18 09:00:00") == "")
check("P3f 逆测: fetched_at 为 NULL 时**不判过期** (不编数据)",
      _SRF.missing_reason(_H, _FPROW, _AT, None) == "")

check("P4 分析腿: rules_analyzed_at 与 analyzed_raw_hash 在**同一条 UPDATE** 里写",
      "rules_analyzed_at=?, analyzed_raw_hash=?" in _SR_CODE
      and "WHERE display_name=?" in _SR_CODE)
check("P4b 分析腿: 指纹取自该行的 rules_json->'raw' (与判据同一份输入)",
      "rules_json->'raw'" in _SR_CODE and "RM.raw_fingerprint(raw)" in _SR_CODE)
check("P4c 分析腿: 判据是 Python 侧内容比较 (扫全表轻列 / 不在 SQL 里另凑一份指纹)",
      "_scan_missing" in _SR_CODE and "MISSING_SCAN_PAGE" in _SR_CODE)

check("P5 ★合并腿**不再写** rules_analyzed_at (该语义归分析腿独占 —— 本次 P0 的根因)",
      "rules_analyzed_at" not in _MG_CODE)
check("P5b 合并腿写 analyzed_raw_hash, 且仍按主键回写",
      "analyzed_raw_hash=?" in _MG_CODE and "WHERE id=?" in _MG_CODE)
check("P5c 合并腿增量判据含'structured 比 raw 旧' (raw 被原地刷新时自动重算)",
      "STRUCT_STALE_SQL" in _MG_CODE and "merged_at" in _MG_CODE)
check("P5d 合并腿用 metrics._conn() → **显式**补列 (不走 post_store.init_tables)",
      "ensure_rules_columns" in _MG_CODE)

check("P6 回填脚本判据**: merged_at >= rules_fetched_at 且 rules_analysis_source <> ''",
      "PROVABLE_SQL" in _BG_CODE
      and ">= rules_fetched_at" in _BG_CODE
      and "rules_analysis_source" in _BG_CODE)
check("P6b ★回填脚本**绝不写** rules_analyzed_at (只写指纹; 注明/打印提到它不算写)",
      "SET rules_analyzed_at" not in _BG_CODE and "rules_analyzed_at=?" not in _BG_CODE
      and "SET analyzed_raw_hash=?" in _BG_CODE)
check("P6c 回填脚本默认 dry-run (--apply 才写), 且回填也走 WHERE id=? (Index Scan)",
      '"--apply"' in _BG_CODE and "WHERE id=?" in _BG_CODE)
check("P6d 回填脚本走**锁** (写者身份) + 走安全入口补列",
      "sub_rules_lock" in _BG_CODE and "ensure_rules_columns" in _BG_CODE)

check("P7 DDL 走既有安全入口: 列声明在 post_store 且用 _pg_column_exists/_pg_try_ddl",
      '"analyzed_raw_hash", "TEXT"' in _PS
      and "SUB_CATALOG_RULES_COLUMNS" in _PS
      and "def ensure_rules_columns(" in _PS
      and '_pg_column_exists(c, "sub_catalog", _col)' in _PS)
check("P7b 没有裸 ALTER: 仓库里 analyzed_raw_hash 的 ALTER 只出现在 post_store 的安全入口里",
      _SR_CODE.count("ALTER TABLE sub_catalog") == 0
      and _MG_CODE.count("ALTER TABLE sub_catalog") == 0
      and _BG_CODE.count("ALTER TABLE sub_catalog") == 0)
_DOC_P0 = _read(os.path.join(_ROOT, "docs", "sub-rules-schema-v1-20260914.md"))
check("P8 文档同步 (§2.10): 内容判据 + 互斥锁 + **3,804 行假已分析**的事实 + "
      "'rules_analyzed_at 非空 ≠ 已分析'这条口径 (改代码不改口径 = 红)",
      "## 2.10" in _DOC_P0 and "analyzed_raw_hash" in _DOC_P0
      and "3,804" in _DOC_P0 and "非空 ≠ 这行被分析过" in _DOC_P0
      and "_sub_catalog_rules.lock" in _DOC_P0)

print("== LK. 互斥锁 (2026-09-18 P0: fail-closed) ==")
_LK_SRC = _read(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "sub_rules_lock.py"))
_FS_SRC = FS
check("LK1 锁原语: 原子获取 O_CREAT|O_EXCL + fail-closed 退出码 9 (与 3=上游不可用 区分)",
      "O_CREAT | os.O_EXCL" in _LK_SRC and "REFUSED_EXIT = 9" in _LK_SRC)
check("LK2 锁原语: 死 pid / pid 复用 / 锁龄三条回收判据 + 回收打日志",
      "def _reclaim_reason(" in _LK_SRC and "已不存在" in _LK_SRC
      and "已被复用" in _LK_SRC and "锁龄超阈值" in _LK_SRC
      and "_log(" in _LK_SRC)
check("LK3 三个手工入口都**先取锁再干活**, 取不到就 refuse (非零退出)",
      "LK.acquire(" in _FS_SRC and "LK.refuse(" in _FS_SRC
      and "LK.acquire(" in _SR_SRC and "LK.refuse(" in _SR_SRC
      and "LK.acquire(" in _MG_CODE and "LK.refuse(" in _MG_CODE)
check("LK3b 只读入口**不占锁** (--check/--pending/--dry/--text/--stats 不该被锁挡住)",
      "只读" in _FS_SRC and "只读" in _SR_SRC)
check("LK4 阶段6: rules_backfill 里**先取锁**再抓取/配对腿, 且成功路径也释放",
      "if ! rules_lock_acquire; then" in SRC
      and SRC.index("if ! rules_lock_acquire; then") < SRC.index("-m scripts.fetch_sub_rules --scope all")
      and "rules_close" in SRC
      and SRC.index("rules_lock_release          # ★成功路径也释放")
      > SRC.index("-m scripts.merge_sub_rules --only-new"))
check("LK5 阶段6: EXIT/INT/TERM trap 释放 (异常/被 kill 也要还锁)",
      "trap 'rules_lock_release' EXIT INT TERM" in SRC)
check("LK6 阶段6: 锁路径/锁龄是常量 (可覆盖), token 透传给子进程走重入",
      "RULES_LOCK_PATH=" in SRC and "RULES_LOCK_STALE_SECONDS=" in SRC
      and "export VIBEDOLLAR_SUB_RULES_LOCK_TOKEN=" in SRC)

_d5 = _run_leg(_null(4), 2, 2, "RULES")               # 正常: 取锁 → 抓取 → 分析 → 合并 → 释放
_d6 = _run_leg(_null(4), 2, 2, "RULES", hold_lock=True)   # 第二者: 已被真锁占住
_d7 = _run_leg(_null(2), 0, 2, "RULES", trap_test=True)   # trap: 取锁后 exit
if any(c[0] is None for c in (_d5, _d6, _d7)):
    skip("LK7-LK9 动态锁断言", "本机 bash 跑不了临时脚本 —— 业务机 Linux 上必跑")
else:
    check("LK7 ★动态(真锁): 无冲突时 rules_backfill 正常跑完, 且**退出前锁已释放** (得 %s)"
          % (_d5[0],),
          _d5[0].get("LOCKFILE") == "no" and int(_d5[0].get("ANALYZED", 0)) >= 1
          and int(_d5[0].get("MERGED", 0)) >= 1
          and _d5[1].count("已持有互斥锁") >= 1)
    check("LK8 ★动态(真锁被占): 第二个写入者被拒 → **整段跳过** (0 抓取/0 分析/0 合并), 且日志点名 fail-closed",
          _d6[0].get("FETCH_CALLS") == "0" and _d6[0].get("ANALYZED") == "0"
          and _d6[0].get("MERGED") == "0"
          and "未取得互斥锁" in _d6[1] and "skipping" not in _d6[1].lower(),
          "vals=%s log=%r" % (_d6[0], _d6[1][:400]))
    check("LK8b ★被拒时**不许删别人的锁** (守卫的锁仍在: LOCKFILE=yes)",
          _d6[0].get("LOCKFILE") == "yes", "vals=%s" % (_d6[0],))
    check("LK9 ★动态(trap): 取锁后立刻 exit → LOCKBEFORE=yes / LOCKAFTER=no (EXIT trap 真释放)",
          _d7[0].get("LOCKBEFORE") == "yes" and _d7[0].get("LOCKAFTER") == "no",
          "vals=%s out=%r log=%r" % (_d7[0], _d7[2][-400:], _d7[1][:400]))

print()
print("=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
print("PASSED=%d FAILED=%d SKIPPED=%d" % (PASSED, FAILED, SKIPPED))
sys.exit(1 if FAILED else 0)
