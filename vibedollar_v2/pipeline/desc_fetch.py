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


def _gen_sd_json(product_en: str) -> str:
    """LLM 从产品描述生成供需侧写 JSON (supply/demand) — 2026-08-27 补齐。

    返回 {"supply": "...", "demand": "..."} 的 JSON 串; 失败返回 ""。
    注意: 不传 max_tokens (LLM 铁律 — 用 config.max_tokens 默认)。
    """
    try:
        import json
        import sys
        from pathlib import Path as _P

        root = _P(__file__).parent.parent.parent  # /opt/vibedollar 或仓库根
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from pipeline.config import Config
        from pipeline.llm import call_llm

        env = {}
        _envp = root / ".env"
        if _envp.exists():
            for line in _envp.read_text(encoding="utf-8").splitlines():
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
        cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                     prompt_dir=root / "prompts")
        prompt = (
            "Extract the supply-demand profile of this product from its description.\n"
            "Return JSON only:\n"
            '{"supply_side": "<who provides: category + core value, 1 line>", '
            '"demand_side": "<who needs it — broad persona + the scene they are in, '
            '1-2 lines (people actually doing/investing in this, not just interested)>", '
            '"core_friction": "<the core inefficiency between supply and demand, 1 line>", '
            '"demand_pain": "<the demand side\'s main pain without this product, 1 line, '
            'how they would complain on Reddit>"}\n'
            "No markdown, no extra text.")
        r = call_llm(prompt, product_en, cfg, timeout=30)
        if not isinstance(r, dict) or r.get("error"):
            return ""
        sd = {k: str(r.get(k, "")).strip()
              for k in ("supply_side", "demand_side",
                        "core_friction", "demand_pain")}
        if any(sd.values()):
            return json.dumps(sd, ensure_ascii=False)
    except Exception:  # noqa: BLE001 - 供需生成失败降级, 不阻塞订阅
        return ""
    return ""


def fetch_and_save_desc(sub_id: int, product: str, conn=None) -> bool:
    """抓取官网简介 → 填 product_en (+ sd_json 供需) — 幂等 (已填跳过)。"""
    _own = conn is None
    if conn is None:
        from vibedollar_v2.pipeline.db import db_conn
        conn = db_conn()
    try:
        row = conn.execute(
            "SELECT product_en FROM product_subs WHERE id=?", (sub_id,)).fetchone()
        if not row:
            return False
        if row[0] and row[0].strip() and row[0].strip() not in ("''", '"'):
            return True  # 已填 (排除字面引号污染 — 2026-08-27 事故 f34470b)
        desc = fetch_product_desc(product)
        if not desc:
            return False  # 未找到官网/tagline, 留空等 C/人工
        conn.execute("UPDATE product_subs SET product_en=? WHERE id=?",
                     (desc, sub_id))
        conn.commit()
        # 回填 domain (2026-08-29 email-sub-linkage-fix ②: 描述 URL 提取 —
        # 新订阅自动带 JOIN 邮箱键; 无 URL 留空 — backfill 定时补)
        import re as _re
        md = _re.search(r"https?://([a-z0-9.-]+\.[a-z]{2,})", product.lower())
        if md:
            dom = md.group(1).removeprefix("www.").split("/")[0]
            conn.execute("UPDATE product_subs SET domain=? WHERE id=? "
                         "AND (domain IS NULL OR domain='')", (dom, sub_id))
            conn.commit()
        # sd_json 供需侧写 (2026-08-27 补齐 — LLM 从描述生成)
        # scorer-context-fix (2026-09-03): 门条件排除字面引号污染 "''"/'"'
        # (原只判真空 — 污染值被当"已填"跳过 → 永不生成)
        row2 = conn.execute(
            "SELECT sd_json FROM product_subs WHERE id=?", (sub_id,)).fetchone()
        if row2 and (row2[0] or "").strip() in ("", "''", '"'):
            sd = _gen_sd_json(desc)
            if sd:
                conn.execute("UPDATE product_subs SET sd_json=? WHERE id=?",
                             (sd, sub_id))
                conn.commit()
        return True
    except Exception:  # noqa: BLE001 - 失败降级, 不阻塞订阅
        return False
    finally:
        # 2026-09-02 #601 P0-①: 自建 conn 必须归还 — 原无 close — 每次
        # 泄漏 1 连接 (HTTP+LLM 10-40s) — 占满 20 池 (订阅并发 PoolError)
        if _own:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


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
