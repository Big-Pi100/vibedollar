"""P0-1 回归测试: usage_log 超量双写修复。

背景 (已核实根因, 生产实证同秒两条 $1.5):
  _charge() 曾内嵌 INSERT INTO usage_log (cost_usd, ts, leads_used 默认 0),
  调用方随后 _log_usage() 再写一行 (含 cost_usd + leads_used),
  导致同一超量调用在 usage_log 出现两条记录:
    - vibe_reddit 超量: _charge 行 (cost, leads_used=0) + _log_usage 行 (cost, leads_used=N)
    - vibe_knowledge 超量: 两条完全相同的 (cost=COST_AUX_CALL, leads_used=0)
  后果: SUM(cost_usd) 恒为实扣 2 倍 (财务对账失真); knowledge/cases 配额 COUNT(*) 每次超量 +2。

修复后约定 (每个调用在 usage_log 恰一行, cost_usd == 实际从钱包扣减金额):
  - 超量调用: _charge 只扣钱包, _log_usage 单行记账 (cost + leads_used)
  - 配额内调用: 单行记账, cost_usd=0.0 (reddit 历史曾记 0.002 成本核算, 已改为 0.0,
    保证 SUM(usage_log.cost_usd) == 实扣金额)

覆盖:
  1. _charge 本身不写 usage_log (单元)
  2. vibe_reddit 超量: usage_log 行数 +1 (非 +2), SUM(cost_usd) == 实扣, 余额减少量 == SUM
  3. vibe_knowledge 超量: 同上 (+1 行, cost=0.05)
  4. (v2.3: vibe_cases 已并入 vibe_knowledge, 覆盖由 3 承担)
  5. 两个工具配额内: 各 +1 行, cost=0.0, 余额不变

Run: python -m pytest tests/test_usage_log_single_write.py -q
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


def auth_headers(api_key: str) -> dict:
    """构造带 Bearer 鉴权的请求头 (模拟客户端配置 Authorization header)"""
    return {"authorization": f"Bearer {api_key}"}


class UsageLogHelperMixin:
    """配额/DB 操作辅助 (与 test_mcp_server.py / test_vibe_reddit_clamp.py 同构)。"""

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
        """手动置订阅档位 (v1.6 免费档归零后, 配额内场景需用 starter/pro)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        conn.execute("UPDATE api_keys SET tier=? WHERE api_key=?", (tier, api_key))
        conn.commit()
        conn.close()

    @staticmethod
    def _get_verification_code(email: str) -> str:
        """从 email_verifications 读当前验证码"""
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


class UsageLogSingleWriteTest(UsageLogHelperMixin, unittest.TestCase):
    """P0-1 回归: 每个调用恰一行 usage_log, SUM(cost_usd) == 实扣金额。"""

    @classmethod
    def setUpClass(cls):
        # 用临时 DB, 不污染生产数据 data/mcp_store.db
        cls._tmpdir = tempfile.mkdtemp(prefix="mcp_usage_log_test_")
        mcp_server.DB_PATH = Path(cls._tmpdir) / "test_mcp_store.db"
        mcp_server._init_db()

        # mock 底层数据源 (不真实调用外部 API/LLM)
        cls._orig_query = pm.query_knowledge
        cls._orig_collect = pm.collect_reddit
        cls._orig_discover = pm.discover_cases
        pm.query_knowledge = cls._fake_query_knowledge
        pm.collect_reddit = cls._fake_collect_reddit
        pm.discover_cases = cls._fake_discover_cases

    def setUp(self):
        # 每个用例前清空发送限速状态 (防用例间互相污染)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    @classmethod
    def tearDownClass(cls):
        pm.query_knowledge = cls._orig_query
        pm.collect_reddit = cls._orig_collect
        pm.discover_cases = cls._orig_discover

    @staticmethod
    def _fake_query_knowledge(product_type="", limit=5, min_revenue=0):
        """返回 limit 条可聚合的假案例 (revenue 递减)"""
        cases = [
            {
                "name": f"Case{i}",
                "revenue_mrr": 10000 - i * 1000,
                "tagline": f"tagline {i}",
                "category": "saas" if i % 2 == 0 else "tool",
            }
            for i in range(max(0, int(limit)))
        ]
        return {
            "similar_cases": cases,
            "available_channels": [{"name": "SEO", "cases": "c1,c2"}],
            "available_tools": [{"name": "Next.js", "cases": ""}],
            "matched_count": len(cases),
        }

    @staticmethod
    def _fake_collect_reddit(keywords, config=None, max_results=10, reddit_only=True):
        """假采集器: 返回 max_results 帖, 每帖 0 评论 → leads_used 恰好 = 帖子数, 便于精确断言"""
        from pipeline.models import RedditPost

        n = max(0, int(max_results))
        return [
            RedditPost(
                title=f"post {i} about {keywords}",
                url=f"https://reddit.com/r/test/{i}",
                subreddit="r/test",
                score=10,
                comments_count=0,
                body="sample body",
                comments=[],
            )
            for i in range(n)
        ]

    @staticmethod
    def _fake_discover_cases(min_revenue=5000, max_results=5, config=None):
        """返回 max_results 条假案例 (free 聚合视图取 3 条摘要)"""
        return [
            {
                "name": f"Case{i}",
                "revenue_mrr": 10000 - i * 500,
                "tagline": f"tagline {i}",
                "category": "saas",
            }
            for i in range(max(0, int(max_results)))
        ]

    # ── 1. _charge 单元: 只扣钱包, 不写 usage_log ──────────────

    def test_charge_does_not_write_usage_log(self):
        """_charge 成功扣费后 usage_log 无新增行 (记账由 _log_usage 统一负责)"""
        key = self._register_fresh("charge-unit@test.dev")
        self._seed_credit(key, 1.0)
        before = self._usage_rows(key, "vibe_reddit")
        ok, msg = mcp_server._charge(key, "vibe_reddit", 0.15)
        self.assertTrue(ok, f"charge failed: {msg}")
        after = self._usage_rows(key, "vibe_reddit")
        self.assertEqual(len(after), len(before), "_charge 不应写 usage_log (P0-1)")
        self.assertAlmostEqual(self._balance(key), 0.85)  # 只扣钱包

    def test_charge_insufficient_no_log_no_deduct(self):
        """余额不足: _charge 返回 False, 不扣钱也不写 usage_log"""
        key = self._register_fresh("charge-insuf@test.dev")
        before = self._usage_rows(key, "vibe_knowledge")
        ok, msg = mcp_server._charge(key, "vibe_knowledge", 0.05)
        self.assertFalse(ok)
        self.assertIn("Insufficient", msg)
        after = self._usage_rows(key, "vibe_knowledge")
        self.assertEqual(len(after), len(before))
        self.assertAlmostEqual(self._balance(key), 0.0)

    # ── 2. vibe_reddit 超量: +1 行, SUM == 实扣 ─────────────────

    def test_overquota_reddit_single_log_row(self):
        """reddit 超量: usage_log 行数 +1 (非 +2), SUM(cost_usd) == 余额减少量"""
        key = self._register_fresh("ul-reddit-over@test.dev")
        self._seed_credit(key, 5.0)
        self._seed_usage(key, "vibe_reddit", 20, leads_used=1)  # 超 free 3 线索配额
        before = len(self._usage_rows(key, "vibe_reddit"))

        res = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=4, headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota reddit failed: {res}")
        leads = res["quota"]["used"] - 20  # 本次消耗线索 = 返回帖子数 (fake 0 评论)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertGreater(leads, 0)
        self.assertEqual(res["cost_usd"], expected_cost)

        rows = self._usage_rows(key, "vibe_reddit")
        self.assertEqual(len(rows), before + 1, "超量调用应恰 +1 行 usage_log (P0-1)")
        # 新增行: cost == 实扣, leads_used == 本次线索数
        new_row = rows[-1]
        self.assertAlmostEqual(new_row[1], expected_cost)
        self.assertEqual(new_row[2], leads)
        # SUM(cost_usd) == 实扣金额 (seed 行 cost=0, 仅新增行有成本)
        total_cost = sum(r[1] for r in rows)
        self.assertAlmostEqual(total_cost, expected_cost)
        # 余额减少量 == SUM(cost_usd)
        balance_delta = 5.0 - self._balance(key)
        self.assertAlmostEqual(balance_delta, total_cost)
        self.assertAlmostEqual(self._balance(key), 5.0 - expected_cost)

    def test_overquota_reddit_two_calls_still_one_row_each(self):
        """连续两次超量: 每次恰 +1 行, SUM 仍等于两次实扣之和"""
        key = self._register_fresh("ul-reddit-over2@test.dev")
        self._seed_credit(key, 5.0)
        self._seed_usage(key, "vibe_reddit", 20, leads_used=1)
        before = len(self._usage_rows(key, "vibe_reddit"))

        res1 = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=3, headers=auth_headers(key)
        )
        self.assertTrue(res1["ok"])
        res2 = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=3, headers=auth_headers(key)
        )
        self.assertTrue(res2["ok"])
        rows = self._usage_rows(key, "vibe_reddit")
        self.assertEqual(len(rows), before + 2, "两次超量应各 +1 行, 共 +2 (P0-1)")
        total_cost = sum(r[1] for r in rows)
        self.assertAlmostEqual(total_cost, 5.0 - self._balance(key))

    # ── 3. vibe_knowledge 超量: +1 行, SUM == 实扣 ──────────────

    def test_overquota_knowledge_single_log_row(self):
        """knowledge 超量: usage_log 行数 +1 (非 +2), SUM(cost_usd) == 0.05"""
        key = self._register_fresh("ul-kn-over@test.dev")
        self._seed_credit(key, 1.0)
        self._seed_usage(key, "vibe_knowledge", 50)  # 超 free 50 次配额
        before = len(self._usage_rows(key, "vibe_knowledge"))

        res = mcp_server.vibe_knowledge(
            product_type="saas", headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota knowledge failed: {res}")
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)

        rows = self._usage_rows(key, "vibe_knowledge")
        self.assertEqual(len(rows), before + 1, "超量调用应恰 +1 行 usage_log (P0-1)")
        total_cost = sum(r[1] for r in rows)
        self.assertAlmostEqual(total_cost, mcp_server.COST_AUX_CALL)
        # 余额减少量 == SUM(cost_usd)
        self.assertAlmostEqual(1.0 - self._balance(key), total_cost)

    # ── 4. (v2.3: vibe_cases 已并入 vibe_knowledge, 超量单行由 knowledge 覆盖) ──

    # ── 5. 配额内: 各 +1 行, cost=0.0, 余额不变 ─────────────────

    def test_in_quota_two_tools_single_row_cost_zero(self):
        """配额内两个工具: 各 +1 行, cost_usd=0.0, 余额不变 (reddit 不再记 0.002 成本核算)"""
        key = self._register_fresh("ul-in-quota@test.dev")
        # v1.6 免费档归零 (free 0 配额 → 永走付费通道), 配额内场景需用 starter
        self._set_tier(key, "starter")

        # reddit 配额内 (starter 800 线索, 返回 2 帖 → leads=2 ≤ 500)
        res_r = mcp_server.vibe_reddit(
            keywords="indie hacker", max_results=2, headers=auth_headers(key)
        )
        self.assertTrue(res_r["ok"], f"in-quota reddit failed: {res_r}")
        self.assertEqual(res_r["cost_usd"], 0.0)
        rows_r = self._usage_rows(key, "vibe_reddit")
        self.assertEqual(len(rows_r), 1, "配额内 reddit 应恰 +1 行")
        self.assertAlmostEqual(rows_r[0][1], 0.0, "配额内 reddit cost_usd 应为 0 (P0-1)")
        self.assertGreater(rows_r[0][2], 0)

        # knowledge 配额内 (starter aux 不限)
        res_k = mcp_server.vibe_knowledge(
            product_type="saas", headers=auth_headers(key)
        )
        self.assertTrue(res_k["ok"], f"in-quota knowledge failed: {res_k}")
        self.assertEqual(res_k["cost_usd"], 0.0)
        rows_k = self._usage_rows(key, "vibe_knowledge")
        self.assertEqual(len(rows_k), 1, "配额内 knowledge 应恰 +1 行")
        self.assertAlmostEqual(rows_k[0][1], 0.0)

        # 余额不变 (starter 未充值 0.0, 配额内不扣)
        self.assertAlmostEqual(self._balance(key), 0.0)


if __name__ == "__main__":
    unittest.main()
