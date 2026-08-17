"""Phase 2 内容增强 — 公共工具模块

提供三组能力（沿用现有 batch 模式，不引入新第三方依赖）：
1. 原子写：`_atomic_write_text` / `_atomic_write_json`（tmp + os.replace，避免半写状态）
2. 日志：`_setup_enrich_logging`（FileHandler + StreamHandler 双输出，写 data/enrich.log）
3. 幂等 checkpoint：`EnrichCheckpoint`（fields/story 分 scope，done/unresolvable 去重）
4. 校验：`Grounding`（token 级 grounding、双源 verify、数字规范化 _norm_number）

依赖方向：本模块只依赖标准库 + pipeline.config，被 enrich_cases / story_writer 复用。
"""
import json
import logging
import os
import re
import sys
import tempfile
import time
from pathlib import Path

WORK_DIR = Path(__file__).parent.parent

# grounding 校验用停用词：去掉 a/an/the/of/for 等无信息量词后，
# 剩余 token 才参与“是否能在参考语料中找到依据”的命中判定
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
    "my", "his", "her", "our", "it's", "don't", "didn't", "wasn't", "weren't",
})


def now_iso() -> str:
    """当前 UTC 时间 ISO8601 字符串（如 2026-08-08T00:00:00Z）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def resolve_path(config, attr: str) -> Path:
    """解析配置中的路径字段；相对路径基于项目根目录。"""
    p = Path(getattr(config, attr))
    return p if p.is_absolute() else WORK_DIR / p


# ---------------------------------------------------------------------------
# 原子写
# ---------------------------------------------------------------------------
def _atomic_write_text(path: Path, text: str) -> None:
    """原子写入文本文件：先写临时文件再 os.replace 替换，避免半写状态。

    Args:
        path: 目标文件路径（父目录不存在时自动创建）。
        text: 待写入的完整文本内容。
    """
    path = Path(path)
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
    """原子写入 JSON 文件（供 checkpoint / 抽检报告使用）。"""
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
def _setup_enrich_logging(config) -> logging.Logger:
    """配置 enrich 日志：FileHandler 写 data/enrich.log + StreamHandler 输出 stdout。

    同一 logger 名（vibe_enrich）重复调用不重复挂 handler（幂等）。
    """
    logger = logging.getLogger("vibe_enrich")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    log_path = resolve_path(config, "enrich_log_path")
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


# ---------------------------------------------------------------------------
# EnrichCheckpoint — 幂等 checkpoint（与 batch 的 checkpoint 模式一致）
# ---------------------------------------------------------------------------
class EnrichCheckpoint:
    """enrich 独立 checkpoint：按 scope（fields / story）记录 done / unresolvable / failed。

    state 结构：
    {
      "fields": {cid: {"done": bool, "unresolvable": [field, ...],
                       "statuses": {field: "verified|ai_generated"}, "last_ts": "..."}},
      "stories": {cid: {"done": bool, "status": "ok|failed|ngram_fail|grounding_fail", "last_ts": "..."}},
      "last_ts": "..."
    }
    """

    def __init__(self, config):
        self.config = config
        self.path = resolve_path(config, "enrich_checkpoint_path")
        self._state = self.load()

    def load(self) -> dict:
        """加载 checkpoint；文件缺失或损坏时返回空状态（不抛异常）。"""
        default = {"fields": {}, "stories": {}, "last_ts": ""}
        if not self.path.exists():
            return default
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            out = {
                "fields": data.get("fields", {}) if isinstance(data.get("fields"), dict) else {},
                "stories": data.get("stories", {}) if isinstance(data.get("stories"), dict) else {},
                "last_ts": str(data.get("last_ts", "")),
            }
            return out
        except Exception:
            return default

    def save(self, state: dict = None) -> None:
        """原子保存 checkpoint。"""
        if state is not None:
            self._state = state
        self._state["last_ts"] = now_iso()
        _atomic_write_json(self.path, self._state)

    # ── 字段 scope ──
    def is_done(self, cid: str, scope: str = "fields") -> bool:
        """判断某案例在指定 scope 是否已完成。

        Args:
            cid: 案例 id。
            scope: "fields"（字段补全）或 "story"（故事重写）。
        """
        if scope == "story":
            return bool(self._state["stories"].get(cid, {}).get("done", False))
        return bool(self._state["fields"].get(cid, {}).get("done", False))

    def mark_done(self, cid: str, scope: str = "fields", statuses: dict = None) -> None:
        """标记某案例在指定 scope 完成。

        Args:
            cid: 案例 id。
            scope: "fields" / "story"。
            statuses: 字段级 status 字典（scope="fields" 时记录，用于抽检/渲染）。
        """
        ts = now_iso()
        if scope == "story":
            entry = self._state["stories"].setdefault(cid, {})
            entry["done"] = True
            entry["status"] = "ok"
            entry["last_ts"] = ts
        else:
            entry = self._state["fields"].setdefault(cid, {})
            entry["done"] = True
            entry["statuses"] = dict(statuses or {})
            entry["last_ts"] = ts
        self.save()

    def mark_story(self, cid: str, status: str) -> None:
        """标记故事失败状态（story_failed / story_ngram_fail / story_grounding_fail）。

        失败不置 done=True，重跑时仍会尝试（但重试次数受 cost 护栏限制）。
        """
        entry = self._state["stories"].setdefault(cid, {})
        entry["status"] = status
        entry["last_ts"] = now_iso()
        self.save()

    def mark_unresolvable(self, cid: str, field: str) -> None:
        """标记某字段为 unresolvable（明确查无，不再重试）。"""
        entry = self._state["fields"].setdefault(cid, {})
        unresolvable = entry.setdefault("unresolvable", [])
        if field not in unresolvable:
            unresolvable.append(field)
        entry["last_ts"] = now_iso()
        self.save()

    def is_unresolvable(self, cid: str, field: str) -> bool:
        """判断某字段是否已标 unresolvable。"""
        return field in self._state["fields"].get(cid, {}).get("unresolvable", [])


# ---------------------------------------------------------------------------
# Grounding — 字段级 grounding + 双源 verify + 数字规范化
# ---------------------------------------------------------------------------
class Grounding:
    """校验层：判断提取值是否有依据（官方页 > 搜索 > 候选池）。

    与 batch 的 `_grounding_check_v2` 同一思想：核心 token ≥1 命中 或 命中率 ≥30%；
    关键事实（url 域名 / paying_users 数字）需 ≥2 来源交叉才 verified。
    """

    # 允许的 platform 值（分类到 web / ios / android / chrome_extension / cross / other）
    PLATFORMS = ("web", "ios", "android", "chrome_extension", "cross", "other")

    def __init__(self, config=None):
        self.config = config

    # ── token 级 grounding（复用 batch 的 _extract_tokens / _token_hit 思路）──
    def _extract_tokens(self, text: str) -> list:
        """从文本中提取有信息量的英文 token（小写；过滤停用词/纯数字/单字符噪声）。"""
        tokens = re.findall(r"[a-z][a-z0-9]*", (text or "").lower())
        return [t for t in tokens if t not in _STOPWORDS and len(t) >= 2]

    def _token_hit(self, token: str, sr_norm: str) -> bool:
        """判断单个 token 是否在归一化后的参考语料中出现。

        核心 token（len>=5 实义词）允许子串命中；短 token 需整词命中避免误伤。
        """
        token = (token or "").lower()
        if len(token) >= 5:
            return token in (sr_norm or "")
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", sr_norm or ""))

    def _token_hit_rate(self, text: str, ref: str) -> float:
        """text 去停用词后的 token 在 ref（归一化小写）中的命中率（0.0-1.0）。"""
        tokens = self._extract_tokens(text)
        if not tokens:
            return 0.0
        ref_norm = (ref or "").lower()
        hits = [t for t in tokens if self._token_hit(t, ref_norm)]
        return len(hits) / len(tokens)

    # ── 数字规范化（§3.3，grounding 断言 / verify 共用）──
    def _norm_number(self, s: str) -> str:
        """'$30K' / '30,000' / '30k' / '$30,000/mo' / '25 million' → '30000' / '25000000'。

        无数字时返回空字符串（至少要求 1 位数字，避免裸逗号误匹配）。

        P5 修复：支持 thousand/million/billion 单词后缀。LLM 常把 revenue_mrr=25000000
        改写成 "25 million" / "$25M"，若只认 K/M/B 单字符，"25 million" 会被切成 "25"，
        与源文本 "25000000" 对不上 → grounding 误杀。

        P5b 修复（单字符后缀词边界）：`[KMBkmb]` 无词边界会吃掉 "months" 的 m →
        "18 months" 被误判为 18 million（18000000）。单字符后缀必须后不跟字母
        `(?![A-Za-z])` 才算单位（"18 months" 的 m 后是 o → 不算）；单词后缀
        thousand/million/billion 不受影响且优先于单字符匹配（"million" 完整消费，
        不残留 "illion"）。
        """
        m = re.search(
            r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*([KMBkmb](?![A-Za-z])|thousand|million|billion)?",
            s or "",
            re.IGNORECASE,
        )
        if not m:
            return ""
        v = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        if unit in ("k", "thousand"):
            v *= 1_000
        elif unit in ("m", "million"):
            v *= 1_000_000
        elif unit in ("b", "billion"):
            v *= 1_000_000_000
        return str(int(v))

    def _norm_source_text(self, text: str) -> str:
        r"""把参考语料小写并把所有数字形式规范化（'$30K' / '9,000' → '30000' / '9000'）。

        供 grounding 断言 / paying_users 双源 verify 使用，避免 $30K vs 30,000 误判。

        P3 修复（前导空白保留）：原正则的 `\s*` 会吃掉数字前的空格，
        "in 2019" → "in2019"、"Revenue 1.2M" → "revenue1200000"，导致词粘连、
        grounding 子串比对失真（如 "revenue" 事实反而匹配不到）。改为捕获
        前导空白并在替换时原样保留。

        P5 修复（单词后缀）：词单位（thousand/million/billion）须放在单字符
        [kmb] 之前，否则 "25 million" 只吃掉 " m" 会残留 "illion" →
        "25000000illion" 污染规范化文本。

        P5b 修复（单字符后缀词边界）：`[kmb]` 无词边界会把 "18 months" 切成
        "18 m" → "18000000onths" 污染文本，且造成反编造洞（源 "18 months" 与
        故事编造 "$18M" 同归一化 → 放行）。`[kmb](?![a-z])` 保证单字符后缀后
        不跟小写字母才算单位；"months" 的 m 后是 o → 不算，保持原样。
        """
        t = (text or "").lower()

        def _repl(m):
            n = self._norm_number(m.group(0))
            if not n:
                return m.group(0)
            return (m.group(1) or "") + n

        return re.sub(
            r"(\s*)\$?\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:thousand|million|billion))?(?:\s*[kmb](?![a-z]))?(?:\s*/mo)?",
            _repl, t)

    def _norm_text_has(self, text: str, num: str) -> bool:
        """规范化数字 num 是否出现在规范化后的参考语料 text 中。"""
        if not num:
            return False
        return num in self._norm_source_text(text)

    # ── 双源 verify / 证据来源 ──
    def evidence_sources(self, value: str, sources, number: bool = False) -> list:
        """返回包含 value 依据的来源列表（page / search / candidate，可重复）。

        Args:
            value: 待校验的值。
            sources: EnrichSources（含 page/page_text/search_text/candidate）。
            number: True 时按数字规范化比对（paying_users/收入）；False 时 token/子串比对。
        """
        ev: list = []
        page_text = getattr(sources, "page_text", "") or ""
        search_text = getattr(sources, "search_text", "") or ""
        candidate = getattr(sources, "candidate", None) or {}
        cand_text = json.dumps(candidate, ensure_ascii=False)

        if number:
            n = self._norm_number(value)
            if n:
                if self._norm_text_has(page_text, n):
                    ev.append("page")
                if self._norm_text_has(search_text, n):
                    ev.append("search")
                if self._norm_text_has(cand_text, n):
                    ev.append("candidate")
            return ev

        v = (value or "").strip().lower()
        if not v:
            return ev
        for label, text in (("page", page_text), ("search", search_text), ("candidate", cand_text)):
            t = (text or "").lower()
            if not t:
                continue
            # URL 域名子串命中（去 www/路径）
            m = re.search(r"https?://([^/\s]+)", v)
            if m:
                dom = m.group(1).replace("www.", "")
                if dom and dom in t:
                    ev.append(label)
                    continue
            # 短值整词命中（如 platform: ios）
            if len(v) < 5:
                if self._token_hit(v, t):
                    ev.append(label)
                continue
            # 长值：子串命中 或 核心 token ≥1 命中
            if v in t:
                ev.append(label)
                continue
            tokens = self._extract_tokens(v)
            if any(len(tok) >= 5 and self._token_hit(tok, t) for tok in tokens):
                ev.append(label)
        return ev

    def verify_two_source(self, field: str, value: str, sources) -> bool:
        """关键事实（url 域名 / paying_users 数字）需 ≥2 独立来源交叉一致才 verified。"""
        number = field in ("business.paying_users", "revenue")
        return len(self.evidence_sources(value, sources, number=number)) >= 2

    def check(self, field: str, value: str, sources) -> tuple:
        """通用 grounding 判定：返回 (ok, reason)。

        规则（与 _grounding_check_v2 一致）：
          - 空值 / 无有效 token / 无参考语料 → 跳过不误杀（ok=True）；
          - 核心 token（len>=5）≥1 命中 或 命中率 ≥30% → ok=True；
          - 否则 ok=False（字段留空 + 标 unresolvable）。
        """
        text = (value or "").strip()
        if not text:
            return True, "空值跳过"
        if hasattr(sources, "combined_text"):
            corpus = sources.combined_text()
        else:
            corpus = str(sources or "")
        corpus_norm = (corpus or "").lower()
        if not corpus_norm:
            return True, "无参考语料跳过（不误杀）"
        tokens = self._extract_tokens(text)
        if not tokens:
            return True, "无有效 token 跳过"
        hits = [t for t in tokens if self._token_hit(t, corpus_norm)]
        core = [t for t in hits if len(t) >= 5]
        hit_rate = len(hits) / len(tokens)
        if core or (hits and hit_rate >= 0.30):
            return True, ""
        return False, f"grounding 未通过: 无核心 token 命中 (hit_rate={hit_rate:.2f})"


# ---------------------------------------------------------------------------
# category 推断（Part B：回填 + 增量补全共用单一来源）
# ---------------------------------------------------------------------------

# 品类词表（覆盖主流，与 knowledge 查询按 product_type 匹配对齐）
KNOWN_CATEGORIES = (
    "saas", "marketplace", "utility", "ai_tool", "dev_tool", "mobile_app",
    "content", "ecommerce", "education", "health", "finance", "productivity",
)

# tags → category 直接映射（tags 里有明确品类词时优先）
TAG_CATEGORY_MAP = {
    "saas": "saas",
    "micro_saas": "saas",
    "marketplace": "marketplace",
    "utility": "utility",
    "utility_app": "utility",
    "ai_tool": "ai_tool",
    "ai_platform": "ai_tool",
    "ai_app": "ai_tool",
    "ai": "ai_tool",
    "dev_tool": "dev_tool",
    "developer_tool": "dev_tool",
    "api_tool": "dev_tool",
    "mobile_app": "mobile_app",
    "ios_app": "mobile_app",
    "android_app": "mobile_app",
    "content": "content",
    "content_tool": "content",
    "ecommerce": "ecommerce",
    "shopify": "ecommerce",
    "education": "education",
    "edtech": "education",
    "health": "health",
    "health_wellness": "health",
    "fitness": "health",
    "wellness": "health",
    "finance": "finance",
    "fintech": "finance",
    "productivity": "productivity",
    "productivity_tool": "productivity",
    "platform": "saas",
}

# 字段关键词规则：按优先级从高到低，命中即返回。
# 垂直品类放前面（更具体），通用品类放后面（兜底）。
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("marketplace", (
        "marketplace", "c2c marketplace", "peer-to-peer", "peer to peer",
        "buyers and sellers", "buyer and seller", "two-sided", "two sided",
        "connecting buyers", "connecting sellers", "listing platform",
    )),
    ("ecommerce", (
        "ecommerce", "e-commerce", "shopify", "dropshipping", "drop shipping",
        "online store", "online shop", "checkout", "product listings",
        "selling products", "sell products", "store owner", "handmade",
        "sewing",
    )),
    ("finance", (
        "finance", "fintech", "invoice", "accounting", "tax", "crypto",
        "payment", "banking", "bank account", "invest", "investment",
        "budget", "wallet", "money management", "expense", "bookkeeping",
        "payroll", "financial",
    )),
    ("health", (
        "health", "fitness", "wellness", "therapy", "therapist", "mental",
        "workout", "nutrition", "medical", "meditation", "sleep", "healthcare",
        "health care", "patient", "clinic",
    )),
    ("education", (
        "education", "course", "learning", "tutor", "tutoring", "teach",
        "student", "classroom", "academy", "training", "curriculum", "elearning",
        "e-learning", "study", "learn", "essay", "proofreading",
    )),
    ("ai_tool", (
        "ai tool", "ai-powered", "ai powered", "ai writing", "ai chatbot",
        "ai image", "ai video", "ai generator", "ai content", "ai design",
        "ai consulting", "using ai", "gpt", "llm", "chatbot", "openai",
        "claude", "copilot", "whisper", "machine learning", "generative ai",
        "stable diffusion", "midjourney", "ai model", "ai assistant",
        "artificial intelligence",
    )),
    ("dev_tool", (
        "dev tool", "developer tool", "developer platform", "api", "sdk",
        "framework", "database", "deployment", "github", "git ", "programming",
        "software development", "coding", "code editor", "source code",
        "code review", "code quality", "codebase", "developer", "engineer",
        "infrastructure", "cloud infrastructure", "ci/cd", "webhook",
        "website builder", "static site", "landing page", "page builder",
    )),
    ("content", (
        "content", "blog", "blogging", "newsletter", "podcast", "video editing",
        "video creation", "video content", "video marketing", "writing",
        "writer", "article", "copywriting", "media", "creator", "youtube",
        "instagram", "tiktok", "seo content", "ebook", "community",
    )),
    ("productivity", (
        "productivity", "todo", "to-do", "calendar", "notes", "note taking",
        "task", "task management", "time tracking", "project management",
        "notion", "organiz", "planner", "focus mode", "deep work",
        "focus timer", "habit", "reminder",
    )),
    ("utility", (
        "utility", "tool", "extension", "browser", "chrome", "pdf",
        "converter", "form builder", "template", "scraper", "tracker",
        "generator", "shortener", "qr code", "transcri", "automation",
        "automates", "repetitive", "workflow", "integration", "resume",
        "analytics", "survey", "scheduling",
    )),
    ("mobile_app", (
        "mobile app", "ios", "android", "app store", "iphone", "ipad",
        "mobile", "swift", "react native", "flutter", "app that",
    )),
    ("saas", (
        "saas", "subscription", "web app", "dashboard", "platform", "cloud",
        "b2b software", "enterprise software", "software as a service",
        "software", "agency", "consulting", "design service", "productized",
        "crm", "平台",
    )),
]

# 字段拼接时使用的 key 顺序（越靠前权重越高）
CATEGORY_FIELD_ORDER = (
    "tagline", "description", "name", "core_insight", "pain_points",
    "model_type", "tools", "acquisition",
)

# 强字段：description 经 grounding 校验（页面 desc 权威）、name 明确；
# 历史部分 tagline 存在 LLM 错位，故 description/name 命中优先于 tagline。
CATEGORY_STRONG_FIELDS = ("description", "name")


def _category_norm_text(value) -> str:
    """把任意值规范化为小写拼接文本。"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(str(x) for x in value if x is not None)
    return str(value)


def category_signals(detail: dict) -> dict:
    """从案例详情 YAML 提取 category 推断用字段（缺失字段安全返回空串）。"""
    methodology = detail.get("methodology") or {}
    acquisition = detail.get("acquisition") or {}
    model = detail.get("model") or {}
    build = detail.get("build") or {}
    return {
        "tagline": _category_norm_text(detail.get("tagline")),
        "description": _category_norm_text(detail.get("description")),
        "name": _category_norm_text(detail.get("name")),
        "core_insight": _category_norm_text(methodology.get("core_insight")),
        "pain_points": _category_norm_text(methodology.get("pain_points")),
        "model_type": _category_norm_text(model.get("type")),
        "tools": _category_norm_text(build.get("tools")),
        "acquisition": _category_norm_text(acquisition.get("primary")),
    }


def category_from_tags(tags) -> str:
    """tags 直接映射品类；无命中返回空串。"""
    if not tags:
        return ""
    if isinstance(tags, str):
        tags = [tags]
    for tag in tags:
        key = str(tag).strip().lower().replace(" ", "_").replace("-", "_")
        if key in TAG_CATEGORY_MAP:
            return TAG_CATEGORY_MAP[key]
    return ""


def category_from_keywords(fields: dict) -> str:
    """字段关键词规则匹配：按 CATEGORY_RULES 优先级顺序，命中即返回。

    先匹配强字段（description + name —— 相对权威、少错位），
    无命中再匹配全字段（tagline/core_insight/pain_points 等兜底）。
    """
    strong = " ".join(fields.get(k, "") for k in CATEGORY_STRONG_FIELDS).lower()
    strong = re.sub(r"\s+", " ", strong)
    hit = _match_category_rules(strong)
    if hit:
        return hit
    combined = " ".join(fields.get(k, "") for k in CATEGORY_FIELD_ORDER).lower()
    combined = re.sub(r"\s+", " ", combined)
    return _match_category_rules(combined)


def _match_category_rules(text: str) -> str:
    """按 CATEGORY_RULES 优先级匹配单个文本；无命中返回空串。"""
    for category, keywords in CATEGORY_RULES:
        for kw in keywords:
            # 词边界匹配（避免 'ai' 命中 'email'、'code' 命中 'encode'）
            pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
            if re.search(pattern, text):
                return category
    return ""


def infer_category(case: dict, detail: dict) -> tuple[str, str]:
    """推断案例 category（回填 + 增量补全共用）。

    Args:
        case: index.yaml 条目（已有 category 优先保留）
        detail: 案例详情 YAML dict

    Returns:
        (category, source) — source ∈ {"existing", "tags", "keywords", "empty"}
    """
    existing = str((case or {}).get("category") or "").strip()
    if existing:
        return existing, "existing"

    tags = (case or {}).get("tags") or (detail or {}).get("tags") or []
    from_tags = category_from_tags(tags)
    if from_tags:
        return from_tags, "tags"

    fields = category_signals(detail or {})
    from_kw = category_from_keywords(fields)
    if from_kw:
        return from_kw, "keywords"

    return "", "empty"
