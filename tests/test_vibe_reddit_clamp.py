"""T04: max_results 超量修复回归测试 (套利止血)。

背景 (已核实根因):
  - collect_reddit 内部 anysearch(reddit_only=True) 对 reddit_post + reddit_comment
    各做 1 次 CLI 调用, 每次 --max_results max_results → 解析合并去重后最多接近
    2×max_results 条 (实测 max_results=10 → 19 帖)
  - vibe_reddit 超量分支 leads_budget=None 不 clamp → 单次最多
    (2×max_results) + (2×max_results)×5 = 12×max_results 条线索 → $0.05 买到 ~120 条,
    对比 Starter $0.078/条 ≈ 190× 杠杆 (套利)

修复 (方案 B, 设计文档 §2):
  1. collect_reddit 返回前 results[:max_results] 截断 (源头修复 2×)
  2. 超量模式 max_results 硬上限 OVERQUOTA_MAX_RESULTS=5 + 线索 clamp
     leads_budget = max_results_eff × (1 + MAX_COMMENTS_PER_POST) ≤ 30

覆盖:
  1. collect_reddit 源头截断: 双搜索合并后仍 ≤ max_results (2× 修复)
  2. 额度内: max_results=10 返回 ≤10 帖 (回归不破坏)
  3. 超量: max_results=10 → ≤5 帖、线索 ≤30 条、扣费 $0.05
  4. 边界: max_results=0 / 负数 / 超大值 → 不崩、单次 ≥1 帖、不超上限

Run: python -m pytest tests/test_vibe_reddit_clamp.py -q
"""

import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# Ensure project root is on sys.path so `pipeline` and `mcp_server` are importable
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mcp_server
import pipeline.modules as pm
from pipeline.models import RedditPost


def auth_headers(api_key: str) -> dict:
    """构造带 Bearer 鉴权的请求头 (模拟客户端配置 Authorization header)"""
    return {"authorization": f"Bearer {api_key}"}


class ClampHelperMixin:
    """配额/DB 操作辅助 (与 test_mcp_server.py 同构): 直接写 usage_log 模拟当月用量。"""

    @staticmethod
    def _seed_usage(api_key: str, tool: str, count: int, cost: float = 0.0, leads_used: int = 0) -> None:
        """往 usage_log 插入 count 条当月记录 (模拟已用次数/线索数)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.executemany(
            "INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
            [(api_key, tool, cost, leads_used, ts)] * count,
        )
        conn.commit()
        conn.close()

    @staticmethod
    def _seed_credit(api_key: str, credit_usd: float) -> None:
        """手动充值钱包 (模拟「付 $0.01 解锁 $1」已入账)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        conn.execute(
            "UPDATE api_keys SET credit_usd=? WHERE api_key=?", (credit_usd, api_key)
        )
        conn.commit()
        conn.close()

    @staticmethod
    def _set_tier(api_key: str, tier: str) -> None:
        """手动置订阅档位 (模拟订阅)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        conn.execute("UPDATE api_keys SET tier=? WHERE api_key=?", (tier, api_key))
        conn.commit()
        conn.close()

    @staticmethod
    def _usage_rows(api_key: str, tool: str) -> list[tuple]:
        """该 key+tool 的全部 usage_log 行 (id, cost_usd, leads_used, ts)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        rows = conn.execute(
            "SELECT id, cost_usd, leads_used, ts FROM usage_log "
            "WHERE api_key=? AND tool=? ORDER BY id",
            (api_key, tool),
        ).fetchall()
        conn.close()
        return rows

    @staticmethod
    def _balance(api_key: str) -> float:
        """从 api_keys 读当前钱包余额"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        row = conn.execute(
            "SELECT credit_usd FROM api_keys WHERE api_key=?", (api_key,)
        ).fetchone()
        conn.close()
        return float(row[0]) if row else 0.0

    @staticmethod
    def _get_verification_code(email: str) -> str:
        """从 email_verifications 读当前验证码 (测试环境 mailer 未配置, 验证码仍入库)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        row = conn.execute("SELECT code FROM email_verifications WHERE email=?", (email,)).fetchone()
        conn.close()
        if not row:
            raise AssertionError(f"no verification record for {email}")
        return row[0]

    def _register_fresh(self, email: str) -> str:
        """两步注册 (register 发验证码 → verify 拿 key), 返回 api_key"""
        res = mcp_server.vibe_register(email=email)
        self.assertTrue(res["ok"], f"register failed: {res}")
        code = self._get_verification_code(email)
        ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify failed: {ver}")
        return ver["api_key"]


class CollectRedditSourceTruncationTest(unittest.TestCase):
    """源头截断 (pipeline/modules/reddit_collector.py): 返回前 results[:max_results]。"""

    @staticmethod
    def _fake_parsed(n: int) -> list[dict]:
        """构造 n 条解析结果 (模拟 anysearch 双搜索合并后最多接近 2×max_results 条)"""
        return [
            {
                "title": f"post {i}",
                "url": f"https://reddit.com/r/test/{i}",
                "subreddit": "r/test",
                "author": "u/user",
                "score": 10,
                "comments_count": 0,
                "body": "body",
                "comments": [],
            }
            for i in range(n)
        ]

    def test_source_truncation_caps_at_max_results(self):
        """双搜索合并 19 条 (max_results=10 的旧 2× 行为) → collect_reddit 返回 ≤10 条"""
        import pipeline.modules.reddit_collector as rc
        from pipeline.config import Config

        config = Config(deepseek_key="", prompt_dir=Path("."))
        fake_parsed = self._fake_parsed(19)
        with patch.object(rc, "anysearch", return_value="dummy"), \
             patch.object(rc, "parse_search_results", return_value=fake_parsed):
            results = rc.collect_reddit(
                keywords="test", config=config, max_results=10, reddit_only=True
            )
        self.assertLessEqual(len(results), 10)
        self.assertEqual(len(results), 10)  # 截断后正好 max_results

    def test_source_truncation_small_max_results(self):
        """max_results=5 双搜索合并 11 条 → 返回 ≤5 条"""
        import pipeline.modules.reddit_collector as rc
        from pipeline.config import Config

        config = Config(deepseek_key="", prompt_dir=Path("."))
        fake_parsed = self._fake_parsed(11)
        with patch.object(rc, "anysearch", return_value="dummy"), \
             patch.object(rc, "parse_search_results", return_value=fake_parsed):
            results = rc.collect_reddit(
                keywords="test", config=config, max_results=5, reddit_only=True
            )
        self.assertLessEqual(len(results), 5)

    def test_source_truncation_no_double_when_under(self):
        """合并结果本来就 < max_results 时截断不影响 (4 条 → 4 条)"""
        import pipeline.modules.reddit_collector as rc
        from pipeline.config import Config

        config = Config(deepseek_key="", prompt_dir=Path("."))
        fake_parsed = self._fake_parsed(4)
        with patch.object(rc, "anysearch", return_value="dummy"), \
             patch.object(rc, "parse_search_results", return_value=fake_parsed):
            results = rc.collect_reddit(
                keywords="test", config=config, max_results=10, reddit_only=True
            )
        self.assertEqual(len(results), 4)


class VibeRedditClampTest(ClampHelperMixin, unittest.TestCase):
    """vibe_reddit 超量/额度内 clamp 行为 (mock collect_reddit, 不真实调用外部 API)。"""

    @classmethod
    def setUpClass(cls):
        # 用临时 DB, 不污染生产数据 data/mcp_store.db
        cls._tmpdir = tempfile.mkdtemp(prefix="mcp_clamp_test_")
        mcp_server.DB_PATH = Path(cls._tmpdir) / "test_mcp_store.db"
        mcp_server._init_db()

        # mock 底层采集器: 返回恰好 max_results 帖, 每帖 5 条评论 (模拟"搜满"上限,
        # 便于验证上游 clamp 生效; 修复后 collect_reddit 契约 = 返回 ≤ max_results)
        cls._orig_collect = pm.collect_reddit
        pm.collect_reddit = cls._fake_collect_reddit

    def setUp(self):
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    @classmethod
    def tearDownClass(cls):
        pm.collect_reddit = cls._orig_collect

    @staticmethod
    def _fake_collect_reddit(keywords, config=None, max_results=10, reddit_only=True):
        """假采集器: 返回 max_results 帖, 每帖 MAX_COMMENTS_PER_POST 条评论。

        与修复后契约一致 (collect_reddit 返回 ≤ max_results); 每帖评论数 = 5,
        用于验证 vibe_reddit 层线索 clamp 是否把总量压到 ≤30。
        """
        n = max(0, int(max_results))
        comments = [
            {"author": f"buyer_{j}", "text": f"I am looking for an alternative to the current tool {j}"}
            for j in range(mcp_server.MAX_COMMENTS_PER_POST)
        ]
        return [
            RedditPost(
                title=f"post {i} about {keywords}",
                url=f"https://reddit.com/r/test/{i}",
                subreddit="r/test",
                score=10,
                comments_count=len(comments),
                body="sample body",
                comments=comments,
            )
            for i in range(n)
        ]

    @staticmethod
    def _count_leads(posts: list[dict]) -> int:
        """线索总数 = 帖子数 + 评论数 (1 帖子=1 线索, 1 评论=1 线索)"""
        return len(posts) + sum(len(p.get("comments") or []) for p in posts)

    # ── 额度内模式 (回归不破坏) ─────────────────────────────

    def test_in_quota_max_results_respected(self):
        """额度内 (Starter 500 线索): max_results=10 → 返回 ≤10 帖, 零成本"""
        key = self._register_fresh("clamp-in@test.dev")
        self._set_tier(key, "starter")
        res = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=10, headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"in-quota reddit failed: {res}")
        self.assertLessEqual(len(res["data"]["posts"]), 10)
        self.assertEqual(res["cost_usd"], 0.0)
        # 额度内按实际线索记账 (Starter 500 配额充足, 10 帖 × 6 线索 = 60)
        self.assertGreaterEqual(res["quota"]["used"], 1)

    def test_in_quota_free_zero_quota_no_credit_guides_topup(self):
        """v1.6 免费档归零: free 0 线索配额 + 0 余额 → 明确引导充值, 不返回任何线索 (0 配额不可击穿)"""
        key = self._register_fresh("clamp-free@test.dev")
        # free 档 leads_quota=0: 任何调用都超量, 无余额 → Insufficient credit
        self._seed_usage(key, "vibe_reddit", 2, leads_used=1)
        res = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=10, headers=auth_headers(key)
        )
        self.assertFalse(res["ok"], f"free 0 配额 + 0 余额应拒绝: {res}")
        self.assertIn("Insufficient credit", res["error"])
        self.assertEqual(self._count_leads(res["data"]["posts"]), 0)  # 0 配额不可能拿到线索

    # ── 超量模式 (套利止血核心) ─────────────────────────────

    def test_overquota_clamps_to_5_posts_30_leads(self):
        """超量: max_results=10 → 实际 ≤5 帖、线索 ≤30 条、按线索计费 $0.05/条"""
        key = self._register_fresh("clamp-over@test.dev")
        self._seed_credit(key, 5.0)  # v1.5: 30 条×$0.05=$1.50, seed 5 保证可付
        self._seed_usage(key, "vibe_reddit", 20, leads_used=1)  # v1.6: free 0 配额, 任何调用都超量 (seed 仅验证 used 累计)
        before = len(self._usage_rows(key, "vibe_reddit"))
        res = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=10, headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota reddit failed: {res}")
        posts = res["data"]["posts"]
        self.assertLessEqual(len(posts), mcp_server.OVERQUOTA_MAX_RESULTS)
        leads = self._count_leads(posts)
        self.assertLessEqual(leads, 30)
        # v1.5: 超量按线索计费 $0.05/条 (不再是固定 $0.05/次)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)
        self.assertAlmostEqual(res["remaining_credit"], 5.0 - expected_cost)
        # P0-1: 超量调用 usage_log 恰 +1 行 (非 +2), SUM(cost_usd) == 实扣金额
        rows = self._usage_rows(key, "vibe_reddit")
        self.assertEqual(len(rows), before + 1, "超量调用应恰 +1 行 usage_log (P0-1)")
        self.assertAlmostEqual(sum(r[1] for r in rows), expected_cost)
        self.assertAlmostEqual(5.0 - self._balance(key), expected_cost)

    def test_overquota_large_max_results_capped(self):
        """超量: 超大 max_results=9999 → 仍 ≤5 帖、≤30 线索 (硬上限生效)"""
        key = self._register_fresh("clamp-over-large@test.dev")
        self._seed_credit(key, 5.0)
        self._seed_usage(key, "vibe_reddit", 20, leads_used=1)
        res = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=9999, headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota large reddit failed: {res}")
        self.assertLessEqual(len(res["data"]["posts"]), mcp_server.OVERQUOTA_MAX_RESULTS)
        leads = self._count_leads(res["data"]["posts"])
        self.assertLessEqual(leads, 30)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)

    # ── 边界: max_results=0 / 负数 / 超大值 ─────────────────

    def test_boundary_zero_negative_large(self):
        """边界: max_results=0/负数/超大值 → 不崩、单次 ≥1 帖、超量不超上限"""
        for bad_value in (0, -5, 10**9):
            key = self._register_fresh(f"clamp-edge-{bad_value}@test.dev")
            self._seed_credit(key, 5.0)
            self._seed_usage(key, "vibe_reddit", 20, leads_used=1)  # 超量
            res = mcp_server.vibe_reddit(
                keywords="indie hacker", max_results=bad_value, headers=auth_headers(key)
            )
            self.assertTrue(res["ok"], f"edge max_results={bad_value} failed: {res}")
            posts = res["data"]["posts"]
            self.assertGreaterEqual(len(posts), 1)  # max(1, ...) 下限保护
            self.assertLessEqual(len(posts), mcp_server.OVERQUOTA_MAX_RESULTS)
            leads = self._count_leads(posts)
            self.assertLessEqual(leads, 30)
            expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
            self.assertEqual(res["cost_usd"], expected_cost)

    def test_boundary_zero_negative_in_quota(self):
        """边界 (额度内): max_results=0/负数 → 不崩、至少 1 帖"""
        key = self._register_fresh("clamp-edge-in@test.dev")
        self._set_tier(key, "starter")
        for bad_value in (0, -5):
            res = mcp_server.vibe_reddit(
                keywords="indie hacker", max_results=bad_value, headers=auth_headers(key)
            )
            self.assertTrue(res["ok"], f"edge in-quota max_results={bad_value} failed: {res}")
            self.assertGreaterEqual(len(res["data"]["posts"]), 1)
            self.assertEqual(res["cost_usd"], 0.0)


if __name__ == "__main__":
    unittest.main()
