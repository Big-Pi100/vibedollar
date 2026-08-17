"""QA 测试：验证改进后的 invert_product.md 提示词效果

验证维度：
1. JSON 结构 / 格式正确（criterion 4）— 确定性测试，mock call_llm
2. 提示词内容审查（method 2）— 静态文本检查，确认提示词含改进所需的结构元素
3. LLM 实际输出质量（criteria 1-3）— 集成测试，调用真实 API（受 env var 保护，
   默认跳过以避免 CI flaky；已知问题：正文始终泄漏 Reddit 域名）

背景：改进前 LLM 把产品功能直接翻译成需求（同义反复）。
改进后增加"从功能穿透到需求(WHAT→WHY)"引导步骤。
"""

import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROMPT_PATH = PROJECT_ROOT / "prompts" / "invert_product.md"


def _fake_llm_response():
    """构造一个符合 invert_product.md 输出契约的假 LLM 响应"""
    return {
        "title": "I have the skills to build anything but no idea what to build",
        "body": "I've been a developer for 10 years. I can ship any feature, "
                "any stack. But every weekend I sit down to start something "
                "and freeze. I don't know what's worth building. I'm scared "
                "of spending 3 months on something nobody wants again.",
        "comments": [
            {"author": "u/AgreesWithYou", "text": "I feel exactly the same."},
            {"author": "u/SkepticalUser", "text": "Just build something."},
            {"author": "u/BeenThereToo", "text": "Took me years to figure out."},
        ],
        "inferred_need": "need to know what product is worth building before investing time",
        "inferred_constraint": "no reliable signal to distinguish a real monetizable need from noise",
    }


# ──────────────────────────────────────────────────────────────────────
# 维度 1：JSON 结构 / 格式正确（criterion 4）
# ──────────────────────────────────────────────────────────────────────
class TestInvertProductFormat(unittest.TestCase):
    """验证 fabricate_from_product 返回结构正确，缺失字段有兜底"""

    def _make_config(self):
        from pipeline.config import Config
        return Config(deepseek_key="fake-key", prompt_dir=PROJECT_ROOT / "prompts")

    @patch("pipeline.fabricate.call_llm", return_value=_fake_llm_response())
    def test_returns_dict_with_all_required_keys(self, _mock):
        """criterion 4：返回 dict 含 title/body/comments/_inferred_need/_inferred_constraint"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product("some product desc", self._make_config())
        for key in ("title", "body", "comments"):
            self.assertIn(key, post, f"缺少必需字段: {key}")
        self.assertIn("_inferred_need", post)
        self.assertIn("_inferred_constraint", post)

    @patch("pipeline.fabricate.call_llm", return_value=_fake_llm_response())
    def test_synthetic_id_prefix(self, _mock):
        """返回的 id 以 synthetic/ 开头（标记合成输入）"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product("desc", self._make_config())
        self.assertTrue(post["id"].startswith("synthetic/"))

    @patch("pipeline.fabricate.call_llm", return_value=_fake_llm_response())
    def test_inferred_fields_propagated_from_llm(self, _mock):
        """_inferred_need/_inferred_constraint 来自 LLM 响应原样透传"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product("desc", self._make_config())
        self.assertEqual(post["_inferred_need"],
                         "need to know what product is worth building before investing time")
        self.assertIn("no reliable signal", post["_inferred_constraint"])

    @patch("pipeline.fabricate.call_llm", return_value={
        "title": "t", "body": "b",
        "comments": [{"author": "a", "text": "x"}],
    })
    def test_missing_inferred_fields_default_to_empty(self, _mock):
        """criterion 4（鲁棒性）：LLM 不返回 inferred 字段时默认空串，不报错"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product("desc", self._make_config())
        self.assertEqual(post.get("_inferred_need", ""), "")
        self.assertEqual(post.get("_inferred_constraint", ""), "")

    @patch("pipeline.fabricate.call_llm", return_value={"raw": "no json here"})
    def test_llm_returns_no_title_body_falls_back_to_input(self, _mock):
        """鲁棒性：LLM 无 title/body 时回退到原始输入文本"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product("fallback product desc text", self._make_config())
        self.assertTrue(post["title"])
        self.assertTrue(post["body"])

    @patch("pipeline.fabricate.call_llm", return_value=_fake_llm_response())
    def test_comments_capped_and_cleaned(self, _mock):
        """criterion 4：评论被清洗为 {author,text} 且上限 5 条"""
        from pipeline.fabricate import fabricate_from_product
        many = _fake_llm_response()
        many["comments"] = [{"author": f"u/{i}", "text": f"c{i}"} for i in range(8)]
        with patch("pipeline.fabricate.call_llm", return_value=many):
            post = fabricate_from_product("desc", self._make_config())
        self.assertLessEqual(len(post["comments"]), 5)
        for c in post["comments"]:
            self.assertIn("author", c)
            self.assertIn("text", c)

    @patch("pipeline.fabricate.call_llm", return_value=_fake_llm_response())
    def test_call_llm_receives_prompt_and_product_context(self, mock_llm):
        """验证 fabricate_from_product 用 invert_product.md 提示词 + 产品描述调用 LLM"""
        from pipeline.fabricate import fabricate_from_product
        fabricate_from_product("MY PRODUCT DESC", self._make_config())
        args, _ = mock_llm.call_args
        # 第一个位置参数是 prompt 文本
        prompt_text = args[0]
        self.assertIn("WHY", prompt_text)
        self.assertIn("before", prompt_text.lower())
        # 第二个位置参数是 context，含产品描述
        context = args[1]
        self.assertIn("MY PRODUCT DESC", context)


# ──────────────────────────────────────────────────────────────────────
# 维度 2：提示词内容审查（method 2）
# ──────────────────────────────────────────────────────────────────────
class TestPromptContentReview(unittest.TestCase):
    """静态审查 invert_product.md 是否含改进所需的结构元素"""

    @classmethod
    def setUpClass(cls):
        cls.prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def test_prompt_file_exists_and_nonempty(self):
        self.assertTrue(self.prompt.strip(), "invert_product.md 为空")

    def test_has_analyze_input_step(self):
        """改进点 1：有"分析输入"步骤（识别输入类型、提取 WHAT）"""
        self.assertTrue(
            re.search(r"step\s*1.*analyze", self.prompt, re.IGNORECASE)
            or "Analyze the input" in self.prompt,
            "缺少 Step 1 分析输入步骤",
        )

    def test_has_penetrate_feature_to_need_step(self):
        """改进点 2（核心）：有"从功能穿透到需求(WHAT→WHY)"引导步骤"""
        self.assertTrue(
            re.search(r"penetrate from feature to need", self.prompt, re.IGNORECASE),
            "缺少 Step 2 穿透步骤",
        )
        self.assertIn("WHY", self.prompt, "未明确区分 WHAT vs WHY")

    def test_explicitly_distinguishes_what_vs_why(self):
        """改进点 3：明确区分 what(功能) vs why(需求)"""
        self.assertIn("WHAT", self.prompt)
        self.assertIn("WHY", self.prompt)
        self.assertIn("feature", self.prompt.lower())

    def test_has_anti_tautology_example(self):
        """改进点 4：含反例（把功能当需求 = 错误）引导"""
        # 提示词应警告"不要把功能翻译成需求"
        self.assertTrue(
            "do NOT translate" in self.prompt or "not the feature" in self.prompt.lower(),
            "缺少反同义反复引导",
        )
        # 应含具体反例：scanning Reddit is tiring = still the feature = wrong
        self.assertTrue(
            "still the feature" in self.prompt.lower() or "wrong" in self.prompt.lower(),
            "缺少'scanning is tiring 仍是功能'式反例",
        )

    def test_post_must_reflect_human_pain_before_state(self):
        """改进点 5：帖子要求反映人的痛苦，发帖人处于"before"状态"""
        self.assertTrue(
            "before" in self.prompt.lower(),
            "未要求发帖人处于产品出现前的状态",
        )
        self.assertTrue(
            "pain" in self.prompt.lower() or "frustration" in self.prompt.lower()
            or "despair" in self.prompt.lower(),
            "未要求帖子反映人的痛苦",
        )
        self.assertTrue(
            "does NOT know" in self.prompt or "do not know" in self.prompt.lower(),
            "未明确发帖人不知道产品存在",
        )

    def test_has_pierce_one_more_layer_instruction(self):
        """Round 2 强化点 1：Step 2 含 PIERCE ONE MORE LAYER 指令

        警告"Doing X manually is slow/tiring"仍然是功能（WHAT），
        要求再穿透一层到产品出现前的人类痛苦。
        """
        self.assertIn("PIERCE ONE MORE LAYER", self.prompt,
                      "缺少 PIERCE ONE MORE LAYER 指令")
        # 应明确"手动版"仍属 WHAT
        self.assertTrue(
            "manual" in self.prompt.lower() or "manually" in self.prompt.lower(),
            "PIERCE 指令未提及'手动版'仍属 WHAT",
        )

    def test_has_anti_pattern_instruction(self):
        """Round 2 强化点 2：Step 3 含 ANTI-PATTERN 指令

        显式禁止帖子描述产品功能的"手动版"。
        """
        self.assertIn("ANTI-PATTERN", self.prompt,
                      "缺少 ANTI-PATTERN 指令")
        # 应明确禁止正文描述手动版功能
        self.assertTrue(
            "must NOT" in self.prompt,
            "ANTI-PATTERN 未用 must NOT 禁止",
        )

    def test_output_schema_has_required_fields(self):
        """改进点 6：输出 JSON schema 含 inferred_need/inferred_constraint 且标注 WHY"""
        self.assertIn("inferred_need", self.prompt)
        self.assertIn("inferred_constraint", self.prompt)
        # inferred_need 描述应标注为 WHY 而非 feature
        need_line = [ln for ln in self.prompt.splitlines() if "inferred_need" in ln]
        self.assertTrue(need_line, "schema 缺 inferred_need 字段")
        self.assertIn("WHY", need_line[0] or self.prompt)


# ──────────────────────────────────────────────────────────────────────
# 维度 3：LLM 实际输出质量（criteria 1-3）— 集成测试，受 env var 保护
# 默认跳过：依赖真实 API + 输出随机；已知 criterion 3（正文泄漏 Reddit 域名）不稳定通过
# 设置环境变量 RUN_LLM_INVERT_TEST=1 可强制运行
# ──────────────────────────────────────────────────────────────────────
@unittest.skipUnless(
    os.environ.get("RUN_LLM_INVERT_TEST") == "1",
    "集成测试默认跳过（需真实 API + 随机输出）；设 RUN_LLM_INVERT_TEST=1 运行",
)
class TestLLMOutputQuality(unittest.TestCase):
    """调用真实 LLM 验证 invert_product.md 的产出质量

    Round 1 结果（3 次实测，PIERCE/ANTI-PATTERN 前）：
    - criterion 1 (inferred_need 是 WHY)：2/3 通过，1/3 临界
    - criterion 2 (标题反映人的痛苦)：2/3 通过，1/3 退回"手动扫 Reddit"模式
    - criterion 3 (正文不出现产品概念)：不稳定——正文始终提及 Reddit/subreddit

    Round 2 结果（3 次实测，PIERCE/ANTI-PATTERN 后）：
    - criterion 1 (inferred_need 是 WHY)：3/3 通过 ✅ PIERCE 指令生效
    - criterion 2 (标题反映人的痛苦)：3/3 通过 ✅ 标题不再描述功能活动
    - criterion 3 (正文不描述手动版功能)：1/3 通过，2/3 失败 ❌
      失败模式变化：正文不再是"系统化扫描走查"，而是以情感痛苦为主
      但仍包含"手动阅读 Reddit"作为叙事背景，且 Run 2 中发帖人直接
      描述想要产品功能（"I want a way to look at all the complaints..."）
      复发率从 ~20% 升至 67%，但严重度降低（情感核心正确，仅叙事载体泄漏）
    """

    @classmethod
    def setUpClass(cls):
        from pipeline.config import Config
        old = (PROJECT_ROOT / "pipeline.py").read_text(encoding="utf-8")
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', old)
        cls.config = Config(
            deepseek_key=m.group(1) if m else "",
            prompt_dir=PROJECT_ROOT / "prompts",
        )
        cls.doc = (PROJECT_ROOT / "docs" / "对抗分析管线文档.md").read_text(encoding="utf-8")

    def test_inferred_need_is_why_not_what(self):
        """criterion 1：inferred_need 描述人类底层需求(WHY)，非产品功能(WHAT)"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product(self.doc, self.config)
        need = (post.get("_inferred_need") or "").lower()
        self.assertTrue(need, "inferred_need 为空")
        # WHAT 反模式：把产品功能当需求
        what_patterns = ["need a tool to", "need a pipeline", "automatically discover",
                         "automate the", "need a system that"]
        for p in what_patterns:
            self.assertNotIn(p, need, f"inferred_need 退回功能描述(WHAT): 含 '{p}'")

    def test_title_reflects_human_pain(self):
        """criterion 2：标题反映人的痛苦/困惑，不描述产品功能活动"""
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product(self.doc, self.config)
        title = post.get("title", "")
        self.assertTrue(title, "标题为空")
        # 反模式：标题描述"手动扫 Reddit"等产品功能活动
        bad_title_patterns = ["scanning reddit", "lurking reddit",
                              "manually scanning", "reddit for ideas"]
        for p in bad_title_patterns:
            self.assertNotIn(p.lower(), title.lower(),
                              f"标题退回功能活动描述: 含 '{p}'")

    def test_body_does_not_describe_product_concepts(self):
        """criterion 3：正文不出现产品概念，也不退回"手动版功能"走查

        Round 2 实测（3 次，PIERCE/ANTI-PATTERN 后）：
        - Run 0：PASS — 正文以情感痛苦为主，仅一笔带过"reading a few Reddit threads"
        - Run 1：FAIL — 正文描述"I'll spend a week reading through r/startups,
          r/Entrepreneur, r/SaaS"（手动版功能），且表达"there HAS to be a better way"
        - Run 2：FAIL — 正文描述"spent hours on Reddit reading forums"，且发帖人
          直接描述产品功能："I want a way to look at all the complaints in the
          world and tell me: this one, right here, is worth your time"

        根因：ANTI-PATTERN 说"must NOT be about doing X manually"，LLM 将"about"
        理解为主题而非内容，仍把 Reddit 阅读作为叙事背景纳入正文。
        路由：Engineer — 需在提示词中显式禁止正文提及产品的数据源（Reddit）。
        """
        from pipeline.fabricate import fabricate_from_product
        post = fabricate_from_product(self.doc, self.config)
        body_lower = post.get("body", "").lower()
        # 硬性产品概念
        for concept in ["pipeline", "demand discovery", "reddit scanning"]:
            self.assertNotIn(concept, body_lower,
                             f"正文出现产品概念 '{concept}'")
        # 软性复发：Reddit + 系统化发现词同时出现 = 手动版功能走查
        discovery_vocab = ["keyword list", "spreadsheet", "sort by",
                           "boolean operator", "filter through", "lurk",
                           "scanning reddit", "manually browsing"]
        has_reddit = "reddit" in body_lower
        has_discovery = any(v in body_lower for v in discovery_vocab)
        self.assertFalse(
            has_reddit and has_discovery,
            "正文退回'手动版产品功能'走查（Reddit + 系统化发现词），"
            "未穿透到产品出现前的人类痛苦",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
