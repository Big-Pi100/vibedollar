"""Outreach 敲门砖邮件发送 (Resend API, 2026-08-23)。

用法:
  python outreach_mail.py --test                  # 通道测试 (发送到测试箱, 跳过同名校验)
  python outreach_mail.py --self-test             # 发前同名校验单测 (不发信)
  python outreach_mail.py <to> <subject> <body> [product]
                                                 # product 可选 (第 4 参): 触发
                                                 #   发前同名校验 (邮箱域名 vs 案例库官网域名)
红线: 全个性化 + 周配额 (养号计划 warm-up); 方法论零泄露。
发送日志: outreach_log 表 (退信+回复间接监控的前提, 2026-08-23)。

发前同名校验 (2026-08-29 ④ — Truebase .com/.io 错配教训):
  收件邮箱域名必须与 knowledge/cases/{id}.yaml 中对应产品 url 的域名一致。
  例: inquire@truebase.com (域 truebase.com) vs 案例库 url truebase.io → 拦截。
  子域忽略: a@b.truebase.io 与官网 truebase.io 视为一致。
  无案例 url (无法判断) → 放行 (宁缺勿误伤, 不静默发错公司)。
"""
import json
import os

# W3 模式 (2026-08-25 M1): 显式 PG — 独立脚本手动跑时环境未设
# 默认 sqlite (与主系统 PG 分裂) — 同 industry 脚本 setdefault 模式
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path


def _case_url(product_name: str) -> str:
    """案例库官网 URL (knowledge/cases/{id}.yaml → url 字段)。

    与 email_screen_cases._case_url 同规则: name 小写规范化 → 文件名
    (Truebase → truebase.yaml); 不中则扫 index.yaml 按 name 找 id。
    返回 '' = 案例库无 url (无法判断 → 放行)。
    """
    root = Path(__file__).resolve().parent.parent
    cases_dir = root / "knowledge" / "cases"
    norm = re.sub(r"[^a-z0-9]+", "_", product_name.lower()).strip("_")
    for cand in (norm, product_name.lower().replace(" ", "_")):
        f = cases_dir / f"{cand}.yaml"
        if f.exists():
            try:
                import yaml
                case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                return str(case.get("url") or "").strip()
            except Exception:  # noqa: BLE001
                return ""
    idx = cases_dir / "index.yaml"
    if idx.exists():
        try:
            import yaml
            data = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
            items = data.get("cases", data) if isinstance(data, dict) else data
            pl = product_name.lower()
            for it in items or []:
                nm = str(it.get("name") or "").lower()
                # 精确匹配或前缀匹配 ("Netcore" → "Netcore Cloud") —
                # 2026-08-29 W3 检查发现: product 参数用简称时匹配不上
                if nm == pl or (len(pl) >= 4 and nm.startswith(pl)):
                    f = cases_dir / f"{it.get('id')}.yaml"
                    if f.exists():
                        case = yaml.safe_load(
                            f.read_text(encoding="utf-8")) or {}
                        return str(case.get("url") or "").strip()
        except Exception:  # noqa: BLE001
            return ""
    return ""


def _domain_from_url(url: str) -> str:
    """官网 URL → 规范域名 (剥 scheme/www./端口/路径/查询/尾点)。

    例: https://www.truebase.io:443/contact?x=1 → truebase.io
    无 scheme 时补 https:// 再解析 (容忍裸域名)。
    """
    import urllib.parse
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        host = (urllib.parse.urlsplit(u).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _page_email_domains(site_url: str) -> set[str]:
    """官网页面实时探测 → 页面公开邮箱的域集合 (A 方案通用版 2026-08-29)。

    规则化白名单: 邮箱域 ∈ 官网页面提取的邮箱域 → 放行 (页面公开即合规)。
    覆盖创业公司用不同域收件 (Kommodo: kommodo.ai 页面公开
    support@komododecks.com — 非官网域但页面公开 — 放行)。
    滤占位/no-reply; 失败返回空集 (走后续规则)。
    """
    import urllib.request
    try:
        req = urllib.request.Request(
            site_url if "://" in site_url else "https://" + site_url,
            headers={"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                    "AppleWebKit/537.36 Chrome/126.0 Safari/537.36")})
        with urllib.request.urlopen(req, timeout=8) as r:
            html = r.read(200000).decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001 - 探测失败不阻塞 (走后续规则)
        return set()
    skip = ("no-reply", "noreply", "donotreply", "example",
            "your@", "name@", "user@", "test@")
    return {e.rsplit("@", 1)[1].strip().lower().rstrip(".")
            for e in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-z]{2,}",
                                html)
            if not any(s in e.lower() for s in skip)}


def _domain_ok(to_email: str, product_name: str) -> tuple[bool, str]:
    """发前同名校验: 收件邮箱域名 vs 案例库对应产品官网域名。

    规则 (2026-08-29 ④ + A 方案通用版):
      - 邮箱域以官网域结尾或相等 → 一致放行 (子域忽略: a@b.truebase.io ✓)
      - 官网页面公开的邮箱域 (页面提取 — 不同域收件) → 放行 (Kommodo 场景)
      - 无案例 url / 官网域解析失败 → 放行 (宁缺勿误伤)
      - 其余 → 拦截 (返回 ok=False + 错误原因 — Truebase .com/.io 教训)
    返回 (ok, reason)。
    """
    addr = to_email.strip()
    m = re.search(r"<([^>]+@[^>]+)>", addr)  # 容忍 "Name <email>" 形式
    if m:
        addr = m.group(1)
    if "@" not in addr:
        return True, "收件地址无 @ — 无法判断, 放行"
    email_dom = addr.rsplit("@", 1)[1].strip().lower().rstrip(".")
    if not email_dom:
        return True, "收件域为空 — 无法判断, 放行"
    case_url = _case_url(product_name)
    if not case_url:
        return True, f"案例库无 url ({product_name}) — 无法判断, 放行"
    site_dom = _domain_from_url(case_url)
    if not site_dom:
        return True, f"官网域解析失败 ({case_url}) — 无法判断, 放行"
    if email_dom == site_dom or email_dom.endswith("." + site_dom):
        return True, f"域名一致: {email_dom} ⊆ {site_dom}"
    # A 方案通用版: 页面公开邮箱域补充 (不同域收件 — Kommodo 场景)
    page_doms = _page_email_domains(case_url)
    if email_dom in page_doms:
        return True, (f"页面公开邮箱域: {email_dom} 在 {site_dom} 官网页面"
                      f"公开 (A 方案通用版放行)")
    return False, (f"domain mismatch: 收件 {email_dom} ≠ 官网 {site_dom} "
                   f"(case.url={case_url}) — 疑似同名错配, 已拦截")


def _log_send(to, subject, ok, msg):
    """发送日志 (2026-08-23: 退信+回复间接监控的前提)。

    2026-08-25 M1 修复: 原 sqlite3.connect(VIBEDOLLAR_DB) — 生产
    环境未设 → 日志静默全丢 (发件无痕) → 改 db_conn() 双后端:
    PG 模式写 PG outreach_log (与主系统同库)。历史邮件无日志 (标注)。
    """
    try:
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from vibedollar_v2.pipeline.db import db_conn
        c = db_conn()
        c.execute("CREATE TABLE IF NOT EXISTS outreach_log ("
                  "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                  "ts TEXT, to_addr TEXT, subject TEXT DEFAULT '',"
                  "ok INTEGER DEFAULT 1, resend_id TEXT DEFAULT '',"
                  "note TEXT DEFAULT '')")
        c.execute("INSERT INTO outreach_log (ts, to_addr, subject, ok, resend_id, note) "
                  "VALUES (?,?,?,?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), to, subject[:80],
                   1 if ok else 0, msg if ok else "", msg if not ok else ""))
        c.commit()
        c.close()
    except Exception as e:  # noqa: BLE001
        # P3 卫生 (2026-09-03): 原静默吞 — 发送无痕且无人知 (audit 1.4 同型)
        # — 打印一次可见 (outreach_log 是退信/回复间接监控前提)
        print(f"  ⚠️ outreach_log 写入失败: {type(e).__name__}: {str(e)[:60]}")


def send(to, subject, body, from_addr="hello@vibedollar.net", product=None):
    """发送敲门砖邮件。

    2026-08-29 ④: 传 product (案例库产品名) 时, 调 Resend API 前执行
    发前同名校验 — 邮箱域名 ≠ 案例库官网域名 → 拒绝发送 (不静默发错公司)。
    product 为空 (无法判断) → 跳过校验放行 (宁缺勿误伤)。
    """
    if product:
        ok, reason = _domain_ok(to, product)
        if not ok:
            print(f"[BLOCKED] 发前同名校验拦截: {reason}")
            _log_send(to, subject, False, reason)
            return {"ok": False, "error": reason}
    key = os.environ.get("RESEND_API_KEY", "")
    if not key:
        _log_send(to, subject, False, "no key")
        return {"ok": False, "error": "RESEND_API_KEY 未设置"}
    payload = json.dumps({"from": from_addr, "to": [to], "subject": subject,
                          "text": body, "reply_to": "hello@vibedollar.net"})
    r = subprocess.run(["curl", "-s", "-m", "20", "-X", "POST",
                        "https://api.resend.com/emails",
                        "-H", "Authorization: Bearer " + key,
                        "-H", "Content-Type: application/json",
                        "-d", payload], capture_output=True, text=True)
    out = r.stdout
    try:
        d = json.loads(out)
        if d.get("id"):
            _log_send(to, subject, True, d["id"])
            return {"ok": True, "id": d["id"]}
        _log_send(to, subject, False, d.get("message", out[:200]))
        return {"ok": False, "error": d.get("message", out[:200])}
    except Exception:
        _log_send(to, subject, False, out[:200])
        return {"ok": False, "error": out[:200]}


def _self_test() -> int:
    """单测式自检 (发前同名校验) — python outreach_mail.py --self-test。

    覆盖: 一致放行 / 不一致拦截 / www 剥离 / 子域忽略 / 无 url 放行。
    不发信, 不依赖网络。
    """
    fails = 0

    def check(label, got, want):
        nonlocal fails
        ok = got == want
        print(f"{'[PASS]' if ok else '[FAIL]'} {label}: got={got!r} want={want!r}")
        if not ok:
            fails += 1

    # 域名剥离 (www/端口/路径/查询/无 scheme)
    check("www+端口+路径剥离",
          _domain_from_url("https://www.truebase.io:443/contact?x=1"),
          "truebase.io")
    check("裸域", _domain_from_url("https://truebase.io"), "truebase.io")
    check("无 scheme 容忍", _domain_from_url("truebase.io"), "truebase.io")
    # 一致放行 (truebase.yaml url=https://truebase.io)
    ok, reason = _domain_ok("wissam@truebase.io", "Truebase")
    check("一致放行", ok, True)
    # 子域忽略放行
    ok, reason = _domain_ok("a@b.truebase.io", "Truebase")
    check("子域一致放行", ok, True)
    # 不一致拦截 (错配根源: inquire@truebase.com vs 官网 truebase.io)
    ok, reason = _domain_ok("inquire@truebase.com", "Truebase")
    check("不一致拦截", ok, False)
    if not ok:
        print(f"    原因: {reason}")
    # A 方案通用版: 页面公开邮箱域放行 (Kommodo — komododecks.com 在
    # kommodo.ai 页面公开 — 非官网域但页面公开) — 网络依赖 (需可访问官网)
    ok, reason = _domain_ok("support@komododecks.com", "Kommodo")
    check("页面公开域放行 (Kommodo)", ok, True)
    if not ok:
        print(f"    原因: {reason}")
    # 无案例/无 url → 放行 (宁缺勿误伤)
    ok, reason = _domain_ok("someone@nowhere.test", "ThisProductDoesNotExist123")
    check("无案例 url 放行", ok, True)

    print(f"\n自检完成: {'全部通过' if fails == 0 else f'{fails} 项失败'}")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        # 通道测试: 发送到测试箱 — product 为空 → 跳过同名校验 (与旧行为一致)
        r = send("690861018@qq.com", "vibedollar outreach test",
                 "测试: outreach 通道 + 发送日志就绪 (Resend)")
        print(r)
    elif len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        raise SystemExit(_self_test())
    elif len(sys.argv) >= 4:
        # <to> <subject> <body> [product] — product 可选 (第 4 参, 触发同名校验)
        product = sys.argv[4] if len(sys.argv) >= 5 else None
        r = send(sys.argv[1], sys.argv[2], sys.argv[3], product=product)
        print(r)
    else:
        print("用法: outreach_mail.py --test | --self-test | "
              "<to> <subject> <body> [product]")
