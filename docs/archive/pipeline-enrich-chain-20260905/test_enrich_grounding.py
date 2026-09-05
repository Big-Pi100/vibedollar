"""T02 字段补全流水线测试 — EnrichRunner grounding 判定 / 双源 verify / 数字规范化。

直接运行：python tests/test_enrich_grounding.py
也可被 pytest 收集（test_* 函数）。

全部在临时目录运行（monkeypatch fetch_business_page / anysearch / call_llm），
不触碰真实 knowledge/ 与真实 LLM。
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
from pipeline.enrich_common import Grounding
import pipeline.enrich_cases as ec

_tmp_dirs: list = []

# ── 场景 A：官方页有信号 ──
FAKE_PAGE_A = {
    "desc": "FakeProd is a productivity tool for indie makers.",
    "founder_names": ["Ada Lovelace"],
    "revenue_line": "$10K/mo",
    "monetization": "subscription",
    "growth": "",
    "tools_note": "Built with React and Supabase",
    "signals": "FakeProd is a productivity tool for indie makers. subscription",
    "page_text": (
        "FakeProd is a productivity tool for indie makers.\n"
        "Founder\nof FakeProd\nAda Lovelace\n"
        "Monetization\nsubscription\n"
        "Built with\nReact and Supabase\n"
        "$10K/mo\nWebsite: https://fakeprod.com"
    ),
}
FAKE_SEARCH_A = (
    "FakeProd: productivity tool for indie makers. 5,000 paying users. "
    "Website: https://fakeprod.com. Built with React and Supabase. "
    "Founder Ada Lovelace grew revenue to $10K per month. It is a web app."
)
FAKE_LLM_A = {
    "description": "",
    "url": "https://fakeprod.com",
    "platform": "web",
    "founder_background": "Ada Lovelace is a mathematician and programmer.",
    "tech_stack": "React and Supabase",
    "paying_users": "5,000",
    "paying_users_approximate": False,
}

# ── 场景 B：单源 LLM（官方页无信号）→ ai_generated ──
FAKE_PAGE_B = {
    "desc": "",
    "founder_names": [],
    "revenue_line": "",
    "monetization": "",
    "growth": "",
    "tools_note": "",
    "signals": "",
    "page_text": "FakeProd minimal page content only.",
}
FAKE_SEARCH_B = (
    "FakeProd is an ios app for tracking habits. 1,200 paying users. "
    "Website https://fakeprodapp.com. Built with Python and Flask. "
    "The founder started alone."
)
FAKE_LLM_B = {
    "description": "FakeProd is an ios app for tracking habits.",
    "url": "https://fakeprodapp.com",
    "platform": "ios",
    "founder_background": "The founder started alone and self-taught.",
    "tech_stack": "Python and Flask",
    "paying_users": "1,200",
    "paying_users_approximate": False,
}

# ── 场景 C：编造无依据 → 留空 + unresolvable ──
FAKE_PAGE_C = None  # 官方页 404
FAKE_SEARCH_C = ""  # 搜索无结果
FAKE_LLM_C = {
    "description": "Quantum widgets for enterprise dreams.",
    "url": "https://madeupdomain.example",
    "platform": "web",
    "founder_background": "A mysterious founder from nowhere.",
    "tech_stack": "QuantumForge",
    "paying_users": "9,999,999",
    "paying_users_approximate": False,
}

# ── 场景 D：paying_users 近似值 → approximate 标记 ──
FAKE_PAGE_D = {
    "desc": "",
    "founder_names": [],
    "revenue_line": "",
    "monetization": "",
    "growth": "",
    "tools_note": "",
    "signals": "",
    "page_text": "FakeProd page without user numbers.",
}
FAKE_SEARCH_D = (
    "FakeProd reportedly has around 5,000 paying users and is growing monthly."
)
FAKE_LLM_D = {
    "description": "FakeProd is a saas product.",
    "url": "",
    "platform": "web",
    "founder_background": "",
    "tech_stack": "",
    "paying_users": "~5,000",
    "paying_users_approximate": True,
}


def _tmp() -> Path:
    d = Path(tempfile.mkdtemp(prefix="enrich_ground_"))
    _tmp_dirs.append(d)
    return d


def _make_case(tmp: Path, cid: str = "fakeprod", name: str = "FakeProd") -> Path:
    """在临时 knowledge/cases 下创建案例 YAML + index.yaml + 候选池。"""
    cases_dir = tmp / "knowledge" / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    data_dir = tmp / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    case_doc = {
        "id": cid,
        "name": name,
        "status": "pending",
        "tagline": "Fake tool for testing",
        "description": "",
        "url": "",
        "platform": "",
        "founder": {"name": "", "background": ""},
        "build": {"tools": [], "tech_stack": ""},
        "business": {"revenue_mrr": 10000, "paying_users": 0},
        "methodology": {},
        "sources": [{"type": "web", "platform": "Starter Story",
                     "url": f"https://starterstory.com/businesses/{cid}"}],
        "tags": [],
    }
    (cases_dir / f"{cid}.yaml").write_text(
        yaml.safe_dump(case_doc, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    index = {"cases": [{"id": cid, "name": name, "revenue_mrr": 10000,
                        "category": "tool", "founder_name": "", "tags": ["high_value"],
                        "status": "pending"}]}
    (cases_dir / "index.yaml").write_text(
        yaml.safe_dump(index, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    (data_dir / "starter_story_businesses.json").write_text(
        json.dumps([{"slug": cid, "title": f"{name}: Revenue", "revenue": "$10K/mo",
                     "built_with": "", "growth": "", "description": ""}], ensure_ascii=False),
        encoding="utf-8",
    )
    return cases_dir


def _runner(tmp: Path, cases_dir: Path, calls: dict):
    config = Config(
        deepseek_key="test-key",
        prompt_dir=ROOT / "prompts",
        enrich_log_path=str(tmp / "data" / "enrich.log"),
        enrich_checkpoint_path=str(tmp / "data" / "enrich_progress.json"),
    )
    runner = ec.EnrichRunner(config, cases_dir=str(cases_dir), data_dir=str(tmp / "data"))
    return runner


def _patch(page, search, llm, calls: dict):
    """monkeypatch 网络/LLM 入口，并统计 call_llm 次数。"""
    ec.fetch_business_page = lambda slug, name="", timeout=8: page
    ec.anysearch = lambda query, config=None, reddit_only=True: search

    def _llm(prompt, ctx, config, max_tokens=None):
        calls["llm"] = calls.get("llm", 0) + 1
        return llm

    ec.call_llm = _llm


def _load_yaml(tmp: Path, cid: str) -> dict:
    return yaml.safe_load((tmp / "knowledge" / "cases" / f"{cid}.yaml").read_text(encoding="utf-8"))


# ── 场景 A：官方页有信号 → verified ──
def test_page_signals_verified():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_A, FAKE_SEARCH_A, FAKE_LLM_A, calls)
    runner = _runner(tmp, cases_dir, calls)

    result = runner.run_case("fakeprod", include_story=False)
    assert result["status"] == "ok", result
    data = _load_yaml(tmp, "fakeprod")

    # description：官方页 desc → verified
    assert data["description"] == "FakeProd is a productivity tool for indie makers."
    assert data["enrichment"]["fields"]["description"]["status"] == "verified"
    assert data["enrichment"]["fields"]["description"]["sources"] == ["page"]

    # url：域名在 page + search 双源（candidate 亦可作为第三来源）→ verified
    assert data["url"] == "https://fakeprod.com"
    assert data["enrichment"]["fields"]["url"]["status"] == "verified"
    url_sources = data["enrichment"]["fields"]["url"]["sources"]
    assert "page" in url_sources and "search" in url_sources

    # tech_stack：LLM 值双源（React/Supabase 在 page+search）→ verified
    assert data["build"]["tech_stack"] == "React and Supabase"
    assert data["enrichment"]["fields"]["build.tech_stack"]["status"] == "verified"

    # founder.name：页面 founder_names 权威覆盖；background ai_generated
    assert data["founder"]["name"] == "Ada Lovelace"
    assert data["founder"]["background"] == "Ada Lovelace is a mathematician and programmer."
    assert data["enrichment"]["fields"]["founder.background"]["status"] == "ai_generated"

    # paying_users：搜索单源 → ai_generated（非近似，存 int）
    assert data["business"]["paying_users"] == 5000
    assert data["enrichment"]["fields"]["business.paying_users"]["status"] == "ai_generated"
    assert "approximate" not in data["enrichment"]["fields"]["business.paying_users"]
    print("[PASS] 官方页信号 → verified；双源 url/tech_stack verified；founder 权威覆盖")


# ── 场景 B：单源 LLM → ai_generated ──
def test_single_source_llm_ai_generated():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_B, FAKE_SEARCH_B, FAKE_LLM_B, calls)
    runner = _runner(tmp, cases_dir, calls)

    result = runner.run_case("fakeprod", include_story=False)
    assert result["status"] == "ok", result
    data = _load_yaml(tmp, "fakeprod")

    # description：LLM 单源 → ai_generated（token 在搜索中命中）
    assert data["description"] == "FakeProd is an ios app for tracking habits."
    assert data["enrichment"]["fields"]["description"]["status"] == "ai_generated"
    assert "search" in data["enrichment"]["fields"]["description"]["sources"]

    # url：域名只在 search → ai_generated
    assert data["url"] == "https://fakeprodapp.com"
    assert data["enrichment"]["fields"]["url"]["status"] == "ai_generated"

    # platform：ios 在搜索整词命中 → ai_generated
    assert data["platform"] == "ios"
    assert data["enrichment"]["fields"]["platform"]["status"] == "ai_generated"

    # tech_stack：单源（Python/Flask 在搜索）→ ai_generated
    assert data["build"]["tech_stack"] == "Python and Flask"
    assert data["enrichment"]["fields"]["build.tech_stack"]["status"] == "ai_generated"

    # founder.background：无页面 founder → grounding token 命中 → ai_generated
    assert data["founder"]["name"] == ""
    assert data["founder"]["background"] == "The founder started alone and self-taught."
    assert data["enrichment"]["fields"]["founder.background"]["status"] == "ai_generated"

    # paying_users：单源 → ai_generated，精确值存 int
    assert data["business"]["paying_users"] == 1200
    assert data["enrichment"]["fields"]["business.paying_users"]["status"] == "ai_generated"
    print("[PASS] 单源 LLM → ai_generated（不误标 verified）")


# ── 场景 C：无依据 → 留空 + unresolvable ──
def test_no_basis_unresolvable():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_C, FAKE_SEARCH_C, FAKE_LLM_C, calls)
    runner = _runner(tmp, cases_dir, calls)

    result = runner.run_case("fakeprod", include_story=False)
    assert result["status"] == "ok", result
    # 官方页 404 + 搜索无结果 → 不调用 LLM（不烧钱）
    assert calls.get("llm", 0) == 0

    data = _load_yaml(tmp, "fakeprod")
    assert data["description"] == ""
    assert data["url"] == ""
    assert data["platform"] == ""
    assert data["founder"]["background"] == ""
    assert data["build"]["tech_stack"] == ""
    assert data["business"]["paying_users"] == 0

    fields = data["enrichment"]["fields"]
    for f in ("description", "url", "platform", "founder.background",
              "build.tech_stack", "business.paying_users"):
        assert fields[f]["status"] == "unresolvable", f"{f} 应标 unresolvable"
    assert result["fields"]["unresolvable"] == [
        "description", "url", "platform", "founder.background",
        "build.tech_stack", "business.paying_users",
    ]
    print("[PASS] 无依据 → 留空 + unresolvable（不调 LLM、不写占位符）")


# ── 场景 D：paying_users 近似值 → approximate 标记 ──
def test_paying_users_approximate():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_D, FAKE_SEARCH_D, FAKE_LLM_D, calls)
    runner = _runner(tmp, cases_dir, calls)

    result = runner.run_case("fakeprod", include_story=False)
    assert result["status"] == "ok", result
    data = _load_yaml(tmp, "fakeprod")

    assert data["business"]["paying_users"] == "~5000"
    pu = data["enrichment"]["fields"]["business.paying_users"]
    assert pu["status"] == "ai_generated"
    assert pu["approximate"] is True
    assert pu["value"] == "~5,000"
    print("[PASS] paying_users 近似值 → 存 ~N + approximate 标记")


# ── checkpoint 幂等：重复跑不重复烧 LLM ──
def test_checkpoint_idempotent_no_llm_burn():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_A, FAKE_SEARCH_A, FAKE_LLM_A, calls)
    runner = _runner(tmp, cases_dir, calls)

    r1 = runner.run_case("fakeprod", include_story=False)
    assert r1["status"] == "ok"
    n_after_first = calls.get("llm", 0)
    assert n_after_first == 1

    r2 = runner.run_case("fakeprod", include_story=False)
    assert r2["status"] == "skipped"
    assert calls.get("llm", 0) == n_after_first, "重复跑不应再调 LLM"
    print("[PASS] checkpoint 幂等：重复跑同一案例不重复烧 LLM")


# ── 不存在的案例 → failed，不调 LLM、不写 checkpoint ──
def test_nonexistent_case_failed():
    tmp = _tmp()
    cases_dir = _make_case(tmp)
    calls: dict = {}
    _patch(FAKE_PAGE_A, FAKE_SEARCH_A, FAKE_LLM_A, calls)
    runner = _runner(tmp, cases_dir, calls)

    result = runner.run_case("no_such_case", include_story=False)
    assert result["status"] == "failed", result
    assert calls.get("llm", 0) == 0, "不存在案例不应调 LLM"
    # checkpoint 不应记录该案例
    assert not runner.checkpoint.is_done("no_such_case", "fields")
    print("[PASS] 不存在案例 → failed（不调 LLM、不写 checkpoint）")


# ── 扫描冒烟：--scan-fields --limit 2（隔离目录）──
def test_scan_fields_limit_smoke():
    tmp = _tmp()
    # 造两个案例
    _make_case(tmp, cid="fakeprod", name="FakeProd")
    cases_dir = tmp / "knowledge" / "cases"
    # 第二个案例手动追加
    case2 = {
        "id": "fakeprod2", "name": "FakeProd2", "status": "pending",
        "tagline": "", "description": "", "url": "", "platform": "",
        "founder": {"name": "", "background": ""},
        "build": {"tools": [], "tech_stack": ""},
        "business": {"revenue_mrr": 20000, "paying_users": 0},
        "methodology": {},
        "sources": [{"type": "web", "platform": "Starter Story",
                     "url": "https://starterstory.com/businesses/fakeprod2"}],
        "tags": [],
    }
    (cases_dir / "fakeprod2.yaml").write_text(
        yaml.safe_dump(case2, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    index = yaml.safe_load((cases_dir / "index.yaml").read_text(encoding="utf-8"))
    index["cases"].append({"id": "fakeprod2", "name": "FakeProd2", "revenue_mrr": 20000,
                           "category": "tool", "founder_name": "", "tags": [],
                           "status": "pending"})
    (cases_dir / "index.yaml").write_text(
        yaml.safe_dump(index, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    (tmp / "data" / "starter_story_businesses.json").write_text(
        json.dumps([
            {"slug": "fakeprod", "title": "FakeProd", "revenue": "$10K/mo"},
            {"slug": "fakeprod2", "title": "FakeProd2", "revenue": "$20K/mo"},
        ], ensure_ascii=False), encoding="utf-8",
    )

    calls: dict = {}
    _patch(FAKE_PAGE_B, FAKE_SEARCH_B, FAKE_LLM_B, calls)
    runner = _runner(tmp, cases_dir, calls)

    res = runner.run_scan_fields(limit=2, tier="all")
    assert res["processed"] == 2, res
    assert res["ok"] == 2, res

    # 幂等重跑：全部 done → processed=0
    res2 = runner.run_scan_fields(limit=2, tier="all")
    assert res2["processed"] == 0, res2
    assert res2["skipped"] == 2, res2

    # 抽检报告生成（spotcheck_ratio=0.1 → 至少 1 份）
    spot = list((tmp / "data").glob("enrich_spotcheck_*.md"))
    assert len(spot) >= 1, "应生成抽检报告"
    assert "fakeprod" in spot[0].read_text(encoding="utf-8")
    print("[PASS] --scan-fields --limit 2 冒烟：processed=2、幂等重跑跳过、抽检报告生成")


# ── P3 回归：_write_updates 后故事输入能看到刚补全的字段 ──
def test_story_input_sees_fresh_description():
    import pipeline.story_writer as sw_mod

    captured: dict = {}

    class SpyWriter(sw_mod.StoryWriter):
        """拦截 rewrite，捕获传入的 case（不真正生成故事）。"""

        def rewrite(self, cid, sources, case=None):
            captured["case"] = case
            captured["detail"] = (case or {}).get("detail") or {}
            return {"status": "ok", "reason": "", "attempts": 1}

    orig = sw_mod.StoryWriter
    sw_mod.StoryWriter = SpyWriter
    try:
        tmp = _tmp()
        cases_dir = _make_case(tmp)
        calls: dict = {}
        _patch(FAKE_PAGE_A, FAKE_SEARCH_A, FAKE_LLM_A, calls)
        runner = _runner(tmp, cases_dir, calls)

        result = runner.run_case("fakeprod", include_story=True)
        assert result["status"] == "ok", result
        detail = captured["detail"]
        # 字段补全刚写入的值必须出现在故事输入中（而非运行前快照）
        assert detail.get("description") == "FakeProd is a productivity tool for indie makers."
        assert detail.get("url") == "https://fakeprod.com"
        assert detail.get("business", {}).get("paying_users") == 5000
        assert detail.get("build", {}).get("tech_stack") == "React and Supabase"
        assert detail.get("founder", {}).get("name") == "Ada Lovelace"
        print("[PASS] P3 回归：_write_updates 后故事输入看到刚补全的 description/url/paying_users/tech_stack/founder")
    finally:
        sw_mod.StoryWriter = orig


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
