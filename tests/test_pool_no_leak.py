#!/usr/bin/env python3
"""PG 池连接「借了必须还」的守卫 (2026-09-2x P0 事故)。

事故现场 (线上 2026-09-20 01:40): mcp-server **所有**工具返回 HTTP 200 但 body 是
    Error calling tool 'vibe_balance': connection pool exhausted
即: 不是某个工具坏了, 是**池被借空**。根因是 4 个工具借了连接不还:

  · vibe_outreach_profile: conn = _init_db() 之后**两条分支都不 close**
    —— app 每次打开工作台都会调它回显侧栏 "Reddit account" → 每次泄漏 1 个;
  · vibe_outreach_sent / vibe_outreach_advice / vibe_sub_safety:
    **裸调 _init_db()** (连变量都没接), 从语法上就不可能还 → 每次泄漏 1 个。

池上限 40 (db.py: ThreadedConnectionPool(1, 40)), 所以第 41 次调用起全服务 500;
用户侧看到的是"余额/订阅全是 –/–"。而且在此之前**完全静默**: 没有日志、没有指标。

本守卫用 AST 静态扫描 (比正则可靠 —— 正则会被嵌套 def / 多行表达式搞出假阳性):
  ① 任何函数里 conn = _init_db()/db_conn() 之后, 必须在**本函数作用域**里 close;
  ② 不准裸调 _init_db() (不回收到变量 = 必然泄漏);
  ③ 白名单只有 3 个, 且各自写明理由; 白名单一旦变化本测试会**显式失败**。

跑法: python tests/test_pool_no_leak.py
"""
from __future__ import annotations

import ast
import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []

# 允许"借了不还"的三处, 理由必须成立 (新增白名单 = 改这条断言, 逼一次 review)
WHITELIST = {
    "_init_db": "首次建表路径: 把刚建好的连接**交给调用方**用 (调用方负责 close)",
    "main": "启动期确保表存在 (_init_db 已缓存, 至多 1-2 次)",
    "_ensure_schema": "本 helper 的语义就是[借完立刻还] (它自己 close)",
}


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def _walk_own(node):
    """遍历函数体, 但**不进嵌套函数** —— 嵌套 def 的连接是它自己的作用域。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield child
        yield from _walk_own(child)


def _is_call_to(node, names):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in names)


def _assigned_conn(node):
    out = []
    for n in _walk_own(node):
        if isinstance(n, ast.Assign) and _is_call_to(n.value, ("_init_db", "db_conn")):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    out.append((t.id, getattr(n, "lineno", 0)))
    return out


def _bare_init_calls(node):
    out = []
    for n in _walk_own(node):
        if isinstance(n, ast.Expr) and _is_call_to(n.value, ("_init_db",)):
            out.append(getattr(n, "lineno", 0))
    return out


def _closes(node):
    out = set()
    for n in _walk_own(node):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "close" and isinstance(n.func.value, ast.Name)):
            out.add(n.func.value.id)
    return out


def t_ast_no_leak():
    print("== ① mcp_server: 借了必须还 (AST 静态扫) ==")
    src = (ROOT / "vibedollar_v2" / "mcp_server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = [n for n in ast.walk(tree)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    leak_assign, leak_bare = [], []
    for fn in funcs:
        if fn.name in WHITELIST:
            continue
        closes = _closes(fn)
        for var, ln in _assigned_conn(fn):
            if var not in closes:
                leak_assign.append((fn.name, ln, var))
        for ln in _bare_init_calls(fn):
            leak_bare.append((fn.name, ln))
    ck(not leak_assign, "①a 没有[接了连接却从不 close]的函数", leak_assign)
    ck(not leak_bare, "①b 没有[裸调 _init_db()]的函数 (裸调必然泄漏)", leak_bare)
    names = {f.name for f in funcs}
    ck(set(WHITELIST) <= names, "①c 白名单函数都还在 (改名要同步本测试)",
       sorted(set(WHITELIST) - names))
    ck(len(WHITELIST) == 3, "①d 白名单**恰好 3 个** —— 新增等于改契约, 必须显式改这里",
       sorted(WHITELIST))


def t_tools_use_helper():
    print("== ② 三个[只要确保建表]的工具必须用 _ensure_schema ==")
    src = (ROOT / "vibedollar_v2" / "mcp_server.py").read_text(encoding="utf-8")
    ck("def _ensure_schema() -> None:" in src, "②a _ensure_schema 存在")
    body = src.split("def _ensure_schema() -> None:")[1].split("def ")[0]
    ck("conn = _init_db()" in body and "conn.close()" in body,
       "②b _ensure_schema 借完立刻还")
    for tool in ("vibe_outreach_sent", "vibe_outreach_advice", "vibe_sub_safety"):
        seg = src.split("def %s(" % tool)[1].split("@mcp.tool()")[0]
        ck("_ensure_schema()" in seg, "②c %s 用 _ensure_schema (不再裸调 _init_db)" % tool)
        ck("    _init_db()" not in seg, "②d %s 里没有裸调" % tool)
    prof = src.split("def vibe_outreach_profile(")[1].split("@mcp.tool()")[0]
    ck("conn = _init_db()" in prof and "finally:" in prof and "conn.close()" in prof,
       "②e vibe_outreach_profile 用 try/finally 归还 (app 每次打开都调它)")


def t_pool_observability():
    print("== ③ 池使用率必须可观测 (这次事故之所以致命是因为完全静默) ==")
    db = (ROOT / "vibedollar_v2" / "pipeline" / "db.py").read_text(encoding="utf-8")
    ck("def pool_usage() -> dict:" in db, "③a pool_usage() 快照存在")
    ck("def _warn_if_pool_hot() -> None:" in db, "③b 高温告警函数存在")
    ck("_POOL_WARN_AT = 0.8" in db, "③c 阈值 80%")
    ck("_warn_if_pool_hot()" in db.split("class PgConn:")[1].split("def execute")[0],
       "③d 取连接时调用 (池一热就留痕)")
    ck("_get_pg_pool" in db and "ThreadedConnectionPool(1, 40" in db,
       "③e 池上限仍是 40 (数字变动要重新评估告警阈值)")
    hot = db.split("def _warn_if_pool_hot()")[1].split("class ")[0]
    ck("print(" in hot and "stderr" in hot, "③f 告警走 stderr (stdout 有单行 JSON 契约)")


def main():
    t_ast_no_leak()
    t_tools_use_helper()
    t_pool_observability()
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
