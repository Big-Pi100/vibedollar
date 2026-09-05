"""
客户线索库（案例知识库自动发现管线）— 搜索成功产品案例入库

（用户定名 2026-08-27: "batch" 命令行参数名废弃, 功能名 = 客户线索库——
 从 Starter Story 抓成功产品案例 → LLM 提取 → 写入 knowledge/cases）
数据源: Starter Story 官网 (batch_fetch_starter.get_slugs 428 slugs) —
  与营销订阅 Reddit 候选 (lead_pool) 是两条独立线。

用法：
  python pipeline/vibe_product_demo.py              # 全自动：搜索→提取→展示候选案例
  python pipeline/vibe_product_demo.py --write <id>  # 写入指定候选案例到知识库
  python pipeline/vibe_product_demo.py --batch       # 批量导入：断点续跑 + 文件日志 + 第二源 grounding 校验
  python pipeline/vibe_product_demo.py --purge <id>  # 删除指定案例（yaml+索引+checkpoint）
  python pipeline/vibe_product_demo.py --reimport <id>  # 删除并重新导入指定案例
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

WORK_DIR = Path(__file__).parent.parent
PROMPT_DIR = WORK_DIR / "prompts"
CASES_DIR = WORK_DIR / "knowledge" / "cases"
DATA_DIR = WORK_DIR / "data"

sys.path.insert(0, str(WORK_DIR))
from pipeline.config import Config
from pipeline.llm import call_llm, load_prompt
from pipeline.search import anysearch
from pipeline.batch_fetch_starter import fetch_business_page


def _get_key() -> str:
    """DeepSeek key: 直读 .env (2026-08-27 修复 — 对齐 v3_scheduler._cfg)。

    原实现从 pipeline.py 源码正则提取硬编码 DEEPSEEK_KEY — pipeline.py
    迁移 .env 方案 (os.getenv) 后正则失配 → 空 key → LLM 401 → daily
    pipeline 入库 0 连续 11 天 (根因调查报告 2026-08-27)。旧正则已废弃。
    """
    env_path = WORK_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == "DEEPSEEK_API_KEY":
                    return v.strip()
    return ""


def _load_existing_ids() -> set:
    """加载知识库中已有的项目ID列表"""
    ids = set()
    index_path = CASES_DIR / "index.yaml"
    if not index_path.exists():
        return ids
    text = index_path.read_text(encoding="utf-8")
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("- id:"):
            ids.add(line.split(":", 1)[1].strip().strip('"'))
    return ids


def _log_path(config: Config) -> Path:
    """解析日志文件路径（相对路径基于项目根目录）"""
    p = Path(config.batch_log_path)
    return p if p.is_absolute() else WORK_DIR / p


def _checkpoint_path(config: Config) -> Path:
    """解析 checkpoint 文件路径（相对路径基于项目根目录）"""
    p = Path(config.checkpoint_path)
    return p if p.is_absolute() else WORK_DIR / p


def _setup_logging(config: Config) -> logging.Logger:
    """配置批量导入日志：FileHandler 写 data/batch_import.log + StreamHandler 输出 stdout"""
    logger = logging.getLogger("vibe_batch")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    log_path = _log_path(config)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(str(log_path), encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return logger


def _atomic_write_text(path: Path, text: str) -> None:
    """原子写入文本文件：先写临时文件再 os.replace 替换，避免半写状态"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.stem + "_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, str(path))
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, data: dict) -> None:
    """原子写入 JSON 文件（供 checkpoint 使用）"""
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _load_checkpoint(config: Config) -> dict:
    """加载批量导入 checkpoint；文件缺失或损坏时返回空状态"""
    cp_path = _checkpoint_path(config)
    if not cp_path.exists():
        return {"done_ids": [], "failed": [], "last_ts": ""}
    try:
        data = json.loads(cp_path.read_text(encoding="utf-8"))
        return {
            "done_ids": list(data.get("done_ids", [])),
            "failed": list(data.get("failed", [])),
            "last_ts": str(data.get("last_ts", "")),
        }
    except Exception:
        return {"done_ids": [], "failed": [], "last_ts": ""}


def _save_checkpoint(config: Config, done_ids, failed: list) -> None:
    """原子保存 checkpoint：成功 id 列表 + 失败记录列表 + 时间戳"""
    _atomic_write_json(_checkpoint_path(config), {
        "done_ids": sorted(set(done_ids)),
        "failed": failed,
        "last_ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    })


def _upsert_failed(failed: list, case_id: str, reason: str) -> list:
    """在 failed 列表按 id 去重更新（同一 id 只保留最新失败原因）"""
    out = [f for f in failed if f.get("id") != case_id]
    out.append({"id": case_id, "reason": reason})
    return out


# grounding 校验用停用词：去掉 a/an/the/of/for 等无信息量词后，
# 剩余 token 才参与“是否能在搜索源文本中找到依据”的命中判定
_STOPWORDS = frozenset({
    "a", "an", "the", "of", "for", "and", "or", "to", "in", "on", "with",
    "their", "your", "that", "this", "these", "those", "is", "are", "was",
    "were", "be", "been", "being", "it", "its", "at", "by", "as", "from",
    "into", "not", "but", "than", "so", "if", "then", "can", "will", "would",
    "could", "should", "may", "might", "must", "just", "about", "out", "up",
    "down", "off", "over", "under", "again", "there", "here", "all", "any",
    "both", "each", "few", "more", "most", "other", "some", "such", "no",
    "nor", "only", "own", "same", "too", "very", "now", "has", "have", "had",
    "do", "does", "did", "doing", "which", "who", "whom", "what", "when",
    "where", "why", "how", "also", "after", "before", "while", "because",
    "using", "use", "used", "make", "made", "get", "got", "one", "two",
    "three", "i", "you", "we", "they", "he", "she", "me", "us", "them",
    "my", "his", "her", "our",
})


def _extract_tokens(text: str) -> list:
    """从文本中提取有信息量的英文 token

    小写归一化；过滤停用词、纯标点/数字片段与单字符噪声。
    返回空列表表示无有效 token（此时不应触发 grounding 拒收）。
    """
    tokens = re.findall(r"[a-z][a-z0-9]*", (text or "").lower())
    return [t for t in tokens if t not in _STOPWORDS and len(t) >= 2]


def _token_hit(token: str, sr_norm: str) -> bool:
    """判断单个 token 是否在归一化后的搜索源文本中出现

    核心 token（长度 >= 5 的实义词）允许子串命中（如 sell 命中 selling）；
    短 token 需完整词命中，避免 "ai" 之类短词在 email/said 等单词里误命中。
    """
    if len(token) >= 5:
        return token in sr_norm
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", sr_norm))


def _grounding_check(name: str, tagline: str, pattern: str, confidence: str, sr: str = "") -> tuple:
    """B2 轻量校验 LLM 提取结果：返回 (是否通过, 原因)

    ① grounding token 匹配：pattern（必要时参考 tagline）中提取有信息量的 token，
       在搜索源文本 sr 中必须能找到依据，否则判定为“编造/无依据”拒收：
       - pattern 中至少 1 个核心 token（长度 >= 5）在 sr 中命中 → 通过；
       - 或去停用词后 token 命中率 >= 30% 且至少命中 1 个 → 通过；
       - sr 为空，或 pattern/tagline 无有效 token → 跳过该校验（不误杀）。
    ② confidence=low 且 tagline/pattern 大面积为空 → 低质拒收。
    """
    sr_norm = (sr or "").strip().lower()
    if sr_norm:
        # pattern 为主；pattern 为空时参考 tagline
        ground_text = (pattern or "").strip() or (tagline or "").strip()
        tokens = _extract_tokens(ground_text)
        if tokens:
            hits = [t for t in tokens if _token_hit(t, sr_norm)]
            core_hits = [t for t in hits if len(t) >= 5]
            hit_rate = len(hits) / len(tokens)
            if not core_hits and not (hits and hit_rate >= 0.30):
                return False, "grounding 校验未通过: pattern 内容在搜索结果中无依据"
    tag_txt = (tagline or "").strip()
    pat_txt = (pattern or "").strip()
    if confidence == "low" and len(tag_txt) + len(pat_txt) < 20:
        return False, (
            f"confidence=low 且 tagline/pattern 大面积为空 "
            f"(tagline {len(tag_txt)} 字符, pattern {len(pat_txt)} 字符)"
        )
    return True, ""


# 纯占位符创始人名：LLM 输出 "N/A"/"Unknown" 等占位符时不应参与 founder 校验
_PLACEHOLDER_NAMES = frozenset({
    "n/a", "na", "unknown", "tbd", "null", "none", "nil", "?", "??", "???", "-", "--",
})


def _founder_surnames(founder_str: str) -> list:
    """从 founder 字符串拆出子姓名数组，每个子姓名取姓氏（最后 token，len>=3）

    - 子姓名按 , / 、 / and 拆分；
    - 单 token 且 len<=2（如 "AJ"）保留原样，用于整词精确匹配；
    - 纯占位符（N/A、unknown、TBD、空 等）忽略，不参与校验。
    """
    surnames = []
    for part in re.split(r",|、|\s+and\s+", founder_str or ""):
        part = part.strip().strip(".")
        if not part:
            continue
        part_low = part.lower()
        if part_low in _PLACEHOLDER_NAMES or part_low.startswith(("unknown", "n/a", "tbd", "not available")):
            continue
        tokens = part.split()
        if len(tokens) == 1 and len(part) <= 2:
            surnames.append(part)
        elif len(tokens) >= 1 and len(tokens[-1]) >= 3:
            surnames.append(tokens[-1])
    return surnames


def _founder_name_match(surname: str, founder_name: str) -> bool:
    """姓氏与页面创始人名匹配

    核心姓氏（len>=5）子串命中；短姓氏先做标点归一（去掉 .- 等标点）
    再包含比较，兼容页面 "A.J." 与 LLM 输出 "AJ" 的差异。
    """
    s = (surname or "").lower()
    f = (founder_name or "").lower()
    if len(s) >= 5:
        return s in f
    s_compact = re.sub(r"[^a-z0-9]", "", s)
    f_compact = re.sub(r"[^a-z0-9]", "", f)
    if s_compact and f_compact:
        return s_compact in f_compact or f_compact in s_compact
    return s in f


def _token_hit_rate(text: str, ref: str) -> float:
    """text 去停用词后的 token 在 ref（归一化小写）中的命中率（0.0-1.0）

    无有效 token 时返回 0.0。
    """
    tokens = _extract_tokens(text)
    if not tokens:
        return 0.0
    ref_norm = (ref or "").lower()
    hits = [t for t in tokens if _token_hit(t, ref_norm)]
    return len(hits) / len(tokens)


def _grounding_check_v2(name: str, tagline: str, founder: str, pattern: str,
                        page: dict | None, sr: str = "", confidence: str = "high") -> tuple:
    """第二源 grounding 校验：官方页面（权威）优先，搜索结果兜底

    返回 (是否通过, 原因)。page 为 None 时降级到 _grounding_check（行为与旧版一致）。
    page 非 None 时规则（综合判定 REJECT 当且仅当三者之一失败）：
      - founder 主闸（最严）：任一子姓名姓氏命中页面 founder → PASS（短姓氏标点归一，
        兼容 "A.J." vs "AJ"）；页面无 founder 行时姓氏匹配全文 page_text（姓氏 len<4
        未命中放行不拒，len>=4 未命中拒）；founder 非空且全部失败 → REJECT。
      - tagline 中闸：token>=3 时 hit_rate>=0.3 → PASS；token 1-2 个时 >=1 核心 token
        （len>=5）命中 → PASS；tagline 空跳过。参考语料优先 page["signals"]，signals
        过短（<3 个有效 token，如页面提取失败）时降级用全文 page_text，避免误杀。
      - pattern 兜底闸（最松）：仅 founder 空且 tagline 空时触发；token>=4 时
        hit_rate>=0.2 或 >=1 核心 token → PASS；空跳过。
    """
    if page is None:
        return _grounding_check(name, tagline, pattern, confidence, sr)
    if not isinstance(page, dict):
        return _grounding_check(name, tagline, pattern, confidence, sr)

    page_text = (page.get("page_text") or "").strip()
    founder_names = [str(f).strip() for f in (page.get("founder_names") or []) if str(f).strip()]
    signals = (page.get("signals") or "").strip()
    page_text_norm = page_text.lower()
    founder_names_norm = [f.lower() for f in founder_names]

    # ── founder 主闸（最严）──
    founder_raw = (founder or "").strip()
    if founder_raw:
        surnames = _founder_surnames(founder_raw)
        if surnames:
            founder_ok = False
            for s in surnames:
                s_norm = s.lower()
                if founder_names_norm:
                    # 有 founder 行：核心姓氏子串 / 短姓氏标点归一后匹配
                    if any(_founder_name_match(s_norm, f_norm) for f_norm in founder_names_norm):
                        founder_ok = True
                        break
                else:
                    # 无 founder 行：姓氏匹配全文；len<4 未命中放行不拒
                    if _token_hit(s_norm, page_text_norm) or len(s_norm) < 4:
                        founder_ok = True
                        break
            if not founder_ok:
                return False, f"founder 与官方页面不符: {founder_raw!r}"
    # founder 为空 → 主闸跳过

    # ── tagline 中闸 ──
    tagline_raw = (tagline or "").strip()
    if tagline_raw:
        tokens = _extract_tokens(tagline_raw)
        if tokens:
            # 参考语料：signals 过短（<3 有效 token，如 desc/monetization 提取失败）
            # 时降级用全文，避免"提取失败 → 误杀"
            ref = signals if len(_extract_tokens(signals)) >= 3 else page_text_norm
            if not ref:
                ref = page_text_norm
            if len(tokens) >= 3:
                if _token_hit_rate(tagline_raw, ref) < 0.3:
                    return False, "tagline 与官方页面不符"
            elif len(tokens) in (1, 2):
                if not any(len(t) >= 5 and _token_hit(t, ref) for t in tokens):
                    return False, "tagline 与官方页面不符"

    # ── pattern 兜底闸（最松）：仅 founder 空且 tagline 空时触发 ──
    pattern_raw = (pattern or "").strip()
    if not founder_raw and not tagline_raw and pattern_raw and page_text:
        tokens = _extract_tokens(pattern_raw)
        if len(tokens) >= 4:
            hit_rate = _token_hit_rate(pattern_raw, page_text)
            core_hit = any(len(t) >= 5 and _token_hit(t, page_text_norm) for t in tokens)
            if not (hit_rate >= 0.2 or core_hit):
                return False, "pattern 与官方页面不符"

    return True, ""


def _search_all(config: Config) -> list[dict]:
    """Phase A+B: 排名/趋势驱动搜索所有来源，返回原始搜索结果"""
    existing = _load_existing_ids()
    print(f"  当前知识库: {len(existing)} 个案例 ({', '.join(sorted(existing))})")
    print(f"\n  ⏳ 正在搜索...")

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/json,*/*",
    }

    all_results = []
    source_index = 0

    # ── 1. App Store: iTunes Search 按评分排序 ──
    source_index += 1
    indie_terms = [
        "indie app founder", "solo developer tool", "small business app",
        "productivity indie", "community social app", "creative tool app",
        "subscription app", "utility app free", "marketplace app local",
        "fitness tracker app", "habit building app", "journal app",
        "learning app", "language app", "meditation app",
        "budget app", "expense tracker", "recipe app",
    ]
    print(f"    [{source_index}/8] App Store 高评分独立App...")
    for term in indie_terms:
        try:
            r = requests.get(
                "https://itunes.apple.com/search",
                params={"term": term, "entity": "software", "limit": 10, "country": "US"},
                timeout=10
            )
            data = r.json()
            for app in data.get("results", []):
                rating = app.get("averageUserRating", 0)
                rating_count = app.get("userRatingCount", 0)
                if rating >= 4.0 and rating_count >= 10:
                    desc = (
                        f"{app.get('trackName','')} by {app.get('sellerName','')} | "
                        f"★{rating:.1f} ({rating_count} ratings) | "
                        f"{app.get('formattedPrice','Free')} | "
                        f"{app.get('description','')[:300]}"
                    )
                    all_results.append({"source": "App Store", "query": term, "text": desc})
        except Exception:
            pass
    print(f"      ✓ 共获取 {len([r for r in all_results if r['source']=='App Store'])} 个App")

    # ── 1.5 App Store → Starter Story 交叉搜索 ──
    # 从App Store搜到的App反搜Starter Story找创始人访谈
    source_index += 1
    print(f"    [{source_index}/8] App Store App → Starter Story 交叉搜索...")
    app_names = set()
    for r in all_results:
        if r["source"] == "App Store":
            name = r["text"].split(" by ")[0].strip()
            if name and len(name) > 2:
                app_names.add(name)
    found_cross = 0
    for i, name in enumerate(list(app_names)[:15]):  # 最多搜15个
        try:
            sr = anysearch(f'site:starterstory.com "{name}" founder OR revenue OR month', config, reddit_only=False) or ""
            if sr and len(sr) > 200:
                all_results.append({"source": "App Store→Starter Story", "query": name, "text": sr[:20000]})
                found_cross += 1
                print(f"        ✓ {name}: found interview")
            time.sleep(0.3)
        except Exception:
            pass
    print(f"      ✓ {found_cross}/{min(15, len(app_names))} 个App在Starter Story找到对应访谈")
    source_index += 1
    print(f"    [{source_index}/8] Indie Hackers 热门帖子...")
    try:
        r = requests.get("https://www.indiehackers.com/", headers=HEADERS, timeout=30)
        if r.status_code == 200:
            # 提取帖子链接 — 只取普通帖子，跳过 /tech/ 分类帖
            post_links = re.findall(r'href="(/post/[^"]+)"', r.text)
            post_links = [p for p in post_links if not p.startswith("/post/tech/")]
            post_links = list(dict.fromkeys(post_links))[:20]  # 去重+取前20
            print(f"      ✓ 发现 {len(post_links)} 个热门帖子")
            
            # 抓取每个帖子的详情（最多12个，避免太慢）
            for i, link in enumerate(post_links[:12]):
                try:
                    r2 = requests.get(f"https://www.indiehackers.com{link}", headers=HEADERS, timeout=10)
                    text = r2.text[:8000]
                    # 提取标题
                    title_match = re.search(r'<title>([^<]+)</title>', text)
                    title = title_match.group(1).strip() if title_match else link
                    print(f"        [{i+1}/{min(12, len(post_links))}] {title[:60]}")
                    all_results.append({
                        "source": "Indie Hackers",
                        "query": link,
                        "text": f"Title: {title}\n\n{text[:6000]}"
                    })
                except Exception:
                    pass
                time.sleep(0.3)
    except Exception as e:
        print(f"      ✗ 错误: {e}")

    # ── 3. Starter Story: 首页最新故事 ──
    source_index += 1
    print(f"    [{source_index}/8] Starter Story 最新故事...")
    try:
        r = requests.get("https://www.starterstory.com/", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            text = r.text
            # 提取故事链接 — 只取 /stories/xxx, /xxx-story 或含有 founder/app 关键词的
            story_links = re.findall(r'href="/([^"]*(?:make|saas|app|revenue|month|build|founder)[^"]*)"', text, re.I)
            story_links = [f"https://www.starterstory.com/{s}" for s in story_links if not s.startswith("assets")]
            story_links = list(dict.fromkeys(story_links))[:20]  # 去重+取前20
            print(f"      ✓ 发现 {len(story_links)} 个故事")
            
            for i, url in enumerate(story_links[:10]):
                try:
                    r2 = requests.get(url, headers=HEADERS, timeout=12)
                    p_text = r2.text[:12000]
                    title_match = re.search(r'<title>([^<]+)</title>', p_text)
                    title = title_match.group(1).strip() if title_match else url.split("/")[-1]
                    # 提取正文段落（大致提取）
                    paras = re.findall(r'<p[^>]*>([^<]+)</p>', p_text)
                    body = "\n".join(p.strip() for p in paras if len(p.strip()) > 50)[:5000]
                    print(f"        [{i+1}/{min(10, len(story_links))}] {title[:60]}")
                    combined_text = f"Title: {title}\n\n{body}\n\n(Full HTML: {p_text[:5000]})"
                    all_results.append({
                        "source": "Starter Story",
                        "query": url,
                        "text": combined_text[:12000]
                    })
                except Exception:
                    pass
                time.sleep(0.3)
    except Exception as e:
        print(f"      ✗ 错误: {e}")

    # ── 4. Product Hunt (API被封, anysearch兜底) ──
    source_index += 1
    print(f"    [{source_index}/8] Product Hunt (anysearch)...")
    try:
        sr = anysearch("site:producthunt.com \"launched\" \"upvotes\"", config, reddit_only=False) or ""
        if sr:
            all_results.append({"source": "Product Hunt", "query": "trending", "text": sr[:30000]})
            print(f"      ✓ {len(sr)} chars")
        else:
            print(f"      - 无结果")
    except Exception as e:
        print(f"      ✗ 错误: {e}")

    # ── 5. 深度补充: AnySearch 针对性搜索 (弥补爬取不到完整访谈的不足) ──
    source_index += 1
    print(f"    [{source_index}/8] 深度搜索: Starter Story 数据库(solo+AI+app)...")
    for label, query in [
        ("Solo+AI构建", 'site:starterstory.com cursor OR claude OR chatgpt "solo" "revenue" "month"'),
        ("高收入单人", 'site:starterstory.com "solo" "$50k" OR "$100k" OR "$30k" "month"'),
        ("AI工具App", 'site:starterstory.com "built with" cursor OR claude OR bolt OR lovable'),
        ("零代码App", 'site:starterstory.com "no-code" OR "zero-code" OR "AI" "app" "revenue"'),
    ]:
        try:
            sr = anysearch(query, config, reddit_only=False) or ""
            if sr:
                all_results.append({"source": f"Starter Story {label}", "query": query, "text": sr[:30000]})
                print(f"      ✓ {label}: {len(sr)} chars")
        except Exception as e:
            print(f"      ✗ {label}: {e}")

    # ── 6. 深度补充: Indie Hackers 具体收入帖子 ──
    source_index += 1
    print(f"    [{source_index}/8] 深度搜索: Indie Hackers 收入分享...")
    for label, query in [
        ("AI和收入", 'site:indiehackers.com "MRR" "built with" "AI" OR "cursor" OR "claude"'),
        ("月收入", 'site:indiehackers.com "$10k" OR "$20k" OR "$30k" "MRR"'),
    ]:
        try:
            sr = anysearch(query, config, reddit_only=False) or ""
            if sr:
                all_results.append({"source": f"Indie Hackers {label}", "query": query, "text": sr[:25000]})
                print(f"      ✓ {label}: {len(sr)} chars")
        except Exception as e:
            print(f"      ✗ {label}: {e}")

    # ── 7. 兜底: 全网 vibecoding 案例 ──
    source_index += 1
    print(f"    [{source_index}/8] 兜底: 全网 vibecoding 案例...")
    for label, query in [
        ("AI构建创收", '"vibe coding" OR "AI built" "MRR" OR "revenue" "month"'),
        ("独立开发月入", '"indie" "app" "$10k" OR "$20k" OR "$30k" "month"'),
        ("Cursor构建", '"built with cursor" "$10k" OR "$20k" OR "$30k"'),
        ("单人SaaS创收", '"solo founder" "saas" "$10k" "month"'),
        ("AI辅助开发", '"AI" "built an app" "revenue" "cursor" OR "claude"'),
    ]:
        try:
            sr = anysearch(query, config, reddit_only=False) or ""
            if sr:
                all_results.append({"source": f"全网 {label}", "query": query, "text": sr[:25000]})
                print(f"      ✓ {label}: {len(sr)} chars")
        except Exception as e:
            print(f"      ✗ {label}: {e}")

    print(f"\n  ✓ 共获取 {len(all_results)} 条搜索结果")
    return all_results


def cmd_auto_discover(config: Config):
    """全自动运行：搜索→提取→展示候选案例"""
    print(f"\n{'='*60}")
    print(f"🔍 案例知识库自动更新")
    print(f"{'='*60}")

    # Phase A+B: 搜索
    raw_results = _search_all(config)

    # 将搜索结果合并成文本
    combined = ""
    for r in raw_results:
        combined += f"\n## 【{r['source']}】{r['query']}\n{r['text']}\n"

    print(f"\n{'='*60}")
    print(f"🔎 正在分析候选案例...")
    print(f"{'='*60}")

    # Phase C: LLM 提取候选案例
    config = Config(deepseek_key=_get_key(), prompt_dir=PROMPT_DIR)
    prompt = load_prompt("vibe_discover.md", config)
    result = call_llm(prompt, f"Search results:\n{combined[:96000]}", config)

    candidates = result.get("candidates", [])
    summary = result.get("summary", "")

    print(f"\n  发现 {len(candidates)} 个候选案例")
    if summary:
        print(f"  {summary}")

    # 保存候选列表供--write使用
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    output_path = DATA_DIR / "vibe_candidates.json"
    output_path.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n  {'='*60}")
    print(f"  📋 候选案例列表")
    print(f"  {'='*60}")

    new_count = 0
    for c in candidates:
        name = c.get("name", "?")
        mrr = c.get("revenue_mrr", 0)
        founder = c.get("founder", "?")
        pattern = c.get("pattern", "")[:60]
        conf = c.get("confidence", "?")
        already = c.get("already_in_knowledge_base", False)

        status = "✅ 已存在" if already else "🆕 新发现"
        if not already:
            new_count += 1

        print(f"\n  {status} {name}")
        print(f"    创始人: {founder} | MRR: ${mrr} | 可信度: {conf}")
        print(f"    模式: {pattern}")

    print(f"\n  {'─'*50}")
    print(f"  新案例: {new_count} 个")
    if new_count > 0:
        print(f"  要写入知识库，运行:")
        for c in candidates:
            if not c.get("already_in_knowledge_base"):
                name = c.get("name", "").lower().replace(" ", "_")
                print(f"    python pipeline/vibe_product_demo.py --write \"{name}\"")


def cmd_write(case_id: str):
    """写入指定候选案例到知识库"""
    candidates_path = WORK_DIR / "data" / "vibe_candidates.json"
    if not candidates_path.exists():
        print(f"❌ 未找到候选列表，请先运行 python pipeline/vibe_product_demo.py")
        return

    candidates = json.loads(candidates_path.read_text(encoding="utf-8"))
    case = None
    for c in candidates:
        cid = c.get("name", "").lower().replace(" ", "_").replace("-", "_")
        if cid == case_id.lower():
            case = c
            break
        if cid.startswith(case_id.lower()) or case_id.lower().startswith(cid):
            case = c
            break

    if not case:
        print(f"❌ 未找到 case_id={case_id}")
        return

    if case.get("already_in_knowledge_base"):
        print(f"⚠️ {case['name']} 已在知识库中")
        return

    # 生成 YAML
    safe_id = case.get("name", "").lower()
    safe_id = re.sub(r"[^a-z0-9_]", "_", safe_id.replace(" ", "_"))
    mrr = case.get("revenue_mrr", 0) or 0

    tags_list = ["vibecoding", "pending"]
    if mrr > 50000:
        tags_list.append("high_value")
    cat = case.get("category", "")
    if cat:
        tags_list.append(cat)

    yaml = f"""id: {safe_id}
name: "{case.get('name', '')}"
status: active

tagline: "{case.get('tagline', '')}"
description: ""
url: ""
platform: ""

founder:
  name: "{case.get('founder', '')}"
  age: {case.get('founder_age', 0)}
  background: ""
  prev_experience: ""

build:
  tools: {json.dumps(case.get('tools', []))}
  team_size: 1
  tech_stack: ""

business:
  revenue_mrr: {mrr}
  timeline: ""
  paying_users: 0
  app_store_rating: 0

model:
  type: "{case.get('category', '')}"
  monetization: ""

acquisition:
  primary: []
  cold_start: ""
  growth_loop: ""

methodology:
  core_insight: ""
  key_quote: ""

sources:
  - type: "web"
    platform: "WebSearch"
    url: ""
    format: "search"

tags: {json.dumps(tags_list)}
"""

    yaml_path = CASES_DIR / f"{safe_id}.yaml"
    if yaml_path.exists():
        print(f"⚠️ 文件已存在: {yaml_path}，跳过")
        return

    yaml_path.write_text(yaml, encoding="utf-8")
    print(f"✅ 已写入: {yaml_path}")

    # 更新索引 — 用 YAML 列表重建而非字符串插入
    import yaml
    index_path = CASES_DIR / "index.yaml"
    if not index_path.exists():
        print(f"❌ 未找到索引文件")
        return

    with open(index_path, "r", encoding="utf-8") as f:
        index_data = yaml.safe_load(f)

    if not index_data or "cases" not in index_data:
        print(f"❌ 索引格式错误")
        return

    # 检查是否已存在
    for c in index_data["cases"]:
        if c.get("id") == safe_id:
            print(f"⚠️ {safe_id} 已在索引中")
            return

    # 追加新条目
    index_data["cases"].append({
        "id": safe_id,
        "name": case.get("name", ""),
        "revenue_mrr": mrr,
        "category": cat,
        "founder_name": case.get("founder", ""),
        "founder_age": case.get("founder_age", 0),
        "build_time": case.get("build_time", ""),
        "tags": tags_list,
        "sources": ["starter_story"],
        "status": "pending",
    })

    # 重建 YAML（保持手工格式可读）
    lines = ["# Vibecoding 成功案例索引\n", "\n", "cases:\n"]
    for c in index_data["cases"]:
        lines.append(f"""  - id: {c['id']}
    name: "{c['name']}"
    revenue_mrr: {c['revenue_mrr']}
    category: "{c.get('category', '')}"
    founder_name: "{c.get('founder_name', '')}"
    founder_age: {c.get('founder_age', 0)}
    build_time: "{c.get('build_time', '')}"
    tags: {json.dumps(c.get('tags', []))}
    sources: {json.dumps(c.get('sources', []))}
    status: {c.get('status', 'pending')}

""")

    index_path.write_text("".join(lines), encoding="utf-8")
    print(f"✅ 索引已更新: {index_path}")
    
    # 自动重新提取三个知识库
    print(f"\n  ⏳ 重新提取知识库(business-models/acquisition/toolchains)...")
    extract_script = WORK_DIR / "pipeline" / "extract_knowledge.py"
    if extract_script.exists():
        result = subprocess.run(
            [sys.executable, str(extract_script)],
            capture_output=True, text=True, cwd=str(WORK_DIR), timeout=60
        )
        if result.returncode == 0:
            print(f"  ✅ 知识库已同步更新")
        else:
            print(f"  ⚠️ 知识库提取失败: {result.stderr[:200]}")
    else:
        print(f"  ⚠️ extract_knowledge.py 未找到，跳过知识库更新")
    
    print(f"⚠️ 案例数据已自动写入，部分字段需手动补全 details")


def _rev_usd(s: str) -> int:
    """解析 '$25K/mo' 等收入字符串为美元月收入；解析失败返回 0"""
    m = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)\s*([KMB])?/mo(?:nth)?", s or "", re.I)
    if not m:
        return 0
    v = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").upper()
    if unit == "K":
        v *= 1_000
    elif unit == "M":
        v *= 1_000_000
    elif unit == "B":
        v *= 1_000_000_000
    return int(v)


def _make_candidate(d: dict) -> dict:
    """把 starter_story_businesses.json 的单条记录转成候选 dict（含 id/_rev）"""
    name = d["title"].split(":")[0].strip().replace("&amp;", "&")
    safe = name.lower().replace(" ", "_").replace("-", "_").replace("&", "and")
    safe = re.sub(r"[^a-z0-9_]", "", safe)
    return {
        "name": name,
        "revenue": d.get("revenue", ""),
        "slug": d.get("slug", ""),
        "_rev": _rev_usd(d.get("revenue", "")),
        "id": safe,
    }


def _rerun_extract() -> bool:
    """重跑 extract_knowledge.py 重建三个知识库；返回是否成功"""
    extract_script = WORK_DIR / "pipeline" / "extract_knowledge.py"
    if not extract_script.exists():
        print("  ⚠️ extract_knowledge.py 未找到，跳过知识库更新")
        return False
    try:
        result = subprocess.run(
            [sys.executable, str(extract_script)],
            capture_output=True, text=True, cwd=str(WORK_DIR), timeout=60
        )
        if result.returncode == 0:
            print("  ✅ 知识库已同步更新")
            return True
        print(f"  ⚠️ 知识库提取失败: {result.stderr[:200]}")
        return False
    except Exception as e:
        print(f"  ⚠️ 知识库提取异常: {e}")
        return False


def _process_one(config: Config, c: dict, log: logging.Logger, prompt: str) -> tuple:
    """处理单个候选：抓官方页面 → 搜索 → LLM 提取 → v2 grounding 校验 → 写库

    返回 (outcome, reason)：
      outcome ∈ {"imported", "skipped", "failed", "low_quality"}
    checkpoint 的 done_ids/failed 更新与保存由调用方负责（每条处理完原子保存）。
    """
    # ① 先抓官方页面（失败降级为 None，不阻塞后续）
    page = None
    try:
        page = fetch_business_page(c["slug"], c["name"], timeout=config.page_fetch_timeout)
    except Exception as e:
        log.warning("  ⚠️ 页面抓取异常 %s: %s", c["name"], e)
    if page is None:
        log.warning("  ⚠️ %s: 官方页面抓取失败/无内容，降级搜索校验", c["name"])
    page_text = (page or {}).get("page_text", "") or ""

    # ② 搜索详细信息（单条兜底：搜索异常降级为空，不影响整批）
    try:
        sr = anysearch(f'site:starterstory.com "{c["name"]}" founder OR built OR tech', config, reddit_only=False) or ""
        if len(sr) < 500:
            sr = anysearch(f'"{c["name"]}" "starter story" founder revenue', config, reddit_only=False) or ""
    except Exception as e:
        log.error("搜索异常 %s: %s", c["name"], e, exc_info=True)
        sr = ""

    # 页面与搜索都无内容 → 跳过（后续流程无法提供依据）
    if (not page_text) and (not sr or len(sr) < 300):
        return "skipped", "无详细信息，跳过"

    # ③ LLM 提取：官方页面文本放最前；页面缺失退回纯 sr ctx
    try:
        if page_text:
            ctx = f"【Starter Story 官方页面 — {c['name']}】\n{page_text}\n\n【搜索结果】\n{sr}"
        else:
            ctx = f"Search results for {c['name']} ({c['revenue']}):\n{sr}"
        result = call_llm(prompt, ctx, config)
    except Exception as e:
        log.error("LLM 调用异常 %s: %s", c["name"], e, exc_info=True)
        return "failed", f"call_llm 异常: {e}"

    if isinstance(result, dict) and result.get("error"):
        log.error("LLM 返回错误 %s: %s", c["name"], result["error"])
        return "failed", f"call_llm 返回错误: {result['error']}"

    candidates_list = result.get("candidates") or []
    if not isinstance(candidates_list, list):
        candidates_list = []
    if not candidates_list:
        return "skipped", "LLM判定不符合条件"

    best = candidates_list[0]
    # 类型保护：LLM 可能返回字符串/数字/null 等非 dict candidate
    if not isinstance(best, dict):
        log.error("LLM 返回非 dict candidate %s: %r", c["name"], best)
        return "failed", f"LLM 返回非 dict candidate: {type(best).__name__} -> {str(best)[:200]}"

    # 本地权威判断：是否已在知识库（读本地 index）。
    # reimport 时 purge 已清 index → 不会误跳；LLM 的 already_in_knowledge_base
    # 信号不再作为跳过依据（LLM 凭记忆可能误报），仅作提示日志。
    if c["id"] in _load_existing_ids():
        return "skipped", "已在知识库中"
    if best.get("already_in_knowledge_base"):
        log.info("  ℹ️ %s: LLM 提示已在知识库，但本地 index 未收录，继续处理", c["name"])

    # revenue 交叉校验：与官方页面收入不一致仅警告，不拦截
    if page and page.get("revenue_line"):
        page_rev = _rev_usd(page["revenue_line"])
        if page_rev and c["_rev"] and page_rev != c["_rev"]:
            ratio = abs(page_rev - c["_rev"]) / max(page_rev, c["_rev"])
            if ratio > 0.5:
                log.warning("  ⚠️ %s: 收入与官方页面不一致 (列表 %s vs 页面 %s)",
                            c["name"], c["revenue"], page["revenue_line"])

    # ④' founder 确定性提取（方案A）：页面有 founder_names 时强制使用页面值，
    # 覆盖 LLM 输出（LLM 可能凭记忆编造，如把 Pexels 创始人安到 Gumroad 上）。
    # 页面无 founder 行 / 页面缺失时保留 LLM 值（走 v2 全文姓氏匹配兜底或旧校验）。
    page_founder_names = [str(f).strip() for f in (page or {}).get("founder_names") or [] if str(f).strip()]
    if page is not None and page_founder_names:
        founder = ", ".join(page_founder_names)
        log.info("  ℹ️ %s: founder 采用官方页面确定性值: %s", c["name"], founder)
    else:
        founder = best.get("founder", "")

    # ④ v2 grounding 校验：官方页面优先；页面缺失时降级旧校验
    #    founder 已确定为页面值（同源必 PASS）；tagline/pattern 幻觉拦截不放松。
    ok, reason = _grounding_check_v2(
        c["name"],
        best.get("tagline", ""),
        founder,
        best.get("pattern", ""),
        page,
        sr,
        best.get("confidence", "low"),
    )
    if not ok:
        return "low_quality", f"校验未通过: {reason}"

    # ⑤ 直接写入（单条兜底：写入异常记入 failed）
    case_data = {
        "name": c["name"],
        "tagline": best.get("tagline", ""),
        "founder": founder,
        "revenue_mrr": c["_rev"],
        "build_time": best.get("build_time", ""),
        "tools": best.get("tools", []),
        "pain_points": best.get("pain_points", []),
        "product_insight": best.get("product_insight", ""),
        "pattern": best.get("pattern", ""),
        "source_url": f"https://starterstory.com/businesses/{c['slug']}",
        "confidence": best.get("confidence", "low"),
        "category": "",
        "already_in_knowledge_base": False,
        "grounding": "page+sr" if page else "sr",
        "page_fetched": bool(page),
    }
    try:
        ok_write = _write_case(case_data)
    except Exception as e:
        log.error("写入异常 %s: %s", c["name"], e, exc_info=True)
        return "failed", f"_write_case 异常: {e}"

    if ok_write:
        # T05 增量 enrich：新入库后立即字段补全 + Tier1 故事重写。
        # - 仅在 _write_case 返回 True（真正新入库）时触发；返回 False（已存在）不触发，避免重复烧 LLM。
        # - try/except 包裹：enrich 失败（网络/LLM/写库）不影响 batch 主流程。
        # - enrich 用独立 checkpoint（data/enrich_progress.json），与 batch checkpoint 互不干扰。
        try:
            from pipeline.enrich_cases import enrich_case
            enrich_result = enrich_case(c["id"], include_story=True)
            if enrich_result.get("status") == "ok":
                log.info("  ✅ %s: 增量 enrich 完成 fields=%s story=%s", c["name"],
                         enrich_result.get("fields", {}).get("updated"),
                         (enrich_result.get("story") or {}).get("status", "n/a"))
            else:
                log.info("  ℹ️ %s: 增量 enrich %s: %s", c["name"],
                         enrich_result.get("status", ""), enrich_result.get("reason", ""))
        except Exception as e:
            log.warning("  ⚠️ %s: 增量 enrich 异常（不影响导入）: %s", c["name"], e)
        return "imported", ""
    return "skipped", "已存在，跳过"


def cmd_batch_import(config: Config):
    """批量导入: 从 starter_story_businesses.json 筛选+入库

    特性：文件日志（data/batch_import.log + stdout 双输出）、checkpoint 断点续跑
    （data/batch_import_progress.json）、单条异常兜底、原子写、
    第二源 grounding 校验（每条先抓 Starter Story 官方页面，v2 校验：
    官方页面优先；页面缺失降级搜索结果 token 校验；low 置信度大面积空则拒收）。
    """
    log = _setup_logging(config)
    json_path = WORK_DIR / "data" / "starter_story_businesses.json"
    if not json_path.exists():
        log.error("未找到 %s", json_path)
        return

    raw = json.loads(json_path.read_text(encoding="utf-8"))

    # 断点续跑：合并 checkpoint 已完成 + 索引已有 id，去重后跳过已完成
    existing_ids = _load_existing_ids()
    checkpoint = _load_checkpoint(config)
    done_ids = set(checkpoint.get("done_ids", [])) | set(existing_ids)
    failed = list(checkpoint.get("failed", []))

    # 过滤: 不在已完成集合中（取消收入区间限制）
    candidates = []
    for d in raw:
        c = _make_candidate(d)
        if c["id"] in done_ids:
            continue
        candidates.append(c)

    log.info("批量导入: %d 个候选（已完成 %d 个跳过）", len(candidates), len(done_ids))

    prompt = load_prompt("vibe_discover.md", config)
    imported = 0
    skipped = 0
    failed_count = 0
    low_quality_count = 0

    for i, c in enumerate(candidates):
        log.info("[%d/%d] %s (%s)", i + 1, len(candidates), c["name"], c["revenue"])
        outcome, reason = _process_one(config, c, log, prompt)
        if outcome == "imported":
            imported += 1
            done_ids.add(c["id"])
            failed = [f for f in failed if f.get("id") != c["id"]]
            log.info("  ✅ 已入库")
            _save_checkpoint(config, done_ids, failed)
        elif outcome == "low_quality":
            low_quality_count += 1
            failed = _upsert_failed(failed, c["id"], reason)
            log.warning("  ⚠️ %s: %s", c["name"], reason)
            _save_checkpoint(config, done_ids, failed)
        elif outcome == "failed":
            failed_count += 1
            failed = _upsert_failed(failed, c["id"], reason)
            log.error("  ❌ %s: %s", c["name"], reason)
            _save_checkpoint(config, done_ids, failed)
        else:  # skipped
            skipped += 1
            log.info("  ⏭ %s: %s", c["name"], reason)

    # 最后重提知识库
    log.info("重提知识库...")
    _rerun_extract()

    log.info("批量导入完成: 成功 %d | 跳过 %d | 失败 %d | 低质 %d",
             imported, skipped, failed_count, low_quality_count)
    print(f"\n{'='*60}")
    print(f"✅ 批量导入完成: 成功 {imported} | 跳过 {skipped} | 失败 {failed_count} | 低质 {low_quality_count}")
    print(f"{'='*60}")


def cmd_purge(case_id: str):
    """删除指定案例：yaml 文件 + index.yaml 条目 + checkpoint 记录，并重提知识库"""
    import yaml

    safe_id = case_id.lower().strip().replace(" ", "_").replace("-", "_").replace("&", "and")
    safe_id = re.sub(r"[^a-z0-9_]", "", safe_id)

    yaml_path = CASES_DIR / f"{safe_id}.yaml"
    if yaml_path.exists():
        yaml_path.unlink()
        print(f"✅ 已删除: {yaml_path}")
    else:
        print(f"⚠️ 未找到案例文件: {yaml_path}")

    removed_from_index = False
    index_path = CASES_DIR / "index.yaml"
    if index_path.exists():
        index_data = yaml.safe_load(index_path.read_text(encoding="utf-8"))
        cases_list = index_data.get("cases") if isinstance(index_data, dict) else None
        if isinstance(cases_list, list):
            before = len(cases_list)
            index_data["cases"] = [c for c in cases_list if c.get("id") != safe_id]
            removed_from_index = len(index_data["cases"]) < before
        index_text = yaml.safe_dump(index_data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        _atomic_write_text(index_path, index_text)
        print(f"{'✅' if removed_from_index else '⚠️'} 索引更新: {index_path} (移除条目: {removed_from_index})")
    else:
        print(f"⚠️ 未找到索引文件: {index_path}")

    config = Config(deepseek_key=_get_key(), prompt_dir=PROMPT_DIR)
    checkpoint = _load_checkpoint(config)
    done_ids = set(checkpoint.get("done_ids", [])) - {safe_id}
    failed = [f for f in checkpoint.get("failed", []) if f.get("id") != safe_id]
    _save_checkpoint(config, done_ids, failed)
    print(f"✅ checkpoint 已移除: {safe_id}")

    print("\n  ⏳ 重新提取知识库...")
    _rerun_extract()


def cmd_reimport(case_id: str):
    """删除并重新导入指定案例：purge → 从 starter_story_businesses.json 取单条 → 全链路重导"""
    cmd_purge(case_id)

    safe_id = case_id.lower().strip().replace(" ", "_").replace("-", "_").replace("&", "and")
    safe_id = re.sub(r"[^a-z0-9_]", "", safe_id)

    json_path = WORK_DIR / "data" / "starter_story_businesses.json"
    if not json_path.exists():
        print(f"❌ 未找到 {json_path}")
        return
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    c = None
    for d in raw:
        cand = _make_candidate(d)
        if cand["id"] == safe_id:
            c = cand
            break
    if c is None:
        print(f"❌ 未在 starter_story_businesses.json 中找到 {safe_id}")
        return

    config = Config(deepseek_key=_get_key(), prompt_dir=PROMPT_DIR)
    log = _setup_logging(config)
    prompt = load_prompt("vibe_discover.md", config)
    outcome, reason = _process_one(config, c, log, prompt)
    print(f"\nreimport {safe_id}: {outcome} ({reason})")

    checkpoint = _load_checkpoint(config)
    done_ids = set(checkpoint.get("done_ids", []))
    failed = list(checkpoint.get("failed", []))
    if outcome == "imported":
        done_ids.add(safe_id)
        failed = [f for f in failed if f.get("id") != safe_id]
        _save_checkpoint(config, done_ids, failed)
        print(f"✅ 已重新导入: {safe_id}")
    else:
        failed = _upsert_failed(failed, safe_id, reason)
        _save_checkpoint(config, done_ids, failed)
        print(f"⚠️ reimport 未入库: {outcome} — {reason}")

    print("\n  ⏳ 重新提取知识库...")
    _rerun_extract()


def _write_case(case: dict) -> bool:
    """写入单个案例到知识库（内部调用，批量导入专用）

    返回 True 表示成功入库；返回 False 表示该案例已在索引中（跳过）。
    写案例 YAML 与更新 index.yaml 均为原子写（tmp + os.replace）；
    若案例文件已存在但索引缺失（上次崩溃遗留），保留文件并仅补齐索引后返回 True。
    """
    import yaml

    safe_id = case["name"].lower().replace(" ", "_").replace("-", "_").replace("&", "and")
    safe_id = re.sub(r"[^a-z0-9_]", "", safe_id)
    mrr = case.get("revenue_mrr", 0) or 0

    yaml_path = CASES_DIR / f"{safe_id}.yaml"
    index_path = CASES_DIR / "index.yaml"
    if not index_path.exists():
        raise FileNotFoundError(f"索引文件不存在: {index_path}")
    index_data = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    cases_list = index_data.get("cases") if isinstance(index_data, dict) else None
    if not isinstance(cases_list, list):
        raise ValueError(f"索引格式错误: {index_path} 缺少 cases 列表")

    # 已在索引中：视为已导入，跳过（避免重复追加）
    if any(c.get("id") == safe_id for c in cases_list):
        return False

    tags_list = ["vibecoding", "batch_import"]
    if mrr > 50000:
        tags_list.append("high_value")

    # 用 safe_dump 生成 YAML：自动处理引号/冒号/换行等转义，确保可安全读回
    case_doc = {
        "id": safe_id,
        "name": case["name"],
        "status": "active",
        "tagline": case.get("tagline", ""),
        "description": "",
        "url": "",
        "platform": "",
        "founder": {
            "name": case.get("founder", ""),
            "age": 0,
            "background": "",
            "prev_experience": "",
        },
        "build": {
            "tools": case.get("tools", []),
            "team_size": 1,
            "tech_stack": "",
        },
        "business": {
            "revenue_mrr": mrr,
            "timeline": case.get("build_time", ""),
            "paying_users": 0,
            "app_store_rating": 0,
        },
        "model": {
            "type": "",
            "monetization": "",
        },
        "acquisition": {
            "primary": [],
            "cold_start": "",
            "growth_loop": "",
        },
        "methodology": {
            "pain_points": case.get("pain_points", []),
            "product_insight": case.get("product_insight", ""),
            "core_insight": case.get("pattern", ""),
            "key_quote": "",
        },
        "sources": [
            {
                "type": "web",
                "platform": "Starter Story",
                "url": case.get("source_url", ""),
                "format": "batch_import",
                "grounding": case.get("grounding", "sr"),
                "page_fetched": bool(case.get("page_fetched", False)),
            }
        ],
        "tags": tags_list,
    }
    yaml_text = yaml.safe_dump(case_doc, allow_unicode=True, sort_keys=False, default_flow_style=False)

    if yaml_path.exists():
        # 案例文件已存在但未入索引：崩溃遗留，保留现有文件，仅补齐索引
        logging.getLogger("vibe_batch").warning("案例文件已存在但未入索引，补齐索引: %s", yaml_path)
    else:
        _atomic_write_text(yaml_path, yaml_text)

    cases_list.append({
        "id": safe_id,
        "name": case["name"],
        "revenue_mrr": mrr,
        "category": case.get("category", ""),
        "founder_name": case.get("founder", ""),
        "founder_age": 0,
        "build_time": case.get("build_time", ""),
        "tags": tags_list,
        "sources": ["starter_story"],
        "status": "pending",
    })
    index_text = yaml.safe_dump(index_data, allow_unicode=True, default_flow_style=False, sort_keys=False)
    _atomic_write_text(index_path, index_text)
    return True


def main():
    parser = argparse.ArgumentParser(
        description="案例知识库自动发现管线 — 搜索+批量导入+入库"
    )
    parser.add_argument("--write", type=str, help="写入指定候选案例到知识库")
    parser.add_argument("--batch", action="store_true", help="批量导入: 从 starter_story_businesses.json 自动筛选入库")
    parser.add_argument("--purge", type=str, help="删除指定案例（yaml+索引+checkpoint）")
    parser.add_argument("--reimport", type=str, help="删除并重新导入指定案例（第二源 grounding 全链路）")
    args = parser.parse_args()

    config = Config(deepseek_key=_get_key(), prompt_dir=PROMPT_DIR)

    # 全局兜底：任何未捕获异常记录到日志后以退出码 1 结束，避免静默失败
    try:
        if args.batch:
            cmd_batch_import(config)
        elif args.reimport:
            cmd_reimport(args.reimport)
        elif args.purge:
            cmd_purge(args.purge)
        elif args.write:
            cmd_write(args.write)
        else:
            cmd_auto_discover(config)
    except SystemExit:
        raise
    except Exception as e:
        log = logging.getLogger("vibe_batch")
        if not log.handlers:
            _setup_logging(config)
        log.error("批处理异常退出: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
