"""Phase 2 LLM 故事重写 — StoryWriter

范围：仅 Tier1（high_value 案例）；story 已存在则跳过（幂等）。
流程：组装输入 → call_llm（prompts/story_rewrite.md）→ 8-gram 查重 → grounding 断言
      → 双门通过才写库；失败重试 ≤2 次后标 story_failed，不无限烧钱。

成本护栏：max_tokens / 输入截断遵循 config 全局配置（config.max_tokens / config.input_chars）；
          enrich_retry_max=2 / checkpoint 幂等。
"""
import json
import re
import sys
from pathlib import Path

import requests
import yaml

WORK_DIR = Path(__file__).parent.parent

sys.path.insert(0, str(WORK_DIR))
from pipeline.config import Config
from pipeline.llm import load_prompt
from pipeline.enrich_common import (
    Grounding,
    _atomic_write_text,
    _setup_enrich_logging,
    now_iso,
)

# grounding 断言中过滤的人名停用词（句子首词 / 话语标记词 / 无信息量词）
# P2 修复：扩充句首话语标记词（Eventually/However/Meanwhile/Finally 等），
# 避免被 `[A-Z][a-z]{2,}` 误当人名断言 → 合法故事因"词不在源文本"被拒并烧 LLM。
_STOPWORDS = frozenset({
    "a", "an", "the", "in", "on", "at", "by", "for", "with", "and", "or", "of",
    "to", "from", "into", "over", "under", "about", "after", "before", "while",
    "because", "this", "that", "these", "those", "it", "its", "his", "her",
    "their", "our", "your", "my", "we", "you", "they", "he", "she", "them",
    "us", "me", "him", "not", "but", "than", "so", "if", "then", "also",
    "very", "just", "now", "when", "where", "why", "how", "one", "two",
    "three", "first", "second", "third", "more", "most", "other", "some",
    # ── 句首话语标记 / 时间副词 / 连接词（常见大写句首词）──
    "however", "meanwhile", "finally", "eventually", "additionally", "moreover",
    "furthermore", "nevertheless", "nonetheless", "although", "though", "since",
    "during", "then", "later", "soon", "initially", "originally", "ultimately",
    "importantly", "interestingly", "notably", "therefore", "thus", "hence",
    "consequently", "accordingly", "similarly", "likewise", "indeed", "actually",
    "basically", "essentially", "overall", "last", "lastly", "next", "besides",
    "anyway", "instead", "otherwise", "today", "yesterday", "tomorrow",
    "every", "each", "everyone", "everybody", "someone", "somebody",
    "anyone", "anybody", "nobody", "noone", "nothing", "something",
    "anything", "everything",
    # ── 句首介词 / 连接介词（Within/Through/Despite 等）──
    "within", "without", "through", "between", "among", "upon", "via", "per",
    "toward", "towards", "across", "beyond", "despite", "around", "inside",
    "outside", "above", "below", "near", "beneath", "throughout", "along",
    "against", "except", "including", "regarding",
    # ── P3 修复：真实扫描发现的句首大写普通词（辅助过滤，治本靠句首跳过）──
    "rather", "keeping", "subscribers", "zoopla", "meditators",
    "according", "unable", "unlike", "opening", "starting", "once",
    "equally", "positive", "modern", "early", "pairing",
})


class StoryWriter:
    """故事重写器：生成 2-4 段英文叙事，双质量门（8-gram 查重 + grounding 断言）拦截复制/编造。"""

    def __init__(self, config: Config, checkpoint=None, cases_dir=None, log=None):
        self.config = config
        self.cases_dir = Path(cases_dir) if cases_dir else (WORK_DIR / "knowledge" / "cases")
        self.log = log or _setup_enrich_logging(config)
        self.checkpoint = checkpoint
        self.grounding = Grounding(config)

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def rewrite(self, cid: str, sources, case: dict = None) -> dict:
        """为单个案例生成故事（幂等 + 重试上限）。

        Args:
            cid: 案例 id。
            sources: EnrichSources（官方页 + 搜索，enrich 已抓取则直接复用）。
            case: 案例 dict（index + detail 合并）；None 时内部加载。

        Returns:
            {"status": "ok"|"skipped"|"failed", "reason": str, "attempts": int}
        """
        if self.checkpoint and self.checkpoint.is_done(cid, "story"):
            return {"status": "skipped", "reason": "story already done", "attempts": 0}

        if case is None:
            case = self._load_case(cid)
        if not case:
            return {"status": "failed", "reason": f"case {cid} not found", "attempts": 0}
        if not self._is_tier1(case):
            return {"status": "skipped", "reason": "not tier1 (high_value)", "attempts": 0}
        # 已有 story 块 → 跳过（幂等）
        detail = case.get("detail") or {}
        if detail.get("story") and detail["story"].get("paragraphs"):
            if self.checkpoint:
                self.checkpoint.mark_done(cid, "story")
            return {"status": "skipped", "reason": "story already exists in YAML", "attempts": 0}

        prompt = load_prompt("story_rewrite.md", self.config)
        # P4 修复：grounding 断言源与 LLM 输入保持一致（结构化字段 + 页面 + 搜索）。
        # 此前 grounding/ngram 只用 combined_text()（页面 + 搜索），LLM 却能看结构化字段
        # （如 founder_name="Nimrod (co-founder Tal)"）→ LLM 写了输入里有、断言源里没有的
        # 专名/数字 → 误杀并白烧重试。改为直接把 LLM 输入 ctx 作为断言/查重源：
        # 结构化字段是项目自有数据，故事基于它们写不算侵权；且能防 LLM 复制 tagline/insight。
        ctx = self._assemble_input(case, sources)
        source_text = ctx

        max_attempts = int(getattr(self.config, "enrich_retry_max", 2)) + 1
        last_fail = "unknown"
        attempts = 0
        for attempt in range(max_attempts):
            attempts = attempt + 1
            result = self._call_story_llm(prompt, ctx)
            paragraphs = result.get("story") if isinstance(result, dict) else None
            if not self._valid_paragraphs(paragraphs):
                last_fail = "invalid_story_json"
                continue

            story_text = "\n".join(paragraphs)
            ok_ngram, dup, ratio = self.ngram_dedup(story_text, source_text)
            if not ok_ngram:
                last_fail = "story_ngram_fail"
                self.log.warning("  ⚠️ %s: 8-gram 查重未通过 (dup=%d ratio=%.3f)", cid, dup, ratio)
                continue

            missing = self.grounding_assert(story_text, source_text)
            if missing:
                last_fail = "story_grounding_fail"
                self.log.warning("  ⚠️ %s: grounding 断言未通过: %s", cid, missing[:5])
                continue

            # 双门通过 → 写库 + 标 done
            meta = {
                "ai_generated": True,
                "verified": False,
                "grounded": True,
                "ngram_pass": True,
                "facts": sorted(set(self._extract_facts(story_text)))[:12],
                "created_at": now_iso(),
            }
            ok_save = self._save_story(cid, paragraphs, meta)
            if ok_save and self.checkpoint:
                self.checkpoint.mark_done(cid, "story")
            return {"status": "ok" if ok_save else "failed",
                    "reason": "" if ok_save else "save failed", "attempts": attempts}

        # 重试耗尽：记录失败状态（不无限烧钱）
        if self.checkpoint:
            self.checkpoint.mark_story(cid, last_fail)
        return {"status": "failed", "reason": f"max retries exceeded ({last_fail})",
                "attempts": attempts}

    # ------------------------------------------------------------------
    # 输入组装 / LLM 调用
    # ------------------------------------------------------------------
    def _load_case(self, cid: str) -> dict:
        """加载案例（index + detail 合并），用于 story 输入组装；不存在时返回 {}。"""
        detail = {}
        found_detail = False
        detail_path = self.cases_dir / f"{cid}.yaml"
        if detail_path.exists():
            try:
                d = yaml.safe_load(detail_path.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    detail = d
                    found_detail = True
            except yaml.YAMLError:
                detail = {}
        case: dict = {}
        index_path = self.cases_dir / "index.yaml"
        if index_path.exists():
            try:
                index = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
                for item in index.get("cases") or []:
                    if isinstance(item, dict) and item.get("id") == cid:
                        case = dict(item)
                        break
            except yaml.YAMLError:
                pass
        if not found_detail and not case:
            return {}
        case.setdefault("id", cid)
        case["detail"] = detail
        if detail:
            case.setdefault("name", detail.get("name", "") or cid)
        return case

    def _is_tier1(self, case: dict) -> bool:
        """Tier1 = tags 含 high_value 或 high_value: true。"""
        tags = case.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        if any(t in ("high_value", "high_value: true") for t in tags):
            return True
        detail = case.get("detail") or {}
        tags = detail.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        return any(t in ("high_value", "high_value: true") for t in tags)

    def _assemble_input(self, case: dict, sources) -> str:
        """优先级拼接：结构化字段 + 官方页 + 搜索结果，按 config.input_chars 截断。"""
        detail = case.get("detail") or {}
        business = detail.get("business") or {}
        methodology = detail.get("methodology") or {}
        founder = detail.get("founder") or {}
        acquisition = detail.get("acquisition") or {}
        build = detail.get("build") or {}
        # tags：index（case）优先，detail 兜底；兼容字符串形式
        tags = case.get("tags") or detail.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        fields = {
            "name": case.get("name", ""),
            "tagline": detail.get("tagline", ""),
            "description": detail.get("description", ""),
            "revenue_mrr": business.get("revenue_mrr", 0),
            "build_time": case.get("build_time", ""),
            "tools": build.get("tools", []),
            "tech_stack": build.get("tech_stack", ""),
            "acquisition_primary": acquisition.get("primary", []),
            "methodology_core_insight": methodology.get("core_insight", ""),
            "product_insight": methodology.get("product_insight", ""),
            "pain_points": methodology.get("pain_points", []),
            "founder_name": founder.get("name", "") or case.get("founder_name", ""),
            "founder_background": founder.get("background", ""),
            "paying_users": business.get("paying_users", 0),
            "platform": detail.get("platform", ""),
            "url": detail.get("url", ""),
            # P3 修复：补充分支字段，给 LLM 更多可依据信息（少编年份/数字）
            "business_timeline": business.get("timeline", ""),
            "business_category": business.get("category", "") or case.get("category", ""),
            "status": case.get("status", "") or detail.get("status", ""),
            "tags": tags,
        }
        parts = ["【Case 结构化字段】\n" + json.dumps(fields, ensure_ascii=False, indent=2)]
        if sources.has_page():
            parts.append("【Starter Story 官方页面】\n" + (sources.page_text or "")[:12000])
        if sources.has_search():
            parts.append("【搜索结果】\n" + (sources.search_text or "")[:12000])
        return "\n\n".join(parts)[: self.config.input_chars]

    def _call_story_llm(self, prompt: str, ctx: str) -> dict:
        """调用 LLM 生成故事 JSON（max_tokens 遵循 config.max_tokens 全局配置）。

        说明：llm.call_llm 的 JSON 解析对尾逗号 / ```json 代码块 / BOM / 截断不健壮，
        且 llm.py 为只读复用（约束），故此处直调 DeepSeek 获取原始文本后交给
        `_extract_story_json` 做健壮解析；请求参数与 call_llm 完全一致。
        """
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.config.deepseek_key}"},
                json={
                    "model": self.config.llm_model,
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": ctx[: self.config.input_chars]},
                    ],
                    "temperature": self.config.llm_temperature,
                    "max_tokens": self.config.max_tokens,
                },
                timeout=self.config.llm_timeout,
            )
            raw = r.json()["choices"][0]["message"]["content"]
            return self._extract_story_json(raw)
        except Exception as e:  # noqa: BLE001 - 网络/接口异常统一记 error，计入重试
            return {"error": str(e)}

    # ------------------------------------------------------------------
    # 健壮 JSON 提取（story）
    # ------------------------------------------------------------------
    def _strip_code_fence(self, text: str) -> str:
        """去除 BOM 与 ```json / ``` 代码块包裹，返回干净文本。"""
        t = (text or "").strip()
        if not t:
            return ""
        if t.startswith("\ufeff"):
            t = t[1:].strip()
        if "```" in t:
            parts = t.split("```")
            if len(parts) >= 3:
                inner = parts[1].strip()
                # 去掉开头的 json 语言标记（```json）
                if inner.lower().startswith("json"):
                    inner = inner[4:].lstrip("\n ").strip()
                t = inner
            elif len(parts) == 2:
                t = parts[1].strip()
        return t

    def _strip_trailing_commas(self, text: str) -> str:
        """去除 JSON 中尾逗号（逗号后紧跟 } 或 ]）。"""
        return re.sub(r",\s*([}\]])", r"\1", text or "")

    def _extract_story_json(self, raw: str) -> dict:
        """从 LLM 原始输出中健壮提取 story JSON。

        容错：BOM / ```json 代码块 / 前后杂散文本 / 尾逗号 / 截断 / story 被当字符串返回。
        仍失败返回 {"error": "..."}（计入重试，重试 ≤2 保持）。
        """
        cleaned = self._strip_code_fence(raw)
        # ① 直接解析（原样 / 去尾逗号）
        for candidate in (cleaned, self._strip_trailing_commas(cleaned)):
            try:
                obj = json.loads(candidate)
                if isinstance(obj, dict) and isinstance(obj.get("story"), list):
                    return obj
            except Exception:  # noqa: BLE001 - 逐级降级
                pass
        # ② 正则提取 "story": [ ... ] 片段（容忍前后杂散文本）
        m = re.search(r'"story"\s*:\s*\[(.*)\]', cleaned, re.DOTALL)
        if m:
            frag = '{"story": [' + m.group(1) + ']}'
            try:
                obj = json.loads(self._strip_trailing_commas(frag))
                if isinstance(obj.get("story"), list):
                    return obj
            except Exception:  # noqa: BLE001
                pass
        # ③ 取第一个 { 到最后一个 } 的完整对象（容忍截断/杂散文本）
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            frag = cleaned[start:end + 1]
            try:
                obj = json.loads(self._strip_trailing_commas(frag))
                if isinstance(obj, dict) and isinstance(obj.get("story"), list):
                    return obj
            except Exception:  # noqa: BLE001
                pass
        # ④ 兜底：LLM 把 story 当字符串返回 → 按空行拆分段落
        m = re.search(r'"story"\s*:\s*"((?:[^"\\]|\\.)*)"', cleaned, re.DOTALL)
        if m:
            paras = [p.strip() for p in m.group(1).split("\n") if p.strip()]
            if paras:
                return {"story": paras}
        return {"error": f"story json parse failed: {raw[:200]}"}

    def _valid_paragraphs(self, paragraphs) -> bool:
        """校验 LLM 输出：JSON story 数组 2-4 段，每段为英文段落且词数达标。"""
        if not isinstance(paragraphs, list):
            return False
        if not (2 <= len(paragraphs) <= 4):
            return False
        for p in paragraphs:
            if not isinstance(p, str):
                return False
            words = len(p.split())
            if words < 30:  # 设计 §4.3：每段 60-120 词，宽松下限 30 防空段
                return False
        return True

    # ------------------------------------------------------------------
    # 8-gram 查重（§4.5）
    # ------------------------------------------------------------------
    def _ngrams(self, text: str, n: int = 8) -> set:
        """提取 n-gram（小写 token 序列）。"""
        tokens = re.findall(r"[a-z0-9']+", (text or "").lower())
        return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}

    def ngram_dedup(self, story_text: str, source_text: str, n: int = 8) -> tuple:
        """8-gram 查重：返回 (通过, 重合 8-gram 数, 重合率)。

        允许「事实性 n-gram」（含 $ / K / M / /mo 数字模式）视为事实表达不判为复制；
        其余重合 <10 个且重合率 <5% → 通过。

        P5 校准（真实数据）：source 现含结构化字段（founder.name/tagline/core_insight
        等事实文本），grounded 故事必须复述这些事实（如 "22-year-old business student
        at the University of Oregon" / "tracking peptide protocols, vials, doses, and
        side effects"）→ 会产生 5-8 个重合 8-gram、重合率仅 1.4-2.5%。旧阈值
        dup<2 把这类合法事实复述误判为复制（replit 实测 3 次全拒）。真复制
        （整段照抄）重合率 22-44%、dup 19+，仍被 ratio≥5% / dup≥10 拦截。
        """
        story_ng = self._ngrams(story_text, n)
        src_ng = self._ngrams(source_text, n)
        dup = story_ng & src_ng
        # 事实性 n-gram（含 $ / K/M / /mo 数字模式）视为事实表达不判为复制；
        # token 已小写归一，因此 K/M 需同时匹配大小写（30k / 30K）
        factual = {g for g in dup if any(re.search(r"\$|\d+[KkMm]|/mo", tok) for tok in g)}
        dup_non_factual = dup - factual
        ratio = len(dup_non_factual) / len(story_ng) if story_ng else 0
        ok = len(dup_non_factual) < 10 and ratio < 0.05
        return ok, len(dup_non_factual), ratio

    # ------------------------------------------------------------------
    # Grounding 断言（§4.6）
    # ------------------------------------------------------------------
    def _extract_facts(self, text: str) -> set:
        """提取故事中的可断言事实：
        - 数字：$30K / 30,000 / 4 months / 2026 / 45%（规范化后）
        - 大写人名/专名：[A-Z][a-z]{2,}（过滤句首普通词与停用词）

        P3 修复（句首大写普通词误杀）：`\b[A-Z][a-z]{2,}\b` 会把句首普通词
        （Rather / Keeping / Subscribers / Zoopla 等）当专名提取 → 源文本没有
        → grounding 断言误杀合法故事。治本规则：句首大写词仅当**后接另一个
        大写词**（如 "Bhanu Chopra" / "Sahil Lavingia" 全名）才视作人名断言；
        后接小写词（"Rather than" / "Keeping costs"）则跳过。_STOPWORDS 保留
        作辅助过滤（列不完所有词，不依赖它）。
        """
        facts = set()
        text = text or ""
        # P5 修复：数字正则支持小写 k/m/b 与 thousand/million/billion 单词后缀
        # （LLM 把 25000000 改写成 "$25 million" 时，原 `[KMB]?` 只匹配 "$25" →
        # 事实 "25" 与源 "25000000" 对不上 → 误杀）。词单位放在单字符前，避免
        # "25 million" 只吃掉 " m" 残留 "illion"。
        # P5b 修复：单字符后缀加词边界 `[KMBkmb](?![A-Za-z])` —— 否则 "18 months"
        # 会被切成 "18 m" → 误判 18 million（18000000），污染 facts 元数据并造成
        # 反编造洞（源 "18 months" 与故事编造 "$18M" 同归一化 → 放行）。
        for m in re.finditer(
            r"\$?\s*[\d,]+(?:\.\d+)?(?:\s*(?:thousand|million|billion))?(?:\s*[KMBkmb](?![A-Za-z]))?(?:\s*(?:/mo|%|months?|days?|weeks?|years?))?",
            text
        ):
            g = m.group(0).strip()
            if not g:
                continue
            n = self.grounding._norm_number(g)
            if n:
                facts.add(n)
        for m in re.finditer(r"\b[A-Z][a-z]{2,}\b", text):
            w = m.group(0).lower()
            # 过滤停用词/句首话语标记词；真名（如 Bhanu/Chopra）不在表内 → 仍按人名断言
            if w in _STOPWORDS:
                continue
            if self._is_sentence_initial(text, m.start()):
                # 句首词：仅当后接大写词（全名 "Sahil Lavingia"）才视作人名，
                # 否则（"Rather than"）是普通词 → 跳过，避免误杀合法故事。
                if not self._next_word_capitalized(text, m.end()):
                    continue
            facts.add(w)
        return facts

    @staticmethod
    def _is_sentence_initial(text: str, start: int) -> bool:
        """判断 start 位置是否为句首词首字母。

        规则：该位置之前（去尾部空白/引号/括号后）为空 → 文本开头；
        或最后一个字符是 . ! ? → 句首。否则视为句中。
        """
        prefix = (text or "")[:start].rstrip(" \t\r\n\"'([{")
        return not prefix or prefix[-1] in ".!?"

    @staticmethod
    def _next_word_capitalized(text: str, pos: int) -> bool:
        """判断 pos 之后的下一个英文单词是否以大写字母开头（用于句首全名识别）。"""
        m = re.search(r"[A-Za-z][A-Za-z']*", (text or "")[pos:])
        return bool(m and m.group(0)[0].isupper())

    def grounding_assert(self, story_text: str, source_text: str) -> list:
        """返回未在源文本中找到的事实；空列表 = 通过。

        源文本先小写 + 数字规范化（'$30K' / '9,000' → '30000' / '9000'），
        与故事中的规范化数字比对，避免 $30K vs 30,000 误判。

        数字一律用词边界正则 `(?<![0-9])N(?![0-9])` 整词匹配（P1 修复）：
        源 "3M"→"3000000" 与故事编造 "300K"→"300000" 是前缀子串关系，
        若用裸子串会误判命中放行；词边界可拦截这类 10 倍缩水编造。
        """
        src_norm = self.grounding._norm_source_text(source_text)
        missing = []
        for f in self._extract_facts(story_text):
            if not f:
                continue
            if f.isdigit():
                if not re.search(rf"(?<![0-9]){f}(?![0-9])", src_norm):
                    missing.append(f)
            else:
                if f not in src_norm:
                    missing.append(f)
        return missing

    # ------------------------------------------------------------------
    # 写库
    # ------------------------------------------------------------------
    def _save_story(self, cid: str, paragraphs: list, meta: dict) -> bool:
        """原子写入 story 块（§4.4 输出结构；向后兼容纯增量）。"""
        path = self.cases_dir / f"{cid}.yaml"
        if not path.exists():
            return False
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            return False
        if not isinstance(data, dict):
            data = {}
        data["story"] = {"paragraphs": list(paragraphs), **meta}
        text = yaml.safe_dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        _atomic_write_text(path, text)
        return True
