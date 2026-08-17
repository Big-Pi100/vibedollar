"""临时自检脚本（不触碰真实 LLM）：验证 grounding 断言源与 LLM 输入一致（P4 修复）。"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config
from pipeline.enrich_common import EnrichCheckpoint
from pipeline.enrich_cases import EnrichSources
import pipeline.story_writer as sw

FILLER = ("the product stayed focused on solving one clear problem for a specific group of "
          "customers every single day while keeping the team small and the costs low")


def _para(lead: str) -> str:
    return f"{lead} {FILLER} {FILLER}"


def _tmp() -> Path:
    return Path(tempfile.mkdtemp(prefix="p4_selfcheck_"))


def _config(tmp: Path) -> Config:
    return Config(deepseek_key="test-key", prompt_dir=ROOT / "prompts",
                  enrich_log_path=str(tmp / "data" / "enrich.log"),
                  enrich_checkpoint_path=str(tmp / "data" / "enrich_progress.json"))


def _setup_case(tmp: Path, cid: str = "suno") -> Path:
    """创建 Tier1 案例：结构化字段 founder_name 含 Nimrod/Tal，但页面文本不含。"""
    cases_dir = tmp / "knowledge" / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    (tmp / "data").mkdir(parents=True, exist_ok=True)

    case_doc = {
        "id": cid, "name": "Suno", "status": "active",
        "tagline": "AI music creation", "description": "AI music generation platform",
        "url": "", "platform": "web",
        "founder": {"name": "Nimrod (co-founder Tal)", "background": "Musician"},
        "build": {"tools": [], "tech_stack": ""},
        "business": {"revenue_mrr": 30000, "paying_users": 9000},
        "methodology": {"core_insight": "Speed beats polish.",
                        "product_insight": "Focus on creation.",
                        "pain_points": []},
        "acquisition": {"primary": ["Viral demos"]},
        "tags": [],
    }
    (cases_dir / f"{cid}.yaml").write_text(
        yaml.safe_dump(case_doc, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    index = {"cases": [{"id": cid, "name": "Suno", "revenue_mrr": 30000,
                        "category": "ai", "founder_name": "Nimrod (co-founder Tal)",
                        "tags": ["high_value"], "status": "active"}]}
    (cases_dir / "index.yaml").write_text(
        yaml.safe_dump(index, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    return cases_dir


def _sources() -> EnrichSources:
    # 页面文本刻意不含 Nimrod / Tal / 99999 / Grace Hopper
    page = ("Suno is an AI music generation platform. The product reached 9,000 paying users "
            "and crossed $30K in monthly revenue within its first year. Growth came from viral demos.")
    return EnrichSources(page={"desc": page}, page_text=page, search_text="", candidate={})


def _writer(tmp: Path, cases_dir: Path, calls: dict, response):
    config = _config(tmp)
    checkpoint = EnrichCheckpoint(config)

    def _story_llm(self, prompt, ctx):
        calls["llm"] = calls.get("llm", 0) + 1
        return response

    sw.StoryWriter._call_story_llm = _story_llm
    return sw.StoryWriter(config, checkpoint=checkpoint, cases_dir=str(cases_dir))


tmp = _tmp()
cases_dir = _setup_case(tmp)
cfg = _config(tmp)
w = sw.StoryWriter(cfg, cases_dir=str(cases_dir))
sources = _sources()
ctx = w._assemble_input(w._load_case("suno"), sources)

print("=== 1 结构化字段含 Nimrod/Tal，故事写 Nimrod/Tal -> grounding 通过 ===")
assert "Nimrod (co-founder Tal)" in ctx, "ctx 应包含 founder_name"
missing = w.grounding_assert("The company was co-founded by Nimrod and Tal.", ctx)
assert missing == [], "Nimrod/Tal 在 LLM 输入里应通过: %s" % missing
print("[PASS] grounding_assert('...Nimrod and Tal...', ctx) -> 通过 (missing=%s)" % missing)

print("=== 2 任何源都没有的 Grace Hopper -> 仍拒 ===")
missing = w.grounding_assert("Grace Hopper founded the company.", ctx)
assert ("grace" in missing) or ("hopper" in missing), "Grace Hopper 应被拒: %s" % missing
print("[PASS] Grace Hopper -> 拒绝 (%s)" % missing)

print("=== 3 编造数字 99999 -> 仍拒 ===")
missing = w.grounding_assert("The product crossed $99,999 in monthly revenue.", ctx)
assert "99999" in missing, "99999 应被拒: %s" % missing
print("[PASS] 编造数字 99999 -> 拒绝")

print("=== 4 端到端 rewrite：mock LLM 写 Nimrod -> ok（1 次调用，不误杀）===")
calls: dict = {}
resp_ok = {"story": [
    _para("The company was co-founded by Nimrod and Tal with a vision for effortless music creation."),
    _para("Within its first year the platform crossed $30K in monthly revenue through viral demos."),
    _para("Suno reached 9,000 paying users while keeping the team small and the costs low."),
]}
w2 = _writer(tmp, cases_dir, calls, resp_ok)
result = w2.rewrite("suno", _sources())
assert result["status"] == "ok", "Nimrod 故事应 ok: %s" % result
assert calls["llm"] == 1, "正常路径只调 1 次 LLM: %s" % calls
print("[PASS] rewrite(Nimrod story) -> ok, llm calls=%d" % calls["llm"])

print("=== 5 端到端 rewrite：mock LLM 编 Grace Hopper -> grounding_fail ===")
tmp5 = _tmp()
cases_dir5 = _setup_case(tmp5)
calls2: dict = {}
resp_bad_name = {"story": [
    _para("Grace Hopper founded the company with a vision for effortless music creation."),
    _para("Within its first year the platform crossed $30K in monthly revenue through viral demos."),
    _para("Suno reached 9,000 paying users while keeping the team small and the costs low."),
]}
w3 = _writer(tmp5, cases_dir5, calls2, resp_bad_name)
result = w3.rewrite("suno", _sources())
assert result["status"] == "failed" and "grounding_fail" in result["reason"], \
    "Grace Hopper 故事应 grounding_fail: %s" % result
print("[PASS] rewrite(Grace Hopper story) -> failed (grounding_fail)")

shutil.rmtree(tmp, ignore_errors=True)
shutil.rmtree(tmp5, ignore_errors=True)
print("\nALL P4 SELF-CHECK PASSED")
