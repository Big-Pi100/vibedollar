"""冷门案例邮件筛选 — 批量域名探测 + 官网邮箱提取 (2026-08-27)。

对每个产品: 探测候选域名 → 抓首页/常见路径 → 正则提取邮箱。
输出: 有邮箱的进队列 (后续建订阅)。
"""
import json
import re
import socket
import socket
import sys
import urllib.request

socket.setdefaulttimeout(8)

TARGETS = ["Crisp", "Refine", "Flower Wand", "Nektr", "Wisegrid", "PlainToolbox", "Voris AI tool", "Ben's Bites", "Kommodo", "LUMIQ", "Marketing Max", "Mostly Metrics",
           "Strategy Breakdowns", "Superpath Job Board App", "Vivor", "Gymdesk",
           "Jennifer Maker", "Live Tourney", "Parseur", "Puff Count", "Truebase",
           "Notion Forms", "viral.app", "StandOut CV", "OutboundSync", "Typeshare",
           "ProsperStack"]

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,}")
BLOCK = {"png", "jpg", "jpeg", "gif", "webp", "svg", "example", "domain",
         "yourdomain", "email@example", "email.com", "name@", "user@", "support@you"}


def _norm(name: str) -> str:
    n = name.lower().strip()
    n = re.sub(r"[^a-z0-9.]+", "", n)
    for t in (".app", ".com", ".ai", ".io", ".co"):
        n = n.replace(t, "")
    return n


def _domains(name: str) -> list[str]:
    n = _norm(name)
    return list(dict.fromkeys([f"{n}.com", f"{n}.co", f"{n}.io", f"{n}.ai",
                               f"get{n}.com", f"{n}.app", f"{n}.net"]))


def _fetch(url: str, timeout: int = 12) -> str:
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/120 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(300000).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _emails(text: str) -> list[str]:
    out = []
    for m in EMAIL_RE.findall(text):
        m = m.strip(".")
        if m.endswith(".png") or m.endswith(".jpg") or m.startswith("@"):
            continue
        if any(b in m.lower() for b in BLOCK):
            continue
        if m.lower() not in [x.lower() for x in out]:
            out.append(m)
    return out[:5]


def main():
    results = {}
    for name in TARGETS:
        found = []
        for dom in _domains(name):
            for path in ("/", "/contact", "/contact-us", "/support", "/privacy", "/about"):
                url = f"https://{dom}{path}"
                text = _fetch(url)
                if not text:
                    continue
                em = _emails(text)
                if em:
                    found.append({"domain": dom, "page": path, "emails": em})
                    break
            if found:
                break
        results[name] = found
        status = "✅" if found else "❌"
        print(f"{status} {name}: {found[0]['emails'] if found else '未找到'}")
    print("\n=== 汇总 ===")
    ok = {k: v for k, v in results.items() if v}
    print(f"有邮箱: {len(ok)}/{len(TARGETS)}")
    for k, v in ok.items():
        print(f"  {k}: {v[0]['emails']}")


if __name__ == "__main__":
    main()
