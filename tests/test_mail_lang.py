#!/usr/bin/env python3
"""用户可见邮件的语言守卫 (owner 2026-09-2x: "注册验证码、key、提醒邮件是中文的, 应该是英文的")。

三封客户可见邮件 —— 注册验证码 / API key / 候选积压提醒(单订阅+汇总) —— 必须是**英文**
(客户全部来自 Reddit, 英文语境)。做法: 捕获 send_mail 的实际入参, 断言 subject/body
里没有中日韩字符, 且关键信息 (验证码/key/条数/动作指引) 都在。

跑法: python tests/test_mail_lang.py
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
import mailer  # noqa: E402

CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u4e00-\u9fff\uff00-\uffef]")
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def capture(fn, *args):
    """捕获一次发信的真实 (subject, body) —— 不真的发信。"""
    box = {}

    def _fake(to, subject, body):
        box["to"], box["subject"], box["body"] = to, subject, body
        return True

    old = mailer.send_mail
    mailer.send_mail = _fake
    try:
        ok = fn(*args)
    finally:
        mailer.send_mail = old
    return ok, box


def t_verification():
    print("== ① 注册验证码邮件 ==")
    ok, b = capture(mailer.send_verification_code, "user@example.com", "123456")
    ck(ok is True and b.get("subject"), "①a 发信被调用 (send_mail 入参齐全)", b)
    ck(not CJK.search(b.get("subject", "") or ""), "①b 标题无中文", b.get("subject"))
    ck(not CJK.search(b.get("body", "") or ""), "①c 正文无中文", (b.get("body") or "")[:60])
    ck("123456" in (b.get("body") or ""), "①d 验证码在正文里")
    ck("verification code" in (b.get("subject") or "").lower(),
       "①e 标题是英文验证码语义", b.get("subject"))


def t_api_key():
    print("== ② API key 邮件 ==")
    ok, b = capture(mailer.send_api_key_email, "user@example.com", "vibedollar_test_key")
    ck(ok is True, "②a 发信被调用")
    ck(not CJK.search((b.get("subject") or "") + (b.get("body") or "")),
       "②b 标题+正文无中文", (b.get("body") or "")[:60])
    ck("vibedollar_test_key" in (b.get("body") or ""), "②c key 在正文里")
    ck("Authorization: Bearer" in (b.get("body") or ""), "②d 使用入口在正文里")


def t_lead_mail():
    print("== ③ 候选提醒邮件 (单订阅 + 汇总) ==")
    # 产品名用英文 —— 邮件正文里的产品名是**用户数据**, 不会被翻译 (测试别拿中文数据当模板漏译)
    ok, b = capture(mailer.send_lead_notification, "user@example.com",
                    "WalkLoop dog-walker scheduling", 7)
    ck(ok is True and not CJK.search((b.get("subject") or "") + (b.get("body") or "")),
       "③a 单订阅提醒: 标题+正文无中文", (b.get("subject") or ""))
    ck("7" in (b.get("subject") or "") and "vibe_leads" in (b.get("body") or ""),
       "③b 条数(标题)与动作指引 vibe_leads(正文) 都在", b.get("subject"))
    ok2, b2 = capture(mailer.send_lead_digest, "user@example.com",
                      [("WalkLoop dog-walker scheduling", 7), ("Accordio AI contracts", 3)])
    ck(ok2 is True and not CJK.search((b2.get("subject") or "") + (b2.get("body") or "")),
       "③c 汇总提醒: 标题+正文无中文 (多条订阅时会走这里)", (b2.get("subject") or ""))
    ck("10" in (b2.get("subject") or "") and "Accordio" in (b2.get("body") or ""),
       "③d 汇总条数 10 + 逐订阅明细都在", b2.get("subject"))
    ok3, b3 = capture(mailer.send_lead_digest, "user@example.com", [("only one", 5)])
    ck(ok3 is True and "only one" in (b3.get("subject") or ""),
       "③e 单条订阅走单订阅模板 (不崩)", b3.get("subject"))


def t_billing_copy():
    print("== ④ 文案与现行计费口径一致 (首领即计费) ==")
    _, b = capture(mailer.send_lead_notification, "u@e.com", "P", 3)
    body = (b.get("body") or "").lower()
    ck("first claim" in body, "④a 明说[首次领取计费]", body[:80])
    ck("scoring is free" in body, "④b 明说[评分免费]")
    ck("评分通过才计费" not in (b.get("body") or ""),
       "④c 逆测: 旧口径[评分通过才计费]不得残留 (与 claim 计费矛盾)")


def t_source_guard():
    print("== ⑤ 逆测: 四个发信函数的**字符串字面量**里不许有中文 (docstring 除外) ==")
    import ast
    src = (ROOT / "mailer.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    targets = {"send_verification_code", "send_api_key_email",
               "send_lead_notification", "send_lead_digest"}
    bad = []
    seen = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.FunctionDef) and node.name in targets):
            continue
        seen.add(node.name)
        # 跳过 docstring 节点 (函数体第一条 Expr-Constant)
        skip: set = set()
        if node.body and isinstance(node.body[0], ast.Expr) and \
                isinstance(node.body[0].value, ast.Constant):
            skip.add(id(node.body[0].value))
        # 跳过 logger.* 的参数 (内部日志中文无妨)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                f = sub.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                        and f.value.id == "logger":
                    for a in sub.args:
                        skip.add(id(a))
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                if id(sub) in skip:
                    continue
                if CJK.search(sub.value):
                    bad.append("%s: %s" % (node.name, sub.value[:60]))
    ck(seen == targets, "⑤a 四个发信函数都在 (守卫覆盖完整)", sorted(targets - seen))
    ck(not bad, "⑤b 模板字面量无中文 (中文 docstring/日志不算)", bad[:3])


def t_recover_purpose():
    print("== ⑥ 找回 key 的验证码邮件 (purpose=recover) ==")
    ok, b = capture(mailer.send_verification_code, "user@example.com", "654321", "recover")
    ck(ok is True and not CJK.search((b.get("subject") or "") + (b.get("body") or "")),
       "⑥a 找回流程也是英文", b.get("subject"))
    ck("recover" in (b.get("subject") or "").lower()
       or "recover" in (b.get("body") or "").lower(), "⑥b 文案点明是[找回 key]")
    ck("654321" in (b.get("body") or ""), "⑥c 验证码在正文里")


def t_no_inline_templates():
    print("== ⑦ 逆测: 调用方不许再自己写一份邮件模板 (本次踩的坑) ==")
    import ast
    bad = []
    sites = []
    for rel in ("vibedollar_v2/mcp_server.py", "vibedollar_v2/v3_scheduler.py",
                "vibedollar_v2/pipeline/monitoring.py"):
        p = ROOT / rel
        if not p.exists():
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for nd in ast.walk(tree):
            if not isinstance(nd, ast.Call):
                continue
            fn = nd.func
            name = fn.attr if isinstance(fn, ast.Attribute) else (
                fn.id if isinstance(fn, ast.Name) else "")
            if name not in ("send_mail", "send_verification_code", "send_api_key_email",
                            "send_lead_notification", "send_lead_digest"):
                continue
            sites.append("%s:%s" % (rel, getattr(nd, "lineno", 0)))
            for a in nd.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) \
                        and CJK.search(a.value):
                    bad.append("%s:%s %s" % (rel, getattr(nd, "lineno", 0), a.value[:50]))
    print("   发信调用点 %d 个" % len(sites))
    ck(not bad, "⑦a 发信调用的字面量里没有中文 (用户可见邮件), 全部走 mailer 单源", bad[:3])
    mcp = (ROOT / "vibedollar_v2/mcp_server.py").read_text(encoding="utf-8")
    ck("send_verification_code(email, code" in mcp
       and "send_api_key_email(email, api_key)" in mcp,
       "⑦b 注册/验证/找回四条路径都走 mailer 单源 (改一处即全改)")


def main():
    t_verification()
    t_api_key()
    t_lead_mail()
    t_billing_copy()
    t_source_guard()
    t_recover_purpose()
    t_no_inline_templates()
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
