"""冷门案例邮件筛选 — 官网邮箱提取 (2026-08-27, 2026-08-29 改造)。

v2 (2026-08-29 case-url-extraction-fix ③ + 用户定调): 基于案例库官网
URL 探测邮箱; 信息源-官网拿不到邮箱 → 直接过滤 (不猜域名/不找创始人/
不用推断格式弥补 —— Truebase 同名错配教训, 2026-08-29 用户定调)。

流程: 读 knowledge/cases/{id}.yaml 的 url 字段 (正确官网 — 数据源
Visit 链接回填) → 探测该官网邮箱 → 无则 SKIP。

输出: 有邮箱的进队列 (后续建订阅)。
"""
import json
import os
import re
import socket
import sys
import urllib.request

# 模块级防遮蔽 (2026-09-02): 被 importlib 加载时 (launcher _contact_ok) —
# 脚本目录 scripts/inspect.py 遮蔽标准库 — 模块级移除 (自跑也安全 — 只
# 用标准库 + ROOT 依赖)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE in sys.path:
    sys.path.remove(_HERE)

socket.setdefaulttimeout(8)

TARGETS = ["Crisp", "Refine", "Flower Wand", "Nektr", "Wisegrid", "PlainToolbox", "Voris AI tool", "Ben's Bites", "Kommodo", "LUMIQ", "Marketing Max", "Mostly Metrics",
           "Strategy Breakdowns", "Superpath Job Board App", "Vivor", "Gymdesk",
           "Jennifer Maker", "Live Tourney", "Parseur", "Puff Count", "Truebase",
           "Notion Forms", "viral.app", "StandOut CV", "OutboundSync", "Typeshare",
           "ProsperStack"]

_ED_MOD = None  # 2026-09-01: email_drafter 惰性加载 (防遮蔽同目录)

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,}")
BLOCK = {"png", "jpg", "jpeg", "gif", "webp", "svg", "example", "domain",
         "yourdomain", "email@example", "email.com", "name@", "user@",
         "support@you", "you@company", "you@your", "you@email"}


def _case_meta(name: str) -> dict:
    """案例库 yaml 元数据 {url, url_source, tagline, description} (R-20 复核用)。
    同 _case_url 查法 — 返回空 dict = 无案例/无 url。"""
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
                return {"url": str(case.get("url") or "").strip(),
                        "url_source": str(case.get("url_source") or "").strip(),
                        "tagline": str(case.get("tagline") or case.get("description") or ""),
                        "description": str(case.get("description") or "")}
            except Exception:  # noqa: BLE001
                return {}
    idx = cases_dir / "index.yaml"
    if idx.exists():
        try:
            import yaml
            data = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
            items = data.get("cases", data) if isinstance(data, dict) else data
            for it in items or []:
                nm = str(it.get("name") or "").lower()
                if nm == name.lower() or \
                   (len(name) >= 4 and nm.startswith(name.lower())):
                    f = cases_dir / f"{it.get('id')}.yaml"
                    if f.exists():
                        case = yaml.safe_load(
                            f.read_text(encoding="utf-8")) or {}
                        return {"url": str(case.get("url") or "").strip(),
                                "url_source": str(case.get("url_source") or "").strip(),
                                "tagline": str(case.get("tagline") or case.get("description") or ""),
                                "description": str(case.get("description") or "")}
        except Exception:  # noqa: BLE001
            return {}
    return {}


_SIG_STOP = {"the", "and", "for", "with", "your", "that", "this", "from",
             "their", "they", "have", "has", "are", "was", "into", "more"}


def _sig_tokens(text: str, n: int = 6) -> list[str]:
    """身份特征词: 文本中 ≥4 字符非停用词长词 (品牌复核 token 源)。"""
    out = []
    for w in re.findall(r"[a-z0-9]{4,}", (text or "").lower()):
        if w not in _SIG_STOP and w not in out:
            out.append(w)
            if len(out) >= n:
                break
    return out


def _identity_check(name: str, meta: dict, site: str) -> bool:
    """R-20 (2026-09-03 rereview 收口 — 双源品牌复核): http_verify 自动回填
    url 只验 HTTP+品牌词 — 同名他司/目录站可命中 (Truebase 教训)。消费端
    二次复核: 官网首页须含 tagline/description 身份特征 (≥1 token) —
    纯同名无特征 → 拦截 (疑似同名他司/目录站 — 防错配发信)。人工源
    (url_source≠http_verify) 豁免 (人工验证过)。返回 True=通过。"""
    if not meta.get("url_source") == "http_verify":
        return True
    tagline = meta.get("tagline") or meta.get("description") or ""
    toks = _sig_tokens(tagline, 6)
    if not toks:
        return True  # 无 tagline/description 可核 — 不拦 (宁勿误杀)
    text = _fetch(site, timeout=12).lower()
    if not text:
        return False  # 页面不可达 → 拦截 (http_verify 源页面已变/挂 — 别用旧凭据)
    hit = any(t in text for t in toks)
    if not hit:
        import time as _tm
        try:
            import pathlib as _pl
            import importlib.util as _iu3
            _spec3 = _iu3.spec_from_file_location(
                "marketing_db", str(_pl.Path(__file__).resolve().parent /
                                    "marketing_db.py"))
            _mdb3 = _iu3.module_from_spec(_spec3)
            _spec3.loader.exec_module(_mdb3)
            _mdb3.init_db()
            _mk3 = _mdb3.connect()
            _mk3.execute(
                "INSERT INTO decisions (action, entity_id, source, verdict, "
                "reason, created_at) VALUES (?,?,?,?,?,?)",
                ("官网复核拦截", name, "email_screen_cases", "blocked",
                 f"{site} 无身份特征 ({toks[:3]}) — 疑似同名他司/目录站 (R-20)",
                 _tm.strftime("%Y-%m-%d %H:%M:%S")))
            _mk3.commit()
            _mk3.close()
        except Exception:  # noqa: BLE001 — 留痕失败不阻断拦截
            pass
    return hit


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


# ── LLM 补全 (2026-09-01 用户定调 — 马上解决邮件抓取难) ────────────────
LLM_EMAIL_PROMPT = """你是官网联系信息提取器。从给定网页文本中提取【真实存在】的联系信息。

规则:
  - 只提取页面中【实际出现】的邮箱——含混淆格式（"xxx [at] yyy [dot] com"、
    "email: name at domain.com"）、图片 alt、footer、表格文本
  - 页面无邮箱 → 指出页面中真实存在的联系页链接（href——/contact /team
    /get-in-touch /say-hi 等——只列页面里有的）
  - 【禁止编造】——页面没有就没有——不猜 support@域名（宁缺勿猜——猜错
    邮箱 = 发错人/退信——敲门砖第一印象崩）
输出 JSON: {"emails": ["真实邮箱..."], "contact_urls": ["真实联系页相对路径..."],
"note": "一句话说明"}"""


def _llm_extract(page_text: str) -> dict:
    """LLM 提取邮箱变体/联系页线索（提取定位非猜——2026-09-01）。"""
    import json as _j
    # 2026-09-01: 脚本目录已移除 (防遮蔽) — email_drafter 同目录 —
    # importlib 从文件加载
    import importlib.util as _iu
    import os as _os
    _spec = _iu.spec_from_file_location(
        "email_drafter", _os.path.join(
            _os.path.dirname(_os.path.abspath(__file__)), "email_drafter.py"))
    _ed = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(_ed)
    _llm_generate_text = _ed._llm_generate_text
    _get_deepseek_key = _ed._get_deepseek_key
    _get_deepseek_key()
    text = _llm_generate_text(LLM_EMAIL_PROMPT,
                              f"网页文本:\n{page_text[:6000]}\n\n输出:", max_tokens=200)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"emails": [], "contact_urls": [], "note": "LLM 无 JSON"}
    try:
        d = _j.loads(m.group())
        emails = [e for e in d.get("emails", []) if "@" in e
                  and not any(b in str(e).lower() for b in BLOCK)][:3]
        return {"emails": emails,
                "contact_urls": [u for u in d.get("contact_urls", [])
                                 if u.startswith("/") or "http" in str(u)][:3],
                "note": str(d.get("note", ""))[:80]}
    except Exception:  # noqa: BLE001
        return {"emails": [], "contact_urls": [], "note": "LLM JSON 解析失败"}


def _domain_ok(email: str, site: str) -> bool:
    """邮箱域名 vs 官网域名一致性（防停放域名/页面串——2026-09-01）。

    OutboundSync 官网页面出现 jane@goldennuggetpastries.com（饼干店）——
    域名停放/页面串——邮箱域 ≠ 官网域 → 可疑剔除（发错人 = 敲门砖大忌）。
    """
    import re as _re
    m = _re.search(r"@([a-z0-9.-]+)", str(email).lower())
    if not m:
        return False
    em_dom = m.group(1).rstrip(".")
    site_dom = _re.sub(r"https?://(www\.)?", "", str(site).lower()).split("/")[0]
    if em_dom == site_dom or em_dom.endswith("." + site_dom):
        return True
    return False  # 不同域 = 可疑（停放/串页）——宁缺勿猜


def _probe(site: str, paths: list[str], use_llm: bool) -> dict:
    """抓取路径集找邮箱（正则先行 → LLM 兜底 → 联系页递归深度 1）。

    2026-09-01 修补 (opencli 浏览器核实实证): 静态 urllib 抓取对【JS 渲染页】
    是结构性盲区 — LUMIQ(有 info@lumiq.com 首页) / ProsperStack(3 社媒)
    静态无料 — 真实浏览器可见。补: 静态文本极少 → 标记 js_render 待浏览器核实
    （宁缺勿猜——不误判"无邮箱"——JS 页需浏览器兜底）。"""
    found = []
    js_render = []
    for path in paths:
        text = _fetch(f"{site.rstrip('/')}{path}")
        if not text:
            continue
        em = [e for e in _emails(text) if _domain_ok(e, site)]
        if em:
            return {"domain": site, "page": path, "emails": em, "via": "regex"}
        if use_llm:
            r = _llm_extract(text)
            em2 = [e for e in r["emails"] if _domain_ok(e, site)]
            if em2:
                return {"domain": site, "page": path, "emails": em2,
                        "via": "llm", "note": r["note"]}
            # LLM 联系页定位 → 递归抓取（深度 1）
            for cp in r["contact_urls"]:
                ctext = _fetch(f"{site.rstrip('/')}{cp}")
                if not ctext:
                    continue
                cem = [e for e in _emails(ctext) if _domain_ok(e, site)]
                if cem:
                    return {"domain": site, "page": cp, "emails": cem,
                            "via": "llm-recursive"}
                r2 = _llm_extract(ctext)
                em3 = [e for e in r2["emails"] if _domain_ok(e, site)]
                if em3:
                    return {"domain": site, "page": cp, "emails": em3,
                            "via": "llm-recursive", "note": r2["note"]}
        # JS 渲染识别 (2026-09-01 修补): 静态 HTML 正文极少（渲染壳——无内容
        # 无邮箱）→ 待浏览器核实——不误判"无邮箱"（LUMIQ/ProsperStack 类）
        body_text = re.sub(r"<[^>]+>", " ", text)
        if len(body_text.strip()) < 300 and path in ("/", "/contact"):
            js_render.append(path)
    if js_render:
        return {"domain": site, "js_render": js_render,
                "note": "疑似 JS 渲染页——静态无料——需浏览器核实（opencli browser）"}
    return {}


# ── 官网社媒账号提取 (2026-09-01 用户指正 — 除 Reddit 外 — 官网抓取) ──
SOCIAL_PLATFORMS = (
    ("X", r"(?:x\.com|twitter\.com)/([A-Za-z0-9_]{3,})"),
    ("IndieHackers", r"indiehackers\.com/(?:product/)?([A-Za-z0-9_]{3,})"),
    ("LinkedIn", r"linkedin\.com/(?:company|in)/([A-Za-z0-9_-]{3,})"),
    ("YouTube", r"youtube\.com/(@[A-Za-z0-9_]{2,}|channel/[A-Za-z0-9_-]{8,})"),
    ("GitHub", r"github\.com/([A-Za-z0-9_-]{3,})"),
    ("Facebook", r"facebook\.com/([A-Za-z0-9._]{3,})"),
    ("Instagram", r"instagram\.com/([A-Za-z0-9._]{3,})"),
)
SOCIAL_BLOCK = {"example", "yourname", "yourcompany", "username", "yourusername",
                "placeholder", "your-company", "facebook", "twitter", "x", "linkedin"}


def _social_links(text: str) -> list[dict]:
    """正则提取官网 HTML 中的社媒账号链接（除 Reddit 外——X/IH/LinkedIn 等）。"""
    out, seen = [], set()
    for platform, pat in SOCIAL_PLATFORMS:
        for m in re.finditer(pat, text, re.I):
            handle = m.group(1).strip().rstrip("/")
            if any(b in handle.lower() for b in SOCIAL_BLOCK):
                continue
            if handle.lower() in seen:
                continue
            seen.add(handle.lower())
            out.append({"platform": platform, "handle": handle,
                        "url": m.group(0).rstrip("/")})
            break  # 每平台取首个（官网 footer 通常一个）
    return out[:8]


LLM_SOCIAL_PROMPT = """你是官网社媒账号提取器。从网页文本中提取【真实存在】的社媒账号
（除 Reddit 外——X/Twitter、Indie Hackers、LinkedIn、YouTube、GitHub 等）。

规则:
  - 只提取页面中实际出现的账号链接（含 JS 渲染/混淆格式——"twitter: @handle"、
    "follow us on X" 等）
  - 【禁止编造】——页面没有就没有——不猜 handle
输出 JSON: {"social": [{"platform": "X|IndieHackers|LinkedIn|YouTube|GitHub|其他",
"handle": "账号名", "url": "链接"}]}"""


def _llm_social(page_text: str) -> list[dict]:
    # 2026-09-01: 防遮蔽后同目录 import — importlib 加载 (同 _llm_extract)
    global _ED_MOD
    if _ED_MOD is None:
        import importlib.util as _iu
        import os as _os
        _spec = _iu.spec_from_file_location(
            "email_drafter", _os.path.join(
                _os.path.dirname(_os.path.abspath(__file__)),
                "email_drafter.py"))
        _ED_MOD = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_ED_MOD)
    """LLM 兜底提取（JS 渲染/混淆——提取非猜——2026-09-01）。"""
    import json as _j
    _ED_MOD._get_deepseek_key()
    text = _ED_MOD._llm_generate_text(LLM_SOCIAL_PROMPT,
                              f"网页文本:\n{page_text[:6000]}\n\n输出:", max_tokens=200)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return []
    try:
        d = _j.loads(m.group())
        return [s for s in d.get("social", [])
                if s.get("handle") and not any(b in str(s.get("handle","")).lower()
                                               for b in SOCIAL_BLOCK)][:5]
    except Exception:  # noqa: BLE001
        return []


def _social_probe(site: str, paths: list[str], use_llm: bool) -> dict:
    """官网多路径 → 社媒账号（正则 → LLM 兜底）。返回 {"social": [...]}。"""
    all_text = ""
    for path in paths:
        text = _fetch(f"{site.rstrip('/')}{path}")
        if text:
            all_text += f"\n{text}"
    social = _social_links(all_text)
    via = "regex"
    if not social and use_llm:
        social = _llm_social(all_text)
        via = "llm"
    if social:
        return {"domain": site, "social": social, "via": via}
    return {}


def main():
    # 模块级防遮蔽 (2026-09-01): scripts/inspect.py 遮蔽标准库 — requests
    # 运行时 typing→inspect — 运行期移除脚本目录 (本脚本只用 ROOT 依赖)
    import os as _os
    _here = _os.path.dirname(_os.path.abspath(__file__))
    import sys as _s
    if _here in _s.path:
        _s.path.remove(_here)
    import argparse
    import time
    ap = argparse.ArgumentParser(description="冷门案例邮箱筛选（正则 + LLM 补全）")
    ap.add_argument("--llm", action="store_true",
                    help="启用 LLM 补全（提取变体/联系页递归——默认关——快筛）")
    ap.add_argument("--social", action="store_true",
                    help="提取官网社媒账号（X/IH/LinkedIn 等——除 Reddit 外）")
    ap.add_argument("--name", default="", help="只处理指定案例名（调试）")
    args = ap.parse_args()
    results = {}
    for name in TARGETS:
        if args.name and args.name.lower() not in name.lower():
            continue
        # 竞品过滤 (2026-08-30 — v3 步骤 3): 案例库 is_competitor=true 跳过
        if _is_competitor(name):
            print(f"SKIP {name}: 竞品 (案例库标记) — 不输出为候选")
            results[name] = []
            continue
        found = {}  # 2026-09-01 修: 每案例重置 — else 分支 (url 空) 不赋值
                    # 残留上一个案例结果 → 串案例 (Notion Forms 显示 Truebase 邮箱)
        meta = _case_meta(name)
        site = meta.get("url") or _case_url(name)
        if site:
            # R-20 (2026-09-03): http_verify 源双源品牌复核 (同名他司/目录站拦截)
            if not _identity_check(name, meta, site):
                print(f"SKIP {name}: 官网复核失败 — {site} 无身份特征"
                      f" (R-20 — 疑似同名他司/目录站)")
                results[name] = []
                continue
            # v2: 基于案例库官网 URL (正确官网 — 不猜域名) + 多路径
            paths = ("/", "/contact", "/contact-us", "/support",
                     "/privacy", "/about", "/team")
            if args.social:
                found = _social_probe(site, list(paths), use_llm=args.llm)
            else:
                found = _probe(site, list(paths), use_llm=args.llm)
            if not found:
                print(f"SKIP {name}: 官网 {site} 无{'社媒账号' if args.social else '公开邮箱'}"
                      + (" — LLM 也未定位" if args.llm else " — 可 --llm 再试") + ")")
        else:
            # 2026-08-29 用户定调: 信息源-官网拿不到邮箱 → 直接过滤,
            # 不猜域名/不找创始人/不用推断格式弥补 (Truebase 错配教训)
            print(f"SKIP {name}: 案例库无 url — 直接过滤 (不猜域名)")
        results[name] = found
        if found:
            if args.social:
                socials = found.get("social", [])
                print(f"OK {name}: " + ", ".join(
                    f"{s['platform']}@{s['handle']}" for s in socials)
                    + f" (via {found.get('via','regex')})")
                # 存库 social_accounts (2026-09-01 — 社交触达数据底座 — 去重)
                try:
                    import importlib.util as _iu2
                    import os as _os2
                    _spec2 = _iu2.spec_from_file_location(
                        "marketing_db", _os2.path.join(
                            _os2.path.dirname(_os2.path.abspath(__file__)),
                            "marketing_db.py"))
                    _mdb = _iu2.module_from_spec(_spec2)
                    _spec2.loader.exec_module(_mdb)
                    _mdb.init_db()  # 2026-09-01: 表仅在 init_db 建 (connect 不建)
                    _mk2 = _mdb.connect()
                    _now = time.strftime("%Y-%m-%d %H:%M:%S")
                    for s in socials:
                        _mk2.execute(
                            "INSERT OR IGNORE INTO social_accounts "
                            "(case_name, platform, handle, url, source_page, "
                            "via, created_at) VALUES (?,?,?,?,?,?,?)",
                            (name, s.get("platform", ""), s.get("handle", ""),
                             s.get("url", ""), found.get("page", "/"),
                             found.get("via", "regex"), _now))
                    _mk2.commit()
                    _mk2.close()
                    print(f"  📥 social_accounts 存库 {len(socials)} 条")
                except Exception as _e:  # noqa: BLE001
                    print(f"  ⚠️ social_accounts 存库失败: {str(_e)[:50]}")
            else:
                # 2026-09-02 系统审查 1.5 修复: found 可能为 js_render 返回
                # （无 emails 键）— KeyError 中断整轮 — 防御分支
                if found.get("emails"):
                    print(f"OK {name}: {found['emails']} (via {found.get('via','regex')})")
                elif found.get("js_render"):
                    print(f"⏳ {name}: 疑似 JS 渲染页 — 静态无料 — 待浏览器核实")
                else:
                    print(f"⏭ {name}: 探测异常返回 — 跳过")
    print("\n=== 汇总 ===")
    ok = {k: v for k, v in results.items() if v}
    print(f"有{'社媒' if args.social else '邮箱'}: {len(ok)}/{len(TARGETS)}")
    for k, v in ok.items():
        if args.social:
            print(f"  {k}: " + ", ".join(
                f"{s['platform']}@{s['handle']}" for s in v.get("social", [])))
        else:
            print(f"  {k}: {v['emails']} (via {v.get('via','regex')})")


if __name__ == "__main__":
    main()
