"""临时诊断：monkeypatch ngram_dedup 打印 replit 查重命中的 8-gram 及其来源（JSON vs page/search）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

import pipeline.enrich_cases as ec
import pipeline.story_writer as sw

_orig_ngram = sw.StoryWriter.ngram_dedup
_orig_assemble = sw.StoryWriter._assemble_input
_orig_grounding = sw.StoryWriter.grounding_assert

_captured = {}


def _debug_assemble(self, case, sources):
    ctx = _orig_assemble(self, case, sources)
    _captured["ctx"] = ctx
    return ctx


def _debug_ngram(self, story_text, source_text, n=8):
    ok, dup, ratio = _orig_ngram(self, story_text, source_text, n)
    story_ng = self._ngrams(story_text, n)
    src_ng = self._ngrams(source_text, n)
    dup_set = story_ng & src_ng
    factual = {g for g in dup_set if any(re_search(r"\$|\d+[KkMm]|/mo", tok) for tok in g)}
    dup_non = dup_set - factual
    print(f"[DIAG] ngram ok={ok} dup={dup} ratio={ratio:.4f} story_ngrams={len(story_ng)}")
    if dup_non:
        ctx = _captured.get("ctx", "")
        json_part = ctx.split("【Starter Story 官方页面】")[0] if ctx else ""
        page_part = ctx.split("【Starter Story 官方页面】")[1] if ctx and "【Starter Story 官方页面】" in ctx else ""
        for g in sorted(dup_non):
            joined = " ".join(g)
            in_json = joined in json_part
            in_page = joined in page_part
            print(f"  [DUP] {'JSON ' if in_json else ''}{'PAGE ' if in_page else ''}| {' '.join(g)}")
    return ok, dup, ratio


def re_search(pattern, tok):
    import re
    return re.search(pattern, tok)


sw.StoryWriter._assemble_input = _debug_assemble
sw.StoryWriter.ngram_dedup = _debug_ngram

sys.argv = ["enrich_cases.py", "--case", "replit"]
ec.main()
