"""需求信号词表测试 — pipeline/signal_lexicon.py

Run: python tests/test_signal_lexicon.py

覆盖:
- 6 类信号类别齐全 (pain_point/solution_request/advice_request/alternatives/money/optimization)
- 每个类别定义字段完整 (id/label_cn/reason_cn/weight/patterns), 可扩展
- 每类至少能命中一条代表性评论
- 强信号评论命中多类 (solution_request + alternatives)
- 无信号评论 / 空文本零命中
- 命中短语片段从原文提取 (reason 生成用)
"""

import sys
import unittest
from pathlib import Path

# Ensure project root on sys.path so `pipeline` is importable
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline import signal_lexicon
from pipeline.signal_lexicon import (
    SIGNAL_CATEGORIES,
    SIGNAL_CATEGORY_IDS,
    category_lookup,
    match_signals,
)


class LexiconStructureTest(unittest.TestCase):
    """词表结构测试: 类别齐全 + 字段完整 (可扩展性保障)"""

    def test_six_categories_present(self):
        self.assertEqual(len(SIGNAL_CATEGORIES), 6)
        for cid in ("pain_point", "solution_request", "advice_request",
                    "alternatives", "money", "optimization"):
            self.assertIn(cid, SIGNAL_CATEGORY_IDS)
            self.assertIsNotNone(category_lookup(cid), f"missing category {cid}")

    def test_category_fields_complete(self):
        for cat in SIGNAL_CATEGORIES:
            for field in ("id", "label_cn", "reason_cn", "weight", "patterns"):
                self.assertIn(field, cat, f"{cat.get('id')} missing {field}")
            self.assertIsInstance(cat["label_cn"], str)
            self.assertTrue(cat["label_cn"])
            self.assertIsInstance(cat["reason_cn"], str)
            self.assertTrue(cat["reason_cn"])
            self.assertIsInstance(cat["weight"], int)
            self.assertGreater(cat["weight"], 0)
            self.assertLessEqual(cat["weight"], 100)
            self.assertIsInstance(cat["patterns"], list)
            self.assertTrue(cat["patterns"], f"{cat['id']} has no patterns")
            for p in cat["patterns"]:
                self.assertIsInstance(p, str)
                self.assertTrue(p.strip())

    def test_ids_unique_and_stable_order(self):
        ids = [cat["id"] for cat in SIGNAL_CATEGORIES]
        self.assertEqual(len(ids), len(set(ids)), "category ids must be unique")
        # tags 展示顺序 = 定义顺序, 应与常量一致
        self.assertEqual(tuple(ids), SIGNAL_CATEGORY_IDS)


class LexiconMatchingTest(unittest.TestCase):
    """匹配行为测试: 每类能命中代表评论, 复合/无信号边界正确"""

    def test_pain_point_hit(self):
        hits = match_signals("I hate using Excel for this, it is so annoying and clunky")
        self.assertIn("pain_point", [h.category for h in hits])

    def test_solution_request_hit(self):
        hits = match_signals("I am looking for a tool that does X automatically")
        self.assertIn("solution_request", [h.category for h in hits])

    def test_advice_request_hit(self):
        hits = match_signals("Does anyone have experience with tool Y? Any recommendations?")
        self.assertIn("advice_request", [h.category for h in hits])

    def test_alternatives_hit(self):
        hits = match_signals("Looking for alternatives to A, thinking about switching from A")
        self.assertIn("alternatives", [h.category for h in hits])

    def test_money_hit(self):
        hits = match_signals("It is too expensive, I cannot afford the subscription anymore")
        self.assertIn("money", [h.category for h in hits])

    def test_optimization_hit(self):
        hits = match_signals("I want to automate my workflow to be more efficient, it is too slow")
        self.assertIn("optimization", [h.category for h in hits])

    def test_compound_strong_signal(self):
        # 需求里给的强信号样例: looking for an alternative → 至少 solution_request + alternatives
        hits = match_signals("looking for an alternative to Notion because it is too expensive")
        tags = [h.category for h in hits]
        self.assertIn("solution_request", tags)
        self.assertIn("alternatives", tags)
        self.assertIn("money", tags)

    def test_case_insensitive(self):
        hits = match_signals("LOOKING FOR an ALTERNATIVE")
        self.assertIn("solution_request", [h.category for h in hits])
        self.assertIn("alternatives", [h.category for h in hits])

    def test_no_signal(self):
        self.assertEqual(match_signals("great post thanks for sharing"), [])
        self.assertEqual(match_signals(""), [])
        self.assertEqual(match_signals("  "), [])
        self.assertEqual(match_signals(None), [])

    def test_phrase_extracted_from_original(self):
        # 命中短语应从原文提取 (保留原大小写), reason 生成依赖它
        hits = match_signals("I am LOOKING FOR an alternative")
        sol = [h for h in hits if h.category == "solution_request"]
        self.assertTrue(sol)
        self.assertEqual(sol[0].phrase, "LOOKING FOR")

    def test_each_category_max_one_hit(self):
        # 同一类别多个模式命中时只返回 1 条 (去重, 稳定顺序)
        hits = match_signals("annoying and frustrating and i hate it")
        pain = [h for h in hits if h.category == "pain_point"]
        self.assertEqual(len(pain), 1)

    def test_hit_fields_complete(self):
        hits = match_signals("looking for an alternative")
        for h in hits:
            self.assertIsInstance(h.category, str)
            self.assertIsInstance(h.label_cn, str)
            self.assertIsInstance(h.reason_cn, str)
            self.assertIsInstance(h.phrase, str)
            self.assertTrue(h.phrase)
            self.assertIsInstance(h.weight, int)
            self.assertGreater(h.weight, 0)


class LexiconPrecisionTest(unittest.TestCase):
    """v1.1 精度回归: 7 项词表微调 (QA 建议) — 误报不命中 / 漏报命中 / 双计决策"""

    def test_vs_code_not_alternatives(self):
        # "VS Code" 是产品名, 不是比较句式 → 不应命中 alternatives
        hits = match_signals("I use VS Code for development")
        self.assertEqual([h.category for h in hits], [])

    def test_user_manual_not_optimization(self):
        # "user manual" 是名词, 不是低效信号 → 不应命中 optimization
        hits = match_signals("Check the user manual for setup")
        self.assertEqual([h.category for h in hits], [])

    def test_alternatively_not_alternatives(self):
        # "alternatively" 是副词, 不是找替代 → 不应命中 alternatives
        hits = match_signals("Alternatively, you could try X")
        self.assertEqual([h.category for h in hits], [])

    def test_switching_from_hit(self):
        # 动名词 "switching from" 是明确迁移信号 → 应命中 alternatives
        hits = match_signals("I am switching from Notion to Obsidian")
        self.assertIn("alternatives", [h.category for h in hits])

    def test_how_much_hit(self):
        # "How much does it cost?" 主动问价 → 应命中 money
        hits = match_signals("How much does it cost?")
        self.assertIn("money", [h.category for h in hits])

    def test_done_with_and_fed_up_hit(self):
        # "done with" / "fed up with" 是对现状失去耐心 → 应命中 pain_point
        hits1 = match_signals("I am done with this tool")
        self.assertIn("pain_point", [h.category for h in hits1])
        hits2 = match_signals("I am fed up with the bugs")
        self.assertIn("pain_point", [h.category for h in hits2])

    def test_waste_of_money_dual_signal(self):
        # 设计决策: "waste of money" 保留跨类双计 (pain_point 35 + money 25 = 60)
        # 因为它同时是抱怨 + 成本敏感, 双信号确实强; 已在词表加注释说明
        hits = match_signals("what a waste of money")
        tags = [h.category for h in hits]
        self.assertIn("pain_point", tags)
        self.assertIn("money", tags)


if __name__ == "__main__":
    unittest.main(verbosity=2)
