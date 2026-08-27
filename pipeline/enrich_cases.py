"""Phase 2 字段补全流水线 — EnrichRunner + CLI

用法：
  python pipeline/enrich_cases.py --case snag                      # 单案例字段补全(+Tier1故事)
  python pipeline/enrich_cases.py --scan-fields --limit 30 --tier all
  python pipeline/enrich_cases.py --scan-stories --limit 30 --tier high_value

设计要点（docs/system_design.md §2/§3）：
- 幂等：checkpoint 记录 done/unresolvable；重跑只处理未完成项，不重复烧 LLM。
- Grounding 优先，宁缺毋滥：逐字段 grounding 判定后才写入 YAML；无依据留空 + 标 unresolvable。
- 官方页权威 > 搜索兜底 > 候选池入口；关键事实（url 域名 / paying_users 数字）≥2 来源才 verified。
- 原子写：tmp + os.replace；先写库后标 done（崩溃重跑因字段已存在而跳过）。
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml

WORK_DIR = Path(__file__).parent.parent
CASES_DIR = WORK_DIR / "knowledge" / "cases"
DATA_DIR = WORK_DIR / "data"

sys.path.insert(0, str(WORK_DIR))
from pipeline.config import Config
from pipeline.llm import call_llm, load_prompt
from pipeline.search import anysearch
from pipeline.batch_fetch_starter import fetch_business_page
from pipeline.enrich_common import (
    Grounding,
    EnrichCheckpoint,
    _atomic_write_text,
    _setup_enrich_logging,
    now_iso,
    infer_category,
)

# 7 个缺口字段（§3.1 字段总表；2026-08-28 加 tagline —
# 案例错位事故: tegus/nylas 等 tagline 张冠李戴, grounding 兜底防复发）
ALL_FIELDS = [
    "tagline",
    "description",
    "url",
    "platform",
    "founder.background",
    "build.tech_stack",
    "business.paying_users",
]


def _get_key() -> str:
    """从旧 pipeline.py 读取 DEEPSEEK_KEY（与现有脚本一致）。"""
    old = WORK_DIR / "pipeline.py"
    if old.exists():
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', old.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return ""


def _load_existing_ids(cases_dir: Path = CASES_DIR) -> set:
    """加载知识库中已有的项目ID列表（复用 batch 的索引解析方式）。"""
    ids = set()
    index_path = cases_dir / "index.yaml"
    if not index_path.exists():
        return ids
    text = index_path.read_text(encoding="utf-8")
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("- id:"):
            ids.add(line.split(":", 1)[1].strip().strip('"'))
    return ids


class EnrichSources:
    """单案例的来源集合：官方页 + 搜索结果 + 候选池入口。

    同一案例内 page/search 复用（enrich 抓取后直接传给 StoryWriter，避免二次抓取）。
    """

    def __init__(self, page: dict = None, page_text: str = "",
                 search_text: str = "", candidate: dict = None):
        self.page = page or {}
        self.page_text = page_text or str(self.page.get("page_text") or "")
        self.search_text = search_text or ""
        self.candidate = candidate or {}

    def has_page(self) -> bool:
        """是否成功抓取到官方页。"""
        return bool(self.page) and bool(self.page_text)

    def has_search(self) -> bool:
        """是否有可用的搜索结果（阈值 50 字符过滤噪声）。"""
        return bool(self.search_text and len(self.search_text.strip()) >= 50)

    def combined_text(self) -> str:
        """页面 + 搜索拼接的 grounding 参考语料。"""
        parts = []
        if self.page_text:
            parts.append(self.page_text)
        if self.search_text:
            parts.append(self.search_text)
        return "\n\n".join(parts)


class EnrichRunner:
    """字段补全流水线编排器（L5 增强层）。

    run_case: 单案例全链路（幂等检查 → 抓官方页 → 搜索 → LLM 提取 → grounding → 原子写 → checkpoint）。
    run_scan_fields / run_scan_stories: 存量回填批量入口（预算 limit 封顶 + checkpoint 幂等）。
    """

    def __init__(self, config: Config, cases_dir=None, data_dir=None, log=None):
        self.config = config
        self.cases_dir = Path(cases_dir) if cases_dir else CASES_DIR
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.log = log or _setup_enrich_logging(config)
        self.checkpoint = EnrichCheckpoint(config)
        self.grounding = Grounding(config)

    # ------------------------------------------------------------------
    # 单案例全链路
    # ------------------------------------------------------------------
    def run_case(self, cid: str, include_story: bool = True) -> dict:
        """处理单个案例：字段补全 +（Tier1 时）故事重写。

        Returns:
            {"status": "ok"|"skipped"|"failed", "reason": str,
             "fields": {"updated": [...], "unresolvable": [...]}, "story": dict|None}
        """
        try:
            case = self._load_case(cid)
            if not case:
                return {"status": "failed", "reason": f"case {cid} not found"}

            fields_done = self.checkpoint.is_done(cid, "fields")
            story_done = self.checkpoint.is_done(cid, "story")
            if fields_done and (not include_story or story_done):
                return {"status": "skipped", "reason": "checkpoint done (fields/story)"}

            name = str(case.get("name") or cid)
            slug = self._starter_slug(case) or cid

            # 字段补全
            fields_result = {"updated": [], "unresolvable": []}
            sources = None
            if not fields_done:
                sources = self._gather_sources(case, name, slug)
                extracted = self._extract_fields(sources, case)
                updates, unresolvable = self._apply_grounding(extracted, sources, case)
                if updates or unresolvable:
                    self._write_updates(cid, updates, unresolvable)
                # 先写库后标 done（崩溃重跑因字段已存在而跳过）
                self.checkpoint.mark_done(cid, "fields", statuses={
                    f: u.get("status", "ai_generated") for f, u in updates.items()
                })
                for f in unresolvable:
                    self.checkpoint.mark_unresolvable(cid, f)
                fields_result = {"updated": sorted(updates.keys()), "unresolvable": unresolvable}
                # P3 修复：字段写库后重载最新 case，确保 StoryWriter 输入能看到
                # 刚补全的 description/url/paying_users/founder.background（而非运行前快照）
                case = self._load_case(cid) or case

            # Part B：category 增量补全（纯规则、幂等；不占用 checkpoint fields scope）
            self._ensure_category(cid)

            # 故事重写（Tier1 且 story 缺失）
            story_result = None
            if include_story and not story_done:
                if sources is None:
                    sources = self._gather_sources(case, name, slug)
                from pipeline.story_writer import StoryWriter
                writer = StoryWriter(self.config, checkpoint=self.checkpoint,
                                     cases_dir=self.cases_dir, log=self.log)
                story_result = writer.rewrite(cid, sources, case)

            return {"status": "ok", "reason": "", "fields": fields_result, "story": story_result}
        except Exception as e:  # noqa: BLE001 - 单案例兜底，不中断批量
            self.log.error("run_case %s 异常: %s", cid, e, exc_info=True)
            return {"status": "failed", "reason": str(e), "fields": {}, "story": None}

    # ------------------------------------------------------------------
    # 批量回填
    # ------------------------------------------------------------------
    def run_scan_fields(self, limit: int, tier: str = "all") -> dict:
        """存量字段补全回填：按 revenue 降序取未完成案例，逐条 run_case(include_story=False)。

        Args:
            limit: 本批处理条数上限（默认 config.daily_enrich_limit）。
            tier: "all" 全部案例 / "high_value" 仅 Tier1。
        """
        cases = self._index_cases()
        if tier == "high_value":
            cases = [c for c in cases if self._is_tier1(c)]
        cases.sort(key=lambda c: -(c.get("revenue_mrr") or 0))

        processed, ok_count, skipped, failed = 0, 0, 0, 0
        results = []
        for case in cases:
            if processed >= limit:
                break
            cid = case.get("id")
            if not cid:
                continue
            if self.checkpoint.is_done(cid, "fields"):
                skipped += 1
                continue
            self.log.info("[scan-fields] %s (%s)", cid, case.get("name", ""))
            r = self.run_case(cid, include_story=False)
            processed += 1
            # 2026-08-13: 请求间隔防 Starter Story 限流 (连续抓官方页会 TLS 超时/空结果)
            time.sleep(3)
            if r["status"] == "ok":
                ok_count += 1
            elif r["status"] == "skipped":
                skipped += 1
            else:
                failed += 1
            results.append({"id": cid, **r})

        self._spotcheck_report(results, "fields")
        return {"mode": "fields", "limit": limit, "tier": tier,
                "processed": processed, "ok": ok_count, "skipped": skipped,
                "failed": failed, "results": results}

    def run_scan_stories(self, limit: int, tier: str = "high_value") -> dict:
        """Tier1 故事回填：按 revenue 降序取未写 story 的高价值案例，逐条重写。

        Args:
            limit: 本批处理条数上限（默认 config.daily_enrich_limit）。
            tier: "high_value" 仅 Tier1（故事范围固定为 Tier1）。
        """
        cases = self._index_cases()
        if tier == "high_value":
            cases = [c for c in cases if self._is_tier1(c)]
        cases.sort(key=lambda c: -(c.get("revenue_mrr") or 0))

        processed, ok_count, skipped, failed = 0, 0, 0, 0
        results = []
        for case in cases:
            if processed >= limit:
                break
            cid = case.get("id")
            if not cid:
                continue
            if self.checkpoint.is_done(cid, "story"):
                skipped += 1
                continue
            self.log.info("[scan-stories] %s (%s)", cid, case.get("name", ""))
            r = self.run_case(cid, include_story=True)
            processed += 1
            if r["status"] == "ok":
                ok_count += 1
            elif r["status"] == "skipped":
                skipped += 1
            else:
                failed += 1
            results.append({"id": cid, **r})

        self._spotcheck_report(results, "stories")
        return {"mode": "stories", "limit": limit, "tier": tier,
                "processed": processed, "ok": ok_count, "skipped": skipped,
                "failed": failed, "results": results}

    # ------------------------------------------------------------------
    # 数据读取
    # ------------------------------------------------------------------
    def _index_cases(self) -> list:
        """读取 index.yaml 返回案例列表（含 id/name/revenue_mrr/tags）。"""
        index_path = self.cases_dir / "index.yaml"
        if not index_path.exists():
            return []
        try:
            index = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
            return [dict(c) for c in (index.get("cases") or []) if isinstance(c, dict)]
        except yaml.YAMLError:
            return []

    def _load_case(self, cid: str) -> dict:
        """加载单个案例：index 条目 + 详情 YAML 合并。不存在时返回 {}（不产生 stub）。"""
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
            case.setdefault("tagline", detail.get("tagline", ""))
            case.setdefault("description", detail.get("description", ""))
        return case

    def _starter_slug(self, case: dict) -> str:
        """从 sources 里的 Starter Story 链接提取 business slug；否则回退 id。"""
        sources = case.get("sources") or (case.get("detail") or {}).get("sources") or []
        for src in sources:
            if isinstance(src, dict):
                url = str(src.get("url") or "")
                m = re.search(r"starterstory\.com/businesses/([^/?#]+)", url)
                if m:
                    return m.group(1)
        return str(case.get("slug") or "")

    def _current_values(self, case: dict) -> dict:
        """当前 YAML 中 6 个字段的非空值（paying_users=0 视为未采集）。"""
        detail = case.get("detail") or {}
        founder = detail.get("founder") or {}
        build = detail.get("build") or {}
        business = detail.get("business") or {}
        pu = business.get("paying_users")
        return {
            "description": str(detail.get("description") or "").strip(),
            "url": str(detail.get("url") or "").strip(),
            "platform": str(detail.get("platform") or "").strip(),
            "founder.background": str(founder.get("background") or "").strip(),
            "build.tech_stack": str(build.get("tech_stack") or "").strip(),
            "business.paying_users": "" if pu in (None, "", 0) else str(pu).strip(),
        }

    # ------------------------------------------------------------------
    # 来源收集
    # ------------------------------------------------------------------
    def _gather_sources(self, case: dict, name: str, slug: str) -> EnrichSources:
        """抓官方页 + 搜索兜底 + 候选池入口（失败降级，不阻塞）。"""
        page = None
        try:
            page = fetch_business_page(slug, name, timeout=self.config.page_fetch_timeout)
        except Exception as e:  # noqa: BLE001
            self.log.warning("  ⚠️ %s: 官方页抓取异常: %s", name, e)
        page_text = (page or {}).get("page_text", "") or ""

        sr = ""
        try:
            sr = anysearch(f'site:starterstory.com "{name}" founder OR revenue OR built',
                           self.config, reddit_only=False) or ""
            if len(sr) < 500:
                sr2 = anysearch(f'"{name}" "starter story" founder revenue built',
                                self.config, reddit_only=False) or ""
                sr = (sr + "\n" + sr2).strip()
        except Exception as e:  # noqa: BLE001
            self.log.warning("  ⚠️ %s: 搜索异常: %s", name, e)

        candidate = self._load_candidate(slug)
        return EnrichSources(page=page, page_text=page_text, search_text=sr, candidate=candidate)

    def _load_candidate(self, slug: str) -> dict:
        """从候选池 data/starter_story_businesses.json 找对应条目（仅入口，非内容源）。"""
        path = self.data_dir / "starter_story_businesses.json"
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for d in raw:
                if isinstance(d, dict) and d.get("slug") == slug:
                    return d
        except Exception:  # noqa: BLE001
            return {}
        return {}

    # ------------------------------------------------------------------
    # LLM 提取 + grounding
    # ------------------------------------------------------------------
    def _build_fields_ctx(self, sources: EnrichSources, case: dict) -> str:
        """组装字段提取 LLM 上下文（页面最前，搜索兜底，候选池入口补充）。"""
        parts = []
        name = case.get("name") or ""
        if name:
            parts.append(f"【案例】{name}")
        if sources.page_text:
            parts.append(f"【Starter Story 官方页面】\n{sources.page_text}")
        if sources.search_text:
            parts.append(f"【搜索结果】\n{sources.search_text}")
        cand = sources.candidate
        if cand and cand.get("revenue"):
            parts.append(f"【候选池信息】revenue: {cand.get('revenue')}")
        return "\n\n".join(parts)[: self.config.input_chars]

    def _extract_fields(self, sources: EnrichSources, case: dict) -> dict:
        """提取 6 个字段：官方页权威值直接取；其余交给 LLM（prompts/enrich_fields.md）。

        Returns:
            {field: {"value": str, "from": "page"|"llm", "approximate": bool, "name_value": str}}
        """
        extracted: dict = {}
        current = self._current_values(case)
        missing = [f for f in ALL_FIELDS if not current.get(f)]
        if not missing:
            return extracted

        page = sources.page or {}
        # description: 页面 desc 权威
        page_desc = str(page.get("desc") or "").strip()
        if page_desc and not current.get("description"):
            extracted["description"] = {"value": page_desc[:200], "from": "page"}

        # 其余字段（及无页面 desc 时的 description）交给 LLM
        ctx = self._build_fields_ctx(sources, case)
        if len(ctx.strip()) < 50:
            return extracted  # 无任何依据语料，不烧 LLM

        prompt = load_prompt("enrich_fields.md", self.config)
        result = call_llm(prompt, ctx, self.config)
        llm = result if isinstance(result, dict) and not result.get("error") else {}
        if not llm:
            return extracted

        if "description" not in extracted and not current.get("description"):
            d = str(llm.get("description") or "").strip()
            if d:
                extracted["description"] = {"value": d[:200], "from": "llm"}
        if not current.get("url"):
            u = str(llm.get("url") or "").strip()
            if u:
                extracted["url"] = {"value": u[:300], "from": "llm"}
        if not current.get("platform"):
            p = str(llm.get("platform") or "").strip().lower()
            if p in Grounding.PLATFORMS:
                extracted["platform"] = {"value": p, "from": "llm"}
        if not current.get("founder.background"):
            fb = str(llm.get("founder_background") or "").strip()
            if fb:
                extracted["founder.background"] = {"value": fb[:200], "from": "llm"}
        if not current.get("build.tech_stack"):
            ts = str(llm.get("tech_stack") or "").strip()
            if ts:
                extracted["build.tech_stack"] = {"value": ts[:200], "from": "llm"}
        if not current.get("business.paying_users"):
            pu = str(llm.get("paying_users") or "").strip()
            if pu:
                extracted["business.paying_users"] = {
                    "value": pu[:60], "from": "llm",
                    "approximate": bool(llm.get("paying_users_approximate")),
                }

        # tech_stack: 页面 tools_note 权威（LLM 缺失时兜底）
        tools_note = str(page.get("tools_note") or "").strip()
        if tools_note and "build.tech_stack" not in extracted and not current.get("build.tech_stack"):
            cleaned = re.sub(r"(?i)^(built with|tools they use)\s*[:,-]\s*", "", tools_note)
            extracted["build.tech_stack"] = {"value": cleaned[:200], "from": "page"}

        # founder.name: 页面 founder_names 权威（确定性覆盖）
        founder_names = [str(f).strip() for f in (page.get("founder_names") or []) if str(f).strip()]
        if founder_names and "founder.background" in extracted:
            extracted["founder.background"]["name_value"] = ", ".join(founder_names)
        return extracted

    def _apply_grounding(self, extracted: dict, sources: EnrichSources, case: dict) -> tuple:
        """逐字段 grounding 判定，返回 (updates, unresolvable)。

        updates: {field: {"value", "status", "sources", "approximate", "display", "name_value"}}
        unresolvable: [field, ...] 本轮明确查无、不再重试的字段。
        """
        updates: dict = {}
        current = self._current_values(case)
        page = sources.page or {}

        for field, info in extracted.items():
            if current.get(field):
                continue  # 已有非空值 → 不覆盖
            value = (info.get("value") or "").strip()
            if not value:
                continue
            from_ = info.get("from", "llm")

            if field == "description":
                if from_ == "page":
                    updates[field] = {"value": value, "status": "verified", "sources": ["page"]}
                else:
                    ok, _ = self.grounding.check(field, value, sources)
                    if ok:
                        updates[field] = {
                            "value": value, "status": "ai_generated",
                            "sources": self.grounding.evidence_sources(value, sources),
                        }

            elif field == "url":
                domain = self._domain_of(value)
                if not domain or "starterstory" in domain:
                    continue  # 无域名 / 自身站点 → 不写
                ev = self.grounding.evidence_sources(domain, sources)
                if len(ev) >= 2:
                    updates[field] = {"value": value, "status": "verified", "sources": ev}
                elif len(ev) == 1:
                    updates[field] = {"value": value, "status": "ai_generated", "sources": ev}

            elif field == "platform":
                if from_ == "page":
                    updates[field] = {"value": value, "status": "verified", "sources": ["page"]}
                else:
                    ev = self.grounding.evidence_sources(value, sources)
                    if ev:
                        status = "verified" if len(ev) >= 2 else "ai_generated"
                        updates[field] = {"value": value, "status": status, "sources": ev}

            elif field == "founder.background":
                # 页面 founder_names 权威 → 写入 founder.name（verified）+ background（ai_generated）
                founder_names = [str(f).strip() for f in (page.get("founder_names") or []) if str(f).strip()]
                if founder_names and info.get("name_value"):
                    updates[field] = {
                        "value": value, "status": "ai_generated",
                        "sources": ["page", "llm"], "name_value": info["name_value"],
                    }
                else:
                    ok, _ = self.grounding.check(field, value, sources)
                    if ok:
                        ev = self.grounding.evidence_sources(value, sources)
                        status = "verified" if len(ev) >= 2 else "ai_generated"
                        updates[field] = {"value": value, "status": status, "sources": ev}

            elif field == "build.tech_stack":
                if from_ == "page":
                    updates[field] = {"value": value, "status": "verified", "sources": ["page"]}
                else:
                    ev = self.grounding.evidence_sources(value, sources)
                    if ev:
                        status = "verified" if len(ev) >= 2 else "ai_generated"
                        updates[field] = {"value": value, "status": status, "sources": ev}

            elif field == "business.paying_users":
                num = self.grounding._norm_number(value)
                if not num:
                    continue
                approx = bool(info.get("approximate"))
                ev = self.grounding.evidence_sources(value, sources, number=True)
                if ev:
                    status = "verified" if len(ev) >= 2 else "ai_generated"
                    # 近似值存 "~N" 字符串；精确值存 int（与现有 YAML 语义一致）
                    stored = f"~{num}" if approx else int(num)
                    updates[field] = {
                        "value": stored,
                        "display": ("~" if approx else "") + f"{int(num):,}",
                        "status": status, "sources": ev, "approximate": approx,
                    }

        # 明确查无的字段（未更新且当前为空）→ unresolvable，checkpoint 不再重试
        unresolvable = []
        for field in ALL_FIELDS:
            if field in updates or current.get(field):
                continue
            unresolvable.append(field)
        return updates, unresolvable

    def _domain_of(self, url: str) -> str:
        """提取 URL 域名（去协议 / www / 路径 / 查询），无效返回空串。"""
        m = re.search(r"https?://([^/\s?#]+)", (url or "").strip())
        if not m:
            return ""
        dom = m.group(1).lower()
        return dom[4:] if dom.startswith("www.") else dom

    # ------------------------------------------------------------------
    # 写库
    # ------------------------------------------------------------------
    def _write_updates(self, cid: str, updates: dict, unresolvable: list) -> bool:
        """原子合并 YAML：写入字段值 + enrichment.fields 溯源块（§12 新增块向后兼容）。"""
        path = self.cases_dir / f"{cid}.yaml"
        if not path.exists():
            return False
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            return False
        if not isinstance(data, dict):
            data = {}

        ts = now_iso()
        for field, info in updates.items():
            value = info.get("value")
            if field == "description":
                data["description"] = value
            elif field == "url":
                data["url"] = value
            elif field == "platform":
                data["platform"] = value
            elif field == "founder.background":
                founder = data.setdefault("founder", {})
                if info.get("name_value"):
                    founder["name"] = info["name_value"]
                founder["background"] = value
            elif field == "build.tech_stack":
                data.setdefault("build", {})["tech_stack"] = value
            elif field == "business.paying_users":
                data.setdefault("business", {})["paying_users"] = value

        # enrichment 溯源块（纯增量，不改变 status 语义）
        enrich = data.setdefault("enrichment", {})
        if not isinstance(enrich, dict):
            enrich = {}
        enrich["last_run_at"] = ts
        fmap = enrich.setdefault("fields", {})
        if not isinstance(fmap, dict):
            fmap = {}
        for field, info in updates.items():
            prov = {
                "status": info.get("status", "ai_generated"),
                "sources": info.get("sources", []),
                "updated_at": ts,
            }
            if info.get("approximate"):
                prov["approximate"] = True
            if info.get("display"):
                prov["value"] = info["display"]
            fmap[field] = prov
        for field in unresolvable:
            fmap[field] = {"status": "unresolvable", "sources": [], "updated_at": ts}
        enrich["fields"] = fmap
        data["enrichment"] = enrich

        text = yaml.safe_dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        _atomic_write_text(path, text)
        return True

    # ------------------------------------------------------------------
    # category 增量补全（Part B）
    # ------------------------------------------------------------------
    def _ensure_category(self, cid: str) -> str:
        """推断并写回 category（index.yaml + 详情 YAML；已有非空保留）。

        纯规则、幂等、不依赖 LLM：仅当 index 条目 category 为空时推断，
        推断成功则同步写 index.yaml 与详情 yaml，保证 knowledge 按
        product_type 过滤时可命中 category。

        Returns:
            当前（推断后）的 category；无法推断返回 ""。
        """
        index_path = self.cases_dir / "index.yaml"
        if not index_path.exists():
            return ""
        try:
            index = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
            cases = index.get("cases") or []
            if not isinstance(cases, list):
                return ""
        except yaml.YAMLError:
            return ""

        entry = None
        for item in cases:
            if isinstance(item, dict) and item.get("id") == cid:
                entry = item
                break
        if entry is None:
            return ""
        current = str(entry.get("category") or "").strip()
        if current:
            return current

        detail_path = self.cases_dir / f"{cid}.yaml"
        detail = {}
        if detail_path.exists():
            try:
                d = yaml.safe_load(detail_path.read_text(encoding="utf-8"))
                detail = d if isinstance(d, dict) else {}
            except yaml.YAMLError:
                detail = {}

        new_cat, _source = infer_category(entry, detail)
        if not new_cat:
            return ""

        # ① index.yaml 条目写 category
        entry["category"] = new_cat
        _atomic_write_text(index_path, yaml.safe_dump(
            index, allow_unicode=True, default_flow_style=False, sort_keys=False))

        # ② 详情 YAML 同步写回（保持单一来源一致）
        if detail and str(detail.get("category") or "").strip() != new_cat:
            detail["category"] = new_cat
            _atomic_write_text(detail_path, yaml.safe_dump(
                detail, allow_unicode=True, default_flow_style=False, sort_keys=False))
        return new_cat

    # ------------------------------------------------------------------
    # Tier1 判定 / 抽检
    # ------------------------------------------------------------------
    def _is_tier1(self, case: dict) -> bool:
        """Tier1 = tags 含 high_value 或 high_value: true（设计 §4.1 用户决策①）。"""
        tags = case.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        return any(t in ("high_value", "high_value: true") for t in tags)

    def _spotcheck_report(self, results: list, kind: str) -> None:
        """按比例（≥10%）随机抽样，输出 data/enrich_spotcheck_<ts>.md 供人工复核。"""
        ratio = float(getattr(self.config, "enrich_spotcheck_ratio", 0.1) or 0)
        if ratio <= 0 or not results:
            return
        step = max(1, int(1 / ratio))
        sampled = results[::step]
        ts = time.strftime("%Y%m%d-%H%M%S")
        lines = [f"# Enrich Spot-check {kind} {ts}", ""]
        for r in sampled:
            lines.append(f"## {r.get('id')}")
            lines.append(f"- status: {r.get('status')} {r.get('reason', '')}".rstrip())
            fields = r.get("fields") or {}
            if isinstance(fields, dict) and fields.get("updated"):
                lines.append(f"- updated fields: {', '.join(fields['updated'])}")
            if isinstance(fields, dict) and fields.get("unresolvable"):
                lines.append(f"- unresolvable: {', '.join(fields['unresolvable'])}")
            story = r.get("story") or {}
            if story:
                lines.append(f"- story: {story.get('status')} {story.get('reason', '')}".rstrip())
            lines.append("")
        out_path = self.data_dir / f"enrich_spotcheck_{ts}.md"
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(out_path, "\n".join(lines))
        except OSError as e:  # noqa: BLE001
            self.log.warning("  ⚠️ 抽检报告写入失败: %s", e)


# ---------------------------------------------------------------------------
# 模块级入口（供 batch 回调复用）
# ---------------------------------------------------------------------------
def enrich_case(cid: str, include_story: bool = True) -> dict:
    """单案例 enrich 入口（batch 导入 _write_case 成功后回调；异常不外抛）。

    Args:
        cid: 案例 id。
        include_story: 是否在字段补全后触发 Tier1 故事重写。
    """
    config = Config(deepseek_key=_get_key(), prompt_dir=WORK_DIR / "prompts")
    try:
        return EnrichRunner(config).run_case(cid, include_story=include_story)
    except Exception as e:  # noqa: BLE001 - 回调兜底，不影响 batch 主流程
        return {"status": "failed", "reason": f"enrich_case 异常: {e}", "fields": {}, "story": None}


def main():
    parser = argparse.ArgumentParser(
        description="Phase 2 字段补全 + 故事重写流水线"
    )
    parser.add_argument("--case", type=str, help="单案例 enrich（可含 Tier1 故事）")
    parser.add_argument("--scan-fields", action="store_true", help="存量字段补全回填")
    parser.add_argument("--scan-stories", action="store_true", help="存量故事重写回填（Tier1）")
    parser.add_argument("--limit", type=int, default=None, help="批量条数上限（默认 config.daily_enrich_limit=30）")
    parser.add_argument("--tier", type=str, default=None, choices=["all", "high_value"],
                        help="批量筛选层级（默认：scan-fields=all，scan-stories=high_value）")
    args = parser.parse_args()

    config = Config(deepseek_key=_get_key(), prompt_dir=WORK_DIR / "prompts")
    limit = args.limit if args.limit is not None else config.daily_enrich_limit
    # R2 修复：--scan-stories 默认 tier 联动 high_value（故事范围固定为 Tier1）
    tier = args.tier if args.tier is not None else ("high_value" if args.scan_stories else "all")
    runner = EnrichRunner(config)

    if args.case:
        result = runner.run_case(args.case, include_story=True)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.scan_fields:
        result = runner.run_scan_fields(limit, tier)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.scan_stories:
        result = runner.run_scan_stories(limit, tier)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
