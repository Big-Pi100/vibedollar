"""邮箱提取器: 官网 Terms/Privacy/contact 页 → 正则提取 (2026-08-24 P1)。

用法: python extract.py [--limit N] [--batch K]
通道: 官网 /terms /privacy /contact /support (常见路径) + 首页
验证: 格式正则 + 排除假邮箱 (noreply/no-reply/example)
注意: 页面抓取命中率 ~30% (实测) — 其余靠人工/LLM 补充 (email_status=none)
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import conn

try:
    import requests
except ImportError:
    requests = None

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
BAD_EMAIL = ("noreply", "no-reply", "no_reply", "example.com", "email.com",
             "@domain", "support@example", "@yourdomain", "@sentry", "@google")
PATHS = ("", "/terms", "/privacy", "/contact", "/support", "/about",
         "/pages/terms", "/pages/privacy", "/legal", "/imprint")


def _get(url, timeout=15):
    if requests is None:
        return None
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout,
                         allow_redirects=True)
        return r.text if r.status_code == 200 else None
    except Exception:
        return None


def extract_email(domain):
    """多路径抓取 → 首个合格邮箱。返回 (email, source_path)。"""
    if not domain:
        return "", ""
    base = domain if domain.startswith("http") else f"https://{domain}"
    for path in PATHS:
        html = _get(base + path)
        if not html:
            continue
        for m in EMAIL_RE.findall(html):
            low = m.lower()
            if any(b in low for b in BAD_EMAIL):
                continue
            if low.endswith((".png", ".jpg", ".svg", ".gif", ".webp")):
                continue
            return m, path or "/"
    return "", ""


def run(limit=30, batch=5):
    c = conn()
    rows = c.execute(
        "SELECT id, name, domain FROM startup_pipeline "
        "WHERE email_status='pending' AND domain != '' LIMIT ?",
        (limit,)).fetchall()
    c.close()
    found = 0
    for i, (sid, name, domain) in enumerate(rows):
        email, src = extract_email(domain)
        st = "found" if email else "none"
        c = conn()
        c.execute("UPDATE startup_pipeline SET email=?, email_status=?, email_source=? "
                  "WHERE id=?", (email, st, src, sid))
        c.commit()
        c.close()
        if email:
            found += 1
            print(f"  ✅ {name[:25]}: {email} ({src})")
        else:
            print(f"  ⬜ {name[:25]}: 无 ({domain})")
        if (i + 1) % batch == 0:
            time.sleep(2)  # 礼貌限速
    print(f"\n提取完成: {len(rows)} 个, 找到 {found} 个邮箱")


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    run(limit)
