"""QA 测试：验证 _run_synthetic 函数的完整帖子输出修改

验证项：
1. 帖子标题完整输出（无 [:80] 截断）
2. 帖子正文输出
3. 评论内容输出（author + text）
4. hypothesis / product 两个入口都正常
5. Phase 1 调用不受影响
6. 模块可正常 import
"""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from pipeline.models import LoopResult, NeedClue
from pipeline.cli import _run_synthetic


def _make_post(title="测试标题", body="测试正文内容", comments=None,
               inferred_need="", inferred_constraint=""):
    """构造一个标准帖子 dict（与 fabricate._normalize 输出结构一致）"""
    post = {
        "id": "synthetic/test-001",
        "title": title,
        "body": body,
        "comments": comments or [],
        "score": 0,
    }
    if inferred_need:
        post["_inferred_need"] = inferred_need
    if inferred_constraint:
        post["_inferred_constraint"] = inferred_constraint
    return post


def _make_loop_result():
    """构造一个 LoopResult mock（与 run_loop 真实输出结构一致）"""
    clue = NeedClue(
        need="用户需要一个快速分析 Reddit 的工具",
        constraint="现有工具太贵且不够精准",
        persona="独立开发者 / 创业者",
        angle="Productivity",
        keywords=["reddit", "analysis"],
        confidence=72.5,
        user_ids=["u1", "u2"],
        audience_estimate=150,
    )
    return LoopResult(rounds=[], total_confidence=72.5, clue=clue)


class TestRunSyntheticImport(unittest.TestCase):
    """验证项 6：模块可正常 import，无语法错误"""

    def test_module_imports_without_error(self):
        import importlib
        mod = importlib.import_module("pipeline.cli")
        self.assertTrue(hasattr(mod, "main"))
        self.assertTrue(hasattr(mod, "_run_synthetic"))


class TestRunSyntheticHypothesis(unittest.TestCase):
    """验证项 1-3, 5：hypothesis 分支完整输出"""

    def test_full_title_printed_no_truncation(self):
        """验证项 1：标题完整输出，无 [:80] 截断"""
        long_title = "这是一个超过80个字符的标题" + "测试" * 30  # 远超 80 字符
        post = _make_post(title=long_title, body="正文", comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        # 完整标题应出现在输出中（若被 [:80] 截断则尾巴不会出现）
        self.assertIn(long_title, output, "标题未被完整输出（可能被 [:80] 截断）")

    def test_title_exactly_80_chars_boundary(self):
        """边界：标题恰好较长时仍完整输出（不依赖具体截断点）"""
        title = "T" * 200
        post = _make_post(title=title, body="正文", comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertIn(title, output, "200 字符标题未被完整输出")

    def test_body_printed(self):
        """验证项 2：帖子正文被打印"""
        body_text = "这是帖子的正文内容，描述了用户的痛点。" * 5
        post = _make_post(title="标题", body=body_text, comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertIn(body_text, output, "正文未被打印")

    def test_comments_printed_with_author_and_text(self):
        """验证项 3：评论遍历输出 author 和 text"""
        comments = [
            {"author": "alice", "text": "第一条评论内容"},
            {"author": "bob", "text": "第二条评论内容"},
        ]
        post = _make_post(title="标题", body="正文", comments=comments)

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertIn("alice", output, "评论 author 未被打印")
        self.assertIn("第一条评论内容", output, "评论 text 未被打印")
        self.assertIn("bob", output, "评论 author 未被打印")
        self.assertIn("第二条评论内容", output, "评论 text 未被打印")
        self.assertIn("评论 (2 条)", output, "评论数量标签未正确显示")

    def test_empty_comments_handled(self):
        """边界：空评论列表不报错且显示 0 条"""
        post = _make_post(title="标题", body="正文", comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertIn("评论 (0 条)", output)

    def test_missing_comments_key_handled(self):
        """边界：帖子 dict 无 comments 键时不报错（cli 用 .get 兜底）"""
        post = {"id": "synthetic/x", "title": "标题", "body": "正文", "score": 0}

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertIn("评论 (0 条)", output)

    def test_phase1_run_loop_called_unchanged(self):
        """验证项 5：Phase 1 run_loop(post, config) 调用逻辑未改动"""
        post = _make_post(title="标题", body="正文", comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post) as mock_fab, \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()) as mock_loop:
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        mock_fab.assert_called_once_with("测试假设", None)
        mock_loop.assert_called_once_with(post, None)
        self.assertIn("Phase 1", output, "Phase 1 标识未打印")
        self.assertIn("根因分析", output)


class TestRunSyntheticProduct(unittest.TestCase):
    """验证项 4：product 分支保留 _inferred_need/_inferred_constraint 并打印完整帖子"""

    def test_inferred_need_and_constraint_printed(self):
        """product 分支：反推 need/constraint 被打印"""
        post = _make_post(
            title="产品相关帖子标题",
            body="产品相关正文",
            comments=[{"author": "user1", "text": "评论"}],
            inferred_need="用户需要自动化分析工具",
            inferred_constraint="预算有限，月费不超过50元",
        )

        with patch("pipeline.cli.fabricate_from_product", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("产品描述", None, input_type="product")
            output = buf.getvalue()

        self.assertIn("用户需要自动化分析工具", output, "_inferred_need 未被打印")
        self.assertIn("预算有限，月费不超过50元", output, "_inferred_constraint 未被打印")

    def test_product_branch_prints_full_post(self):
        """product 分支：同样打印完整标题/正文/评论"""
        long_title = "产品标题" + "X" * 90
        body_text = "产品正文内容详情"
        comments = [{"author": "reviewer", "text": "这条评论很重要"}]
        post = _make_post(
            title=long_title,
            body=body_text,
            comments=comments,
            inferred_need="need",
            inferred_constraint="constraint",
        )

        with patch("pipeline.cli.fabricate_from_product", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("产品描述", None, input_type="product")
            output = buf.getvalue()

        self.assertIn(long_title, output, "product 分支标题未完整输出")
        self.assertIn(body_text, output, "product 分支正文未打印")
        self.assertIn("reviewer", output, "product 分支评论 author 未打印")
        self.assertIn("这条评论很重要", output, "product 分支评论 text 未打印")

    def test_product_calls_fabricate_from_product_not_hypothesis(self):
        """product 分支调用 fabricate_from_product 而非 fabricate_from_hypothesis"""
        post = _make_post(title="t", body="b", comments=[],
                          inferred_need="n", inferred_constraint="c")

        with patch("pipeline.cli.fabricate_from_product", return_value=post) as mock_prod, \
             patch("pipeline.cli.fabricate_from_hypothesis") as mock_hyp, \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("产品描述", None, input_type="product")

        mock_prod.assert_called_once_with("产品描述", None)
        mock_hyp.assert_not_called()

    def test_product_no_inferred_fields_no_crash(self):
        """边界：product 分支无 _inferred_need/_inferred_constraint 时不报错"""
        post = _make_post(title="标题", body="正文", comments=[])  # 无 inferred 字段

        with patch("pipeline.cli.fabricate_from_product", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                # 不应抛异常（.get 兜底）
                _run_synthetic("产品描述", None, input_type="product")

    def test_product_phase1_run_loop_called_unchanged(self):
        """验证项 5：product 分支 Phase 1 run_loop 调用未改动"""
        post = _make_post(title="t", body="b", comments=[],
                          inferred_need="n", inferred_constraint="c")

        with patch("pipeline.cli.fabricate_from_product", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()) as mock_loop:
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("产品描述", None, input_type="product")

        mock_loop.assert_called_once_with(post, None)


class TestRunSyntheticBranchIsolation(unittest.TestCase):
    """综合验证：分支隔离正确"""

    def test_hypothesis_does_not_print_inferred(self):
        """hypothesis 分支不应有 _inferred_need/constraint 打印逻辑"""
        post = _make_post(title="标题", body="正文", comments=[])
        # 故意加上 inferred 字段，确认 hypothesis 分支不打印
        post["_inferred_need"] = "不应出现的need"
        post["_inferred_constraint"] = "不应出现的constraint"

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")
            output = buf.getvalue()

        self.assertNotIn("反推 need", output, "hypothesis 分支不应打印反推 need")
        self.assertNotIn("反推 constraint", output, "hypothesis 分支不应打印反推 constraint")

    def test_hypothesis_does_not_call_fabricate_from_product(self):
        """hypothesis 分支不应调用 fabricate_from_product"""
        post = _make_post(title="标题", body="正文", comments=[])

        with patch("pipeline.cli.fabricate_from_hypothesis", return_value=post), \
             patch("pipeline.cli.fabricate_from_product") as mock_prod, \
             patch("pipeline.cli.run_loop", return_value=_make_loop_result()):
            buf = io.StringIO()
            with redirect_stdout(buf):
                _run_synthetic("测试假设", None, input_type="hypothesis")

        mock_prod.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
