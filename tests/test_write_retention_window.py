"""C2 写入侧**保留窗过滤** + 窗口**单一真源** —— 静态守卫 + 动态逆测 (2026-09-19)。

背景 (实测, docs/cleanup-delete-growth-20260919.md):
  C2 体量回填 (scripts/backfill_sub_catalog.py) 每 sub **一次请求** (days=90, limit<=100),
  回包**原样入库**; 而非 deep 的保留窗只有 30 天 → 30–90 天的行"写进来就注定被次日
  清理删掉"。实测: 待删集里 88.6% 入库 <24h; 窗口腿占删除量 91% (其中 96.9% 是 24h 内
  写进来的); ≈23 万行/天 的写入+删除 churn。

修法 (owner 已批"改"):
  ① 请求**不变** (仍 days=90/limit<=100 —— 量纲 posts_90d 必须要 90 天样本);
  ② 在 upsert_posts **之前**按该 sub 的保留窗过滤 (deep 90 / 非 deep 30);
  ③ 窗口天数**单一真源** = post_store.retention_window_days —— 清理腿与写入过滤共用;
  ④ 量纲 estimate_dimensions() **仍吃未过滤的全样本** (别把量纲改坏)。

覆盖:
  G1-G8 静态 (AST): 真源唯一 / 清理腿与 C2 都调它 / 过滤在 upsert 之前 / 请求参数未变 /
                    量纲走未过滤全样本 / 别处不许再手写窗口三元式 / 反证名单可判伪
  D1-D6 动态: 1d/20d/40d/80d 样本 → 非 deep 只留 ≤30d、deep 只留 ≤90d;
              ★量纲与未过滤时**逐字一致**; 边界严格小于; 未知时间按 upsert 兜底;
              C2 扣掉的行 == 清理窗口腿会删的行 (同一条判据)
  R1-R3 逆测 (旧代码/写错必红): 不裁剪时 4/4 入库 (正是被修掉的行为);
              过滤后再算量纲数字会变 (证明"量纲吃全样本"这条断言是敏感的)；
              写错窗口 (拿 deep 窗给非 deep 用) 会被 D2 抓住
运行: python tests/test_write_retention_window.py   (纯静态 + 纯函数, 不连库)
"""
import ast
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts import backfill_sub_catalog as C            # noqa: E402
from vibedollar_v2.pipeline import post_store as P       # noqa: E402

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


def _src(rel):
    with open(os.path.join(_ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _iter_py(scope):
    base = os.path.join(_ROOT, scope)
    for dp, dn, fn in os.walk(base):
        dn[:] = [d for d in dn if d != "__pycache__"]
        for f in sorted(fn):
            if f.endswith(".py"):
                p = os.path.join(dp, f)
                yield os.path.relpath(p, _ROOT).replace(os.sep, "/"), p


def _tree(rel):
    return ast.parse(_src(rel))


def _func(node, name):
    for n in ast.walk(node):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


def _callee(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _first_line(node, names):
    """该子树里第一次调用 names 之一的行号 (没有 → None)。"""
    lines = [n.lineno for n in ast.walk(node)
             if isinstance(n, ast.Call) and _callee(n) in names]
    return min(lines) if lines else None


def _names(node):
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
    return out


def _kw_names(call):
    return {k.arg for k in call.keywords}


PS = "vibedollar_v2/pipeline/post_store.py"
C2 = "scripts/backfill_sub_catalog.py"
SP = "vibedollar_v2/pipeline/sub_pull.py"

print("== G. 静态守卫 (AST) ==")
# G1 真源唯一: retention_window_days 在整个生产树里**只被定义一次**
_defs = []
for rel, path in list(_iter_py("vibedollar_v2")) + list(_iter_py("scripts")):
    try:
        t = ast.parse(open(path, encoding="utf-8").read())
    except SyntaxError:
        continue
    for n in ast.walk(t):
        if isinstance(n, ast.FunctionDef) and n.name == "retention_window_days":
            _defs.append((rel, n.lineno))
check("G1 ★窗口真源唯一: retention_window_days 只定义一处 (%s)" % (_defs,),
      len(_defs) == 1 and _defs[0][0] == PS, str(_defs))

_ps = _tree(PS)
_rwd = _func(_ps, "retention_window_days")
check("G2 真源函数体就是 deep ? 90 : 30 (只此一处三元式)",
      _rwd is not None and {"POST_WINDOW_DAYS", "SHALLOW_WINDOW_DAYS"} <= _names(_rwd),
      str(sorted(_names(_rwd))) if _rwd else "缺失")
# G3 清理腿调它, 且**不再**自己写数字
for _fn in ("cleanup_expired", "cleanup_comments"):
    _f = _func(_ps, _fn)
    _has = _f is not None and _first_line(_f, {"retention_window_days"}) is not None
    _raw = _f is not None and bool({"POST_WINDOW_DAYS", "SHALLOW_WINDOW_DAYS"} & _names(_f))
    check("G3 ★清理腿 %s 调 retention_window_days 且不再手写窗口常量" % _fn,
          _has and not _raw, "call=%s raw_const=%s" % (_has, _raw))
# G4 tick 增量腿 (sub_pull) 同一个真源
_sp = _tree(SP)
_sp_hits = [n.lineno for n in ast.walk(_sp)
            if isinstance(n, ast.Call) and _callee(n) == "retention_window_days"]
check("G4 sub_pull 拉取窗也走同一真源 (不再写三元式): %s" % _sp_hits, bool(_sp_hits))
# G5 全仓: 窗口三元式只允许出现在 post_store.retention_window_days
_tern = []
for rel, path in list(_iter_py("vibedollar_v2")) + list(_iter_py("scripts")):
    try:
        t = ast.parse(open(path, encoding="utf-8").read())
    except SyntaxError:
        continue
    for n in ast.walk(t):
        if isinstance(n, ast.IfExp) and {"POST_WINDOW_DAYS", "SHALLOW_WINDOW_DAYS"} <= _names(n):
            _tern.append((rel, n.lineno))
check("G5 ★没有第二处 \"POST_WINDOW_DAYS if ... else SHALLOW_WINDOW_DAYS\" (%s)" % (_tern,),
      all(r == PS for r, _ in _tern) and len(_tern) >= 1, str(_tern))

# G6 C2: 过滤在 upsert **之前**, 且用真源取窗
_c2 = _tree(C2)
_main = _func(_c2, "main")
_dim = _first_line(_main, {"estimate_dimensions"})
_flt = _first_line(_main, {"filter_by_retention"})
_ups = _first_line(_main, {"upsert_posts"})
_win = _first_line(_main, {"retention_window_days_for_sub", "retention_window_days"})
check("G6 ★C2 顺序: estimate_dimensions < filter_by_retention < upsert_posts "
      "(dims=%s filter=%s upsert=%s)" % (_dim, _flt, _ups),
      None not in (_dim, _flt, _ups) and _dim < _flt < _ups)
check("G6b ★C2 的窗来自单一真源 (retention_window_days_for_sub, 行 %s)" % _win,
      _win is not None and _win < _flt)
# 量纲的第一个实参必须是**未过滤**的 posts
_est_calls = [n for n in ast.walk(_main)
              if isinstance(n, ast.Call) and _callee(n) == "estimate_dimensions"]
_est_arg = ast.unparse(_est_calls[0].args[0]) if _est_calls and _est_calls[0].args else "?"
check("G6c ★量纲吃的是未过滤全样本 (实参 = %s, 不是 kept)" % _est_arg,
      _est_arg == "posts")
_ups_calls = [n for n in ast.walk(_main)
              if isinstance(n, ast.Call) and _callee(n) == "upsert_posts"]
_ups_arg = ast.unparse(_ups_calls[0].args[0]) if _ups_calls and _ups_calls[0].args else "?"
check("G6d ★入库吃的是过滤后的 kept (实参 = %s)" % _ups_arg, _ups_arg == "kept")

# G7 请求参数未变: --days 默认 = POST_WINDOW_DAYS; --posts-cap 默认 = 100;
#    抓取调用 days=args.days, limit=min(max(args.posts_cap,1),100)
_opts = {}
for n in ast.walk(_main):
    if isinstance(n, ast.Call) and _callee(n) == "add_argument" and n.args \
            and isinstance(n.args[0], ast.Constant):
        _kws = {k.arg: ast.unparse(k.value) for k in n.keywords}
        _opts[n.args[0].value] = _kws
_days_ok = _opts.get("--days", {}).get("default") == "post_store.POST_WINDOW_DAYS"
_cap_ok = _opts.get("--posts-cap", {}).get("default") == "100"
check("G7 ★请求参数未变: --days 默认=POST_WINDOW_DAYS(%s) / --posts-cap 默认=100(%s)"
      % (_opts.get("--days", {}).get("default"), _opts.get("--posts-cap", {}).get("default")),
      _days_ok and _cap_ok)
_fetch_kw = []
for n in ast.walk(_main):
    if isinstance(n, ast.Call) and _callee(n) == "fetch_subreddit_posts":
        _fetch_kw.append({k.arg: ast.unparse(k.value) for k in n.keywords})
_fok = bool(_fetch_kw) and all(
    k.get("days") == "args.days" and
    (k.get("limit") or "").replace(" ", "") == "min(max(args.posts_cap,1),100)"
    for k in _fetch_kw)
check("G7b ★抓取调用仍是 days=args.days + limit=min(max(args.posts_cap,1),100): %s"
      % (_fetch_kw,), _fok)
# G8 filter_by_retention 的判据与清理窗口腿同形 (严格小于 + 86400 换算)
_fr = _func(_c2, "filter_by_retention")
_frs = ast.unparse(_fr) if _fr else ""
check("G8 filter_by_retention 判据 = int(now) - 窗*86400, 且用严格小于",
      "* 86400" in _frs and "t < cutoff" in _frs, _frs[:120])

print("== D. 动态: 1d/20d/40d/80d 样本 ==")
NOW = 1789000000            # 固定时刻 (纯函数, 不用真时钟)


def _post(age_days, pid):
    return {"post_id": pid, "subreddit": "X", "url": "u", "title": "t",
            "created_utc": NOW - int(age_days * 86400) - 3600, "comments_count": 1}


SAMPLE = [_post(1, "p1"), _post(20, "p20"), _post(40, "p40"), _post(80, "p80")]

check("D1 ★真源取值: deep=90 / 其余(含无记录)=30 (大小写不敏感)",
      (P.retention_window_days("deep"), P.retention_window_days("DEEP"),
       P.retention_window_days("shallow"), P.retention_window_days(None),
       P.retention_window_days({"tier": "deep"})) == (90, 90, 30, 30, 90),
      str([P.retention_window_days(x) for x in ("deep", "DEEP", "shallow", None)]))
check("D1b retention_window_days_for_sub 与真源同值 (deep_set 注入, 不连库)",
      P.retention_window_days_for_sub("CryptoMoon", deep_set={"cryptomoon"}) == 90
      and P.retention_window_days_for_sub("Other", deep_set={"cryptomoon"}) == 30)

_ndeep_kept, _ndeep_drop = C.filter_by_retention(
    SAMPLE, P.retention_window_days("shallow"), NOW)
_deep_kept, _deep_drop = C.filter_by_retention(
    SAMPLE, P.retention_window_days("deep"), NOW)
check("D2 ★非 deep (30 天窗): 只留 1d/20d, 丢 40d/80d (入库 %d/4, 过滤 %d)"
      % (len(_ndeep_kept), _ndeep_drop),
      sorted(p["post_id"] for p in _ndeep_kept) == ["p1", "p20"] and _ndeep_drop == 2)
check("D3 ★deep (90 天窗): 1d/20d/40d/80d 全留 (入库 %d/4, 过滤 %d)"
      % (len(_deep_kept), _deep_drop),
      sorted(p["post_id"] for p in _deep_kept) == ["p1", "p20", "p40", "p80"]
      and _deep_drop == 0)

_full = C.estimate_dimensions(SAMPLE, 90, NOW)
_after = C.estimate_dimensions(_ndeep_kept, 90, NOW)
check("D4 ★量纲与未过滤时一致: estimate_dimensions(全样本).posts_90d=%s == 4"
      % _full["posts_90d"], _full["posts_90d"] == 4 and _full["posts_7d"] == 1)
check("D5 ★量纲若用过滤后样本就会变 (%s -> %s) —— 所以顺序不可换"
      % (_full["posts_90d"], _after["posts_90d"]),
      _after["posts_90d"] != _full["posts_90d"])

# 边界: 恰在窗上 → 留 (严格小于); 越过 1 分钟 → 丢
_edge_in = {"created_utc": NOW - 30 * 86400, "comments_count": 0}
_edge_out = {"created_utc": NOW - 30 * 86400 - 60, "comments_count": 0}
_ek, _ed = C.filter_by_retention([_edge_in, _edge_out], 30, NOW)
check("D6 边界与清理同形 (严格 <): 恰在窗上留 / 过 1 分钟丢 (留 %d 丢 %d)" % (len(_ek), _ed),
      _ek == [_edge_in] and _ed == 1)
_unk = {"comments_count": 0}
_uk, _ud = C.filter_by_retention([_unk], 30, NOW)
check("D7 未知 created_utc → 按 upsert_posts 的兜底 (写成 now) 留在窗内",
      _uk == [_unk] and _ud == 0)

print("== R. 逆测: 断言对\"不裁剪 / 先裁剪再算量纲\"敏感 ==")
_nofilter = C.filter_by_retention(SAMPLE, 90, NOW)[0]      # = 旧行为 (不按该 sub 的窗裁)
check("R1 ★旧行为 (按 90 天裁/不裁) 会入库 4/4 —— D2 在旧代码上必然红: %s"
      % sorted(p["post_id"] for p in _nofilter), len(_nofilter) == 4 and _ndeep_drop == 2)
check("R2 ★反向: 拿 deep 窗当非 deep 用 → 多留 2 行 (窗口写错会被 D2/D3 抓住)",
      len(_deep_kept) - len(_ndeep_kept) == 2)
check("R3 ★真源与常量同值 (改常量必须两处都动, 不会被悄悄绕过): %s/%s"
      % (P.POST_WINDOW_DAYS, P.SHALLOW_WINDOW_DAYS),
      P.retention_window_days("deep") == P.POST_WINDOW_DAYS
      and P.retention_window_days("shallow") == P.SHALLOW_WINDOW_DAYS)

print()
print("=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)