#!/usr/bin/env python3
"""sub 名**大小写漂移**守卫 (静态检查 + 必须同步的键清单)。(2026-09-19)

事故类 (已实测, 不是假设):
  `sub_catalog.display_name` 是 sub 名的**唯一真源**。但名字会**被改名** ——
  DQ3 (2026-09-19) 把 `audioai` 归一到 `AudioAI` 时只同步了 `sub_catalog` +
  `product_sub_list`, **漏了** `sub_scope_llm` / `sub_rule_llm` 等以 sub 名做键的表。
  留下的两处精确大小写判据于是把**同一条复核记录**读成"不存在":
    · scripts/ops/ops_check.py   scope 脏值判定 (s.sub = c.display_name)
    · scripts/merge_sub_rules.py scope 闸门查表 (scope_by_sub.get(nm))
  实测后果: 22 行"脏值"全部是**同文本 keep 行的大小写变体**; 而只要先跑一次
  `merge_sub_rules --scope`, 这批已落的 scope 就会被判成"未复核" → **被清空**
  (上次只是靠"先 review 后 merge"的执行顺序侥幸躲过)。

本模块 = 这一类的**结构性防线**, 两个不变量:
  A. **必须同步的键清单** (SYNC_KEYS / EXEMPT_KEYS): 任何"以 sub 名做键"的表
     都必须在册 —— 新增表若遗漏, 脚本 `fix_sub_catalog_case.py --check` 与本文件的
     仓库内 DDL 扫描都会**红** (逼人登记, 而不是静默漏同步)。
  B. **静态检查**: 仓库里不允许出现**未归一**的 `sub = display_name` 跨表比较
     (白名单 EXACT_OK 显式列出, 每条必须写原因)。归一/不敏感的写法
     (`lower(...)` / `btrim(...)` / NORM(...) 包一层) 都放过。

为什么是**静态**检查而不是只靠数据: 数据可以再漂 —— 一次改名 + 一个漏同步的表就
复发; 而"精确大小写比较"这个**写法**一旦进仓库, 下次改名就必然踩同一个坑。

用法:
    python scripts/check_sub_key_case.py            # 人读报告 (退出码 0/1)
    python scripts/check_sub_key_case.py --json     # 机器读
    python scripts/check_sub_key_case.py --live     # 额外比对**活库** information_schema
                                                     #  (需 VIBEDOLLAR_PG_DSN; 业务机上跑)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── 判定口径 ────────────────────────────────────────────────────────────────
# sub 名**列名** (只有这两个是"名字"; sub_id / provider_sub_id 是 id, submit_text /
# subscribers / sub_status 是别的语义 —— 按列名枚举时**必须**区分开, 否则会把
# 支付订阅 id 也当成 sub 名去归一)。
SUB_KEY_COLUMNS = ("sub", "subreddit")
# sub_catalog 上的真源列。
CANON_COLUMN = "display_name"
# 大小写归一函数名 (SQL 侧与 Python 侧)。出现在比较式任一侧的**外层**即视为已归一。
NORM_FUNCS = ("lower", "upper", "btrim", "norm", "casefold")
# 比较运算符 (SQL 与 Python 都覆盖)
CMP_OPS = ("=", "<>", "!=")

# 扫描范围 = **会被部署/被守护的源码树**。刻意不扫:
#   _tools/ (开发机草稿, 从不上业务机) · _read/ (一次性排查快照) ·
#   docs/archive (历史归档) · backup/ site/ (产物) · __pycache__
SCAN_DIRS = ("vibedollar_v2", "scripts", "ops", "pipeline", "case_sources", "tests")
# DDL 发现只扫**生产树** —— 测试文件里的建表是**夹具** (最小列/同名不同义:
# 实测 tests/ 里既有 `lead_pool(sub)` 也有 `sub_catalog(... sub ...)` 的合成表,
# 与线上同名表的列**不是一回事)。不变量守的是**会被部署的 schema**。
DDL_DIRS = ("vibedollar_v2", "scripts", "ops", "pipeline", "case_sources")
SCAN_ROOT_FILES = ("internal_api.py", "mailer.py", "sync_nav.py")
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "node_modules", "site-verify"}

# ── A. 必须同步的键清单 (单一真源; fix_sub_catalog_case.py 直接消费本常量) ──────
# 每条 = 一个"以 sub 名做键"的 (表, 列)。归一动作: 把这些列的值统一到
# sub_catalog.display_name 的真实大小写 (幂等; 走脚本, 不手工 UPDATE)。
SYNC_KEYS = (
    # (table, column, why)
    ("sub_scope_llm", "sub", "scope 复核闸门的键; 漂移 = 已落 scope 被判未复核 (会清空)"),
    ("sub_rule_llm", "sub", "规则复核结果的键; 漂移 = 合并腿读不到该 sub 的 LLM 判定"),
    ("sub_monitor", "sub", "监控状态键 (7 天无帖判死/复活); 漂移 = 状态查询打空"),
    ("sub_feedback", "sub", "词级反馈键; 漂移 = 反馈按 sub 聚合时丢行"),
    ("sub_pull_state", "sub", "深拉水位键; 漂移 = 水位读不到 → 重复深拉 (白烧额度)"),
    ("sub_pull_request", "sub", "拉取请求键; 漂移 = 请求与水位对不上"),
    ("sub_reserve", "sub", "预留池键; 漂移 = 同一 sub 分叉成两个池位"),
    ("sub_safety", "sub", "安全画像键 (法人/合规); 漂移 = 画像查不到 → 误放行"),
    ("user_sub_ban", "sub", "用户 ban 名单键; 漂移 = ban 失效 (当前 0 行, 仍须在册)"),
    ("product_sub_list", "sub", "产品清单键 (DQ3 已同步; 列在这里防止回退)"),
    ("post_store", "sub", "帖子事实行的 sub 标签; 漂移 = 按 sub 取语料丢行"
                          " (已有 lower(sub) 表达式索引, 归一后仍保持)"),
    ("comment_store", "sub", "评论事实行的 sub 标签; 同上"),
)

# ── 明确**不**同步的 (名字里有 sub, 但不是"sub_catalog 的 sub 名") ────────────
EXEMPT_KEYS = (
    ("lead_pool", "subreddit", "它是 DQ3 判真源时**投票用的真名来源**, 不是派生的键表;"
                               " 且含 21 个尚未进目录的真实 sub (孤儿是对的, 不是漂移)"),
    ("delivered_log", "subreddit", "**计费/交付史** —— 只读账本, 口径一个字都不许改"),
    # 营销侧是**独立的 SQLite 库** (marketing/marketing.db, 非业务 PG) —— 这两列是
    # 素材/线索行上的 **sub 名标签副本** (证据留痕), 不参与任何 sub_catalog 键连接:
    # 实测全仓没有一处把它们与 sub_catalog.display_name 比较。
    ("materials", "subreddit", "营销 SQLite 库的素材标签副本 (非业务 PG, 不做 sub_catalog 键连接)"),
    ("pipeline_leads", "subreddit", "营销 SQLite 库的线索标签副本 (同上; 真值走 sub_id 关联订阅)"),
)

# ── B. 白名单: 有意为之的精确大小写比较 (每条必须写原因) ──────────────────────
# 键 = (仓库相对路径, 出现的那段比较式原文); 值 = 原因。
# ⚠️ 必须**逐字**匹配 (不做子串/正则) —— 否则一条白名单会把整片代码放行。
EXACT_OK: dict = {
    ("scripts/check_sub_key_case.py", "s.sub = c.display_name"):
        "本守卫的**规格说明**里的反例文本 (docstring, 不是可执行 SQL; 它定义的就是被判红的形状)",
    ("scripts/check_sub_key_case.py", "sub = display_name"):
        "同上 —— 规格说明里对命中形状的简称",
    ("scripts/check_sub_key_case.py", "lp.subreddit <> c.display_name"):
        "本模块**白名单表自身**的那条键 (它是被白名单的文本, 不是可执行 SQL)",
    ("tests/test_sub_key_case.py", "s.sub = c.display_name"):
        "守卫测试里的★逆测样例: **必须**被扫出来 (放进白名单是为了让测试文件自身不红, "
        "测试另有断言要求同一文本在别处命中)",
    ("tests/test_sub_key_case.py", "lp.subreddit <> c.display_name"):
        "同上 —— ★逆测的'反向 + <>'样例 (T3b 断言它必须被扫出来)",
}


def declared_keys() -> set:
    """在册的全部 (表, 列): 同步的 + 明确豁免的。"""
    out = {(t, c) for t, c, _w in SYNC_KEYS}
    out |= {(t, c) for t, c, _w in EXEMPT_KEYS}
    return out


def undeclared(discovered) -> list:
    """发现但**没在册**的键 → 新表漏登记 (测试红)。"""
    return sorted(set(discovered) - declared_keys())


# ── 仓库侧发现: 扫 CREATE TABLE 文本 (无 DB 也能红) ──────────────────────────
_CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"']?(\w+)[\"']?\s*\((.*?)\)\s*(?:;|'''|\"\"\"|$)",
    re.IGNORECASE | re.DOTALL)


def discover_repo(root: str = ROOT) -> set:
    """扫仓库里所有 CREATE TABLE 定义 → 含 sub 名列的表 (表名, 列名)。

    覆盖 DDL 在哪个文件不重要 (post_store / mcp_server / sub_pull / ...) —— 只要
    仓库里建得出这张表, 它的 sub 键就必须在册。
    """
    found = set()
    for path in _iter_py(root, dirs=DDL_DIRS):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                src = f.read()
        except OSError:
            continue
        for m in _CREATE_RE.finditer(src):
            table, body = m.group(1).lower(), m.group(2)
            for col in _columns_of(body):
                if col in SUB_KEY_COLUMNS:
                    found.add((table, col))
    return found


_SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


def _columns_of(body: str) -> set:
    """从一个 CREATE TABLE 定义体里抽出**列名** (跳过约束行 + SQL 注释)。

    ⚠️ 必须先剥注释: 实测 `emails` 的 DDL 里有一行
       `evidence TEXT DEFAULT '[]', -- JSON: [{author, subreddit, title, ...}]`
    —— 不剥注释就会把注释里的 `subreddit` 当成一列 (假红)。
    """
    cols = set()
    for raw in _SQL_COMMENT_RE.sub("", body).split(","):
        ln = raw.strip()
        if not ln:
            continue
        head = ln.split(None, 1)[0].strip().strip('"').strip("'")
        # 约束/索引行: PRIMARY KEY (sub) / UNIQUE (a,b) / FOREIGN KEY ...
        if head.upper() in ("PRIMARY", "UNIQUE", "FOREIGN", "CHECK",
                            "CONSTRAINT", "EXCLUDE"):
            continue
        cols.add(head.lower())
    return cols


# ── 活库侧发现: information_schema (业务机上跑) ─────────────────────────────
def discover_live(conn) -> set:
    """活库里所有 BASE TABLE 的 sub 名列。"""
    rows = conn.execute(
        "SELECT lower(c.table_name), lower(c.column_name) "
        "FROM information_schema.columns c "
        "JOIN information_schema.tables t "
        "  ON t.table_schema=c.table_schema AND t.table_name=c.table_name "
        " AND t.table_type='BASE TABLE' "
        "WHERE c.table_schema='public' AND lower(c.column_name) = ANY(?)",
        (list(SUB_KEY_COLUMNS),)).fetchall()
    return {(r[0], r[1]) for r in rows}


# ── B. 静态扫描: 未归一的 sub 名跨表比较 ────────────────────────────────────
# 目标形状: <qualifier.>sub <cmp> <qualifier.>display_name  (任一侧为 sub 名, 另一侧
# 为 display_name) —— 两侧**都**没被归一函数包住 = 命中。
_SUB_SIDE = r"(?:[A-Za-z_]\w*\s*\.\s*)?(?:%s)\b" % "|".join(SUB_KEY_COLUMNS)
_CANON_SIDE = r"(?:[A-Za-z_]\w*\s*\.\s*)?%s\b" % CANON_COLUMN
_CMP = r"\s*(%s)\s*" % "|".join(re.escape(o) for o in CMP_OPS)
_HIT_RE = re.compile("(%s)%s(%s)|(%s)%s(%s)" % (
    _SUB_SIDE, _CMP, _CANON_SIDE, _CANON_SIDE, _CMP, _SUB_SIDE))
_NORM_OPEN_RE = re.compile(r"\b(?:%s)\s*\(\s*(?:[A-Za-z_]\w*\s*\.\s*)?$"
                           % "|".join(NORM_FUNCS), re.IGNORECASE)


def _is_normed(text: str, pos: int, window: int = 80) -> bool:
    """pos 处开始的这个操作数, 左边是不是套了一层归一函数 (`lower(` 等)。"""
    return bool(_NORM_OPEN_RE.search(text[max(0, pos - window):pos]))


def scan_sql_text(blob: str) -> list:
    """扫描一段 SQL 文本, 返回**未归一**的 sub↔display_name 比较式原文。"""
    hits = []
    for m in _HIT_RE.finditer(blob):
        lhs = m.group(1) or m.group(4)
        rhs = m.group(3) or m.group(6)
        lgroup = 1 if m.group(1) else 4
        rgroup = 3 if m.group(3) else 6
        if _is_normed(blob, m.start(lgroup)) or _is_normed(blob, m.start(rgroup)):
            continue
        snippet = "%s %s %s" % (lhs.strip(), (m.group(2) or m.group(5) or "=").strip(),
                                rhs.strip())
        hits.append(re.sub(r"\s+", " ", snippet))
    return hits


def _string_blobs(path: str) -> list:
    """把文件里的所有字符串字面量分**逻辑段**抽出来 (tokenize; 失败则退回整文件)。

    为什么要 tokenize 而不是直接扫源码: 注释里的举例 (`# 别写 sub = display_name`)
    不该被当成命中; 而 SQL 常常用相邻字面量拼接 (`"s.sub = " "c.display_name"`) ——
    所以再把**相邻**字面量合成一段, 让跨 token 的比较式也能看见。
    """
    import tokenize
    try:
        with open(path, "rb") as f:
            toks = list(tokenize.tokenize(f.readline))
    except Exception:  # noqa: BLE001 — 语法不合法/读不了: 退回整文件扫描
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return [f.read()]
        except OSError:
            return []
    segs = []
    cur = ""
    last_end = None
    for tk in toks:
        if tk.type == tokenize.STRING:
            if last_end is not None and (tk.start[0] - last_end[0] <= 1):
                cur += "\n" + tk.string
            else:
                if cur:
                    segs.append(cur)
                cur = tk.string
            last_end = tk.end
        elif tk.type in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                         tokenize.DEDENT, tokenize.COMMENT):
            if tk.type == tokenize.NEWLINE and cur:
                segs.append(cur)
                cur = ""
                last_end = None
        else:
            if cur:
                segs.append(cur)
                cur = ""
                last_end = None
    if cur:
        segs.append(cur)
    return segs


def _iter_py(root: str, dirs=SCAN_DIRS):
    for d in dirs:
        base = os.path.join(root, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".py"):
                    yield os.path.join(dirpath, fn)
    for fn in SCAN_ROOT_FILES:
        p = os.path.join(root, fn)
        if os.path.isfile(p):
            yield p


def scan_repo(root: str = ROOT) -> list:
    """全仓库扫描 → [{path, snippet}] (白名单已扣除)。"""
    out = []
    for path in _iter_py(root):
        rel = os.path.relpath(path, root).replace("\\", "/")
        seen = set()
        for blob in _string_blobs(path):
            for snip in scan_sql_text(blob):
                if snip in seen:
                    continue
                seen.add(snip)
                if (rel, snip) in EXACT_OK:
                    continue
                out.append({"path": rel, "snippet": snip})
    return sorted(out, key=lambda d: (d["path"], d["snippet"]))


def main() -> int:
    ap = argparse.ArgumentParser(description="sub 名大小写漂移守卫 (静态)")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--live", action="store_true",
                    help="额外比对活库 information_schema (需 VIBEDOLLAR_PG_DSN)")
    a = ap.parse_args()

    hits = scan_repo(a.root)
    repo_keys = discover_repo(a.root)
    miss = undeclared(repo_keys)
    rep = {
        "exact_case_comparisons": hits,
        "declared_keys": sorted(declared_keys()),
        "repo_discovered_keys": sorted(repo_keys),
        "undeclared_keys": miss,
    }
    if a.live:
        sys.path.insert(0, a.root)
        from vibedollar_v2.pipeline.db import db_conn   # noqa: PLC0415
        c = db_conn()
        try:
            live = discover_live(c)
        finally:
            c.close()
        rep["live_discovered_keys"] = sorted(live)
        rep["undeclared_live_keys"] = undeclared(live)

    bad = bool(hits) or bool(miss) or bool(rep.get("undeclared_live_keys"))
    rep["ok"] = not bad
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print("=== sub 名大小写漂移守卫 ===")
        print("在册键 %d 个 (同步 %d + 豁免 %d)"
              % (len(declared_keys()), len(SYNC_KEYS), len(EXEMPT_KEYS)))
        print("仓库 DDL 里发现的 sub 名键 %d 个" % len(repo_keys))
        if miss:
            print("❌ 未登记 (新表漏同步): %s" % ", ".join("%s.%s" % k for k in miss))
        else:
            print("✅ 仓库 DDL 的 sub 名键**全部在册** (新表若遗漏这里会红)")
        if "undeclared_live_keys" in rep:
            ul = rep["undeclared_live_keys"]
            print("活库: %s" % ("❌ 未登记 %s" % ", ".join("%s.%s" % k for k in ul)
                                if ul else "✅ 全部在册"))
        if hits:
            print("❌ 未归一的 sub↔display_name 精确大小写比较 %d 处:" % len(hits))
            for h in hits:
                print("   %s:%s" % (h["path"], h["snippet"]))
        else:
            print("✅ 没有未归一的 sub↔display_name 精确大小写比较")
        print("结果: %s" % ("❌ 红" if bad else "✅ 绿"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
