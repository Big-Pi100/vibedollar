"""产品描述抓取 — 官网 tagline 填充 product_en (2026-08-27)。

修复: vibe_subscribe 只存产品名, product_en/sd_json 全空 →
扩词硬猜/打分无上下文/邮件无从了解产品 (product-description-fix-plan)。

fetch_and_save_desc(sid, product): 域名探测 → 抓官网首页 →
提取 meta description/title → UPDATE product_subs SET product_en。
异步调用 (订阅不阻塞); 失败降级留空 (不抛异常)。
"""
import re
import urllib.request
from pathlib import Path


def _norm(name: str) -> str:
    n = name.lower().strip()
    n = re.sub(r"[^a-z0-9.]+", "", n)
    for t in (".app", ".com", ".ai", ".io", ".co", ".net"):
        n = n.replace(t, "")
    return n


def _domains(name: str) -> list[str]:
    n = _norm(name)
    return list(dict.fromkeys([f"{n}.com", f"{n}.co", f"{n}.io", f"{n}.ai",
                               f"{n}.app", f"{n}.net", f"get{n}.com",
                               f"www.{n}.com", f"{n}.dev", f"{n}.chat"]))


def _fetch(url: str, timeout: int = 8) -> str:
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/120 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(200000).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _extract_tagline(text: str) -> str:
    """提取官网定位: og:description > meta description > title > h1。"""
    for pat in (
        r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"',
        r'<meta[^>]+content="([^"]+)"[^>]+property="og:description"',
        r'<meta[^>]+name="description"[^>]+content="([^"]+)"',
        r'<meta[^>]+content="([^"]+)"[^>]+name="description"',
        r"<title>(.*?)</title>",
        r"<h1[^>]*>(.*?)</h1>",
    ):
        m = re.search(pat, text, re.S | re.I)
        if m:
            t = re.sub(r"<[^>]+>", "", m.group(1))
            t = re.sub(r"\s+", " ", t).strip()
            t = t[:200]
            if t and len(t) >= 8:
                return t
    return ""


def fetch_product_desc(name: str) -> str:
    """抓取产品官网 tagline (空串 = 未找到)。"""
    for dom in _domains(name):
        text = _fetch(f"https://{dom}/")
        if not text:
            continue
        tag = _extract_tagline(text)
        if tag:
            return f"{name}: {tag}"
    return ""


def fetch_and_save_desc(sub_id: int, product: str, conn=None) -> bool:
    """抓取官网简介 → 填 product_subs.product_en (幂等, 已填跳过)。"""
    try:
        if conn is None:
            from vibedollar_v2.pipeline.db import db_conn
            conn = db_conn()
        row = conn.execute(
            "SELECT product_en FROM product_subs WHERE id=?", (sub_id,)).fetchone()
        if not row:
            return False
        if row[0] and row[0].strip():
            return True  # 已填, 跳过
        desc = fetch_product_desc(product)
        if not desc:
            return False  # 未找到官网/tagline, 留空等 C/人工
        conn.execute("UPDATE product_subs SET product_en=? WHERE id=?",
                     (desc, sub_id))
        conn.commit()
        return True
    except Exception:  # noqa: BLE001 - 失败降级, 不阻塞订阅
        return False


if __name__ == "__main__":
    import sys
    # 手动测试: python desc_fetch.py <sub_id> <product>
    if len(sys.argv) >= 3:
        import os
        os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
        ok = fetch_and_save_desc(int(sys.argv[1]), sys.argv[2])
        print(f"sub={sys.argv[1]} {sys.argv[2]}: {'✅ 已填' if ok else '❌ 未填'}")
    else:
        print("用法: python desc_fetch.py <sub_id> <product>")
