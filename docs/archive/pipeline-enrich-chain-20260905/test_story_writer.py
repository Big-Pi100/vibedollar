"""T03 故事重写测试 — StoryWriter 8-gram 查重 / grounding 断言 / 重试上限。

直接运行：python tests/test_story_writer.py
也可被 pytest 收集（test_* 函数）。

全部在临时目录运行（monkeypatch call_llm），不触碰真实 LLM。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config
from pipeline.enrich_common import EnrichCheckpoint
from pipeline.enrich_cases import EnrichSources
import pipeline.story_writer as sw

_tmp_dirs: list = []

# 故事输入用参考语料（官方页 + 搜索）
SOURCE_TEXT = (
    "FakeProd is a productivity tool for indie makers. "
    "The founder Ada Lovelace started building it alone and grew revenue to $30K per month "
    "within a year. Growth came from TikTok UGC creators and paid ads. "
    "The product reached 9,000 paying users and used React with Supabase as its stack."
)

# 每段填充词，保证段落词数 ≥30
_FILLER = ("the product stayed focused on solving one clear problem for a specific group of "
           "customers every single day while keeping the team small and the costs low")


def _para(lead: str) -> str:
    return f"{lead} {_FILLER} {_FILLER}"


def _tmp() -> Path:
    d = Path(tempfile.mkdtemp(prefix="story_writer_"))
    _tmp_dirs.append(d)
    return d


def _config(tmp: Path) -> Config:
    return Config(
        deepseek_key="test-key",
        prompt_dir=ROOT / "prompts",
        enrich_log_path=str(tmp / "data" / "enrich.log"),
        enrich_checkpoint_path=str(tmp / "data" / "enrich_progress.json"),
    )


def _setup_case(tmp: Path, cid: str = "fakeprod") -> Path:
    """创建 Tier1 案例（index tags 含 high_value）+ 详情 YAML。"""
    cases_dir = tmp / "knowledge" / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    (tmp / "data").mkdir(parents=True, exist_ok=True)

    case_doc = {
        "id": cid, "name": "FakeProd", "status": "pending",
        "tagline": "Fake tool for testing", "description": "",
        "url": "", "platform": "",
        "founder": {"name": "Ada Lovelace", "background": "Mathematician"},
        "build": {"tools": ["React", "Supabase"], "tech_stack": "React + Supabase"},
        "business": {"revenue_mrr": 30000, "paying_users": 9000},
        "methodology": {"core_insight": "Execution speed beats idea originality.",
                        "product_insight": "Focus on one niche.",
                        "pain_points": ["Too many features"]},
        "acquisition": {"primary": ["TikTok UGC creators", "Paid ads"]},
        "sources": [{"type": "web", "platform": "Starter Story",
                     "url": f"https://starterstory.com/businesses/{cid}"}],
        "tags": [],
    }
    (cases_dir / f"{cid}.yaml").write_text(
        yaml.safe_dump(case_doc, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    index = {"cases": [{"id": cid, "name": "FakeProd", "revenue_mrr": 30000,
                        "category": "tool", "founder_name": "Ada Lovelace",
                        "tags": ["high_value"], "status": "pending"}]}
    (cases_dir / "index.yaml").write_text(
        yaml.safe_dump(index, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    return cases_dir


def _sources() -> EnrichSources:
    return EnrichSources(page={"desc": "FakeProd is a productivity tool for indie makers."},
                         page_text=SOURCE_TEXT, search_text="", candidate={})


def _writer(tmp: Path, cases_dir: Path, calls: dict):
    config = _config(tmp)
    checkpoint = EnrichCheckpoint(config)

    def _story_llm(self, prompt, ctx):
        """patch StoryWriter._call_story_llm（直调 API，不经过 llm.call_llm）。"""
        calls["llm"] = calls.get("llm", 0) + 1
        return calls.get("response")

    sw.StoryWriter._call_story_llm = _story_llm
    return sw.StoryWriter(config, checkpoint=checkpoint, cases_dir=str(cases_dir))


def _load_yaml(tmp: Path, cid: str) -> dict:
    return yaml.safe_load((tmp / "knowledge" / "cases" / f"{cid}.yaml").read_text(encoding="utf-8"))


# ── 8-gram 查重单测 ──
def test_ngram_dedup_copied_fails():
    w = sw.StoryWriter(_config(_tmp()))
    story = (
        "The founder started building the product alone in a small apartment during winter "
        "and later moved to a bigger office when revenue grew."
    )
    source = (
        "The founder started building the product alone in a small apartment during winter "
        "and kept costs low for the first year."
    )
    ok, dup, ratio = w.ngram_dedup(story, source)
    assert not ok
    assert dup >= 2
    assert ratio >= 0.05
    print(f"[PASS] 8-gram 复制原文 → 打回 (dup={dup}, ratio={ratio:.2f})")


def test_ngram_dedup_factual_allowed():
    w = sw.StoryWriter(_config(_tmp()))
    story = "He earned $30K/mo in his first year and later expanded the team across three countries"
    source = "He earned $30K/mo in his first year while keeping the product simple and focused"
    ok, dup, ratio = w.ngram_dedup(story, source)
    assert ok, "事实性 n-gram（$30K/mo）应豁免"
    print(f"[PASS] 事实性 n-gram 豁免 (dup_non_factual={dup}, ratio={ratio:.2f})")


def test_ngram_dedup_original_passes():
    w = sw.StoryWriter(_config(_tmp()))
    story = "The founder quietly launched a niche tool and let early users shape the roadmap"
    source = "FakeProd grew through creator partnerships and word of mouth over many months"
    ok, dup, ratio = w.ngram_dedup(story, source)
    assert ok
    print(f"[PASS] 完全原创 → 通过 (dup={dup}, ratio={ratio:.2f})")


# ── grounding 断言单测 ──
def test_grounding_assert_number_present():
    w = sw.StoryWriter(_config(_tmp()))
    story = "FakeProd crossed $30K in monthly revenue and passed 9,000 paying customers"
    missing = w.grounding_assert(story, SOURCE_TEXT)
    assert missing == [], f"数字应在源文本中找到: {missing}"
    print("[PASS] grounding 断言：故事数字（$30K / 9,000）在源文本命中")


def test_grounding_assert_missing_number():
    w = sw.StoryWriter(_config(_tmp()))
    story = "FakeProd crossed $99,999 in monthly revenue within its first month"
    missing = w.grounding_assert(story, SOURCE_TEXT)
    assert "99999" in missing, f"编造数字 99999 应被拦截: {missing}"
    print("[PASS] grounding 断言：编造数字 99999 → 拒绝")


def test_grounding_assert_name_present():
    w = sw.StoryWriter(_config(_tmp()))
    story = "Ada Lovelace launched the product alone"
    missing = w.grounding_assert(story, SOURCE_TEXT)
    assert missing == [], f"人名应在源文本中找到: {missing}"
    print("[PASS] grounding 断言：人名 Ada Lovelace 命中")


def test_grounding_assert_missing_name():
    w = sw.StoryWriter(_config(_tmp()))
    story = "Grace Hopper launched the product alone"
    missing = w.grounding_assert(story, SOURCE_TEXT)
    assert "grace" in missing or "hopper" in missing
    print(f"[PASS] grounding 断言：编造人名 Grace Hopper → 拒绝 ({missing})")


# ── P1 回归：数字前缀子串漏判 ──
def test_grounding_assert_prefix_substring_rejected():
    w = sw.StoryWriter(_config(_tmp()))
    # 源 "3M"→norm "3000000"；故事编造 "300K"→"300000" 是前缀子串 → 必须拒
    missing = w.grounding_assert(
        "The company hit $300K in monthly revenue",
        "The company hit $3M in monthly revenue",
    )
    assert "300000" in missing, f"300K vs 3M 前缀子串应被拒: {missing}"
    # 源 "300K" + 故事 "300K" → 通过
    missing2 = w.grounding_assert(
        "The company hit $300K in monthly revenue",
        "The company hit $300K in monthly revenue",
    )
    assert missing2 == [], f"同值 300K 应通过: {missing2}"
    # "9,000" vs "9000"（规范化）→ 通过
    missing3 = w.grounding_assert(
        "FakeProd reached 9,000 paying customers",
        "FakeProd reached 9000 paying customers",
    )
    assert missing3 == [], f"9,000 vs 9000 应通过: {missing3}"
    print("[PASS] P1 回归：300K vs 3M 前缀子串被拒；300K 同值/9,000 规范化通过")


# ── P5b 回归：N months 不被误判为 N million（facts 污染 + 反编造洞）──
def test_grounding_assert_months_not_million():
    w = sw.StoryWriter(_config(_tmp()))
    # _extract_facts 把 "18 months" 规范化为 18，而不是 18000000
    facts = w._extract_facts("He spent 18 months testing the product before launch.")
    assert "18" in facts and "18000000" not in facts, facts
    # 源含 "18 months"，故事写 "18 months" → 通过
    missing = w.grounding_assert(
        "He spent 18 months building the product.",
        "He spent 18 months building the product in his garage.",
    )
    assert missing == [], f"18 months 同源应通过: {missing}"
    # 反编造洞：源只含 "18 months"，故事编造 "$18M" → 必须拒
    missing2 = w.grounding_assert(
        "The company earned $18M in revenue.",
        "He spent 18 months testing the product.",
    )
    assert "18000000" in missing2, f"源 18 months 不应放行编造 18M: {missing2}"
    # 真 $25M vs 源 25000000 → 通过（P5 单词后缀不回退）
    missing3 = w.grounding_assert(
        "The company crossed $25 million in revenue.",
        "revenue_mrr: 25000000",
    )
    assert missing3 == [], f"25 million vs 25000000 应通过: {missing3}"
    print("[PASS] P5b 回归：N months 不误判 million；18M 编造仍拒；25M 单词后缀通过")


# ── P2 回归：句首话语标记词不再误杀合法故事 ──
def test_grounding_assert_sentence_start_discourse_ok():
    w = sw.StoryWriter(_config(_tmp()))
    story = "Eventually, the company hit $50K MRR. However, costs stayed low."
    source = "The company hit $50K MRR with low costs"
    missing = w.grounding_assert(story, source)
    assert missing == [], f"句首 Eventually/However 不应被当人名误杀: {missing}"
    print("[PASS] P2 回归：句首 Eventually/However 合法故事通过")


def test_grounding_assert_real_name_still_asserted():
    w = sw.StoryWriter(_config(_tmp()))
    # 真名（不在停用词表）→ 仍按人名断言
    facts = w._extract_facts("Bhanu Chopra founded the company")
    assert "bhanu" in facts and "chopra" in facts, facts
    missing = w.grounding_assert(
        "Bhanu Chopra founded the company",
        "The founder Bhanu Chopra started in 2019",
    )
    assert missing == [], f"真名在源文本应通过: {missing}"
    missing2 = w.grounding_assert(
        "Bhanu Chopra founded the company",
        "The company was founded by someone else",
    )
    assert "bhanu" in missing2 or "chopra" in missing2
    print("[PASS] P2 回归：真名 Bhanu Chopra 仍按人名断言（命中通过/缺失拒绝）")


# ── rewrite 集成：正常生成 ──
def test_rewrite_success():
    tmp = _tmp()
    cases_dir = _setup_case(tmp)
    calls: dict = {}
    w = _writer(tmp, cases_dir, calls)
    calls["response"] = {"story": [
        _para("Ada Lovelace started building FakeProd alone to help indie makers save time."),
        _para("Within a year the product crossed $30K in monthly revenue through TikTok creators."),
        _para("FakeProd reached 9,000 paying users while keeping the team small and lean."),
        _para("The founder repeated a simple lesson about focusing on one niche problem."),
    ]}

    result = w.rewrite("fakeprod", _sources())
    assert result["status"] == "ok", result
    assert calls["llm"] == 1, "正常路径只调 1 次 LLM"

    data = _load_yaml(tmp, "fakeprod")
    assert data["story"]["paragraphs"] and len(data["story"]["paragraphs"]) == 4
    assert data["story"]["ai_generated"] is True
    assert data["story"]["grounded"] is True
    assert data["story"]["ngram_pass"] is True
    assert data["story"]["created_at"]

    # checkpoint story done
    cp = EnrichCheckpoint(_config(tmp))
    assert cp.is_done("fakeprod", "story")

    # 幂等：再跑直接跳过，不再调 LLM
    result2 = w.rewrite("fakeprod", _sources())
    assert result2["status"] == "skipped"
    assert calls["llm"] == 1
    print("[PASS] rewrite 正常生成 + checkpoint 幂等（不重复烧 LLM）")


# ── rewrite：复制原文 → 打回，重试 ≤2 ──
def test_rewrite_copied_rejected():
    tmp = _tmp()
    cases_dir = _setup_case(tmp)
    calls: dict = {}
    w = _writer(tmp, cases_dir, calls)
    # 逐字复制源文本前几句 → 8-gram 必拒
    copied = (
        "FakeProd is a productivity tool for indie makers the founder Ada Lovelace "
        "started building it alone and grew revenue to 30K per month within a year"
    )
    calls["response"] = {"story": [
        _para(copied),
        _para("FakeProd reached 9,000 paying users and used React with Supabase as its stack."),
        _para("The product stayed focused and grew through creator partnerships."),
    ]}

    result = w.rewrite("fakeprod", _sources())
    assert result["status"] == "failed", result
    assert "ngram_fail" in result["reason"], result
    assert calls["llm"] == 3, f"应重试到上限（retry_max=2 → 3 次）: {calls['llm']}"

    data = _load_yaml(tmp, "fakeprod")
    assert "story" not in data or not data.get("story", {}).get("paragraphs"), "不应写入被拒 story"
    cp = EnrichCheckpoint(_config(tmp))
    assert not cp.is_done("fakeprod", "story")
    assert cp._state["stories"]["fakeprod"]["status"] == "story_ngram_fail"
    print("[PASS] 复制原文 → 8-gram 打回，重试 ≤2 后标 story_ngram_fail")


# ── rewrite：编造数字 → grounding 断言拒 ──
def test_rewrite_fabricated_number_rejected():
    tmp = _tmp()
    cases_dir = _setup_case(tmp)
    calls: dict = {}
    w = _writer(tmp, cases_dir, calls)
    calls["response"] = {"story": [
        _para("Ada Lovelace started building FakeProd alone to help indie makers save time."),
        _para("Within a month the product crossed $99,999 in monthly revenue out of nowhere."),
        _para("FakeProd reached 9,000 paying users while keeping the team small and lean."),
    ]}

    result = w.rewrite("fakeprod", _sources())
    assert result["status"] == "failed", result
    assert "grounding_fail" in result["reason"], result
    cp = EnrichCheckpoint(_config(tmp))
    assert cp._state["stories"]["fakeprod"]["status"] == "story_grounding_fail"
    print("[PASS] 编造数字 → grounding 断言拒，标 story_grounding_fail")


# ── rewrite：LLM JSON 非法 → 重试上限 ──
def test_rewrite_invalid_json_retry_limit():
    tmp = _tmp()
    cases_dir = _setup_case(tmp)
    calls: dict = {}
    w = _writer(tmp, cases_dir, calls)
    calls["response"] = {"story": "not a list"}  # 永远非法

    result = w.rewrite("fakeprod", _sources())
    assert result["status"] == "failed", result
    assert calls["llm"] == 3, f"JSON 非法应重试到上限: {calls['llm']}"
    assert "invalid_story_json" in result["reason"]
    cp = EnrichCheckpoint(_config(tmp))
    assert cp._state["stories"]["fakeprod"]["status"] == "invalid_story_json"
    print("[PASS] LLM JSON 非法 → 重试 ≤2（共 3 次）后失败，不无限烧钱")


# ── rewrite：非 Tier1 跳过 ──
def test_rewrite_non_tier1_skipped():
    tmp = _tmp()
    cases_dir = _setup_case(tmp, cid="fakeprod")
    # 把 index tags 改为无 high_value
    index_path = cases_dir / "index.yaml"
    index = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    index["cases"][0]["tags"] = ["regular"]
    index_path.write_text(
        yaml.safe_dump(index, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    calls: dict = {}
    w = _writer(tmp, cases_dir, calls)
    calls["response"] = {"story": [_para("x"), _para("y"), _para("z")]}

    result = w.rewrite("fakeprod", _sources())
    assert result["status"] == "skipped", result
    assert calls.get("llm", 0) == 0, "非 Tier1 不调 LLM"
    print("[PASS] 非 Tier1（无 high_value）→ 跳过，不调 LLM")


def _cleanup():
    for d in _tmp_dirs:
        shutil.rmtree(d, ignore_errors=True)
    _tmp_dirs.clear()


def main() -> int:
    tests = [
        func
        for name, func in sorted(globals().items())
        if name.startswith("test_") and callable(func)
    ]
    failed = 0
    for func in tests:
        try:
            func()
        except AssertionError as exc:
            failed += 1
            print(f"[FAIL] {func.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 测试 runner 兜底
            failed += 1
            print(f"[ERROR] {func.__name__}: {exc!r}")
    _cleanup()
    passed = len(tests) - failed
    print(f"\n{passed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
