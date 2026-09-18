"""批量抓取Starter Story business页面（从sitemap获取完整列表）

Part B 修复（2026-08）：Starter Story 8 月改版，首页不再包含
`Grew by` / `Built with` 文本——两者分别移到子页：
  /businesses/{slug}/growth-channels  （Growth channels / How did X grow?）
  /businesses/{slug}/tools            （Tools X Uses / N tools · grouped by）
  /businesses/{slug}/founders         （Who Founded X）
fetch_business 因此改为：首页抓 revenue/desc/title（兼容旧版正则），
growth 从 growth-channels 子页抓，built_with 从 tools 子页抓；
任一子页失败/无内容时回退首页旧正则，再失败留空不报错。
main() 抓取后只保留「未入库」案例（对照 knowledge/cases/index.yaml 的 id 集），
避免候选池变成 99% 已处理的残留快照。
"""

import html
import requests
import re
import json
import gzip
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 从sitemap获取所有business slugs（428个）
def get_slugs():
    r = requests.get("https://starterstory.com/sitemap.xml", headers=HEADERS, timeout=30)
    data = gzip.decompress(r.content).decode("utf-8")
    urls = re.findall(r"<loc>https://www\.starterstory\.com/businesses/([^<]+)</loc>", data)
    return list(dict.fromkeys(urls))  # 428 unique slugs


def _fetch_subpage(slug: str, sub: str, timeout: int = 15) -> str:
    """抓取业务子页（growth-channels / tools / founders）的可见文本。

    网络不稳定时轻量重试 2 次（Starter Story 偶发 SSL/连接中断）；
    返回可见文本（可能为空串）；多次失败返回 ""（不抛异常）。
    """
    url = f"https://starterstory.com/businesses/{slug}/{sub}"
    for _attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return _visible_text(r.text)
            return ""  # 明确非 200（如 404）不重试
        except Exception:  # noqa: BLE001 - 子页失败降级，不阻塞主流程
            time.sleep(2)
    return ""


def _extract_growth_v2(page_text: str, name: str = "") -> str:
    """从 growth-channels 子页提取 growth 摘要。

    新版布局：`How did X grow?` → `Summary of the sourced claims below`
    → 一段 summary 文本 → 作者名/投票 → 更多段落 → Channels 列表。
    取 summary 首段（遇到作者名/投票计数行停止，截断 300 字符）；无内容返回 ""。
    """
    if not page_text:
        return ""
    idx = page_text.find("Summary of the sourced claims below")
    if idx < 0:
        # 兼容：直接找 "How did {name} grow?" 之后的段落
        idx = page_text.find("grow?")
    if idx < 0:
        return ""
    rest = page_text[idx + len("Summary of the sourced claims below"):]
    lines = [ln.strip() for ln in rest.split("\n")]
    collected = []
    for ln in lines:
        if not ln:
            if collected:
                break  # 段落结束
            continue
        # 作者名/投票计数行 → 段落结束
        if re.match(r"^\+?[\d.,]+\+?$", ln) or re.match(r"^·\s*[\d.,]+\s+", ln):
            break
        low = ln.lower()
        if low.startswith(("channels", "summary of the sourced", "show ")):
            break
        collected.append(ln)
        if sum(len(x) for x in collected) >= 300:
            break
    return " ".join(collected)[:300].strip()


def _extract_tools_v2(page_text: str) -> str:
    """从 tools 子页提取 built_with（工具名列表）。

    新版布局：`Tools` → `N tools · grouped by what X uses` → 工具名行，
    每个工具名后紧跟 `· N mentions` 计数行（以此锚点严格取工具名，
    避免把分类标签/引文作者等混入）。兼容旧版 `Built with` / `Tools they use` 小节。
    """
    if not page_text:
        return ""
    # ① 新版：工具名后紧跟 '· N mentions' 计数行（mention 单复数均可）
    names = []
    for m in re.finditer(
        r"(?m)^([A-Z][A-Za-z0-9 .&'/-]{1,40})\s*\n\s*·\s*[\d.,]+\s+mention",
        page_text,
    ):
        name = m.group(1).strip()
        if name and name not in names:
            names.append(name)
        if len(names) >= 12 or sum(len(x) for x in names) >= 200:
            break
    if names:
        return ", ".join(names)[:250].strip()
    # ② 旧版：Built with / Tools they use 小节
    m = re.search(r"(?i)(built with|tools they use)\s*[:,-]\s*([^\n]{5,200})", page_text)
    if m:
        return m.group(2).strip()[:250]
    return ""


def fetch_business(slug):
    try:
        r = requests.get(f"https://starterstory.com/businesses/{slug}", headers=HEADERS, timeout=15)
        if r.status_code != 200:
            return None
        text = r.text
        title = ""
        mt = re.search(r"<title>([^<]+)</title>", text)
        if mt:
            title = mt.group(1)

        revenue = ""
        rv = re.findall(r"\$[\d,.]+[KMB]/mo", text)
        if rv:
            revenue = rv[0]

        # Part B：新版页面 Grew by / Built with 已从首页移除 → 从子页抓取；
        # 子页失败/无内容时回退旧版首页正则，再失败留空（不报错）。
        growth = _extract_growth_v2(_fetch_subpage(slug, "growth-channels"))
        if not growth:
            gw = re.search(r"Grew by[^<]{10,200}", text)
            if gw:
                growth = gw.group(0)

        built_with = _extract_tools_v2(_fetch_subpage(slug, "tools"))
        if not built_with:
            bw = re.search(r"Built with[^<]{10,200}", text)
            if bw:
                built_with = bw.group(0)

        desc = ""
        de = re.search(r'meta[name="description"][^>]*content="([^"]+)"', text)
        if de:
            desc = de.group(1)[:200]

        if "404" not in title and revenue:
            return {
                "slug": slug,
                "title": title,
                "revenue": revenue,
                "built_with": built_with,
                "growth": growth,
                "description": desc,
            }
    except:
        pass
    return None


def _visible_text(html_text: str) -> str:
    """从 HTML 提取可见文本：剥 script/style → 去标签 → unescape → 空白归一化

    空白归一化保留换行结构（行内空白折叠为单空格、连续空行压缩），
    供后续按"行"解析 founder/Overview/Monetization 等小节。
    """
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1\s*>", " ", html_text or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _section_text(page_text: str, heading: str) -> str:
    """提取页面某小节（如 Overview/Monetization/Growth/Built with/Category）后的文本

    优先匹配"标题独占一行"的布局；其次兼容"标题: 内容同行"。
    """
    m = re.search(r"(?im)^\s*" + re.escape(heading) + r"\s*:?\s*\n\s*([^\n]{10,400})", page_text)
    if m:
        return m.group(1).strip()
    m = re.search(r"(?i)" + re.escape(heading) + r"\s*:?\s+([A-Za-z$][^\n]{10,400})", page_text)
    return m.group(1).strip() if m else ""


def _is_disclaimer_line(line: str) -> bool:
    """判断一行是否为 AI 研究免责声明/页面元信息（不应作为公司描述）"""
    low = line.strip().lower()
    if low.startswith(("automated research", "ai research", "researched profile", "how this works")):
        return True
    if ("research system" in low or "public sources" in low
            or "misread or misattribute" in low or "the founder didn't write it" in low):
        return True
    return False


def _extract_desc(page_text: str) -> str:
    """取 Overview 小节后第一段真实描述（非 disclaimer、长度>=40、容忍中间短行）

    页面顶部导航也含 "Overview"，取文档中最后一个 Overview 标题行（真实小节标题），
    向后扫描跳过空行/短行（如公司名独占行），取第一个 >=40 字符且非 disclaimer 的行。
    """
    lines = page_text.split("\n")
    overview_idxs = [i for i, l in enumerate(lines) if l.strip().lower() == "overview"]
    for idx in reversed(overview_idxs):
        for j in range(idx + 1, min(idx + 15, len(lines))):
            line = lines[j].strip()
            if not line:
                continue
            if len(line) >= 40 and not _is_disclaimer_line(line):
                return line
    # 兜底：全文第一个 >=40 且非 disclaimer 的行
    for line in lines:
        line = line.strip()
        if len(line) >= 40 and not _is_disclaimer_line(line):
            return line
    return ""


def _split_founder_tokens(rest: str) -> list:
    """同行格式：从剩余文本取大写 token 作为姓名（最多 4 个，遇 See all/@ 停止）"""
    rest = rest.split("@")[0]
    names = []
    for tok in re.findall(r"[A-Z][A-Za-z.'\-]+|[A-Z]{2,}", rest):
        if tok.lower() in ("see", "all"):
            break
        names.append(tok)
        if len(names) >= 4:
            break
    return names


def _extract_founder_names(page_text: str, name: str = "") -> list:
    """解析创始人姓名，兼容同行与分行两种布局

    - 同行：Founder(s) of <公司> <姓名...>
    - 分行（当前 Starter Story 布局）：Founder / of <公司> / <姓名> / @handle（或 See all 停止）
    """
    lines = page_text.split("\n")
    name_clean = (name or "").strip()

    # ① 同行格式
    m = re.search(r"(?i)Founders?\s+of\s+([^\n]{2,200})", page_text)
    if m:
        rest = m.group(1).strip()
        if name_clean:
            rest = re.sub(r"(?i)^\s*" + re.escape(name_clean) + r"\b\s*", "", rest)
            compact_rest = re.sub(r"[^a-z0-9]", "", rest.lower())
            compact_name = re.sub(r"[^a-z0-9]", "", name_clean.lower())
            if compact_name and compact_rest.startswith(compact_name):
                rest = rest[len(name_clean):].lstrip(" :,.-")
        names = _split_founder_tokens(rest)
        if names:
            return names

    # ② 分行格式：Founder(s) 标签行 → of <公司> 行 → 姓名行
    for i, line in enumerate(lines):
        if not re.match(r"(?i)^Founders?\b", line.strip()):
            continue
        for j in range(i + 1, min(i + 8, len(lines))):
            nxt = lines[j].strip()
            if not nxt:
                continue
            if not re.match(r"(?i)^of\s+", nxt):
                continue
            # of <公司> 行之后的非空行即姓名行，直到 @ / See all / 下一小节
            names = []
            for k in range(j + 1, min(j + 8, len(lines))):
                nm = lines[k].strip()
                if not nm:
                    continue
                if nm.startswith("@") or re.match(
                        r"(?i)^(see all|tools they use|growth channels|monetization|overview|launched|updated|est\.)", nm):
                    break
                if re.findall(r"[A-Z][A-Za-z.'\-]+|[A-Z]{2,}", nm):
                    names.append(nm)
                    if len(names) >= 2:
                        break
            if names:
                return names
            break

    # ③ 兜底：直接找 of <公司> 行（无 Founder 标签）
    for i, line in enumerate(lines):
        if not re.match(r"(?i)^of\s+", line.strip()):
            continue
        for k in range(i + 1, min(i + 8, len(lines))):
            nm = lines[k].strip()
            if not nm:
                continue
            if nm.startswith("@") or re.match(
                    r"(?i)^(see all|tools they use|growth channels|monetization|overview|launched|updated)", nm):
                break
            if re.findall(r"[A-Z][A-Za-z.'\-]+|[A-Z]{2,}", nm):
                return [nm]
    return []


def _extract_page_signals(page_text: str, name: str = "") -> dict:
    """从业务页可见文本解析结构化信号

    返回 dict：
      desc: Overview 小节后第一段真实描述（排除 AI 研究 disclaimer）
      founder_names: 创始人姓名（同行/分行布局均兼容，最多 4 个/2 行）
      revenue_line / monetization / growth / tools_note: 各节文本
      signals: desc + monetization + growth + category 拼接（供 tagline 校验参考语料）
    """
    signals = {
        "desc": "",
        "founder_names": [],
        "revenue_line": "",
        "monetization": "",
        "growth": "",
        "tools_note": "",
        "signals": "",
    }
    name_clean = (name or "").strip()

    signals["desc"] = _extract_desc(page_text)
    signals["founder_names"] = _extract_founder_names(page_text, name_clean)

    m = re.search(r"\$[\d,.]+\s*[KMB]?/mo", page_text)
    if m:
        signals["revenue_line"] = m.group(0)
    signals["monetization"] = _section_text(page_text, "Monetization")
    signals["growth"] = _section_text(page_text, "Growth") or _section_text(page_text, "Growth channels")
    signals["tools_note"] = _section_text(page_text, "Built with") or _section_text(page_text, "Tools they use")
    category = _section_text(page_text, "Category")

    signals["signals"] = " ".join(
        x for x in [signals["desc"], signals["monetization"], signals["growth"], category] if x
    )
    return signals


def fetch_business_page(slug: str, name: str = "", timeout: int = 8) -> dict | None:
    """抓取 Starter Story 官方业务页并提取可见文本与信号

    返回 dict（含 page_text 与 _extract_page_signals 的输出）或 None：
    - 网络失败/404/超时/内容过短 → None（不抛异常）
    - 质量门：len(page_text) >= 200 且（公司名在文本中 或 文本含 "Founder"）
    - 2026-08-13: 遇限流/desc 空不激进重试 (Starter Story 反爬, 连续请求会 TLS 超时),
      单次尝试, desc 空时返回 None 由 enrich 降级走 LLM 生成。
    """
    try:
        r = requests.get(
            f"https://starterstory.com/businesses/{slug}", headers=HEADERS, timeout=timeout
        )
        if r.status_code != 200:
            return None
        page_text = _visible_text(r.text)
        if len(page_text) < 200:
            return None
        low = page_text.lower()
        name_clean = (name or "").strip()
        if name_clean:
            if name_clean.lower() not in low and "founder" not in low:
                return None
        elif "founder" not in low:
            return None
        signals = _extract_page_signals(page_text, name_clean)
        signals["page_text"] = page_text[:30000]
        # desc 空时仍返回 (page_text 完整, enrich 可走 LLM 生成 description)
        return signals
    except Exception:
        return None


def _load_known_ids() -> set:
    """读取 knowledge/cases/index.yaml 的已收录 id 集合（候选池过滤用）。"""
    index_path = Path(__file__).parent.parent / "knowledge" / "cases" / "index.yaml"
    if not index_path.exists():
        return set()
    try:
        text = index_path.read_text(encoding="utf-8")
    except OSError:
        return set()
    ids = set()
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("- id:"):
            ids.add(line.split(":", 1)[1].strip().strip('"'))
    return ids


def _load_known_slugs() -> set:
    """读取知识库案例 sources 里的 starterstory business slug 集合。

    用于抓取前预跳过已入库 slug（sources[].url 形如
    https://starterstory.com/businesses/{slug}），减少无效请求。
    与 _load_known_ids 双保险：预跳过失败仍由 id 集合二次过滤。
    """
    cases_dir = Path(__file__).parent.parent / "knowledge" / "cases"
    if not cases_dir.exists():
        return set()
    slugs = set()
    for path in cases_dir.glob("*.yaml"):
        if path.name == "index.yaml":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for m in re.finditer(r"starterstory\.com/businesses/([^/\s?#\"]+)", text):
            slugs.add(m.group(1).strip())
    return slugs


def _candidate_id(entry: dict) -> str:
    """从候选条目的 title 生成 case id（与 vibe_product_demo._make_candidate 一致）。"""
    title = str(entry.get("title") or "")
    name = title.split(":")[0].strip().replace("&amp;", "&")
    safe = name.lower().replace(" ", "_").replace("-", "_").replace("&", "and")
    safe = re.sub(r"[^a-z0-9_]", "", safe)
    return safe


def main():
    print("Fetching slugs from Starter Story data page...")
    all_slugs = get_slugs()
    print(f"Found {len(all_slugs)} business slugs")

    # Part B：候选池快照清理 —— 抓取时预跳过已在知识库的 slug，减少请求；
    # 抓取后仍按 id 集合二次过滤，确保候选池文件 = 真未入库案例。
    known_ids = _load_known_ids()
    known_slugs = _load_known_slugs()
    print(f"Knowledge base has {len(known_ids)} cases; skipping already-imported slugs")
    todo_slugs = [s for s in all_slugs if s not in known_slugs]
    print(f"Slugs to fetch: {len(todo_slugs)} (skipped {len(all_slugs) - len(todo_slugs)} already-imported)")

    results = []
    skipped_existing = 0
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(fetch_business, slug): slug for slug in todo_slugs}
        for i, future in enumerate(as_completed(futures)):
            result = future.result()
            if result:
                if _candidate_id(result) in known_ids:
                    skipped_existing += 1
                else:
                    results.append(result)
            if (i + 1) % 25 == 0:
                print(f"  Progress: {i+1}/{len(todo_slugs)}, new candidates {len(results)}, "
                      f"already-imported {skipped_existing}")

    print(f"\nTotal new candidates: {len(results)} (skipped {skipped_existing} already-imported by id)")

    # 保存（保留全量字段，供后续合并工具读取）
    output_path = Path(__file__).parent.parent / "data" / "starter_story_businesses.json"
    output_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved to {output_path}")

    # 按收入排序
    def parse_rev(r):
        v = r.get("revenue", "")
        v = v.replace("$", "").replace("/mo", "").replace("K", "000").replace("M", "000000").replace(",", "")
        try:
            return int(float(v))
        except:
            return 0

    results.sort(key=parse_rev, reverse=True)
    print("\nTop 20 by revenue:")
    for r in results[:20]:
        print(f"  {r['revenue']:>10s} | {r['title'][:60]}")

if __name__ == "__main__":
    main()
