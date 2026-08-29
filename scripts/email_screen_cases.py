"""冷门案例邮件筛选 — 官网邮箱提取 (2026-08-27, 2026-08-29 改造)。

v2 (2026-08-29 case-url-extraction-fix ③ + 用户定调): 基于案例库官网
URL 探测邮箱; 信息源-官网拿不到邮箱 → 直接过滤 (不猜域名/不找创始人/
不用推断格式弥补 —— Truebase 同名错配教训, 2026-08-29 用户定调)。

流程: 读 knowledge/cases/{id}.yaml 的 url 字段 (正确官网 — 数据源
Visit 链接回填) → 探测该官网邮箱 → 无则 SKIP。

输出: 有邮箱的进队列 (后续建订阅)。
"""
import json
import re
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
         "yourdomain", "email@example", "email.com", "name@", "user@",
         "support@you", "you@company", "you@your", "you@email"}


def _case_url(name: str) -> str:
    """案例库官网 URL (knowledge/cases/{id}.yaml → url 字段)。

    name 匹配: 小写规范化 → 文件名 (Truebase → truebase.yaml);
    不中则扫 index.yaml 按 name 找 id。返回 '' = 案例库无 url (跳过)。
    """
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    cases_dir = root / "knowledge" / "cases"
    norm = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    for cand in (norm, name.lower().replace(" ", "_")):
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
            for it in items or []:
                nm = str(it.get("name") or "").lower()
                # 精确或前缀匹配 ("Netcore" → "Netcore Cloud")
                if nm == name.lower() or \
                   (len(name) >= 4 and nm.startswith(name.lower())):
                    f = cases_dir / f"{it.get('id')}.yaml"
                    if f.exists():
                        case = yaml.safe_load(
                            f.read_text(encoding="utf-8")) or {}
                        return str(case.get("url") or "").strip()
        except Exception:  # noqa: BLE001
            return ""
    return ""


def _is_competitor(name: str) -> bool:
    """案例库 is_competitor=true? (2026-08-30 — competitor-identification
    plan v3 步骤 3 — 邮件候选过滤竞品)。"""
    from pathlib import Path
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    f = Path(__file__).resolve().parent.parent / "knowledge" / "cases" / f"{slug}.yaml"
    if not f.exists():
        return False
    try:
        import yaml
        case = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return False
    return case.get("is_competitor") is True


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
        # 竞品过滤 (2026-08-30 — v3 步骤 3): 案例库 is_competitor=true 跳过
        if _is_competitor(name):
            print(f"SKIP {name}: 竞品 (案例库标记) — 不输出为候选")
            results[name] = []
            continue
        found = []
        site = _case_url(name)
        if site:
            # v2: 基于案例库官网 URL (正确官网 — 不猜域名)
            for path in ("/", "/contact", "/contact-us", "/support",
                         "/privacy", "/about"):
                text = _fetch(f"{site.rstrip('/')}{path}")
                if not text:
                    continue
                em = _emails(text)
                if em:
                    found.append({"domain": site, "page": path,
                                  "emails": em})
                    break
            if not found:
                print(f"SKIP {name}: 官网 {site} 无公开邮箱 (留空)")
        else:
            # 2026-08-29 用户定调: 信息源-官网拿不到邮箱 → 直接过滤,
            # 不猜域名/不找创始人/不用推断格式弥补 (Truebase 错配教训)
            print(f"SKIP {name}: 案例库无 url — 直接过滤 (不猜域名)")
        results[name] = found
        if found:
            print(f"OK {name}: {found[0]['emails']}")
    print("\n=== 汇总 ===")
    ok = {k: v for k, v in results.items() if v}
    print(f"有邮箱: {len(ok)}/{len(TARGETS)}")
    for k, v in ok.items():
        print(f"  {k}: {v[0]['emails']}")


if __name__ == "__main__":
    main()
